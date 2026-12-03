"""Google News RSS 外部交叉验证公共引擎（韩国旬/月报与台湾月报共用）。"""
import html as html_mod
import time
import urllib.parse
import xml.etree.ElementTree as ET

from . import net

RSS_BASE = "https://news.google.com/rss/search"
_DEFAULT_LABELS = {
    "verified": "✓ 数值命中",
    "none": "· 未命中(媒体覆盖/检索词)",
    "mismatch": "✗ 同量级不同数字,待人工复核",
    "unreachable": "? RSS 不可达,下轮补验",
}


def fetch_titles(queries, proxy=None, timeout=12, *,
                 hl="ko", gl="KR", ceid="KR:ko"):
    """逐查询试 Google News RSS，首个有结果的查询返回 [(title, domain), ...]；网络全败返回 None。"""
    for q in queries:
        url = RSS_BASE + "?" + urllib.parse.urlencode(
            {"q": q, "hl": hl, "gl": gl, "ceid": ceid})
        body = None
        for p in ([None, proxy] if proxy else [None]):
            try:
                body = net.fetch(url, timeout=timeout, retries=1, proxy=p)
                break
            except Exception:  # noqa: BLE001 直连失败换代理重试
                body = None
        if body is None:
            return None
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            continue
        out = []
        for item in root.iter("item"):
            title = html_mod.unescape(item.findtext("title") or "").strip()
            src_el = item.find("source")
            dom = (src_el.get("url") or "") if src_el is not None else ""
            if dom.startswith(("http://", "https://")):
                dom = dom.split("://", 1)[1]
            dom = dom.split("/", 1)[0]
            if title:
                out.append((title, dom))
        if out:
            return out
    return []


def run_verify(conn, *, tag, table, key_cols, todo, verify_fn,
               label_fn, unit, lang, extra_labels=None, sleep_s=1.5):
    """通用外部交叉验证循环：逐期核验、幂等落库、遇不可达立即止损。"""
    if not todo:
        return
    labels = {**_DEFAULT_LABELS, **(extra_labels or {})}
    cols = list(key_cols) + ["verdict", "evidence", "dom", "checked_at"]
    ph = ",".join("?" * len(cols))
    conflict = ",".join(key_cols)
    sql = (f"INSERT INTO {table}({','.join(cols)}) VALUES({ph}) "
           f"ON CONFLICT({conflict}) DO UPDATE SET "
           "verdict=excluded.verdict, evidence=excluded.evidence, "
           "dom=excluded.dom, checked_at=excluded.checked_at")
    print(f"[{tag}] 外部交叉验证:{len(todo)} {unit}待验(Google News {lang})",
          flush=True)
    for i, item in enumerate(todo):
        lbl = label_fn(item)
        try:
            key_vals, (verdict, ev, dom) = verify_fn(item)
        except Exception as e:  # noqa: BLE001
            print(f"  {lbl}: ✗ 解析异常跳过({str(e)[:50]})", flush=True)
            key_vals, verdict, ev, dom = item[:len(key_cols)], "none", None, None
        conn.execute(sql, (*key_vals, verdict, ev, dom,
                           time.strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
        vtxt = labels.get(verdict, verdict)
        print(f"  ({i + 1}/{len(todo)}) {lbl}: {vtxt}"
              + (f" ← {dom}: {ev[:56]}…" if ev else ""), flush=True)
        if verdict == "unreachable":
            print(f"[{tag}] RSS 不可达,本轮中止(已验部分已落库,重跑续验)",
                  flush=True)
            return
        net.polite_sleep(sleep_s)
    n_ok = conn.execute(
        f"SELECT COUNT(*) FROM {table} WHERE verdict='verified'").fetchone()[0]
    print(f"[{tag}] 本轮完成;{table} 累计 {n_ok} {unit} verified", flush=True)
