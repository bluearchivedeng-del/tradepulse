"""控制台 §〇 近期更新动态（console_changelog）单测：
- 连续快照 diff（月/周报事实摘要、极端进出、关联腿合并、日频例行）；
- 按日倒序、5 天展开 / 6-14 天折叠、纯例行日单行压缩；
- 同日重跑幂等、30 天滚动清理、只读库降级与全字段 XSS/锚点转义。
"""
from datetime import date
import gzip
import json
import sqlite3
import sys

import pytest


@pytest.fixture(autouse=True)
def _ensure_console_path(runtime_root):
    console_dir = str(runtime_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)


def _write_gz_db(path, init_sql_fn, db_mod):
    raw_db = path.with_suffix(".db")
    conn = sqlite3.connect(raw_db)
    conn.executescript(db_mod.SCHEMA)
    init_sql_fn(conn)
    conn.commit()
    conn.close()
    with open(raw_db, "rb") as fi, gzip.open(path, "wb") as fo:
        fo.write(fi.read())
    raw_db.unlink()


def test_changelog_diff_extremes_merges_and_idempotent_rerun(tmp_path, runtime_root):
    import changelog
    from tp import db

    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    bdir = tmp_path / "backup"
    bdir.mkdir()

    def seed_day1(c):
        c.execute("INSERT INTO fgis_weekly VALUES ('2026-11-26', 'SOYBEANS', 'CHINA', 500000.0)")
        c.execute("INSERT INTO freight_daily VALUES ('BDI', '2026-12-06', 3100.0)")
        c.execute(
            "INSERT INTO vn_fast_monthly VALUES ('2026-10', 64.67, 57.36, 0, 0, 'https://x', '2026-11-06')"
        )
        c.execute("INSERT INTO partner_monthly VALUES ('VN', '2026-10', 64670.0, 57360.0, 0, 0, '{}')")
        c.execute(
            "INSERT INTO console_changelog VALUES ('2026-12-07', '2026-12-06', '[]', '[]', ?, '2026-12-07 02:42')",
            (json.dumps(["IMF 曼德海峡(红海南口) · 集装箱通行", "IMF 霍尔木兹海峡 · 油轮通行"]),),
        )

    _write_gz_db(bdir / "db-20261207.gz", seed_day1, db)

    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    seed_day1(conn)
    # Day 2 变动：FGIS 新周、越南快报+月报同月(应合并去重)、航贸运价日更、极端项进出
    conn.execute("INSERT INTO fgis_weekly VALUES ('2026-12-03', 'SOYBEANS', 'CHINA', 623493.0)")
    conn.execute("INSERT INTO freight_daily VALUES ('BDI', '2026-12-07', 3295.0)")
    conn.execute(
        "INSERT INTO vn_fast_monthly VALUES ('2026-11', 65.32, 61.08, 0, 0, 'https://x', '2026-12-08')"
    )
    conn.execute("INSERT INTO partner_monthly VALUES ('VN', '2026-11', 65320.0, 61080.0, 0, 0, '{}')")
    conn.commit()

    today_ext = ["IMF 霍尔木兹海峡 · 油轮通行", "TradeNow · 韩国·干散货进口"]
    html1 = changelog.record_and_render(
        conn, cfg, today_extremes=today_ext, backup_dir=bdir, today=date(2026, 12, 8)
    )
    html2 = changelog.record_and_render(
        conn, cfg, today_extremes=today_ext, backup_dir=bdir, today=date(2026, 12, 8)
    )
    assert html1 == html2  # 同日连跑幂等，满足 accept.sh 零 diff

    assert "12-08（周二）" in html1 and "今天" in html1
    assert "新晋极端" in html1 and "韩国·干散货进口" in html1
    assert "解除极端" in html1 and "曼德海峡(红海南口) · 集装箱通行" in html1
    assert "霍尔木兹海峡" not in html1  # 持续极端老面孔不刷屏
    assert "FGIS 出口检验" in html1 and "对华大豆 62.3 万吨" in html1
    assert "越南 NSO 快报" in html1 and "出口 653.2 亿$" in html1
    assert "越南 NSO 月报" not in html1  # 同月快报与月报已合并去重
    assert "航贸运价</a>(12-07)" in html1
    # 12-07 无重磅变动，压缩为单行 quiet 样式
    assert "cl-day-quiet" in html1 and "12-07（周一）" in html1
    conn.close()


