"""在快照库上单跑采集器(修复阶梯第 1 步:复现;第 3 步:验证)。

安全模型:主线库 data/trade_pulse.db 处于只读挂载,物理不可写;
复现 = 拷贝快照到 scratch → 子进程跑 module.run(conn, cfg)(conn 指向快照)。
子进程隔离的意义:采集器抛任何异常都不波及 agent 运行时。

replay 模式:评测/离线场景直接采用给定输出,不触网不落盘——判例回放的前提。
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

from .. import config
from ..registry import ENTRIES, LEG_ENTRIES, REPLAY_TIMEOUT  # noqa: F401  单一事实源在 registry.py,保持导出兼容

_FRESHNESS_SPLIT_RE = re.compile(r"\[(?:adapter|run_one)\]\s*各表新鲜度:")
_ZERO_WRITE_RE = re.compile(r"写入\s*0\s*[行条组]")
_SILENT_FAIL_MARKERS: tuple[str, ...] = (
    "拉取失败",
    "采集失败",
    "层失败",
    "刷新失败",
    "[error]",
    "traceback (most recent call last)",
    # 东亚快源采集器(2026-12-01 迁自 ship-pulse)吞异常打印的腿级失败措辞:
    # 「[taiwan] 2026-10 失败: …」「[vietnam] 2026 E04 失败: …」(失败:)、
    # 「下载失败(…)」「第N块失败(…)」「抓取失败(…)」(失败()、「列表第 N 页失败,」
    # (页失败)、「抓取/解析失败,跳过」(解析失败)——退出码 0,须靠标记识别
    "失败:",
    "失败(",
    "页失败",
    "解析失败",
)


def detect_silent_failure(text: str, *, include_zero_write: bool = True) -> str | None:
    """检查采集器输出(剔除末尾各表新鲜度段)是否暗藏静默 0 写入或吞错标记。"""
    body = _FRESHNESS_SPLIT_RE.split(text or "", maxsplit=1)[0]
    if include_zero_write and _ZERO_WRITE_RE.search(body):
        return "单跑输出含『写入 0 行/条/组』"
    low = body.lower()
    for marker in _SILENT_FAIL_MARKERS:
        if marker in low:
            return f"单跑输出含异常标记『{marker}』"
    return None

_ADAPTER = """\
import json, sqlite3, sys
tp_root, module, db_path, entries = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
sys.path.insert(0, tp_root)
import tp                                   # 装载器:懒加载,import 不触网
cfg = json.load(open(tp_root + "/config.json", encoding="utf-8"))
conn = sqlite3.connect(db_path)
mod = getattr(tp, module)
failed = False
for entry in entries or ["run"]:
    fn = getattr(mod, entry, None)
    if fn is None:
        print(f"[adapter] {module} 无入口 {entry},跳过")
        continue
    try:
        fn(conn, cfg)
        print(f"[adapter] {entry}() 完成")
    except Exception as e:
        print(f"[adapter] FAIL {entry} {type(e).__name__}: {e}")
        failed = True
if failed:
    raise SystemExit(2)
try:
    print("[adapter] 各表新鲜度:")
    for t, info in tp.db.table_freshness(conn).items():
        print(f"  {t:<22} 最新 {info['latest']}  共 {info['rows']} 行")
finally:
    conn.close()
"""


def _prune_snapshots(keep: int = 10, min_age_s: float = 120.0) -> None:
    """快照保留策略:只留最近 keep 份(每份 ~108MB,无界增长会吃满磁盘)。
    按 mtime 排序(文件名含模块名,字典序会跨模块误删新快照);
    并发保护:跳过刚创建不足 min_age_s 秒的快照,避免并行 worker 误删正在运行的快照。"""
    now = time.time()
    snaps = sorted(config.SCRATCH.glob("snap-*.db"), key=config.mtime_of)
    for old in snaps[:-keep]:
        try:
            if now - old.stat().st_mtime < min_age_s:
                continue
            old.unlink()
        except OSError:
            pass


def _decode_stream(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


_SUBPROCESS_ENV_ALLOWLIST: tuple[str, ...] = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LANGUAGE",
    "TZ",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
    "TMPDIR",
)


def _build_subprocess_env(module: str) -> dict[str, str]:
    """为采集器子进程构造最小白名单环境变量，彻底剥离 LLM/GitHub 等私有 API Key。"""
    env: dict[str, str] = {"HOME": "/tmp"}
    for key in _SUBPROCESS_ENV_ALLOWLIST:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    if module in config.NEED_PROXY and config.PROXY:
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            env[k] = config.PROXY
    return env


def run_collector(module: str, replay_stdout: str | None = None,
                  timeout: int | None = None, tp_root=None,
                  prepare_snapshot=None,
                  leg: str | None = None) -> dict:
    """tp_root 默认生产挂载;code agent 传工作区根以验证"改过的"采集器。
    leg 非空且在 LEG_ENTRIES 注册时,仅单跑该报错子腿入口(如 ukrbonds-mi → run_mi)。
    timeout 缺省取 registry.REPLAY_TIMEOUT[module](未登记 300s):重采集器须给出
    足以跑完一次增量的窗口,否则超时会被误读为「故障稳定复现」。"""
    if timeout is None:
        timeout = REPLAY_TIMEOUT.get(module, 300)
    tp_root = Path(tp_root) if tp_root else config.TP_ROOT
    if replay_stdout is not None:
        ok = "[adapter] FAIL" not in replay_stdout
        return {"ok": ok, "replayed": True, "exit_code": 0 if ok else 2,
                "tail": replay_stdout[-3000:], "snapshot": None}

    src_db = config.live_db()   # 数据永远取生产快照
    if not src_db.exists():
        return {"ok": False, "replayed": False, "exit_code": -1,
                "tail": f"生产库不存在: {src_db}(检查 TPA_TP_ROOT 挂载)", "snapshot": None}

    config.ensure_dirs()
    _prune_snapshots()
    uid = uuid.uuid4().hex[:6]
    safe_mod = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(module))
    snap = config.SCRATCH / f"snap-{safe_mod}-{time.strftime('%Y%m%d-%H%M%S')}-{uid}.db"
    shutil.copy(src_db, snap)

    prepared = None
    if prepare_snapshot is not None:
        prepared = prepare_snapshot(snap)

    env = _build_subprocess_env(module)
    entries = (LEG_ENTRIES.get(leg) if leg else None) or ENTRIES.get(module, ("run",))

    t0 = time.time()
    # 直接通过 python3 -c 执行适配逻辑,消除并行 worker 覆写 adapter-{module}.py 的文件竞态
    cmd = [sys.executable, "-c", _ADAPTER, str(tp_root), module, str(snap),
           *entries]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, env=env)
        out, code = (proc.stdout + "\n" + proc.stderr), proc.returncode
    except subprocess.TimeoutExpired as e:
        partial = (_decode_stream(e.stdout) + "\n" + _decode_stream(e.stderr)).strip()
        out, code = f"{partial}\n[adapter] 超时 {timeout}s", -9

    out = config.redact_secrets(out)
    # 退出码之外还看采集器静默失败标记:含 run_mi「拉取失败」及东亚采集器吞异常后
    # 退出码 0 的腿级失败措辞——避免复现/沙箱验证(闸①)把局部失败误报为通过。
    ok = code == 0 and detect_silent_failure(out, include_zero_write=False) is None
    res = {"ok": ok, "replayed": False, "exit_code": code,
           "tail": out[-4500:], "snapshot": str(snap),
           "duration_s": round(time.time() - t0, 1)}
    if prepared is not None:
        res["prepared"] = prepared
    return res
