#!/usr/bin/env python3
"""tp-extract：通用公告文本语义提取运行器与全链路审计导出工具。

职责：
  1. 扫描 text_archive 中未提取或缩减后 content_hash 变更的公告；
  2. 执行 HTML→Markdown 缩减（同步刷新 text_archive.content，保留 raw_content 原始全文不动）；
  3. 调用 OpenAI 兼容 LLM 执行零锚定盲提，经三道硬守门后直接写入业务表；
  4. 将完整链路（原文/缩减 MD/完整 Prompt 输入/LLM 原始输出/守门结果/模型名）写入
     llm_extract_log，并支持 --export-audit 一键导出审计文档供更强模型定期复查。
  5. 未配置 TPA_LLM_API_KEY 时优雅降级退出 0（text_archive 原文完整保留，待补配后自动提取）。
"""
import argparse
import datetime as _dtm
import json
import os
from pathlib import Path
import sys
import time

_EXTRACT_DIR = Path(__file__).resolve().parent
_PATIENT_ROOT = _EXTRACT_DIR.parent.parent
for _p in (str(_PATIENT_ROOT), str(_EXTRACT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tp import db, llmc, net  # noqa: E402
import engine  # noqa: E402
import reduce as _reduce  # noqa: E402
import specs  # noqa: E402


def _llm_conf():
    return (os.environ.get("TPA_LLM_BASE_URL", ""),
            os.environ.get("TPA_LLM_API_KEY", ""),
            os.environ.get("TPA_LLM_MODEL", ""))


def _call_llm(system, user):
    base_url, api_key, model = _llm_conf()
    return llmc.call_json(base_url=base_url, api_key=api_key, model=model,
                          system=system, user=user, timeout=150.0)


def _interleave_buckets(buckets):
    out, idx = [], 0
    while True:
        added = False
        for b in buckets:
            if idx < len(b):
                out.append(b[idx])
                added = True
        if not added:
            break
        idx += 1
    return out


def _sync_reduced_archive(conn, source, item_key, md_text):
    """将最新缩减后的 Markdown 回写到 text_archive.content（不动 raw_content）。"""
    conn.execute(
        "UPDATE text_archive SET content=? WHERE source=? AND item_key=?",
        (md_text, source, item_key))


def _save_audit_log(conn, *, source, item_key, chash, model_name,
                    system_prompt, user_prompt, raw_out, extracted,
                    rejected, verdict, evidence, checked_at):
    raw_s = json.dumps(raw_out, ensure_ascii=False) if raw_out is not None else None
    ext_s = json.dumps({"extracted": extracted, "rejected": rejected}, ensure_ascii=False)
    conn.execute(
        "INSERT INTO llm_extract_log("
        "source, item_key, content_hash, verdict, raw_json, checked_at,"
        " model, system_prompt, user_prompt, extracted_json, evidence)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(source, item_key) DO UPDATE SET "
        "content_hash=excluded.content_hash, verdict=excluded.verdict,"
        " raw_json=excluded.raw_json, checked_at=excluded.checked_at,"
        " model=excluded.model, system_prompt=excluded.system_prompt,"
        " user_prompt=excluded.user_prompt, extracted_json=excluded.extracted_json,"
        " evidence=excluded.evidence",
        (source, item_key, chash, verdict, raw_s, checked_at,
         model_name, system_prompt, user_prompt, ext_s, evidence))
    conn.commit()


def _save_badge_mirror(conn, mirror, verdict, evidence, checked_at):
    if not mirror:
        return
    tbl, key_cols, key_vals = mirror
    cols = list(key_cols) + ["verdict", "evidence", "dom", "checked_at"]
    ph = ",".join("?" * len(cols))
    conflict = ",".join(key_cols)
    conn.execute(
        f"INSERT INTO {tbl}({','.join(cols)}) VALUES({ph}) "
        f"ON CONFLICT({conflict}) DO UPDATE SET "
        "verdict=excluded.verdict, evidence=excluded.evidence, "
        "dom=excluded.dom, checked_at=excluded.checked_at",
        (*key_vals, verdict, evidence, None, checked_at))
    conn.commit()


def run(conn, cfg=None, *, sources=None, limit=12, include_legacy=False,
        force=False, llm=None, model_name=None, sleep_s=1.0, report_dir=None):
    """增量运行通用公告文本语义提取。

    sources:        限定提取源列表（None=全部已注册 specs.SPECS）
    limit:          单轮最多处理条目数（默认 12，足够覆盖月度全部新公告；0=不限）
    include_legacy: 是否连带扫描尚未入 text_archive 的历史 korea_flash.content
    force:          忽略 content_hash 强制重跑
    """
    db.ensure_schema(conn)
    checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
    active_srcs = [s for s in (sources or specs.SPECS) if s in specs.SPECS]

    llm_fn = llm if llm is not None else (_call_llm if all(_llm_conf()[1:]) else None)
    if llm_fn is None:
        print("[tp-extract] 未配置 TPA_LLM_API_KEY，跳过 LLM 提取（原文已安全保留于 text_archive）")
        return []
    eff_model = model_name or _llm_conf()[2] or "custom"

    done_hashes = {} if force else {
        (s, k): h for s, k, h in conn.execute(
            "SELECT source, item_key, content_hash FROM llm_extract_log")
    }

    # 按源收集待处理条目（最新优先），跨源交错避免大源饿死小源
    buckets = []
    for src in active_srcs:
        spec = specs.SPECS[src]
        pending = []
        for key in spec.list_keys(conn, include_legacy=include_legacy):
            try:
                item = spec.load_item(conn, key)
            except Exception as e:  # noqa: BLE001
                print(f"[tp-extract] 装载 {src}/{key} 异常跳过: {str(e)[:80]}")
                continue
            if not item or not item.get("raw_text"):
                continue
            md = _reduce.reduce_announcement(item["raw_text"], spec.reduce_spec)
            if not md:
                continue
            chash = _reduce.content_hash(md)
            if done_hashes.get((src, key)) != chash:
                pending.append((src, key, item, md, chash))
        buckets.append(pending)

    queue = _interleave_buckets(buckets)
    if limit and limit > 0:
        queue = queue[:limit]

    results = []
    all_changes = []
    for src, key, item, md, chash in queue:
        spec = specs.SPECS[src]
        _sync_reduced_archive(conn, src, key, md)
        sys_p, usr_p = engine.build_prompt(spec, item["meta"], md)
        try:
            raw_out = llm_fn(sys_p, usr_p)
        except Exception as e:  # noqa: BLE001 单条失败不拖垮整轮
            print(f"[tp-extract] LLM 调用 {src}/{key} 失败: {str(e)[:80]}")
            continue

        extracted, quotes, rejected = engine.parse_and_validate(spec, raw_out, md)
        rec = engine.apply_extraction(
            conn, spec, key, item["db_values"], extracted, quotes, rejected, md)
        conn.commit()
        _save_audit_log(
            conn, source=src, item_key=key, chash=chash, model_name=eff_model,
            system_prompt=sys_p, user_prompt=usr_p, raw_out=raw_out,
            extracted=extracted, rejected=rejected, verdict=rec["verdict"],
            evidence=rec["evidence"], checked_at=checked_at)
        if spec.mirror_key:
            badge_v = "verified" if rec["verdict"] == "extracted" else rec["verdict"]
            _save_badge_mirror(conn, spec.mirror_key(key), badge_v, rec["evidence"], checked_at)

        all_changes.extend(rec["changes"])
        results.append({
            "source": src, "item_key": key, "verdict": rec["verdict"],
            "updates": len(rec["updates"]), "rejected": len(rejected),
            "evidence": rec["evidence"],
        })
        print(f"  [extract] {src}/{key} -> {rec['verdict']}"
              f" (写入 {len(rec['updates'])} 项, 拦截 {len(rejected)} 项)")
        if sleep_s > 0:
            net.polite_sleep(sleep_s)

    if report_dir and Path(report_dir).exists():
        summary = {
            "generated_utc": _dtm.datetime.now(_dtm.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "model": eff_model, "processed": len(results),
            "changes": all_changes,
            "needs_review": [r for r in results if r["verdict"] == "needs_review"],
        }
        (Path(report_dir) / "extract_report.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"[tp-extract] 完成: 处理 {len(results)} 篇（写入变更 {len(all_changes)} 项，"
          f"待审 {sum(1 for r in results if r['verdict'] == 'needs_review')} 篇）")
    return results


def export_audit(conn, *, source=None, since=None, limit=20, fmt="md"):
    """导出全链路审计文档（原文 + 缩减 MD + 完整输入输出 + 最终守门结果），
    供在 Vibe Coding 中交由更强模型定期复核。"""
    db.ensure_schema(conn)
    sql = (
        "SELECT l.source, l.item_key, l.model, l.verdict, l.checked_at, l.evidence,"
        " l.system_prompt, l.user_prompt, l.raw_json, l.extracted_json,"
        " a.title, a.url, a.raw_content, a.content"
        " FROM llm_extract_log l"
        " LEFT JOIN text_archive a ON a.source=l.source AND a.item_key=l.item_key"
        " WHERE 1=1"
    )
    params = []
    if source:
        sql += " AND l.source=?"
        params.append(source)
    if since:
        sql += " AND l.item_key>=?"
        params.append(since)
    sql += " ORDER BY l.checked_at DESC, l.item_key DESC LIMIT ?"
    params.append(int(limit))
    rows = conn.execute(sql, params).fetchall()

    records = []
    for r in rows:
        raw_orig = r[12] or r[13] or ""
        reduced = r[13] or ""
        records.append({
            "source": r[0], "item_key": r[1], "model": r[2], "verdict": r[3],
            "checked_at": r[4], "evidence": r[5], "title": r[10] or "",
            "url": r[11] or "", "raw_len": len(raw_orig), "reduced_len": len(reduced),
            "raw_content": raw_orig, "reduced_md": reduced,
            "system_prompt": r[6] or "", "user_prompt": r[7] or "",
            "llm_raw_output": r[8] or "", "extracted_json": r[9] or "",
        })

    if fmt == "json":
        return json.dumps(records, ensure_ascii=False, indent=2) + "\n"

    lines = [
        f"# tp-extract 语义提取审计包（共 {len(records)} 篇）", "",
        "> 用途：交给更强模型复核 ① `raw_content → reduced_md` 缩减是否遗漏关键段落；"
        "② `reduced_md → llm_raw_output → extracted_json` 数值、单位与正负号是否忠实原文。", "",
    ]
    for rec in records:
        ratio = (f"{(1 - rec['reduced_len'] / rec['raw_len']) * 100:.0f}%"
                 if rec["raw_len"] else "0%")
        lines += [
            f"## {rec['source']} / {rec['item_key']} — `{rec['verdict']}`",
            f"- 模型：`{rec['model']}` | 时间：{rec['checked_at']} | 标题：{rec['title']}",
            f"- 长度：原文 {rec['raw_len']} 字 → 缩减 MD {rec['reduced_len']} 字（压缩 {ratio}）",
            f"- 裁决摘要：{rec['evidence'] or '无变更/全一致'}", "",
            "### 1. 原始公告正文（raw_content）", "```text", rec["raw_content"][:8000], "```", "",
            "### 2. 缩减后 Markdown（reduced_md）", "```markdown", rec["reduced_md"], "```", "",
            "### 3. LLM 完整输入（user_prompt）", "```text", rec["user_prompt"], "```", "",
            "### 4. LLM 原始输出（llm_raw_output）", "```json", rec["llm_raw_output"], "```", "",
            "### 5. 三道守门与换算结果（extracted_json）", "```json", rec["extracted_json"], "```", "",
            "---", "",
        ]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="tp-extract：通用公告文本语义提取与审计导出")
    ap.add_argument("--sources", default="",
                    help="限定提取源（逗号分隔: korea_flash,motie,vnfast）")
    ap.add_argument("--limit", type=int, default=12,
                    help="单轮最多处理篇数（默认 12；0=不限）")
    ap.add_argument("--include-legacy", action="store_true",
                    help="连带扫描尚未入 text_archive 的历史 korea_flash.content")
    ap.add_argument("--force", action="store_true",
                    help="忽略 content_hash 强制重跑")
    ap.add_argument("--export-audit", action="store_true",
                    help="导出全链路审计文档供强模型复查")
    ap.add_argument("--source", default="", help="导出审计时限定单一源")
    ap.add_argument("--since", default="", help="导出审计时限定起始 item_key（如 2026-01）")
    ap.add_argument("--fmt", choices=["md", "json"], default="md", help="审计导出格式")
    ap.add_argument("--out", default="", help="审计导出文件路径（空=打印到 stdout）")
    args = ap.parse_args()

    conn = db.connect()
    try:
        if args.export_audit:
            doc = export_audit(conn, source=args.source or None,
                               since=args.since or None, limit=args.limit or 20,
                               fmt=args.fmt)
            if args.out:
                Path(args.out).write_text(doc, encoding="utf-8")
                print(f"[tp-extract] 审计包已导出至 {args.out}")
            else:
                print(doc)
            return
        srcs = [s.strip() for s in args.sources.split(",") if s.strip()] or None
        run(conn, sources=srcs, limit=args.limit,
            include_legacy=args.include_legacy, force=args.force)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
