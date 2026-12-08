"""read_log:腿名归一化(main.py _safe 腿名→装载名)+ daily.sh 补跑失败行识别
+ 行日期(daily.log 不轮转,旧行重扫会污染复发统计)。"""
import time
from pathlib import Path

from src.tools.read_log import scan


def _log(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "daily.log"
    p.write_text(text, encoding="utf-8")
    return p


def test_leg_suffix_normalized(tmp_path, monkeypatch):
    """main.py collect 腿名归一化:连字符后缀(ukrbonds-onvista / 历史 ukrbonds-mi)与别名表均归一到装载名。"""
    from src.tools import read_log
    monkeypatch.setitem(read_log.LEG_ALIASES, "esrsub", "exportsales")
    p = _log(tmp_path, "\n".join([
        "[ERROR] ukrbonds-mi 采集失败,跳过: HTTP Error 403: Forbidden",
        "[ERROR] ukrbonds-onvista 采集失败,跳过: HTTP Error 502: Bad Gateway",
        "[ERROR] esrsub 采集失败,跳过: HTTP Error 429",
        "[ERROR] portwatch 采集失败,跳过: HTTP Error 500",
    ]))
    hits = {e["module"]: e for e in scan(path=p)}
    assert set(hits) == {"ukrbonds", "exportsales", "portwatch"}
    assert hits["exportsales"]["leg"] == "esrsub"
    assert hits["ukrbonds"]["leg"] == "ukrbonds-onvista"
    assert hits["portwatch"]["leg"] == "portwatch"


def test_same_module_keeps_latest(tmp_path):
    p = _log(tmp_path, "\n".join([
        "[ERROR] ukrbonds-mi 采集失败,跳过: HTTP Error 403",
        "===== 2026-11-12 10:30:00 本地日常采集开始 =====",
        "[ERROR] ukrbonds-mi 采集失败,跳过: HTTP Error 503",
    ]))
    out = scan(path=p)
    assert len(out) == 1 and "503" in out[0]["error"]


def test_daily_sh_proxy_leg_failure(tmp_path):
    """daily.sh 代理补跑失败行——代理腿断源信号。"""
    p = _log(tmp_path, "\n".join([
        "===== 2026-11-12 10:30:00 本地日常采集开始 =====",
        "[daily] newswatch 代理补跑失败(代理不可达?),跳过",
        "[daily] market 代理补跑失败(代理不可达?),跳过",
        "[daily] ukrbonds MI 日频补跑失败(代理不可达?),跳过",
    ]))
    out = {e["module"]: e["error"] for e in scan(path=p)}
    assert set(out) == {"newswatch", "market", "ukrbonds"}
    assert all("代理补跑失败" in e for e in out.values())


def test_marker_and_success_lines_ignored(tmp_path):
    p = _log(tmp_path, "\n".join([
        "===== 2026-11-12 10:30:00 本地日常采集开始 =====",
        "== USDA PSD 供需平衡 ==",
        "[backup] db-20261112.gz(20480 KB)",
    ]))
    assert scan(path=p) == []


def test_line_date_and_today_only(tmp_path):
    """旧行(daily.log 不轮转)不进日常档:11-06 的 429 旧行曾连记 5 天『惯犯』。"""
    today = time.strftime("%Y-%m-%d")
    p = _log(tmp_path, "\n".join([
        "[ERROR] portwatch 采集失败,跳过: HTTP 429(无段标记=更早的历史行)",
        "===== 2026-11-07 10:30:00 本地日常采集开始 =====",
        "[ERROR] tradenow 采集失败,跳过: HTTP 429(11-07 旧行)",
        f"===== {today} 14:05:37 本地日常采集开始 =====",
        "[ERROR] ukrbonds-mi 采集失败,跳过: HTTP 403(今日新失败)",
        "===== 2026-11-12 14:20:24 完成 =====",
    ]))
    all_hits = {h["module"]: h for h in scan(path=p)}
    assert all_hits["portwatch"]["line_date"] is None       # 段标记前=无日期
    assert all_hits["tradenow"]["line_date"] == "2026-11-07"
    assert all_hits["ukrbonds"]["line_date"] == today
    today_hits = scan(path=p, today_only=True)
    assert [h["module"] for h in today_hits] == ["ukrbonds"]
