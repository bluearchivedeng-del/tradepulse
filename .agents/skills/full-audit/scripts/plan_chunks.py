#!/usr/bin/env python3
"""Deterministic repository file enumerator, dual-limit chunker, and coverage verifier.

Pure Python standard library (zero third-party dependencies).
Designed for the `full-audit` skill so that every text file, every line, and every
byte in scope is mathematically accounted for without truncation or silent skips.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

DEFAULT_MAX_LINES = 450
DEFAULT_MAX_BYTES = 28_000
DEFAULT_OVERLAP_LINES = 20
DEFAULT_MAX_OVERLAP_BYTES = 4_000
LONG_LINE_OVERLAP_CHARS = 200

# Packing: several chunks are reviewed by ONE agent to amortize the per-agent fixed
# cost (system prompt + tool schemas). Packs keep file order for locality.
DEFAULT_PACK_BYTES = 56_000
DEFAULT_PACK_MAX_CHUNKS = 12
# Rough cost model used only for the pre-flight estimate (not for correctness).
DEFAULT_AGENT_OVERHEAD_TOKENS = 20_000
PER_CHUNK_PROMPT_TOKENS = 150
PACK_INSTRUCTION_TOKENS = 1_200
BYTES_PER_TOKEN = 3.5
DEFAULT_WINDOW_HOURS = 5.0
DEFAULT_STOP_RATIO = 0.80
DEFAULT_FIVE_HOUR_TOKEN_LIMIT = 1_000_000
DEFAULT_MAX_RUN_TOKENS = 240_000
DEFAULT_CACHE_READ_WEIGHT = 0.10
EST_OUTPUT_THINKING_TOKENS_PER_PACK = 6_000


def default_brain_dir() -> Path:
    env_dir = os.environ.get("ANTIGRAVITY_BRAIN_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / ".gemini" / "antigravity-cli" / "brain").resolve()


def parse_iso_utc(ts: str) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def scan_window_token_usage(
    brain_dir: Path | None = None,
    window_hours: float = DEFAULT_WINDOW_HOURS,
    since_iso: str | None = None,
    cache_read_weight: float = DEFAULT_CACHE_READ_WEIGHT,
) -> dict[str, Any]:
    """Scan local Antigravity transcript.jsonl files for real token usage in the rolling window."""
    root = (brain_dir or default_brain_dir()).resolve()
    now = datetime.now(timezone.utc)
    window_cutoff = datetime.fromtimestamp(now.timestamp() - window_hours * 3600.0, tz=timezone.utc)
    run_cutoff = parse_iso_utc(since_iso) if since_iso else None

    w_in = w_cache = w_out = w_steps = 0
    r_in = r_cache = r_out = r_steps = 0
    conversations_scanned = 0

    if root.is_dir():
        for entry in sorted(root.iterdir()):
            t_path = entry / ".system_generated" / "logs" / "transcript.jsonl"
            if not t_path.is_file():
                continue
            conversations_scanned += 1
            try:
                lines = t_path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if rec.get("type") != "PLANNER_RESPONSE":
                    continue
                dt = parse_iso_utc(str(rec.get("created_at", "")))
                in_tok = int(rec.get("input_tokens") or 0)
                cache_tok = int(rec.get("cache_read_tokens") or 0)
                out_tok = int(rec.get("output_tokens") or 0)
                if dt is None or dt >= window_cutoff:
                    w_in += in_tok
                    w_cache += cache_tok
                    w_out += out_tok
                    w_steps += 1
                if run_cutoff is not None and dt is not None and dt >= run_cutoff:
                    r_in += in_tok
                    r_cache += cache_tok
                    r_out += out_tok
                    r_steps += 1

    w_billed_all = w_in + w_cache + w_out
    w_billed_no_cache = w_in + w_out
    w_weighted = int(w_in + w_out + w_cache * cache_read_weight)
    r_billed_all = r_in + r_cache + r_out
    r_billed_no_cache = r_in + r_out
    r_weighted = int(r_in + r_out + r_cache * cache_read_weight)
    return {
        "scanned_at": now.isoformat(),
        "brain_dir": str(root),
        "conversations_scanned": conversations_scanned,
        "window_hours": window_hours,
        "cache_read_weight": cache_read_weight,
        "window": {
            "planner_turns": w_steps,
            "input_tokens": w_in,
            "cache_read_tokens": w_cache,
            "output_tokens": w_out,
            "total_with_cache": w_billed_all,
            "total_without_cache": w_billed_no_cache,
            "effective_used_tokens": w_weighted,
        },
        "since_run_start": {
            "since_iso": since_iso,
            "planner_turns": r_steps,
            "input_tokens": r_in,
            "cache_read_tokens": r_cache,
            "output_tokens": r_out,
            "total_with_cache": r_billed_all,
            "total_without_cache": r_billed_no_cache,
            "effective_used_tokens": r_weighted,
        },
    }

BLOCKED_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".webp", ".avif", ".tiff",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".whl", ".egg",
    ".pyc", ".pyo", ".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".mkv", ".webm",
    ".db", ".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm", ".parquet",
})

SECRET_SUFFIXES = frozenset({
    ".key", ".pem", ".p12", ".pfx", ".jks", ".keystore", ".crt", ".p8",
})

SECRET_EXACT_NAMES = frozenset({
    ".env", ".npmrc", ".netrc", ".pypirc", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
})

SECRET_GLOBS = (
    "id_rsa.*",
    "id_ed25519.*",
    "id_ecdsa.*",
    "id_dsa.*",
    "*.secret",
    "*.secrets",
)

FALLBACK_IGNORE_DIRS = frozenset({
    ".git", "__pycache__", ".pytest_cache", "node_modules",
    ".venv", "venv", ".mypy_cache", ".ruff_cache", "dist", "build",
})

SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}


def is_secret_path(rel_path: str) -> bool:
    """Identify secret/credential files BEFORE ever opening them."""
    name = Path(rel_path).name
    lower = name.lower()
    if lower in SECRET_EXACT_NAMES:
        return True
    if lower.startswith(".env.") and not lower.endswith((".example", ".sample", ".template")):
        return True
    if Path(rel_path).suffix.lower() in SECRET_SUFFIXES:
        return True
    for pat in SECRET_GLOBS:
        if fnmatch.fnmatch(lower, pat):
            return True
    return False


def discover_files(repo_root: Path, tracked_only: bool = False) -> tuple[list[str], str]:
    """Return all candidate relative paths using NUL-delimited git output (handles non-ASCII)."""
    try:
        subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=repo_root,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cmd = ["git", "ls-files", "--cached", "-z"]
        mode = "git-tracked"
        if not tracked_only:
            cmd = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"]
            mode = "git-tracked-and-untracked"
        raw = subprocess.check_output(cmd, cwd=repo_root)
        paths = [p.decode("utf-8", errors="surrogateescape") for p in raw.split(b"\x00") if p]
        # Deduplicate while preserving deterministic sorted order.
        return sorted(set(paths)), mode
    except (subprocess.CalledProcessError, FileNotFoundError):
        found: list[str] = []
        for dirpath, dirnames, filenames in os.walk(repo_root):
            dirnames[:] = sorted(d for d in dirnames if d not in FALLBACK_IGNORE_DIRS)
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                rel = full.relative_to(repo_root).as_posix()
                found.append(rel)
        return sorted(set(found)), "filesystem-walk"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def slice_long_line(line: str, max_bytes: int) -> list[tuple[int, int, str]]:
    """Slice a single ultra-long line by UTF-8 byte budget without dropping a single character."""
    if len(line.encode("utf-8", errors="replace")) <= max_bytes:
        return [(0, len(line), line)]

    segments: list[tuple[int, int, str]] = []
    n = len(line)
    start = 0
    while start < n:
        end = start
        acc_bytes = 0
        while end < n:
            ch_bytes = len(line[end].encode("utf-8", errors="replace"))
            if acc_bytes + ch_bytes > max_bytes and end > start:
                break
            acc_bytes += ch_bytes
            end += 1
        segments.append((start, end, line[start:end]))
        if end >= n:
            break
        next_start = max(start + 1, end - LONG_LINE_OVERLAP_CHARS)
        start = next_start
    return segments


def chunk_file_lines(
    rel: str,
    lines: list[str],
    max_lines: int,
    max_bytes: int,
    overlap_lines: int,
    max_overlap_bytes: int,
) -> list[dict[str, Any]]:
    """Split text lines into overlapping chunks respecting BOTH line and UTF-8 byte caps."""
    total_lines = len(lines)
    chunks: list[dict[str, Any]] = []

    def emit_normal_chunk(start_idx: int, end_idx: int) -> None:
        # 1-based inclusive line numbers: [start_idx + 1, end_idx]
        numbered = [f"L{i + 1:05d} | {lines[i]}" for i in range(start_idx, end_idx)]
        text = "\n".join(numbered)
        raw_slice = "\n".join(lines[start_idx:end_idx])
        chunks.append({
            "chunk_id": f"{rel}#L{start_idx + 1}-L{end_idx}",
            "file": rel,
            "line_start": start_idx + 1,
            "line_end": end_idx,
            "total_lines": total_lines,
            "part": 1,
            "parts": 1,
            "char_start": None,
            "char_end": None,
            "byte_count": len(raw_slice.encode("utf-8", errors="replace")),
            "payload_bytes": len(text.encode("utf-8", errors="replace")),
            "sha256": sha256_text(text),
            "numbered_text": text,
        })

    idx = 0
    while idx < total_lines:
        line_bytes = len(lines[idx].encode("utf-8", errors="replace")) + 1
        if line_bytes > max_bytes:
            # Handle ultra-long single line without truncation.
            segs = slice_long_line(lines[idx], max_bytes)
            total_parts = len(segs)
            for part_idx, (c_start, c_end, seg_text) in enumerate(segs, start=1):
                numbered = f"L{idx + 1:05d} [part {part_idx}/{total_parts}, chars {c_start}:{c_end}] | {seg_text}"
                chunks.append({
                    "chunk_id": f"{rel}#L{idx + 1}[part{part_idx}/{total_parts}]",
                    "file": rel,
                    "line_start": idx + 1,
                    "line_end": idx + 1,
                    "total_lines": total_lines,
                    "part": part_idx,
                    "parts": total_parts,
                    "char_start": c_start,
                    "char_end": c_end,
                    "byte_count": len(seg_text.encode("utf-8", errors="replace")),
                    "payload_bytes": len(numbered.encode("utf-8", errors="replace")),
                    "sha256": sha256_text(numbered),
                    "numbered_text": numbered,
                })
            idx += 1
            continue

        start = idx
        acc_bytes = 0
        while idx < total_lines and (idx - start) < max_lines:
            lb = len(lines[idx].encode("utf-8", errors="replace")) + 1
            if lb > max_bytes:
                break
            if acc_bytes + lb > max_bytes and idx > start:
                break
            acc_bytes += lb
            idx += 1

        end = idx
        emit_normal_chunk(start, end)

        if end >= total_lines:
            break

        # Compute overlap window strictly smaller than the chunk just emitted (guarantees forward progress).
        if end < total_lines and len(lines[end].encode("utf-8", errors="replace")) + 1 > max_bytes:
            # Next line is an ultra-long single line; start directly on it without overlap.
            continue

        max_back = min(overlap_lines, end - start - 1)
        back = 0
        ov_bytes = 0
        while back < max_back:
            cand = lines[end - 1 - back]
            cb = len(cand.encode("utf-8", errors="replace")) + 1
            if ov_bytes + cb > max_overlap_bytes:
                break
            ov_bytes += cb
            back += 1
        idx = end - back

    # Self-check: mathematically assert every line 1..total_lines is covered.
    covered = set()
    for ch in chunks:
        covered.update(range(ch["line_start"], ch["line_end"] + 1))
    missing = set(range(1, total_lines + 1)) - covered
    if missing:
        raise RuntimeError(f"Internal chunking bug for {rel}: missing lines {sorted(missing)[:10]}")

    return chunks


def build_packs(
    chunks_meta: list[dict[str, Any]],
    pack_bytes: int,
    pack_max_chunks: int,
) -> list[dict[str, Any]]:
    """Greedy, order-preserving bin packing of chunks into review packs.

    Every chunk lands in exactly one pack; a chunk larger than ``pack_bytes``
    gets its own pack (never split or dropped).
    """
    packs: list[dict[str, Any]] = []
    cur_ids: list[str] = []
    cur_files: list[str] = []
    cur_bytes = 0

    def flush() -> None:
        nonlocal cur_ids, cur_files, cur_bytes
        if cur_ids:
            packs.append({
                "pack_id": f"P{len(packs) + 1:04d}",
                "chunk_ids": cur_ids,
                "files": sorted(set(cur_files)),
                "chunk_count": len(cur_ids),
                "payload_bytes": cur_bytes,
            })
        cur_ids, cur_files, cur_bytes = [], [], 0

    for ch in chunks_meta:
        size = int(ch["payload_bytes"])
        if cur_ids and (cur_bytes + size > pack_bytes or len(cur_ids) >= pack_max_chunks):
            flush()
        cur_ids.append(ch["chunk_id"])
        cur_files.append(ch["file"])
        cur_bytes += size
    flush()

    packed = [cid for p in packs for cid in p["chunk_ids"]]
    if packed != [c["chunk_id"] for c in chunks_meta]:
        raise RuntimeError("Internal packing bug: pack membership does not match chunk list")
    return packs


def estimate_tokens(payload_bytes: int, n_chunks: int, n_agents: int, overhead: int) -> int:
    code = payload_bytes / BYTES_PER_TOKEN
    return int(code + n_chunks * PER_CHUNK_PROMPT_TOKENS + n_agents * (overhead + PACK_INSTRUCTION_TOKENS))


def cmd_plan(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    prefixes = [p.lstrip("./") for p in (args.prefixes or []) if p]
    excludes = [e for e in (args.exclude or []) if e]
    discovered, discovery_mode = discover_files(repo_root, tracked_only=args.tracked_only)

    skipped: list[dict[str, str]] = []
    planned_files: list[dict[str, Any]] = []
    all_chunks_meta: list[dict[str, Any]] = []

    chunks_jsonl_path = out_dir / "chunks.jsonl"
    manifest_path = out_dir / "manifest.json"

    with chunks_jsonl_path.open("w", encoding="utf-8") as cf:
        for rel in discovered:
            if prefixes and not any(rel == pref.rstrip("/") or rel.startswith(pref.rstrip("/") + "/") or rel.startswith(pref) for pref in prefixes):
                skipped.append({"file": rel, "reason": "outside_prefix"})
                continue

            if excludes and any(fnmatch.fnmatch(rel, pat) for pat in excludes):
                skipped.append({"file": rel, "reason": "excluded_pattern"})
                continue

            if is_secret_path(rel):
                skipped.append({"file": rel, "reason": "secret_file"})
                continue

            full_path = repo_root / rel
            if full_path.is_symlink():
                try:
                    resolved = full_path.resolve(strict=True)
                    resolved.relative_to(repo_root)
                except (OSError, ValueError):
                    skipped.append({"file": rel, "reason": "symlink_outside_or_broken"})
                    continue

            if not full_path.is_file():
                skipped.append({"file": rel, "reason": "not_regular_file"})
                continue

            if full_path.suffix.lower() in BLOCKED_SUFFIXES:
                skipped.append({"file": rel, "reason": "blocked_binary_suffix"})
                continue

            raw_bytes = full_path.read_bytes()
            if len(raw_bytes) == 0:
                skipped.append({"file": rel, "reason": "empty_file"})
                continue

            if b"\x00" in raw_bytes[:8192]:
                skipped.append({"file": rel, "reason": "binary_nul_bytes"})
                continue

            text = raw_bytes.decode("utf-8", errors="replace")
            lines = text.splitlines()
            if not lines:
                skipped.append({"file": rel, "reason": "empty_file"})
                continue

            file_chunks = chunk_file_lines(
                rel=rel,
                lines=lines,
                max_lines=args.max_lines,
                max_bytes=args.max_bytes,
                overlap_lines=args.overlap_lines,
                max_overlap_bytes=DEFAULT_MAX_OVERLAP_BYTES,
            )

            planned_files.append({
                "file": rel,
                "lines": len(lines),
                "bytes": len(raw_bytes),
                "chunks": len(file_chunks),
                "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            })

            for ch in file_chunks:
                cf.write(json.dumps(ch, ensure_ascii=False) + "\n")
                meta = {k: v for k, v in ch.items() if k != "numbered_text"}
                all_chunks_meta.append(meta)

    packs = build_packs(all_chunks_meta, args.pack_bytes, args.pack_max_chunks)
    packs_path = out_dir / "packs.json"
    packs_path.write_text(json.dumps(packs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    total_payload = sum(int(c["payload_bytes"]) for c in all_chunks_meta)
    overhead = args.agent_overhead_tokens
    avg_pack_bytes = (total_payload // len(packs)) if packs else 0
    est_per_pack_input = estimate_tokens(
        avg_pack_bytes,
        max(1, round(len(all_chunks_meta) / len(packs))) if packs else 0,
        1 if packs else 0,
        overhead,
    )
    estimate = {
        "note": (
            "Rough single-turn INPUT-token estimate (excludes model thinking/output tokens and any "
            "extra tool-call turns, each of which re-sends the whole context)."
        ),
        "agents_if_unpacked": len(all_chunks_meta),
        "agents_packed": len(packs),
        "est_input_tokens_unpacked": estimate_tokens(total_payload, len(all_chunks_meta), len(all_chunks_meta), overhead),
        "est_input_tokens_packed": estimate_tokens(total_payload, len(all_chunks_meta), len(packs), overhead),
        "est_input_tokens_per_pack_avg": est_per_pack_input,
        "est_input_tokens_default_3_packs": est_per_pack_input * min(3, len(packs)),
        "assumed_agent_overhead_tokens": overhead,
        "payload_bytes": total_payload,
    }

    skipped_counts = dict(sorted(Counter(s["reason"] for s in skipped).items()))
    manifest = {
        "schema_version": 3,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "repo_root": str(repo_root),
        "discovery_mode": discovery_mode,
        "prefixes": prefixes,
        "excludes": excludes,
        "limits": {
            "max_lines": args.max_lines,
            "max_bytes": args.max_bytes,
            "overlap_lines": args.overlap_lines,
            "pack_bytes": args.pack_bytes,
            "pack_max_chunks": args.pack_max_chunks,
        },
        "estimate": estimate,
        "counts": {
            "total_discovered": len(discovered),
            "planned_files": len(planned_files),
            "planned_lines": sum(f["lines"] for f in planned_files),
            "planned_bytes": sum(f["bytes"] for f in planned_files),
            "planned_chunks": len(all_chunks_meta),
            "planned_packs": len(packs),
            "skipped_total": len(skipped),
            "skipped_by_reason": skipped_counts,
        },
        "files": planned_files,
        "chunks": all_chunks_meta,
        "skipped": skipped,
    }

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Sanity check: accounted paths == total_discovered.
    assert len(planned_files) + len(skipped) == len(discovered), "Path accounting mismatch"

    usage_now = scan_window_token_usage(
        window_hours=DEFAULT_WINDOW_HOURS,
        cache_read_weight=DEFAULT_CACHE_READ_WEIGHT,
    )

    print(json.dumps({
        "manifest": str(manifest_path),
        "chunks_jsonl": str(chunks_jsonl_path),
        "packs_json": str(packs_path),
        "counts": manifest["counts"],
        "estimate": estimate,
        "rolling_5h_token_usage": usage_now["window"],
    }, ensure_ascii=False, indent=2))
    return 0


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    items: list[dict[str, Any]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Corrupt JSONL in {path} line {lineno}: {exc}") from exc
    return items


def cmd_verify(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).resolve()
    manifest_path = out_dir / "manifest.json"
    results_path = out_dir / "results.jsonl"
    errors_path = out_dir / "errors.jsonl"
    cross_file_path = out_dir / "cross_file_results.json"

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    results = load_jsonl(results_path)
    errors = load_jsonl(errors_path)
    cross_file_data = (
        json.loads(cross_file_path.read_text(encoding="utf-8"))
        if cross_file_path.is_file()
        else None
    )

    planned_chunks = {c["chunk_id"]: c for c in manifest["chunks"]}
    valid_by_id: dict[str, dict[str, Any]] = {}
    hash_mismatches: list[dict[str, str]] = []
    id_mismatches: list[dict[str, str]] = []

    for rec in results:
        cid = rec.get("chunk_id")
        if cid not in planned_chunks:
            continue
        expected = planned_chunks[cid]
        if rec.get("sha256") != expected["sha256"]:
            hash_mismatches.append({
                "chunk_id": cid,
                "expected_sha256": expected["sha256"],
                "actual_sha256": str(rec.get("sha256", "")),
            })
            continue
        payload = rec.get("result") or {}
        if payload.get("chunk_id") != cid:
            id_mismatches.append({
                "expected_chunk_id": cid,
                "returned_chunk_id": str(payload.get("chunk_id", "")),
            })
            continue
        # Latest valid result wins (supports clean resume).
        valid_by_id[cid] = rec

    missing_chunks = [cid for cid in planned_chunks if cid not in valid_by_id]

    # Verify per-file line and multi-part coverage mathematically.
    file_coverage_gaps: list[dict[str, Any]] = []
    covered_lines_total = 0
    covered_files = 0
    covered_bytes_total = 0

    chunks_by_file: dict[str, list[dict[str, Any]]] = {}
    for c in manifest["chunks"]:
        chunks_by_file.setdefault(c["file"], []).append(c)

    for fmeta in manifest["files"]:
        rel = fmeta["file"]
        f_chunks = chunks_by_file.get(rel, [])
        covered_lines: set[int] = set()
        missing_parts: list[str] = []
        all_chunks_ok = True
        for c in f_chunks:
            if c["chunk_id"] in valid_by_id:
                if c["parts"] == 1:
                    covered_lines.update(range(c["line_start"], c["line_end"] + 1))
            else:
                all_chunks_ok = False
                if c["parts"] > 1:
                    missing_parts.append(c["chunk_id"])

        # For multi-part single lines, only count the line as covered if ALL parts succeeded.
        multipart_lines: dict[int, list[dict[str, Any]]] = {}
        for c in f_chunks:
            if c["parts"] > 1:
                multipart_lines.setdefault(c["line_start"], []).append(c)
        for lineno, parts_list in multipart_lines.items():
            if all(p["chunk_id"] in valid_by_id for p in parts_list):
                covered_lines.add(lineno)

        expected_lines = set(range(1, fmeta["lines"] + 1))
        uncovered = sorted(expected_lines - covered_lines)
        covered_lines_total += len(covered_lines)
        if not uncovered and all_chunks_ok:
            covered_files += 1
            covered_bytes_total += fmeta["bytes"]
        else:
            file_coverage_gaps.append({
                "file": rel,
                "uncovered_lines_count": len(uncovered),
                "uncovered_lines_sample": uncovered[:20],
                "missing_parts": missing_parts,
            })

    # Deduplicate findings from valid chunk results.
    dedup_findings: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, int, int, str]] = set()
    for cid in planned_chunks:
        rec = valid_by_id.get(cid)
        if not rec:
            continue
        file_rel = planned_chunks[cid]["file"]
        for f in (rec.get("result") or {}).get("findings", []):
            key = (
                file_rel,
                int(f.get("line_start", 0)),
                int(f.get("line_end", 0)),
                str(f.get("title", "")).strip().lower(),
            )
            if key in seen_keys:
                continue
            seen_keys.add(key)
            dedup_findings.append({"file": file_rel, "chunk_id": cid, **f})

    dedup_findings.sort(
        key=lambda x: (
            SEVERITY_RANK.get(str(x.get("severity", "")), 9),
            x["file"],
            int(x.get("line_start", 0)),
        )
    )

    cross_findings = []
    if isinstance(cross_file_data, dict):
        cross_findings = cross_file_data.get("findings", []) or []
        cross_findings.sort(
            key=lambda x: (
                SEVERITY_RANK.get(str(x.get("severity", "")), 9),
                str(x.get("title", "")),
            )
        )

    planned_files_cnt = manifest["counts"]["planned_files"]
    planned_lines_cnt = manifest["counts"]["planned_lines"]
    planned_bytes_cnt = manifest["counts"]["planned_bytes"]
    planned_chunks_cnt = manifest["counts"]["planned_chunks"]

    verified_100 = (
        len(missing_chunks) == 0
        and len(hash_mismatches) == 0
        and len(id_mismatches) == 0
        and len(file_coverage_gaps) == 0
        and len(errors) == 0
        and covered_files == planned_files_cnt
        and covered_lines_total == planned_lines_cnt
    )

    sev_counts = dict(Counter(f.get("severity", "UNKNOWN") for f in dedup_findings))
    cross_sev_counts = dict(Counter(f.get("severity", "UNKNOWN") for f in cross_findings))

    report = {
        "verified_100_percent": verified_100,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "discovery_mode": manifest["discovery_mode"],
        "prefixes": manifest["prefixes"],
        "coverage": {
            "total_discovered": manifest["counts"]["total_discovered"],
            "skipped_total": manifest["counts"]["skipped_total"],
            "skipped_by_reason": manifest["counts"]["skipped_by_reason"],
            "covered_files": covered_files,
            "planned_files": planned_files_cnt,
            "covered_lines": covered_lines_total,
            "planned_lines": planned_lines_cnt,
            "covered_bytes": covered_bytes_total,
            "planned_bytes": planned_bytes_cnt,
            "reviewed_chunks": len(valid_by_id),
            "planned_chunks": planned_chunks_cnt,
            "missing_chunks": missing_chunks,
            "hash_mismatches": hash_mismatches,
            "id_mismatches": id_mismatches,
            "file_coverage_gaps": file_coverage_gaps,
            "recorded_errors": errors,
        },
        "findings_summary": {
            "chunk_findings_total": len(dedup_findings),
            "chunk_by_severity": sev_counts,
            "cross_file_findings_total": len(cross_findings),
            "cross_file_by_severity": cross_sev_counts,
        },
        "findings": dedup_findings,
        "cross_file_findings": cross_findings,
        "skipped": manifest["skipped"],
    }

    report_json_path = out_dir / "audit_report.json"
    report_md_path = out_dir / "audit_report.md"
    report_json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Build human-readable Markdown report.
    pct = lambda a, b: "100.00%" if b == 0 else f"{(a / b) * 100:.2f}%"
    status_line = (
        "✅ **VERIFIED 100% COVERAGE** (0 missing chunks, 0 line gaps, 0 hash mismatches)"
        if verified_100
        else "⚠️ **INCOMPLETE COVERAGE** — see missing/failed chunks below before trusting completeness"
    )
    md_lines = [
        "# Full-Repository Audit Report",
        "",
        status_line,
        "",
        "## 1. Coverage Proof Table",
        "",
        "| Metric | Covered | Planned | Rate |",
        "| :--- | ---: | ---: | ---: |",
        f"| Text Files | {covered_files} | {planned_files_cnt} | {pct(covered_files, planned_files_cnt)} |",
        f"| Source Lines | {covered_lines_total} | {planned_lines_cnt} | {pct(covered_lines_total, planned_lines_cnt)} |",
        f"| Source Bytes | {covered_bytes_total} | {planned_bytes_cnt} | {pct(covered_bytes_total, planned_bytes_cnt)} |",
        f"| Audit Chunks | {len(valid_by_id)} | {planned_chunks_cnt} | {pct(len(valid_by_id), planned_chunks_cnt)} |",
        "",
        f"- **Discovery Mode**: `{manifest['discovery_mode']}` (`total_discovered = {manifest['counts']['total_discovered']}`)",
        f"- **Scope Prefixes**: `{manifest['prefixes'] or ['<entire repo>']}`",
        f"- **Skipped Breakdown (`{manifest['counts']['skipped_total']}`)**: `{json.dumps(manifest['counts']['skipped_by_reason'], ensure_ascii=False)}`",
        f"- **Missing Chunks**: `{len(missing_chunks)}` | **Recorded Errors**: `{len(errors)}` | **Hash Mismatches**: `{len(hash_mismatches)}`",
        "",
    ]

    if missing_chunks or errors or hash_mismatches or file_coverage_gaps:
        md_lines.append("### Coverage Anomalies")
        md_lines.append("")
        if missing_chunks:
            md_lines.append(f"- Missing chunks: `{missing_chunks}`")
        if errors:
            md_lines.append(f"- Errors: `{json.dumps(errors, ensure_ascii=False)}`")
        if hash_mismatches:
            md_lines.append(f"- Hash mismatches: `{json.dumps(hash_mismatches, ensure_ascii=False)}`")
        if file_coverage_gaps:
            md_lines.append(f"- File gaps: `{json.dumps(file_coverage_gaps, ensure_ascii=False)}`")
        md_lines.append("")

    md_lines.append(f"## 2. Line-by-Line Findings ({len(dedup_findings)})")
    md_lines.append("")
    if not dedup_findings:
        md_lines.append("_No findings reported in chunk review._")
        md_lines.append("")
    else:
        for sev in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
            group = [f for f in dedup_findings if f.get("severity") == sev]
            if not group:
                continue
            md_lines.append(f"### {sev} ({len(group)})")
            md_lines.append("")
            for item in group:
                md_lines.append(
                    f"- **[{item['category']}] {item['title']}** — `{item['file']}:L{item['line_start']}-L{item['line_end']}`"
                )
                if item.get("evidence"):
                    md_lines.append(f"  - Evidence: `{item['evidence']}`")
                md_lines.append(f"  - Detail: {item['detail']}")
                md_lines.append(f"  - Fix: {item['fix']}")
            md_lines.append("")

    md_lines.append(f"## 3. Cross-File & Contract Findings ({len(cross_findings)})")
    md_lines.append("")
    if not cross_findings:
        md_lines.append("_No cross-file findings reported._")
        md_lines.append("")
    else:
        for item in cross_findings:
            files_str = ", ".join(item.get("files", []))
            md_lines.append(
                f"- **[{item.get('severity', 'MEDIUM')}] [{item.get('category', 'cross-file')}] {item.get('title', '')}** — `{files_str}`"
            )
            md_lines.append(f"  - Detail: {item.get('detail', '')}")
            md_lines.append(f"  - Fix: {item.get('fix', '')}")
        md_lines.append("")

    md_lines.extend([
        "## 4. Residual Risks & Complementary Checks",
        "",
        "- Static code audit cannot directly observe live upstream API payloads, production secrets/env drift, or runtime concurrency/locking behavior.",
        "- Always pair this audit with automated static tools (e.g., linter/type-checker) and the project's test/eval suites (`make unit` / `make eval`).",
        "",
    ])

    report_md_path.write_text("\n".join(md_lines), encoding="utf-8")

    print(json.dumps({
        "verified_100_percent": verified_100,
        "report_json": str(report_json_path),
        "report_md": str(report_md_path),
        "coverage": {
            "files": f"{covered_files}/{planned_files_cnt}",
            "lines": f"{covered_lines_total}/{planned_lines_cnt}",
            "bytes": f"{covered_bytes_total}/{planned_bytes_cnt}",
            "chunks": f"{len(valid_by_id)}/{planned_chunks_cnt}",
            "missing_chunks": len(missing_chunks),
            "errors": len(errors),
        },
        "findings_summary": report["findings_summary"],
    }, ensure_ascii=False, indent=2))

    if args.strict and not verified_100:
        return 2
    return 0


def cmd_usage(args: argparse.Namespace) -> int:
    brain_dir = Path(args.brain_dir).expanduser().resolve() if args.brain_dir else default_brain_dir()
    usage = scan_window_token_usage(
        brain_dir=brain_dir,
        window_hours=args.window_hours,
        since_iso=args.since_iso,
        cache_read_weight=args.cache_read_weight,
    )
    limit = int(args.five_hour_limit)
    stop_ratio = float(args.stop_ratio)
    stop_threshold = int(limit * stop_ratio) if limit > 0 else 0
    used = int(usage["window"]["effective_used_tokens"])
    next_est = int(args.next_pack_estimate)
    projected = used + next_est

    max_run_limit = int(args.max_run_tokens)
    max_run_threshold = int(max_run_limit * stop_ratio) if max_run_limit > 0 else 0
    run_used = int(usage["since_run_start"]["effective_used_tokens"])
    run_projected = run_used + next_est

    should_stop_5h = limit > 0 and projected >= stop_threshold
    should_stop_run = max_run_limit > 0 and run_projected >= max_run_threshold
    should_stop = should_stop_5h or should_stop_run

    reason = None
    if should_stop_5h:
        pct = (projected / limit) * 100.0
        reason = (
            f"5h rolling token guard triggered: used={used:,} + next_est={next_est:,} = {projected:,} tokens "
            f"({pct:.1f}% >= {stop_ratio * 100:.0f}% of 5h limit {limit:,}, stop_threshold={stop_threshold:,})"
        )
    elif should_stop_run:
        pct = (run_projected / max_run_limit) * 100.0
        reason = (
            f"Per-run token guard triggered: run_used={run_used:,} + next_est={next_est:,} = {run_projected:,} tokens "
            f"({pct:.1f}% >= {stop_ratio * 100:.0f}% of max_run_tokens {max_run_limit:,}, stop_threshold={max_run_threshold:,})"
        )

    out = {
        **usage,
        "guard": {
            "five_hour_token_limit": limit,
            "stop_ratio": stop_ratio,
            "five_hour_stop_threshold": stop_threshold,
            "window_used_tokens": used,
            "next_pack_estimate_tokens": next_est,
            "window_projected_tokens": projected,
            "window_used_ratio": round(used / limit, 4) if limit > 0 else 0.0,
            "window_projected_ratio": round(projected / limit, 4) if limit > 0 else 0.0,
            "max_run_tokens": max_run_limit,
            "max_run_stop_threshold": max_run_threshold,
            "run_used_tokens": run_used,
            "run_projected_tokens": run_projected,
            "should_stop": should_stop,
            "stop_reason": reason,
        },
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deterministic full-audit chunk planner & coverage verifier")
    sub = parser.add_subparsers(dest="command", required=True)

    p_plan = sub.add_parser("plan", help="Discover files, chunk by lines & bytes, write manifest.json & chunks.jsonl")
    p_plan.add_argument("--repo-root", default=".", help="Repository root directory")
    p_plan.add_argument("--out-dir", required=True, help="Directory to write manifest.json and chunks.jsonl")
    p_plan.add_argument("--prefixes", nargs="*", default=[], help="Optional relative directory/file prefixes")
    p_plan.add_argument("--max-lines", type=int, default=DEFAULT_MAX_LINES)
    p_plan.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    p_plan.add_argument("--overlap-lines", type=int, default=DEFAULT_OVERLAP_LINES)
    p_plan.add_argument("--tracked-only", action="store_true", help="Only scan git-tracked files")
    p_plan.add_argument("--exclude", nargs="*", default=[], help="Optional fnmatch globs on relative paths to skip (recorded as excluded_pattern)")
    p_plan.add_argument("--pack-bytes", type=int, default=DEFAULT_PACK_BYTES, help="Max numbered-payload bytes reviewed by one agent")
    p_plan.add_argument("--pack-max-chunks", type=int, default=DEFAULT_PACK_MAX_CHUNKS, help="Max chunks reviewed by one agent")
    p_plan.add_argument("--agent-overhead-tokens", type=int, default=DEFAULT_AGENT_OVERHEAD_TOKENS, help="Assumed fixed tokens per agent (estimate only)")
    p_plan.set_defaults(func=cmd_plan)

    p_verify = sub.add_parser("verify", help="Verify 100%% chunk/line/byte coverage and write audit_report.{json,md}")
    p_verify.add_argument("--out-dir", required=True, help="Checkpoint directory containing manifest.json & results.jsonl")
    p_verify.add_argument("--strict", action="store_true", help="Exit non-zero if coverage is < 100%%")
    p_verify.set_defaults(func=cmd_verify)

    p_usage = sub.add_parser("usage", help="Check real rolling 5-hour token usage across local transcripts and evaluate 80%% stop guard")
    p_usage.add_argument("--brain-dir", default="", help="Path to Antigravity brain directory (defaults to ~/.gemini/antigravity-cli/brain)")
    p_usage.add_argument("--window-hours", type=float, default=DEFAULT_WINDOW_HOURS, help="Rolling quota window in hours (default 5.0)")
    p_usage.add_argument("--five-hour-limit", type=int, default=DEFAULT_FIVE_HOUR_TOKEN_LIMIT, help="5-hour token limit (default 1,000,000)")
    p_usage.add_argument("--max-run-tokens", type=int, default=DEFAULT_MAX_RUN_TOKENS, help="Per-run token cap (default 240,000)")
    p_usage.add_argument("--stop-ratio", type=float, default=DEFAULT_STOP_RATIO, help="Stop threshold ratio (default 0.80 = 80%%)")
    p_usage.add_argument("--next-pack-estimate", type=int, default=0, help="Estimated tokens for the next pack before launching it")
    p_usage.add_argument("--since-iso", default="", help="UTC ISO timestamp of current workflow run start")
    p_usage.add_argument("--cache-read-weight", type=float, default=DEFAULT_CACHE_READ_WEIGHT, help="Weight for cache_read_tokens in quota calculation (default 0.10; set 0.0 to ignore cache reads or 1.0 for raw sum)")
    p_usage.set_defaults(func=cmd_usage)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    return ns.func(ns)


if __name__ == "__main__":
    sys.exit(main())
