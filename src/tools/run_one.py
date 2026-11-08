"""在快照库上单跑采集器(修复阶梯第 1 步:复现;第 3 步:验证)。

安全模型:主线库 data/trade_pulse.db 处于只读挂载,物理不可写;
复现 = 拷贝快照到 scratch → 子进程跑 module.run(conn, cfg)(conn 指向快照)。
子进程隔离的意义:采集器抛任何异常都不波及 agent 运行时。

replay 模式:评测/离线场景直接采用给定输出,不触网不落盘——判例回放的前提。
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .. import config

# 与 trade-pulse run_one.py 的手写片段等价,但连接指向快照库
_ADAPTER = '''\
import json, sqlite3, sys
sys.path.insert(0, {tp_root!r})
import tp                                   # 装载器:懒加载,import 不触网
module, db_path = sys.argv[1], sys.argv[2]
cfg = json.load(open({tp_root!r} + "/config.json", encoding="utf-8"))
conn = sqlite3.connect(db_path)
mod = getattr(tp, module)
try:
    mod.run(conn, cfg)
    print("[adapter] run() 完成")
except Exception as e:
    print(f"[adapter] FAIL {{type(e).__name__}}: {{e}}")
    raise SystemExit(2)
finally:
    try:
        print("[adapter] 各表新鲜度:")
        for t, info in tp.db.table_freshness(conn).items():
            print(f"  {{t:<22}} 最新 {{info['latest']}}  共 {{info['rows']}} 行")
    finally:
        conn.close()
'''


def _prune_snapshots(keep: int = 10) -> None:
    """快照保留策略:只留最近 keep 份(每份 ~108MB,无界增长会吃满磁盘)。"""
    snaps = sorted(config.SCRATCH.glob("snap-*.db"))
    for old in snaps[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass


def run_collector(module: str, replay_stdout: str | None = None,
                  timeout: int = 300, tp_root=None) -> dict:
    """tp_root 默认生产挂载;code agent 传工作区根以验证"改过的"采集器。"""
    tp_root = Path(tp_root) if tp_root else config.TP_ROOT
    if replay_stdout is not None:
        ok = "[adapter] FAIL" not in replay_stdout
        return {"ok": ok, "replayed": True, "exit_code": 0 if ok else 2,
                "tail": replay_stdout[-3000:], "snapshot": None}

    src_db = config.TP_ROOT / "data" / "trade_pulse.db"   # 数据永远取生产快照
    if not src_db.exists():
        return {"ok": False, "replayed": False, "exit_code": -1,
                "tail": f"生产库不存在: {src_db}(检查 TPD_TP_ROOT 挂载)", "snapshot": None}

    config.ensure_dirs()
    _prune_snapshots()
    snap = config.SCRATCH / f"snap-{module}-{time.strftime('%Y%m%d-%H%M%S')}.db"
    shutil.copy(src_db, snap)
    script = config.SCRATCH / f"adapter-{module}.py"
    script.write_text(_ADAPTER.format(tp_root=str(tp_root)), encoding="utf-8")

    env = dict(os.environ)
    if module in config.NEED_PROXY:
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            env[k] = config.PROXY

    t0 = time.time()
    try:
        proc = subprocess.run([sys.executable, str(script), module, str(snap)],
                              capture_output=True, text=True, timeout=timeout, env=env)
        out, code = (proc.stdout + "\n" + proc.stderr), proc.returncode
    except subprocess.TimeoutExpired as e:
        out, code = (e.stdout or "") + f"\n[adapter] 超时 {timeout}s", -9

    return {"ok": code == 0, "replayed": False, "exit_code": code,
            "tail": out[-3000:], "snapshot": str(snap),
            "duration_s": round(time.time() - t0, 1)}