def test_changelog_expand_5_days_collapse_older_and_xss_escape():
    import changelog

    entries = []
    for i in range(8):
        d = f"2026-12-{10 - i:02d}"
        if i == 0:
            hi = [{"tier": "weekly", "sec": "五", "anchor": "s5",
                   "label": "<script>x</script>", "detail": "值 <img onerror=1>"}]
            rt = [{"sec": "一", "anchor": "javascript:alert(1)", "label": "运价", "detail": "12-10"}]
        elif i == 6:
            hi = [{"tier": "monthly", "sec": "六", "anchor": "s6",
                   "label": "USDA PSD/WASDE", "detail": "快照 2026-12-04（改数 5 处）"}]
            rt = []
        else:
            hi = []
            rt = [{"sec": "七", "anchor": "s7", "label": "新闻事件", "detail": "+1 条"}]
        entries.append({"run_date": d, "highlights": hi, "routines": rt, "extremes": []})

    out = changelog.render_timeline(entries, today=date(2026, 12, 10), expand_days=5)
    assert "<script>" not in out and "<img onerror=" not in out
    assert "&lt;script&gt;x&lt;/script&gt;" in out
    assert "javascript:alert(1)" not in out
    assert "href='#s1'" in out  # 非白名单 anchor 安全回退
    assert "<details class='cl-more'><summary>展开更早 3 天动态（12-03 ~ 12-05，含 1 项月/周/旬报）</summary>" in out
    # 日期严格倒序：12-10 排在 12-06 之前，12-05 在折叠区之后
    assert out.index("12-10") < out.index("12-06") < out.index("<details class='cl-more'>") < out.index("12-05")


def test_changelog_backfill_from_dir_and_readonly_db_safe(tmp_path, runtime_root):
    import changelog
    from tp import db

    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    hdir = tmp_path / "hist"
    hdir.mkdir()

    def s1(c):
        c.execute("INSERT INTO freight_daily VALUES ('BDI', '2026-12-05', 3000.0)")

    def s2(c):
        s1(c)
        c.execute("INSERT INTO freight_daily VALUES ('BDI', '2026-12-06', 3100.0)")

    def s3(c):
        s2(c)
        c.execute("INSERT INTO esr_weekly VALUES (801, 5700, '2026-12-03', 2026, 0, 800000, 0, 5000000, 0, 0, 0)")

    _write_gz_db(hdir / "db-20261205.gz", s1, db)
    _write_gz_db(hdir / "db-20261206.gz", s2, db)
    _write_gz_db(hdir / "db-20261207.gz", s3, db)

    db_file = tmp_path / "live.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(db.SCHEMA)
    s3(conn)
    conn.commit()

    written = changelog.backfill_from_dir(conn, hdir, cfg, max_days=14)
    assert written == 2
    rows = changelog.load_entries(conn)
    assert [r["run_date"] for r in rows] == ["2026-12-07", "2026-12-06"]
    assert any(h["label"] == "ESR 出口销售" for h in rows[0]["highlights"])
    assert rows[1]["highlights"] == [] and len(rows[1]["routines"]) == 1
    conn.close()

    # 只读库调用 record_and_render 不报错且正常渲染已有流水
    ro = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        out = changelog.record_and_render(ro, cfg, backup_dir=hdir, today=date(2026, 12, 8))
    finally:
        ro.close()
    assert "12-08（周二）" in out and "12-07（周一）" in out and "ESR 出口销售" in out


def test_changelog_persists_and_renders_historical_action_token_usage(tmp_path, runtime_root):
    """§〇 按日期持久化每次 Action 的输入/输出 Token，并在重磅日与例行日均独立换行展示。"""
    import changelog
    from tp import db

    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    bdir = tmp_path / "backup"
    bdir.mkdir()

    def seed_day1(c):
        c.execute("INSERT INTO freight_daily VALUES ('BDI', '2026-12-06', 3100.0)")

    _write_gz_db(bdir / "db-20261207.gz", seed_day1, db)

    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    seed_day1(conn)
    # 写入昨日历史记录（带历史 Token，重磅日与纯例行日均验证）
    changelog.upsert_entry(conn, {
        "run_date": "2026-12-07",
        "base_date": "2026-12-06",
        "highlights": [],
        "routines": [{"sec": "一", "anchor": "s1", "label": "航贸运价", "detail": "12-06"}],
        "extremes": [],
        "updated_at": "2026-12-07 00:30",
        "token_usage": {
            "prompt_tokens": 3100,
            "completion_tokens": 450,
            "total_tokens": 3550,
            "calls": 1,
            "planner_mode": "llm",
        },
    })
    # 今日新增高信号周报
    conn.execute("INSERT INTO fgis_weekly VALUES ('2026-12-03', 'SOYBEANS', 'CHINA', 600000.0)")
    conn.commit()

    out = changelog.record_and_render(
        conn,
        cfg,
        today_extremes=[],
        backup_dir=bdir,
        today=date(2026, 12, 8),
        run_usage={
            "prompt_tokens": 12345,
            "completion_tokens": 2678,
            "total_tokens": 15023,
            "calls": 4,
            "planner_mode": "llm",
        },
    )
    # 今日重磅日使用独立 <p class='cl-token'> 换行展示
    assert "<p class='cl-token'>⚡ Action Token：输入 <b>12,345</b> ｜ 输出 <b>2,678</b> ｜ 合计 <b>15,023</b>" in out
    # 昨日纯例行日使用独立 <div class='cl-token'> 换行展示，历史 Token 完整保留
    assert "<div class='cl-token'>⚡ Action Token：输入 <b>3,100</b> ｜ 输出 <b>450</b> ｜ 合计 <b>3,550</b>" in out
    # 库内已持久化两日 token_usage
    entries = changelog.load_entries(conn)
    assert entries[0]["run_date"] == "2026-12-08" and entries[0]["token_usage"]["prompt_tokens"] == 12345
    assert entries[1]["run_date"] == "2026-12-07" and entries[1]["token_usage"]["prompt_tokens"] == 3100
    conn.close()


