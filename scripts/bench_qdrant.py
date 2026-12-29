#!/usr/bin/env python3
"""tradepulse 十亿级同构 Qdrant 量化压测实验台（exact / fp32 / sq8 / bq）。

一键创建 4 个对照临时 Collection（默认 50,000 条 1024d 单位球面聚类向量，支持 --n 200000 ~ 1000000）：
  1. `bench_exact`      Flat 精确暴力搜索基准（exact=True, Recall@10 = 100.0%）
  2. `bench_hnsw_fp32`  标准 HNSW (m=16, ef_construct=128) + on_disk=True（无量化）
  3. `bench_hnsw_sq8`   INT8 SQ8 (quantile=0.99, always_ram=True) + on_disk=True + rescore=True
  4. `bench_hnsw_bq`    1-bit BQ (always_ram=True) + on_disk=True + oversampling=4.0 + rescore=True

量化输出：建库/索引耗时、Qdrant 实测内存/向量理论十亿级内存推演、Recall@10 vs Exact 折损、P50/P95/P99 查询延迟。
默认压测结束后自动清理临时 Collection（传 --keep 可保留供 Web Dashboard 观摩）。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
from pathlib import Path
import random
import sys
import time
from typing import Any

# 允许在仓库根目录或容器 /app 直接运行
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import httpx
from qdrant_client import QdrantClient, models

from src import config

try:
    import numpy as np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]


def _percentile(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    xs = sorted(vals)
    idx = (len(xs) - 1) * max(0.0, min(100.0, pct)) / 100.0
    lo = int(math.floor(idx))
    hi = min(len(xs) - 1, int(math.ceil(idx)))
    if lo == hi:
        return xs[lo]
    return xs[lo] * (1.0 - (idx - lo)) + xs[hi] * (idx - lo)


def _generate_manifold_dataset(
    n: int,
    n_queries: int,
    dim: int,
    *,
    seed: int = 42,
    n_clusters: int = 128,
    intrinsic_dim: int = 64,
) -> tuple[Any, Any]:
    """生成贴近真实神经网络 Embedding 几何特征的低本征维语义流形向量（1024d 单位球面）。

    说明：真实语义向量（如 Qwen3-Embedding-8B）并非 1024 维各向同性白噪声（高维白噪声下任意两点余弦
    均退化为 0±1/√d，破坏近邻几何结构），而是分布在低本征维流形与主题簇附近（类内余弦 ~0.65~0.90）。
    本函数通过共享语义中心 + 范数按 1/√d 精确标定的低维流形扰动，严格还原真实检索近邻分布。
    """
    eff_k = min(intrinsic_dim, dim)
    if np is not None:
        rng = np.random.default_rng(seed)
        # 构造近似正交投影矩阵 B ∈ R^(eff_k × dim) 与语义主题中心
        basis = rng.standard_normal((eff_k, dim), dtype=np.float32)
        basis /= np.linalg.norm(basis, axis=1, keepdims=True) + np.float32(1e-12)

        center_coords = rng.standard_normal((n_clusters, eff_k), dtype=np.float32)
        centers = center_coords @ basis
        centers /= np.linalg.norm(centers, axis=1, keepdims=True) + np.float32(1e-12)

        def _sample(count: int, *, manifold_sigma: float, residual_norm: float) -> Any:
            assign = rng.integers(0, n_clusters, size=count)
            local = (rng.standard_normal((count, eff_k), dtype=np.float32) * np.float32(manifold_sigma)) @ basis
            local_norms = np.linalg.norm(local, axis=1, keepdims=True)
            local *= np.float32(0.55) / np.maximum(local_norms, np.float32(1e-12))

            resid = rng.standard_normal((count, dim), dtype=np.float32)
            resid_norms = np.linalg.norm(resid, axis=1, keepdims=True)
            resid *= np.float32(residual_norm) / np.maximum(resid_norms, np.float32(1e-12))

            vecs = centers[assign] + local + resid
            vecs /= np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), np.float32(1e-12))
            return vecs

        corpus = _sample(n, manifold_sigma=0.35, residual_norm=0.20)
        queries = _sample(n_queries, manifold_sigma=0.35, residual_norm=0.22)
        return corpus, queries

    rng_py = random.Random(seed)
    scale = 1.0 / math.sqrt(dim)
    centers_py = []
    for _ in range(n_clusters):
        c = [rng_py.gauss(0.0, 1.0) for _ in range(dim)]
        cn = math.sqrt(sum(x * x for x in c)) or 1.0
        centers_py.append([x / cn for x in c])

    def _sample_py(count: int, noise_norm: float) -> list[list[float]]:
        out = []
        for _ in range(count):
            c = centers_py[rng_py.randrange(n_clusters)]
            v = [cx + rng_py.gauss(0.0, noise_norm * scale) for cx in c]
            vn = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / vn for x in v])
        return out

    return _sample_py(n, 0.55), _sample_py(n_queries, 0.55)


def _qdrant_metrics_rss_mb(url: str, api_key: str) -> float | None:
    """读取 Qdrant /metrics 中常驻内存（若版本未暴露则安全返回 None）。"""
    try:
        headers = {"api-key": api_key} if api_key else {}
        resp = httpx.get(f"{url}/metrics", headers=headers, timeout=3.0, trust_env=False)
        if resp.status_code != 200:
            return None
        for line in resp.text.splitlines():
            if line.startswith("memory_resident_bytes "):
                val = float(line.split()[-1])
                return round(val / (1024.0 * 1024.0), 2)
    except Exception:  # noqa: BLE001
        return None
    return None


def _wait_collection_green(client: QdrantClient, name: str, *, timeout_s: float = 180.0) -> float:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        info = client.get_collection(name)
        status_s = str(getattr(info, "status", "")).lower()
        if "green" in status_s:
            return time.monotonic() - t0
        time.sleep(0.25)
    return time.monotonic() - t0


def _create_bench_collection(client: QdrantClient, name: str, *, dim: int, profile: str) -> None:
    if client.collection_exists(name):
        client.delete_collection(name)

    if profile == "exact":
        hnsw = models.HnswConfigDiff(m=0)
        qcfg = None
        on_disk = False
    elif profile == "fp32":
        hnsw = models.HnswConfigDiff(m=16, ef_construct=128)
        qcfg = None
        on_disk = True
    elif profile == "sq8":
        hnsw = models.HnswConfigDiff(m=16, ef_construct=128)
        qcfg = models.ScalarQuantization(
            scalar=models.ScalarQuantizationConfig(
                type=models.ScalarType.INT8,
                quantile=0.99,
                always_ram=True,
            ),
        )
        on_disk = True
    elif profile == "bq":
        hnsw = models.HnswConfigDiff(m=16, ef_construct=128)
        qcfg = models.BinaryQuantization(
            binary=models.BinaryQuantizationConfig(always_ram=True),
        )
        on_disk = True
    else:
        raise ValueError(f"Unknown profile: {profile}")

    client.create_collection(
        collection_name=name,
        vectors_config=models.VectorParams(
            size=dim,
            distance=models.Distance.COSINE,
            on_disk=on_disk,
            hnsw_config=hnsw,
        ),
        quantization_config=qcfg,
    )


def _upload_vectors(client: QdrantClient, name: str, vecs: Any, *, batch_size: int = 1000) -> float:
    n = len(vecs)
    t0 = time.monotonic()
    for start in range(0, n, batch_size):
        end = min(n, start + batch_size)
        batch_ids = list(range(start, end))
        batch_vecs = vecs[start:end].tolist() if np is not None else vecs[start:end]
        client.upsert(
            collection_name=name,
            points=models.Batch(ids=batch_ids, vectors=batch_vecs),
            wait=False,
        )
    # 最后同步等待优化与索引收敛
    _wait_collection_green(client, name)
    return time.monotonic() - t0


def _search_params_for(profile: str) -> models.SearchParams | None:
    if profile == "exact":
        return models.SearchParams(exact=True)
    if profile == "fp32":
        return models.SearchParams(hnsw_ef=128)
    if profile == "sq8":
        return models.SearchParams(
            hnsw_ef=128,
            quantization=models.QuantizationSearchParams(rescore=True, oversampling=2.0),
        )
    if profile == "bq":
        return models.SearchParams(
            hnsw_ef=128,
            quantization=models.QuantizationSearchParams(rescore=True, oversampling=4.0),
        )
    return None


def _theoretical_ram_gb_per_billion(dim: int, profile: str) -> float:
    """推演十亿（1e9）条向量的纯向量常驻内存需求（不含 HNSW 图边开销）。"""
    if profile in ("exact", "fp32"):
        bytes_per_vec = dim * 4.0
    elif profile == "sq8":
        bytes_per_vec = dim * 1.0
    elif profile == "bq":
        bytes_per_vec = dim / 8.0
    else:
        bytes_per_vec = dim * 4.0
    return round((bytes_per_vec * 1e9) / (1024.0**3), 1)


def run_benchmark(
    *,
    n: int = 50_000,
    dim: int = 1024,
    n_queries: int = 50,
    top_k: int = 10,
    url: str = "",
    api_key: str = "",
    keep: bool = False,
    save_report: bool = True,
) -> dict[str, Any]:
    eff_url = (url or config.qdrant_url() or "http://127.0.0.1:6333").rstrip("/")
    eff_key = api_key or config.qdrant_api_key()
    client = QdrantClient(
        url=eff_url,
        api_key=eff_key or None,
        timeout=60.0,
        prefer_grpc=False,
        check_compatibility=False,
    )

    print(f"[bench] 生成 {n:,} 条 {dim}d 低本征维语义流形向量 + {n_queries} 条查询向量...", flush=True)
    t_gen = time.monotonic()
    vecs, q_vecs = _generate_manifold_dataset(n, n_queries, dim, seed=42)
    print(f"[bench] 向量生成完成 ({time.monotonic() - t_gen:.2f}s)", flush=True)

    profiles = (
        ("bench_exact", "exact"),
        ("bench_hnsw_fp32", "fp32"),
        ("bench_hnsw_sq8", "sq8"),
        ("bench_hnsw_bq", "bq"),
    )

    ground_truth: list[set[int]] = []
    rows: list[dict[str, Any]] = []
    q_list = [q_vecs[i].tolist() if np is not None else q_vecs[i] for i in range(n_queries)]

    try:
        for col_name, profile in profiles:
            print(f"[bench] 建表并索引 `{col_name}` (profile={profile})...", flush=True)
            rss_before = _qdrant_metrics_rss_mb(eff_url, eff_key)
            _create_bench_collection(client, col_name, dim=dim, profile=profile)
            build_s = _upload_vectors(client, col_name, vecs, batch_size=1000)
            info = client.get_collection(col_name)
            rss_after = _qdrant_metrics_rss_mb(eff_url, eff_key)

            # 预热 3 次
            sp = _search_params_for(profile)
            for qv in q_list[: min(3, len(q_list))]:
                client.query_points(collection_name=col_name, query=qv, search_params=sp, limit=top_k)

            # 正式计时查询
            lats_ms: list[float] = []
            pred_sets: list[set[int]] = []
            for qv in q_list:
                tq = time.monotonic()
                resp = client.query_points(collection_name=col_name, query=qv, search_params=sp, limit=top_k)
                lats_ms.append((time.monotonic() - tq) * 1000.0)
                pred_sets.append({int(pt.id) for pt in (resp.points or ())})

            if profile == "exact":
                ground_truth = pred_sets
                recall = 1.0
            else:
                recalls = [
                    len(pred.intersection(gt)) / max(1, len(gt))
                    for pred, gt in zip(pred_sets, ground_truth)
                ]
                recall = sum(recalls) / max(1, len(recalls))

            # 估算单集合量化常驻内存（MB）与十亿级推演（GB）
            bytes_per_vec = dim * 4.0 if profile in ("exact", "fp32") else (dim * 1.0 if profile == "sq8" else dim / 8.0)
            vec_ram_mb = round((n * bytes_per_vec) / (1024.0 * 1024.0), 2)
            ram_1b_gb = _theoretical_ram_gb_per_billion(dim, profile)
            rss_delta = round(rss_after - rss_before, 2) if (rss_before is not None and rss_after is not None) else None

            row = {
                "collection": col_name,
                "profile": profile,
                "points": int(getattr(info, "points_count", n) or n),
                "indexed": int(getattr(info, "indexed_vectors_count", 0) or 0),
                "segments": int(getattr(info, "segments_count", 0) or 0),
                "build_s": round(build_s, 2),
                "vec_ram_mb": vec_ram_mb,
                "rss_after_mb": rss_after,
                "rss_delta_mb": rss_delta,
                "ram_1b_gb": ram_1b_gb,
                "recall_at_k": round(recall, 4),
                "p50_ms": round(_percentile(lats_ms, 50), 2),
                "p95_ms": round(_percentile(lats_ms, 95), 2),
                "p99_ms": round(_percentile(lats_ms, 99), 2),
            }
            rows.append(row)
            print(
                f"[bench]   ✓ {col_name}: build={row['build_s']:.2f}s | Recall@{top_k}={row['recall_at_k']*100:.2f}% | "
                f"P50={row['p50_ms']:.2f}ms P95={row['p95_ms']:.2f}ms P99={row['p99_ms']:.2f}ms | "
                f"1B推演RAM={row['ram_1b_gb']:.1f}GB",
                flush=True,
            )
            # 非 --keep 时每跑完一个档位立即释放临时集合，避免大 N 压测叠加触发容器 mem_limit
            if not keep:
                try:
                    client.delete_collection(col_name)
                except Exception:  # noqa: BLE001
                    pass
    finally:
        if not keep:
            for col_name, _ in profiles:
                try:
                    if client.collection_exists(col_name):
                        client.delete_collection(col_name)
                except Exception:  # noqa: BLE001
                    pass
        client.close()

    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"# tradepulse Qdrant 十亿级同构量化压测报告 ({now})",
        "",
        f"- **规模**: `{n:,}` 条 × `{dim}d` 单位球面聚类向量（Cosine），`{n_queries}` 次查询，Top-`{top_k}`",
        f"- **Qdrant 服务**: `{config.redact_url(eff_url)}`（临时集合已{'保留' if keep else '自动清理'}）",
        "",
        f"| 对照集合 | 档位 | 建索引耗时 (s) | 向量常驻内存 (MB) | 十亿级(1B)向量内存推演 | Recall@{top_k} vs Exact | P50 (ms) | P95 (ms) | P99 (ms) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| `{r['collection']}` | `{r['profile']}` | {r['build_s']:.2f} | {r['vec_ram_mb']:.2f} | "
            f"**{r['ram_1b_gb']:.1f} GB** | {r['recall_at_k'] * 100:.2f}% | "
            f"{r['p50_ms']:.2f} | {r['p95_ms']:.2f} | {r['p99_ms']:.2f} |"
        )
    lines.append("")
    md = "\n".join(lines)

    report_path = ""
    if save_report:
        out_dir = config.evals_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        p = out_dir / f"qdrant-bench-{stamp}.md"
        p.write_text(md, encoding="utf-8")
        (out_dir / f"qdrant-bench-{stamp}.json").write_text(
            json.dumps({"n": n, "dim": dim, "queries": n_queries, "top_k": top_k, "rows": rows}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        report_path = str(p)

    print("\n" + md)
    if report_path:
        print(f"[bench] 报告已写入 {report_path}")
    return {"rows": rows, "markdown": md, "report_path": report_path}


def main() -> int:
    ap = argparse.ArgumentParser(description="tradepulse Qdrant 十亿级同构量化压测台")
    ap.add_argument("--n", type=int, default=50_000, help="向量条数（默认 50000，可扩展至 200000~1000000）")
    ap.add_argument("--dim", type=int, default=1024, help="向量维度（默认 1024）")
    ap.add_argument("--queries", type=int, default=50, help="查询条数（默认 50）")
    ap.add_argument("--top-k", type=int, default=10, help="Recall@K 的 K 值（默认 10）")
    ap.add_argument("--url", default="", help="Qdrant URL（默认读取 TPA_QDRANT_URL 或 http://127.0.0.1:6333）")
    ap.add_argument("--keep", action="store_true", help="压测后保留临时 Collection 供 Dashboard 观摩")
    args = ap.parse_args()

    run_benchmark(
        n=args.n,
        dim=args.dim,
        n_queries=args.queries,
        top_k=args.top_k,
        url=args.url,
        keep=bool(args.keep),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
