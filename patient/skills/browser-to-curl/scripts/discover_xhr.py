#!/usr/bin/env python3
"""发现型工具(仅调研用,绝不进 tp/ 生产):无头渲染页面并转储全部网络请求。

用途:SKILL.md 第 1-3 步——渲染 SPA、可选点击控件、打印 XHR 候选端点。
依赖(一次性,不在 trade-pulse 运行时):pip install playwright && playwright install chromium

用法:
  python3 discover_xhr.py "https://目标站" [选项]
  python3 discover_xhr.py "https://目标站" --click "#tab-data" --click "input[type=checkbox]" --wait 4 --out /tmp/req.json

输出:stdout 只列疑似数据端点(fetch/xhr 或 URL 含 api|json|rest|query|csv);
      --out 另存全量资源清单 JSON(含相位标记,便于人工看差集)。
"""
import argparse
import json
import sys

from playwright.sync_api import sync_playwright

CAPTURE_JS = """() => performance.getEntriesByType('resource').map(
    e => ({name: e.name, type: e.initiatorType, dur: Math.round(e.duration)}))"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("url")
    ap.add_argument("--click", action="append", default=[],
                    help="要依次点击的 CSS 选择器(可重复传;隐藏元素自动改走 JS click)")
    ap.add_argument("--wait", type=float, default=3.0,
                    help="每次点击后等待网络静止的秒数(默认 3)")
    ap.add_argument("--out", default=None, help="全量资源清单 JSON 输出路径")
    a = ap.parse_args()

    entries = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(user_agent="Mozilla/5.0")
        try:
            page.goto(a.url, wait_until="networkidle", timeout=60000)
        except Exception as exc:  # networkidle 偶发超时不代表失败,降级继续
            print(f"[warn] goto: {exc}", file=sys.stderr)

        def dump(phase):
            for it in page.evaluate(CAPTURE_JS):
                it["phase"] = phase
                entries.append(it)

        dump("load")
        for sel in a.click:
            try:
                page.click(sel, timeout=5000)
            except Exception:
                # 实测坑(FPMA 网格):目标控件是 hidden 元素,常规 click 必超时,
                # 改由 JS 直接派发 click。
                page.evaluate("s => { const el = document.querySelector(s);"
                              " if (el) el.click(); }", sel)
            page.wait_for_timeout(int(a.wait * 1000))
            dump(f"click:{sel}")
        browser.close()

    # 同名 URL 去重,保留最后相位;输出疑似数据端点
    seen = {}
    for e in entries:
        seen[e["name"]] = e
    keys = ("api", "json", "rest", "query", ".csv", "download")
    hits = [e for e in seen.values()
            if e["type"] in ("fetch", "xmlhttprequest")
            or any(k in e["name"].lower() for k in keys)]
    for e in sorted(hits, key=lambda x: x["name"]):
        print(f"[{e['type']:>14}] {e['name']}")

    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(sorted(seen.values(), key=lambda x: x["name"]),
                      f, ensure_ascii=False, indent=1)
        print(f"-- 全量 {len(seen)} 条 → {a.out}(按 phase 字段看各次点击新增的差集)",
              file=sys.stderr)


if __name__ == "__main__":
    main()
