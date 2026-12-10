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