def test_changelog_detects_twse_monthly_update(tmp_path, runtime_root):
    """台股 TWSE 月营收新期入库时，§〇 近期更新动态播报最新期次与家数。"""
    import changelog
    from tp import db

    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    bdir = tmp_path / "backup"
    bdir.mkdir()

    def seed_prev(c):
        c.execute(
            "INSERT INTO tw_revenue_monthly VALUES"
            "('2026-10','TWSE','domestic','2330','台積電','半導體業',100,90,80,10,25,1000,800,25,'-',0,'2026-11-11')"
        )

    _write_gz_db(bdir / "db-20261210.gz", seed_prev, db)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    seed_prev(conn)
    for code in ("2330", "2317"):
        conn.execute(
            "INSERT INTO tw_revenue_monthly VALUES"
            "('2026-11','TWSE','domestic',?,'公司','半導體業',120,100,90,20,33,1120,890,26,'-',0,'2026-12-11')",
            (code,),
        )
    conn.commit()

    html = changelog.record_and_render(conn, cfg, today_extremes=[], backup_dir=bdir, today=date(2026, 12, 11))
    assert "台股 TWSE 月营收" in html
    assert "至 2026-11（2 家）" in html
    assert "href='#ea-tw-rev'" in html
    assert changelog._safe_anchor("ea-tw-rev") == "ea-tw-rev"

    # 同日兼有备注增量标注时合并至单条播报；仅增量补标日独立播报「台股备注增量标注」
    conn.execute(
        "INSERT INTO tw_remark_labels VALUES"
        "('2330_1111222233334444','2330','台積電','半導體業',1,'1111222233334444',1,'2026-11','產能滿載',"
        "0,'supply_tight','',0,'none','产能满载',0,'mock','2026-12-11T00:00:00+00:00')"
    )
    conn.commit()
    html_merged = changelog.record_and_render(conn, cfg, today_extremes=[], backup_dir=bdir, today=date(2026, 12, 11))
    assert "至 2026-11（2 家），增量标注 +1 条" in html_merged
    assert "台股备注增量标注" not in html_merged

    # 次日仅补标 1 条新备注（营收表未变）→ 独立播报「台股备注增量标注」
    _write_gz_db(bdir / "db-20261211.gz", lambda c: (
        seed_prev(c),
        [c.execute(
            "INSERT INTO tw_revenue_monthly VALUES"
            "('2026-11','TWSE','domestic',?,'公司','半導體業',120,100,90,20,33,1120,890,26,'-',0,'2026-12-11')",
            (code,),
        ) for code in ("2330", "2317")],
        c.execute(
            "INSERT INTO tw_remark_labels VALUES"
            "('2330_1111222233334444','2330','台積電','半導體業',1,'1111222233334444',1,'2026-11','產能滿載',"
            "0,'supply_tight','',0,'none','产能满载',0,'mock','2026-12-11T00:00:00+00:00')"
        ),
    ), db)
    conn.execute(
        "INSERT INTO tw_remark_labels VALUES"
        "('2317_aaaa1111bbbb2222','2317','鴻海','其他電子業',1,'aaaa1111bbbb2222',1,'2026-11','AI需求強勁',"
        "0,'supply_tight','',0,'none','AI需求强劲',0,'mock','2026-12-12T00:00:00+00:00')"
    )
    conn.commit()
    html_lbl_only = changelog.record_and_render(conn, cfg, today_extremes=[], backup_dir=bdir, today=date(2026, 12, 12))
    assert "台股备注增量标注" in html_lbl_only
    assert "至 2026-11（新增 +1 条，累计 2 条）" in html_lbl_only
    conn.close()
