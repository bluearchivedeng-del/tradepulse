"""新鲜度哨兵:evaluate 纯函数(节奏判定)+ 链标记判定。

注意 evaluate 会把"缺表"也列为发现(空/缺表形态),故用例需喂全量快照
再逐项覆盖——这正是哨兵的语义:看不到的表就是异常。
"""
import datetime as dt

from src.tools import freshness as fw


def _today():
    return dt.date(2026, 11, 8)


def _full(**over) -> dict:
    """全表现值=今日(全部新鲜),再按用例覆盖个别表。"""
    base = {t: _today().isoformat() for t in fw.CADENCE}
    base.update(over)
    return base


def test_stale_weekly_flagged_with_module():
    stale = (_today() - dt.timedelta(days=20)).isoformat()
    out = fw.evaluate(_full(fgis_weekly=stale, bond_daily=stale), today=_today())
    assert {f["table"] for f in out} == {"fgis_weekly", "bond_daily"}
    hit = {f["table"]: f for f in out}
    assert hit["fgis_weekly"]["module"] == "context" and hit["fgis_weekly"]["age"] == 20
    assert hit["bond_daily"]["module"] == "ukrbonds"   # fgis_weekly 14 天 / bond_daily 10 天,20 天双中


def test_fgis_weekly_monday_pre_release_window_not_flagged():
    # 周一上午发布窗口前距上上周四为 11 天(叠加节假日可达 14 天),不应误报;15 天起正常告警
    d11 = (_today() - dt.timedelta(days=11)).isoformat()
    d14 = (_today() - dt.timedelta(days=14)).isoformat()
    d15 = (_today() - dt.timedelta(days=15)).isoformat()
    assert fw.evaluate(_full(fgis_weekly=d11), today=_today()) == []
    assert fw.evaluate(_full(fgis_weekly=d14), today=_today()) == []
    out = fw.evaluate(_full(fgis_weekly=d15), today=_today())
    assert len(out) == 1 and out[0]["table"] == "fgis_weekly" and out[0]["age"] == 15


def test_fresh_daily_not_flagged():
    lag = (_today() - dt.timedelta(days=12)).isoformat()   # 上游滞后 8-10 天属正常
    assert fw.evaluate(_full(chokepoints_daily=lag, ports_daily=lag),
                       today=_today()) == []


def test_monthly_key_parsed_month_start():
    out = fw.evaluate(_full(wto_monthly="2026-06"), today=_today())
    assert len(out) == 1 and out[0]["age"] >= 120   # 45 天容忍,6 月早已超龄


def test_non_calendar_key_skipped():
    # psd_annual(营销年)不在哨兵节奏表——由同源 psd_vintage 覆盖
    assert fw.evaluate(_full(), today=_today()) == []


def test_missing_table_flagged():
    snap = _full()
    del snap["ports_daily"]
    out = fw.evaluate(snap, today=_today())
    assert [f["table"] for f in out] == ["ports_daily"]
    assert out[0]["latest"] == "(空/缺表)" and out[0]["age"] is None


def test_chain_alive_marker_and_mtime(tmp_path, monkeypatch):
    import src.config as config
    logs = tmp_path / "data" / "logs"
    logs.mkdir(parents=True)
    log = logs / "daily.log"
    monkeypatch.setattr(config, "TP_ROOT", tmp_path)
    log.write_text("...昨日内容...\n本地日常采集开始\n后续行\n", "utf-8")
    alive, _ = fw.chain_alive()
    assert alive                       # mtime=今日 + 尾部含标记
    log.write_text("只有旧行,无标记\n", "utf-8")
    log.touch()                        # mtime 仍=今日,但无标记
    alive, evidence = fw.chain_alive()
    assert not alive and "无开始标记" in evidence


def test_parse_date_timestamps_and_non_calendar():
    assert fw._parse_date("2026-11-08T14:30") == dt.date(2026, 11, 8)
    assert fw._parse_date("2026-11-08 14:30:59") == dt.date(2026, 11, 8)
    assert fw._parse_date("2026-11-08 14:30") == dt.date(2026, 11, 8)
    assert fw._parse_date("2026-11") == dt.date(2026, 11, 1)
    assert fw._parse_date("2026/27") is None
