"""韩国关税厅进出口旬报(KCS 수출입 현황 잠정치)——实体层·中国外贸当月前瞻代理。

背景(2026-11-07 用户调研):中国海关月度快讯次月 7 日才发布,滞后太长;
韩国关税厅每月发布**当月**三次旬度快报(1-10/11-20/21-月末,滞后仅
1-2 天),次月 1-2 日发布当月全月暂定值(잠정치),月末再发布确定值
(확정치)——全球最快的官方贸易数据(10 天粒度)。韩国出口(半导体/
汽车/化工,非粮食口径)与中国出口/全球贸易高度联动,作为中国外贸的
当月内前瞻代理;对航运的意义=裁决规则 1 的需求侧先行读数。

端点通道(2026-11-07 实测判例):
- 列表:GET https://www.customs.go.kr/kcs/na/ntt/selectNttList.do
  ?bbsId=1362&mi=2891&currPage=N(10 条/页,约 7 天/页;板块混发关税厅
  全部新闻稿,按标题过滤"수출입 현황");
- **站内搜索参数(searchType/searchValue)直连无效**(GET/POST 均回
  空表,须会话)——放弃搜索,走翻页过滤;korea.kr 政策门户 JS 渲染且
  RSS 已停服(2026-11 公告),亦放弃;
- 详情:GET /kcs/na/ntt/selectNttInfo.do?bbsId=1362&mi=2891&nttSn={id}
  &nttSnUrl={hash}——**hash 令牌每篇不同,取自列表页条目 data-url
  属性**;返回 1760B 空壳页=令牌失效/参数错,按失败跳过;
- 正文为散文固定句式(去标签后):
  "수출은 {N}억 달러로 전년동기대비 {X}% 증가/감소, 수입은 …"
  (N=亿美元;감소=同比负);数值带千分位逗号。

数值口径与自愈:存新闻稿原文口径(억 달→USD 百万),YoY 带符号;
INSERT OR REPLACE,同一期 확정치发布后以 (period, seg, basis) 区分共存,
报告侧优先 final。**发布形态判例(2026-11-07 回填实测)**:每月三发
——P1(1-10 日,~11-12 日发布)、P2(**1-20 日月累计**,~21-23 日发布,
非当旬值!start_day=1 可辨)、M(全月,次月 1 日发布);无单独"21-月末"
公告(第三旬=M−P2 报告时现算)。对数判例:2026-10 P2 出口 616억
(+105.4%)与 Reuters "record $61.6B, +105.4%" 一致;9 月 P1 350억/
P2 714억/全月 1,209억 加总分解自洽。**深层回填受政府站限流**
(0.5-1 篇/分钟实测,超时冷却循环),建议低峰时段跑或接受增量积累
(幂等,随时续采)。

原始档案层(2026-11-07 旬报全史存档任务):每次成功抓取同步写
korea_tenraw(channel='kcs_news'),附件 fileKey 清单存 extra——
**附件下载判例:/common/nttFileDownload.do?fileKey={32位hex} 免会话
直连**(fileKey 在详情页 HTML,GET 即得 .pdf/.hwpx 原文件;hwpx=
Hancom OOXML,zipfile+<hp:t> 可解文本,含月度史表/累计值/조업일수,
比网页散文富,但无分国别商品表——"PDF 含全表"假设已证伪);
发布日期=详情页 등록일</th><td>YYYY.MM.DD。wayback 通道与附件批量
下载见 sp/koreaten.py(多通道互为备份)。

增量:翻列表前 pages_per_increment 页(默认 3)找新公告,只抓库内
缺失的 (period, seg, basis);回填:currPage 递增直到列表日期早于
config start(默认 2019-01-01,与 AIS/TradeNow 窗口对齐;KCS 旬报
2013 年起有,更早不回填)。防呆:连续空页/重复首页即停(板块改版守卫)。
"""
import html as html_mod
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import db

_BASE = "https://www.customs.go.kr/kcs/na/ntt"
LIST_URL = _BASE + "/selectNttList.do"
VIEW_URL = _BASE + "/selectNttInfo.do"
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_RETRIES = 3
_SLEEP = 1.0          # 详情间隔(2026-11-07 深史回填日政府站限流加剧,
                      # 0.5s→1.0s 放缓;慢而稳,幂等随时续)
_PAGE_SLEEP = 2.0     # 列表翻页间隔(2026-11-07 实测:连续快请求触发
                      # Connection reset/读超时,回填必须慢翻)
_EMPTY_SHELL = 2000   # 令牌失效时返回 ~1.7KB 空壳页

# 标题形态(新旧多代,2026-11-08 谷歌韩文检索判例补第 8 变体):
# 新 旬度 "2026년 10월 1일~10월 10일 수출입 현황 [잠정치]"
#     全月 "2026년 10월 수출입 현황 [잠정치/확정치]"
# 旧 旬度 "’22년 1월 1일 ∼ 1월 10일 수출입 현황"(两位年撇号、全角∼、
#     无 [잠정치] 后缀、波浪号两侧空格不定 \s* 容)
# 更旧旬度(2019 下半年实测,谷歌检索发现):"'19년 9월 수출입 현황
#     (9.1.~9.10.)"——**数字括号日期式**,此前不匹配导致 2019-09/10/12
#     整月被静默跳过;M 期为 "(9.1.~9.30.)" 或无括号
_T_RANGE = re.compile(
    r"['’`′]?(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일\s*[~∼～]\s*"
    r"(?:(\d{1,2})\s*월\s*)?(\d{1,2})\s*일\s*(?:월간\s*)?수출입\s*(?:현황|동향)"
    r"(?:\s*[\[(]\s*(잠정치|확정치)\s*[\])]\s*)?\s*$")
_T_RANGE_NUM = re.compile(  # 2019 下半年数字括号式 "9.1.~9.10."
    r"['’`′]?(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*(?:월간\s*)?수출입\s*"
    r"(?:현황|동향)\s*\(\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*[~∼～]\s*"
    r"(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*\)")
_T_MONTH = re.compile(
    r"[‘’`′]?(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*(?:월간\s*)?수\s*출\s*입\s*(?:현황|동향)"
    r"(?:\s*[\[(]\s*(잠정치|확정치)\s*[\])]\s*|\s+(잠정치|확정치)\s*)?\s*$")
# 12월 M/prelim 특수형(2026-11-10 리스트 스캔 판례):연말 잠정치는 12월+연간
# 병기——"’25년 12월 및 연간 수출입 현황 [잠정치]"(2026.01.02 게시)와
# 순연간형——"’19년 수출입 현황"(2020.01.01 게시,"2018년 수출입 현황"
# 2019.01.02 동일 형태)。기존 _T_MONTH 가 "및 연간" 중缀/월 부재로 미스
# → 2019~2025 매년 12월 M/prelim 정기 누락의 원인이었다
_T_MONTH_ANNUAL = re.compile(
    r"[‘’`′]?(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*및\s*연간\s*수\s*출\s*입\s*"
    r"(?:현황|동향)(?:\s*[\[(]\s*(잠정치|확정치)\s*[\])]\s*|\s+(잠정치|확정치)\s*)?\s*$")
_T_ANNUAL_FIRST = re.compile(  # 倒序式"’20년 연간 및 12월 수출입 현황"(2026-11-10 追加判例)
    r"[‘’`′]?(\d{2}|\d{4})\s*년\s*연간\s*및\s*(\d{1,2})\s*월\s*수\s*출\s*입\s*"
    r"(?:현황|동향)(?:\s*[\[(]\s*(잠정치|확정치)\s*[\])]\s*|\s+(잠정치|확정치)\s*)?\s*$")
_T_ANNUAL = re.compile(  # 순연간형:월 없음 → 당년 12월 M으로 매핑
    r"[‘’`′]?(\d{2}|\d{4})\s*년\s*수\s*출\s*입\s*(?:현황|동향)"
    r"(?:\s*[\[(]\s*(잠정치|확정치)\s*[\])]\s*|\s+(잠정치|확정치)\s*)?\s*$")
# 무년식 타이틀(2019-2021 목록 실측,2026-11-08 리스트 스캔 판례)——
# 년도가 없어 _parse_title 불가,**년도는 등록일에서 역산**(_year_from_pub):
# 숫자 범위식 "5.1-20 수출입 현황"/"7.1~20일 수출입현황"/"10.1~10 …"
# (하이픈/물결混用,期末은 날짜 없는裸 일수;2019-05/07/08/09 P2·P1,
#  2020-10/2021-06 P1 등이この形で静默跳过されていた)
# 월식 "9월 수출입 현황(잠정치)"(2019-09/10 M 등)
_T_NUM_BARE = re.compile(
    r"^\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*[~∼～\-]\s*(\d{1,2})\s*일?\s*"
    r"수\s*출\s*입\s*(?:현황|동향)"
    r"(?:\s*[\[(]\s*(잠정치|확정치)\s*[\])]\s*)?\s*$")
_T_MONTH_BARE = re.compile(
    r"^\s*(\d{1,2})\s*월\s*(?:월간\s*)?수\s*출\s*입\s*(?:현황|동향)"
    r"(?:\s*[\[(]\s*(잠정치|확정치)\s*[\])]\s*|\s+(잠정치|확정치)\s*)?\s*$")

# 正文数值句式(去标签+空格归一后),**四代模板全兼容**(2026-11-08
# 深回填 128 篇系统性失败诊断判例+当日 krsnap 3 样本第 4 式判例):
# 新:수출은 X억 달러로 전년동기대비 p% 증가, 수입은 Y억 달러로 q% 증가
#   (值与百分数相邻;전년동기대비只在出口子句出现一次,进口子句直接接
#   百分数——两句独立锚定)
# 中(2026-01 P1 实测):值对在前+대비紧凑+每个百分比带 △ 前缀:
#   "수출 X억, 수입 Y억 달러로 전년동기대비 수출 △2.3% (…↓) 감소…"
# 旧(2022 快照):值对在前、대비 分词、百分比对在后:
#   "수출 X억, 수입 Y억 달러로 전년 동기 대비 수출 p% (…↑) 증가…"
# △ 判例:**符号只取 증가/감소 词,△ 仅为负数标记不重复取负**
# ("△1.5% 감소"=-1.5 不是 +1.5);词内可空格"수 출"、数字可拆
# "14 .8 %"→_norm 归一
_T_EXP_NEW = re.compile(
    r"수\s*출\s*(?:이|은|는)?\s*([\d,\.]+)\s*억\s*달러\s*(?:으)?로\s*"
    r"(?:전년\s*동기\s*대비\s*)?(?:[△+]\s*)?([\d\.]+)\s*%\s*"
    r"(?:\([^)]{0,40}\)\s*)?(증가|감소)")
_T_IMP_NEW = re.compile(
    r"수\s*입\s*(?:이|은|는)?\s*([\d,\.]+)\s*억\s*달러\s*(?:으)?로\s*"
    r"(?:전년\s*동기\s*대비\s*)?(?:[△+]\s*)?([\d\.]+)\s*%\s*"
    r"(?:\([^)]{0,40}\)\s*)?(증가|감소)")
_T_EXPV = re.compile(r"수\s*출\s*(?:이|은|는)?\s*([\d,\.]+)\s*억\s*달러")
_T_IMPV = re.compile(r"수\s*입\s*(?:이|은|는)?\s*([\d,\.]+)\s*억\s*달러")
_T_EXP_PF = re.compile(
    r"수\s*출\s*(?:이|은|는)?\s*(?:[△+]\s*)?([\d\.]+)\s*%\s*"
    r"(?:\([^)]{0,40}\)\s*)?(증가|감소)(?:\s*한)?\s*([\d,\.]+)\s*억\s*달러")
_T_IMP_PF = re.compile(
    r"수\s*입\s*(?:이|은|는)?\s*(?:[△+]\s*)?([\d\.]+)\s*%\s*"
    r"(?:\([^)]{0,40}\)\s*)?(증가|감소)(?:\s*한)?\s*([\d,\.]+)\s*억\s*달러")
_T_OLD = re.compile(
    r"전\s*년\s*동기\s*대비\s*수\s*출\s*(?:[△+]\s*)?([\d\.]+)\s*%\s*"
    r"(?:\([^)]{0,40}\)\s*)?(증가|감소)[^%;]{0,100}?"
    r"수\s*입\s*(?:[△+]\s*)?([\d\.]+)\s*%\s*(?:\([^)]{0,40}\)\s*)?(증가|감소)")
# 제4식 총괄체(2018-12~2020-01 详情页实测,2026-11-08 krsnap 判例):值对
# 在前同旧式,但 대비 后百分比**直接挂名词**——或括号式 "전년 동기 대비
# 수출(1.0%), 수입(2.2%) 모두 증가"(2018-12 P2),或助词式 "수출은
# △20.8%(조업일수 고려시 △9.5%), 수입은 △21.5% 감소한"(2019-11 P1,
# 2020-01 M);**句尾单一动词适用于两值**(모두 증가/…나타남),故只有
# 一个 증가/감소 捕获组,同号套用两值
_T_OLD2 = re.compile(
    r"전\s*년\s*동기\s*대비\s*수\s*출\s*(?:은|는|이|가)?\s*\(?\s*(?:[△+]\s*)?"
    r"([\d\.]+)\s*%\s*\)?\s*(?:\([^)]{0,60}\)\s*)?[,，]?\s*"
    r"수\s*입\s*(?:은|는|이|가)?\s*\(?\s*(?:[△+]\s*)?"
    r"([\d\.]+)\s*%\s*\)?\s*(?:\([^)]{0,60}\)\s*)?(?:모두\s*)?(증가|감소)")


def _norm(text):
    """旧版页面实体的空格拆散归一(判例:&nbsp; 去标签后残留为字面量,
    挡住数值锚点):先 html.unescape(&nbsp;→\\xa0)→空白折叠→
    "14 .8 %"→"14.8 %"、"1 ,153"→"1153"、"달 러"→"달러"。"""
    text = html_mod.unescape(text)
    text = re.sub(r"[\xa0\s]+", " ", text)
    text = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", text)
    text = re.sub(r"(\d)\s*,\s*(\d)", r"\1\2", text)
    return text.replace("달 러", "달러")


def _fetch(url, timeout=30):
    last_err = None
    for attempt in range(1, _RETRIES + 1):
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001 偶发超时退避重试
            last_err = e
            if attempt < _RETRIES:
                time.sleep(attempt * 2)
    raise last_err


def _month_end(y, m):
    if m == 12:
        return f"{y}-12-31"
    import datetime
    d = datetime.date(y + (m == 12), 1 if m == 12 else m + 1, 1) \
        - datetime.timedelta(days=1)
    return d.isoformat()


def _parse_title(title):
    """→ (period, seg, basis, start_day, end_day) 或 None。seg:
    P1/P2/P3=旬段(按期末日 10/20/月末),M=全月。旧代标题两位年
    (’22→2022)、无 [잠정치] 后缀(缺省 prelim)。"""
    title = title.strip()
    m = _T_RANGE_NUM.match(title)
    if m:  # 2019 下半年数字括号式 "9.1.~9.10."(缺省 prelim)
        y = int(m.group(1))
        y = y + 2000 if y < 100 else y
        mo, d1, d2 = int(m.group(2)), int(m.group(4)), int(m.group(6))
        if not (1 <= mo <= 12 and 1 <= d1 <= 31 and 1 <= d2 <= 31):
            return None
        seg = "P1" if d2 <= 10 else ("P2" if d2 <= 20 else
                                     ("M" if d2 >= 28 else "P3"))
        return (f"{y:04d}-{mo:02d}-{d2:02d}", seg, "prelim", d1, d2)
    m = _T_RANGE.match(title)
    if m:
        y = int(m.group(1))
        y = y + 2000 if y < 100 else y
        mo, d1, d2 = int(m.group(2)), int(m.group(3)), int(m.group(5))
        basis = m.group(6) or "잠정치"
        if not (1 <= mo <= 12 and 1 <= d1 <= 31 and 1 <= d2 <= 31):
            return None
        seg = "P1" if d2 <= 10 else ("P2" if d2 <= 20 else "P3")
        period = f"{y:04d}-{mo:02d}-{d2:02d}"
        return (period, seg, "prelim" if basis == "잠정치" else "final",
                d1, d2)
    m = _T_ANNUAL_FIRST.match(title)
    if m:  # "’20년 연간 및 12월 수출입 현황" → 당월 M(倒序式)
        y = int(m.group(1))
        y = y + 2000 if y < 100 else y
        mo = int(m.group(2))
        basis = m.group(3) or m.group(4) or "잠정치"
        if not 1 <= mo <= 12:
            return None
        return (_month_end(y, mo), "M",
                "prelim" if basis == "잠정치" else "final", 1, 31)
    m = _T_MONTH_ANNUAL.match(title)
    if m:  # "’25년 12월 및 연간 수출입 현황 [잠정치]" → 당월 M
        y = int(m.group(1))
        y = y + 2000 if y < 100 else y
        mo = int(m.group(2))
        basis = m.group(3) or m.group(4) or "잠정치"
        if not 1 <= mo <= 12:
            return None
        return (_month_end(y, mo), "M",
                "prelim" if basis == "잠정치" else "final", 1, 31)
    m = _T_ANNUAL.match(title)
    if m:  # "’19년 수출입 현황"(순연간형) → 당년 12월 M
        y = int(m.group(1))
        y = y + 2000 if y < 100 else y
        basis = m.group(2) or m.group(3) or "잠정치"
        return (f"{y:04d}-12-31", "M",
                "prelim" if basis == "잠정치" else "final", 1, 31)
    m = _T_MONTH.match(title)
    if m:
        y = int(m.group(1))
        y = y + 2000 if y < 100 else y
        mo = int(m.group(2))
        basis = m.group(3) or m.group(4) or "잠정치"
        if not 1 <= mo <= 12:
            return None
        return (_month_end(y, mo), "M",
                "prelim" if basis == "잠정치" else "final", 1, 31)
    return None


def _parse_title_partial(title):
    """무년식 타이틀 → (month, seg, basis, d1, d2|None) 或 None。
    년도가 없い為 _parse_title 出来ず、년도는详情页等록일에서
    역산する(_year_from_pub);月式 M 期 d2=None(月末은 년도 확정후
    _month_end 계산)。seg/basis 规则同 _parse_title。"""
    title = title.strip()
    m = _T_NUM_BARE.match(title)
    if m:
        mo, d1, d2 = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not (1 <= mo <= 12 and 1 <= d1 <= 31 and 1 <= d2 <= 31):
            return None
        seg = "P1" if d2 <= 10 else ("P2" if d2 <= 20 else
                                     ("M" if d2 >= 28 else "P3"))
        basis = "final" if m.group(4) == "확정치" else "prelim"
        return (mo, seg, basis, d1, d2)
    m = _T_MONTH_BARE.match(title)
    if m:
        mo = int(m.group(1))
        if not 1 <= mo <= 12:
            return None
        basis = m.group(2) or m.group(3) or "잠정치"
        return (mo, "M", "prelim" if basis == "잠정치" else "final", 1, None)
    return None


def _year_from_pub(pub_date, month):
    """등록일(YYYY-MM-DD)과 타이틀月 → 년도 或 None(신뢰 불가시 포기,
    안 함지 추측).발행 규칙(판례):P1/P2/M 잠정치=당월~익월 초 발행,
    M 확정치=익월 중순;따라서 발행월∈{당월, 익월}만 수용하고,
    12월+1월 조합만 전년(년말 확정치)."""
    if not pub_date:
        return None
    py, pm = int(pub_date[:4]), int(pub_date[5:7])
    if pm == month or pm == month % 12 + 1:
        return py - 1 if (month == 12 and pm == 1) else py
    return None


def _list_page(page):
    """一页列表 → [(nttSn, nttSnUrl, title), ...](判例:<a> 标签属性顺序
    为 data-id→data-url→class→title,不做顺序假设,逐标签抽取),另返
    (最旧日期, 最新日期) 供回填终止与增量判断;公告不保证有序。"""
    url = LIST_URL + "?" + urllib.parse.urlencode(
        {"bbsId": "1362", "mi": "2891", "currPage": str(page)})
    html = _fetch(url)
    out = []
    for m in re.finditer(r'<a\s[^>]*class="nttInfoBtn"[^>]*>', html):
        tag = m.group(0)
        d_id = re.search(r'data-id="(\d+)"', tag)
        d_url = re.search(r'data-url="([a-f0-9]+)"', tag)
        t = re.search(r'title="([^"]+)"', tag)
        if d_id and d_url and t:
            out.append((d_id.group(1), d_url.group(1), t.group(1)))
    dates = re.findall(r'data-table="date">([\d.]+)<', html)
    return out, (dates[-1] if dates else None), (dates[0] if dates else None)


def _parse_body(text):
    """去标签正文(先 _norm 实体/空格归一)→ 数值 dict 或 None。五类
    句式按序尝试(见 _T_* 注释):新式(值+各自百分数相邻)→中/旧式
    (值对在前,전( 년)동기대비 后百分比对)→제4식 총괄체(值对在前,
    百分比直接挂名词,句尾单一动词)→百分数在前式(확정치 계열
    "p% 증가한 N억 달러");衍生三列各代通用。"""
    text = _norm(text)
    sgn = {"증가": 1.0, "감소": -1.0}
    m_e = _T_EXP_NEW.search(text)
    m_i = _T_IMP_NEW.search(text, m_e.end() if m_e else 0)
    if m_e and m_i:
        exp_usd = float(m_e.group(1).replace(",", "")) * 100.0
        exp_yoy = sgn[m_e.group(3)] * float(m_e.group(2))
        imp_usd = float(m_i.group(1).replace(",", "")) * 100.0
        imp_yoy = sgn[m_i.group(3)] * float(m_i.group(2))
        anchors = [m_e, m_i]
    else:
        m_o = _T_OLD.search(text)
        m_o2 = _T_OLD2.search(text)
        m_ve = _T_EXPV.search(text)
        m_vi = _T_IMPV.search(text, m_ve.end() if m_ve else 0)
        m_pe = _T_EXP_PF.search(text)
        m_pi = _T_IMP_PF.search(text, m_pe.end() if m_pe else 0)
        if m_o and m_ve and m_vi:  # 중/旧式:值对在前,대비 后百分比对
            exp_usd = float(m_ve.group(1).replace(",", "")) * 100.0
            exp_yoy = sgn[m_o.group(2)] * float(m_o.group(1))
            imp_usd = float(m_vi.group(1).replace(",", "")) * 100.0
            imp_yoy = sgn[m_o.group(4)] * float(m_o.group(3))
            anchors = [m_o, m_ve, m_vi]
        elif m_o2 and m_ve and m_vi:  # 제4식 총괄체:值对在前,百分比直接
            # 挂名词(括号式/助词式),句尾单一动词同号适用于两值
            exp_usd = float(m_ve.group(1).replace(",", "")) * 100.0
            exp_yoy = sgn[m_o2.group(3)] * float(m_o2.group(1))
            imp_usd = float(m_vi.group(1).replace(",", "")) * 100.0
            imp_yoy = sgn[m_o2.group(3)] * float(m_o2.group(2))
            anchors = [m_o2, m_ve, m_vi]
        elif m_pe and m_pi:  # 百分数在前式(확정치 계열)
            exp_usd = float(m_pe.group(3).replace(",", "")) * 100.0
            exp_yoy = sgn[m_pe.group(2)] * float(m_pe.group(1))
            imp_usd = float(m_pi.group(3).replace(",", "")) * 100.0
            imp_yoy = sgn[m_pi.group(2)] * float(m_pi.group(1))
            anchors = [m_pe, m_pi]
        else:
            return None
    # 衍生三列(2026-11-07 韩国板块):贸易收支/工作日日均出口同比/
    # 半导体亮点值(导语"반도체 (N억 달러)"句式,非每期必有;旧代
    # 页面收支在表格里带符号(백만 달러),散文锚不命中=留空)
    balance = dayavg = semis = None
    mb = re.search(r"무역수지\s*(?:는)?\s*([\d\,\.]+)\s*억\s*달러\s*(흑자|적자)", text)
    if mb:
        balance = float(mb.group(1).replace(",", "")) * 100.0
        if mb.group(2) == "적자":
            balance = -balance
    md = re.search(r"일\s*평\s*균\s*수\s*출\s*액[^%;]{0,240}?([\d\.]+)\s*%\s*"
                   r"(?:\([^)]{0,40}\)\s*)?(증가|감소)", text)
    if md:
        dayavg = sgn[md.group(2)] * float(md.group(1))
    ms = re.search(r"반도체\s*\(?수출\s*\)?\s*\(?([\d\,\.]+)\s*억\s*달러", text) or \
        re.search(r"반도체\s*\(([\d\,\.]+)\s*억\s*달러", text)
    if ms:
        semis = float(ms.group(1).replace(",", "")) * 100.0
    return {
        "exp_usd": exp_usd, "exp_yoy": exp_yoy,
        "imp_usd": imp_usd, "imp_yoy": imp_yoy,
        "balance_usd": balance, "dayavg_exp_yoy": dayavg, "semis_usd": semis,
        "content": text[max(0, min(a.start() for a in anchors) - 150):
                        max(a.end() for a in anchors) + 2000],
    }


def _attachments(html):
    """详情页 → 附件清单(fileKey 免会话下载判例,供
    koreaten.attach_pass 批量取;live 与 wayback 快照同构)。"""
    return [
        {"fileKey": fk, "name": (nm or "").strip()}
        for fk, nm in re.findall(
            r'href="/common/nttFileDownload\.do\?fileKey=([a-f0-9]{32})"'
            r'[^>]*title="([^"]+)\s+다운로드"', html)]


def items_yoy_from_content(content, vocab):
    """旬报正文 → {(品目/国家韩文名, side): 同比%},报告时现析不落库
    (2026-11-08 品种维度泛化:半导体扩展到全品目+国家)。side=exp 取
    "수입현황"节前,imp 取其后;容三代句式(반도체(△19.7%)/승용차
    (163.5%)/중국 ( △ 9.7 %));`(?![가-힣])` 防"반도체제조장비"误配到
    반도체;金额句防御同 semis 版。**边界(实测 251 期)**:正文品目段
    只列**当期涨跌居前品目**——이차전지(电池)仅 1/251 期出现,
    승용차 151/석유제품 140/무선통신기기 104/기계류 65/정밀기기 47/
    선박 40;国家维度 중국 194/미국 193/일본 165/베트남 139;2024
    整段无品目节、2026 只有半导体金额亮点。"""
    out = {}
    if not content:
        return out
    t = _norm(content)
    i = t.find("수입현황")
    halves = {"exp": t[:i] if i > 0 else t, "imp": t[i:] if i > 0 else ""}
    for side, seg in halves.items():
        if not seg:
            continue
        for item in vocab:
            for m in re.finditer(re.escape(item) + r"(?![가-힣])", seg):
                w = seg[m.end():m.end() + 70]
                mm = re.match(r"\s*\(?([^)%]{0,40}?)([\d\.]+)\s*%", w)
                if not mm:
                    continue
                mid, num = mm.group(1), float(mm.group(2))
                if "억" in mid and "천만" not in mid and num > 1000:
                    continue  # 金额句误吞百分数防御
                neg = ("△" in mid) or ("-" in mid)
                after = w[mm.end():mm.end() + 12]
                if "감소" in after and "증가" not in after:
                    neg = True
                out[(item, side)] = -num if neg else num
                break
    return out


def _fetch_article(ntt_sn, ntt_url, title):
    """详情页 → dict(数值+正文留档+附件清单+发布日期)/ attach-only
    dict(attach_only=True,正文无数值——"첨부 파일 참조"帖,2026-11-08
    裁决:只入档案层)/ None(令牌失效空壳)。发布日期=등록일单元格。"""
    url = VIEW_URL + "?" + urllib.parse.urlencode(
        {"bbsId": "1362", "mi": "2891", "nttSn": ntt_sn, "nttSnUrl": ntt_url})
    html = _fetch(url)
    if len(html) < _EMPTY_SHELL:
        return None  # 404 空壳(令牌失效)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    body = _parse_body(text)
    pub = re.search(r"등록일</th>\s*<td>\s*(\d{4})\.(\d{2})\.(\d{2})", html)
    if not body:
        # 变体诊断落盘(2026-11-08 判例:krsnap 样本判明两类——真句式
        # 变体(已扩 _T_OLD2)与"첨부 파일 참조"附件-only 帖(散文永无
        # 数值,数值只在 hwp 附件里);样本存 /tmp/krsnap/ 供下轮扩正则)
        try:
            from pathlib import Path
            d = Path("/tmp/krsnap")
            d.mkdir(exist_ok=True)
            (d / f"miss_{ntt_sn}.html").write_text(html, encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        return {
            "attach_only": True,
            "title": title.strip(),
            "url": url,
            "pub_date": f"{pub.group(1)}-{pub.group(2)}-{pub.group(3)}" if pub else None,
            "attachments": _attachments(html),
        }
    return {
        **body,
        "title": title.strip(),
        "url": url,
        "pub_date": f"{pub.group(1)}-{pub.group(2)}-{pub.group(3)}" if pub else None,
        "attachments": _attachments(html),
    }


def run(conn, cfg, backfill=False):
    # 轻量迁移:旧库补 2026-11-07 韩国板块新增三列
    for col in ("balance_usd", "dayavg_exp_yoy", "semis_usd"):
        try:
            conn.execute(f"ALTER TABLE korea_flash ADD COLUMN {col} REAL")
        except Exception:  # noqa: BLE001 列已存在
            pass
    kc = cfg.get("koreacustoms") or {}
    start = kc.get("start", "2019-01-01")
    results = {"articles": 0, "rows": 0, "failed": [], "attach_only": 0}
    known = {(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT period, seg, basis FROM korea_flash")}
    max_pages = 999999 if backfill else int(kc.get("pages_per_increment", 3))
    page, empty_streak, page_fail = 1, 0, 0
    while page <= max_pages:
        try:
            items, oldest, newest = _list_page(page)
        except Exception as e:  # noqa: BLE001 页面失败冷却重试(限流态),
            # 连续 3 次仍败才放弃本轮——政府站对连续抓取敏感
            page_fail += 1
            if page_fail >= 3:
                print(f"[koreacustoms] 列表第 {page} 页连续 {page_fail} 次"
                      f"失败({str(e)[:60]}),放弃本轮(幂等,重跑续采)")
                break
            print(f"[koreacustoms] 列表第 {page} 页失败,冷却 45s 重试"
                  f"({page_fail}/3): {str(e)[:60]}")
            time.sleep(45)
            continue
        page_fail = 0
        if not items:
            empty_streak += 1
            if empty_streak >= 3:
                print(f"[koreacustoms] 连续 {empty_streak} 空页,停止"
                      "(板块改版守卫)")
                break
            page += 1
            continue
        empty_streak = 0
        done_this_page = 0
        for ntt_sn, ntt_url, title in items:
            parsed = _parse_title(title)
            partial = _parse_title_partial(title) if not parsed else None
            if not parsed and not partial:
                continue
            if not backfill and oldest and oldest[:7] < start[:7]:
                continue  # 增量模式只关心新期,回填由 backfill 负责
            if parsed:
                period, seg, basis, d1, d2 = parsed
                if (period, seg, basis) in known:
                    continue
            try:
                art = _fetch_article(ntt_sn, ntt_url, title)
            except Exception as e:  # noqa: BLE001
                results["failed"].append(f"{title[:30]}: {e}")
                continue
            time.sleep(_SLEEP)
            if not art:
                results["failed"].append(f"{title[:30]}: 正文句式未命中"
                                         "或令牌失效")
                continue
            if partial:
                # 무년식 타이틀:년도를 등록일에서 역산(불일치시 포기,不猜)
                pmo, pseg, pbasis, pd1, pd2 = partial
                y = _year_from_pub(art.get("pub_date"), pmo)
                if y is None:
                    results["failed"].append(
                        f"{title[:30]}: 등록일({art.get('pub_date')})과"
                        f" 월({pmo}) 불일치,년도 역산 불가")
                    continue
                if pseg == "M" and pd2 is None:
                    period, d1, d2 = _month_end(y, pmo), 1, 31
                else:
                    period, d1, d2 = f"{y:04d}-{pmo:02d}-{pd2:02d}", pd1, pd2
                seg, basis = pseg, pbasis
                if (period, seg, basis) in known:
                    continue
            if art.get("attach_only"):
                # "첨부 파일 참조"帖(2026-11-08 裁决):正文无数值,只入
                # 档案层(fmt=attachonly;附件清单入 extra,attach_pass
                # 下轮自动落盘 .hwp);**不入 korea_flash——数值不猜**
                if art["attachments"]:
                    db.upsert_many(conn, "korea_tenraw",
                                   ["channel", "period", "seg", "basis", "title",
                                    "pub_date", "url", "fmt", "raw", "extra",
                                    "fetched_at"],
                                   [("kcs_news", period, seg, basis, art["title"],
                                     art["pub_date"], art["url"], "attachonly",
                                     "첨부 파일 참조",
                                     json.dumps({"nttSn": ntt_sn,
                                                 "attachments": art["attachments"]},
                                                ensure_ascii=False),
                                     time.strftime("%Y-%m-%d %H:%M:%S"))])
                    conn.commit()
                    results["attach_only"] += 1
                    print(f"  ◇ attach-only 存档:{title.strip()[:44]}"
                          f" → {period} {seg}/{basis}", flush=True)
                else:
                    results["failed"].append(f"{title[:30]}: 正文无数值且无附件")
                continue
            n = db.upsert_many(conn, "korea_flash",
                               ["period", "seg", "basis", "start_day",
                                "end_day", "exp_usd", "exp_yoy", "imp_usd",
                                "imp_yoy", "balance_usd", "dayavg_exp_yoy",
                                "semis_usd", "title", "url", "content"],
                               [(period, seg, basis, d1, d2,
                                 art["exp_usd"], art["exp_yoy"],
                                 art["imp_usd"], art["imp_yoy"],
                                 art["balance_usd"], art["dayavg_exp_yoy"],
                                 art["semis_usd"],
                                 art["title"], art["url"], art["content"])])
            # 原始档案层(2026-11-07 多通道存档任务):官网通道全文+附件
            # fileKey 清单;extra 供 koreaten.attach_pass 批量下载
            db.upsert_many(conn, "korea_tenraw",
                           ["channel", "period", "seg", "basis", "title",
                            "pub_date", "url", "fmt", "raw", "extra",
                            "fetched_at"],
                           [("kcs_news", period, seg, basis, art["title"],
                             art["pub_date"], art["url"], "prose",
                             art["content"],
                             json.dumps({"nttSn": ntt_sn,
                                         "attachments": art["attachments"]},
                                        ensure_ascii=False),
                             time.strftime("%Y-%m-%d %H:%M:%S"))])
            conn.commit()
            # AI 双轨互验(2026-11-11 用户裁决):同一散文交 AI 独立提取
            # 比对,结果只入验证层;未配 key 静默跳过,失败不影响入库
            if ai_ready(cfg):
                try:
                    ai_second_opinion(conn, cfg, period, seg, basis)
                except Exception as e:  # noqa: BLE001
                    print(f"  AI 互验异常(不影响入库): {e}")
            known.add((period, seg, basis))
            results["articles"] += 1
            results["rows"] += n
            done_this_page += 1
        # 回填终止条件:本页最旧日期早于起点(列表大体按日期倒序)
        if backfill and oldest and oldest.replace(".", "-") < start:
            print(f"[koreacustoms] 回填到达起点 {start}"
                  f"(第 {page} 页最旧 {oldest}),停止")
            break
        if not backfill and done_this_page == 0 and page >= 2:
            break  # 增量模式连两页无新公告即止
        page += 1
        time.sleep(_PAGE_SLEEP)
    mode = "回填" if backfill else "增量"
    print(f"[koreacustoms] {mode}完成:{results['articles']} 篇公告 / "
          f"{results['rows']} 行写入;attach-only 存档 {results['attach_only']}"
          f" 期(数值在 hwp 附件,未入 flash);失败 {len(results['failed'])} 篇")
    for f in results["failed"][:5]:
        print(f"  ✗ {f}")
    if not backfill:
        # 外部交叉验证(2026-11-11 用户需求):拿到新旬报后用 Google News
        # 韩文检索独立媒体标题比对数值;任何失败都不影响入库
        try:
            verify_pending(conn, cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[koreacustoms] 外部验证轮异常(不影响入库): {e}")
    return results


# ==================== 外部交叉验证(2026-11-11)====================
# 需求:拿到某期旬报后,经 Google 检索独立媒体(연합뉴스 등)报道比对数值,
# 命中才标 verified,证据(标题原文+媒体域)存 korea_verify。
# 端点判例:走 Google News RSS(news.google.com/rss/search,免 key,同
# newswatch 端点),**hl=ko&gl=KR 韩文 locale**——韩媒标题当天必含
# "335억 달러"/"111.9% 증가"式数值,比对才有意义;本机直连不通→两级
# 切换(cfg koreaten.proxy=同一 Clash,quotes.py 直连→代理先例),两级
# 均败=unreachable 留待下轮补验(媒体覆盖常滞后数小时)。
# 数值不猜红线同样适用于验证方向:只在标题出现与库内一致的数值时记
# verified;none≠错(检索词未命中覆盖也是常态),不报警不拦入库。

_V_BASE = "https://news.google.com/rss/search"
_V_TOL_EOK = 2.0    # 억 级数值容差(标题四舍五入)
_V_TOL_YOY = 0.3    # 百分比容差


def _verify_titles(queries, proxy=None, timeout=12):
    """逐查询试 Google News RSS(韩文),首个有结果的查询返回
    [(title, domain), ...];全败返回 None(网络不可达)。"""
    for q in queries:
        params = {"q": q, "hl": "ko", "gl": "KR", "ceid": "KR:ko"}
        url = _V_BASE + "?" + urllib.parse.urlencode(params)
        openers = [urllib.request.build_opener()]
        if proxy:
            openers.append(urllib.request.build_opener(
                urllib.request.ProxyHandler({"https": proxy, "http": proxy})))
        body = None
        for opener in openers:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with opener.open(req, timeout=timeout) as resp:
                    body = resp.read().decode("utf-8", "ignore")
                break
            except Exception:  # noqa: BLE001 直连失败换代理重试
                body = None
        if body is None:
            return None  # 网络不可达(不再试后续查询,整轮跳过)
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
    return []  # 查询都发了但零条目


def _verify_one(row, proxy=None, old=False):
    """(period, seg, basis, d1, d2, exp, exp_yoy, semis) →
    (verdict, evidence, dom)。old=老期(>180 天):数值锚定查询优先
    (判例:老期中性词召回近乎为零,值本身是唯一有效检索词)。"""
    period, seg, basis, d1, d2, exp_usd, exp_yoy, semis_usd = row
    m = int(period[5:7])
    # 兜底:数值锚定查询(命中仍要求独立媒体**标题**含同一数值,
    # 非自我循环;实测判例 2026-10-31 M 中性词召回的标题数值密度低,
    # "10월 수출 1153억 달러"才召回 연합뉴스TV 速报)
    vq = (f"{m}월 수출 {exp_usd / 100.0:.0f}억 달러" if exp_usd else None)
    if seg in ("P1", "P2"):
        neutral = [f"{m}월 {d1}~{d2}일 수출",
                   f"관세청 수출입 현황 {m}월 {d1}일"]
    else:
        neutral = [f"{m}월 수출입 {'잠정치' if basis == 'prelim' else '확정치'}",
                   f"관세청 {m}월 수출입"]
    if old and vq:
        queries = [vq] + neutral
    elif vq:
        queries = [neutral[0], vq] + neutral[1:]
    else:
        queries = neutral
    hit_val = hit_semis = hit_yoy = False
    near_miss = None   # (标题, 媒体值, 域)——2026-11-17 外部评审 Q8:数值
    # 锚定检索命中同指标同量级但数字不同(±25% 带内、容差外)=差异信号,
    # 不再与"检索未命中"混同为 none;只在值锚定查询(q==vq)的标题里判,
    # 天然排除不相关文章与年度累计等其他口径
    evidence = dom = None
    for q in queries:
        items = _verify_titles([q], proxy)
        if items is None:
            return "unreachable", None, None
        for title, d in items:
            ok = False
            # 判例:数值形态三种——"335억 달러"/"1,153억달러"(无空格)/
            # "1153억弗"(报纸缩写);增速两种——"93.7% 증가"/"93.7% ↑"。
            # 数字段必须 \d 开头:媒体标题常在数字前带省略号("...36.7%"),
            # [\d\.]+ 会吞前导点 → float 崩(2026-11-11 全史深验实测)
            for num in re.findall(r"(\d[\d,\.]*)\s*억\s*(?:달러|弗)", title):
                v = float(num.replace(",", ""))
                if exp_usd is not None and abs(v - exp_usd / 100.0) <= _V_TOL_EOK:
                    hit_val = True
                    ok = True
                elif (semis_usd is not None and "반도체" in title
                      and abs(v - semis_usd / 100.0) <= _V_TOL_EOK):
                    hit_semis = True
                    ok = True
                elif (vq and q == vq and exp_usd
                      and abs(v - exp_usd / 100.0) > _V_TOL_EOK
                      and 0.75 <= v / (exp_usd / 100.0) <= 1.25
                      and near_miss is None):
                    near_miss = (title[:180], v, d or "?")
            for num, w in re.findall(
                    r"(\d[\d\.]*)\s*%\s*(증가|감소|↑|↓)", title):
                s = 1.0 if w in ("증가", "↑") else -1.0
                if exp_yoy is not None and abs(s * float(num) - exp_yoy) <= _V_TOL_YOY:
                    hit_yoy = True
                    ok = True
            if ok and not evidence:
                evidence, dom = title[:180], (d or "?")
        if hit_val or hit_yoy:
            break  # 强命中即止,不消耗余下查询(判例:逐查询累积匹配,
            # 不能"首个有结果的查询即返回"——中性查询常召回无数值标题)
        time.sleep(0.8)
    if hit_val or hit_yoy:
        return "verified", evidence, dom
    if hit_semis:
        return "semis_only", evidence, dom
    if near_miss:
        # mismatch:同指标同量级不同数字(如位数滑落 115↔1153)——待人工
        # 复核的捉虫报警,不自动改数(数值不猜红线同样适用于验证方向)
        return ("mismatch",
                f"媒体 {near_miss[1]:.0f}억 vs 库内 {exp_usd / 100.0:.0f}억:"
                f"{near_miss[0]}", near_miss[2])
    return "none", None, None


def verify_pending(conn, cfg=None, days=None, all_rows=False):
    """窗口内尚未 verified 的期→检索比对,入 korea_verify;run() 增量
    路径自动跑,亦可单跑(main.py krverify)。窗口=cfg koreacustoms.
    verify_days(默认 130 天——判例:Google News 检索可达性无干净截断,
    2026-06~11 全中/2025 稳/2023 稀疏可中/2020 已无,130 天盖住控制台
    12 期表展示范围);all_rows=True 全史深验(一次性可选,慢且老期命中
    率低,全史对数已由散文↔附件档案互验覆盖)。verdict:verified(出口
    额或 YoY 命中)/semis_only/none(未命中≠错)/mismatch(2026-11-17
    评审 Q8:同量级不同数字=差异报警,待人工复核)/unreachable;
    已 verified 的期锁存不再重验。"""
    from datetime import date as _date, timedelta as _td
    kt = (cfg or {}).get("koreaten") or {}
    kc = (cfg or {}).get("koreacustoms") or {}
    proxy = kt.get("proxy") or None
    if days is None:
        days = int(kc.get("verify_days", 130))
    cutoff = ("1990-01-01" if all_rows
              else (_date.today() - _td(days=days)).isoformat())
    done = {tuple(r) for r in conn.execute(
        "SELECT period, seg, basis FROM korea_verify WHERE verdict='verified'")}
    rows = conn.execute(
        "SELECT period, seg, basis, start_day, end_day, exp_usd, exp_yoy, "
        "semis_usd FROM korea_flash WHERE period >= ? "
        "ORDER BY period DESC", (cutoff,)).fetchall()
    todo = [r for r in rows if tuple(r[:3]) not in done]
    if not todo:
        return
    print(f"[koreacustoms] 外部交叉验证:{len(todo)} 期待验(Google News 韩文)",
          flush=True)
    old_cut = (_date.today() - _td(days=180)).isoformat()
    for i, r in enumerate(todo):
        # 逐行容错+逐行落库(2026-11-11 判例:全史深验 358 期,原"跑完
        # 统一落库"在途中崩=进度全丢;单行异常只记日志不拖垮整轮)。
        # 全史模式限流自愈:RSS 429 冷却 120s×3 再续(2026-11-11 实测
        # 连跑 17 期即被 Google 限流;冷却后幂等续验),行间距放宽 3s
        verdict = ev = dom = None
        for attempt in range(3 if all_rows else 1):
            try:
                verdict, ev, dom = _verify_one(r, proxy, old=r[0] < old_cut)
            except Exception as e:  # noqa: BLE001
                print(f"  {r[0]} {r[1]}/{r[2]}: ✗ 解析异常跳过({str(e)[:50]})",
                      flush=True)
                verdict, ev, dom = "none", None, None
            if verdict != "unreachable":
                break
            if attempt < (2 if all_rows else 0):
                print(f"  {r[0]} {r[1]}/{r[2]}: RSS 不可达,冷却 120s 重试"
                      f"({attempt + 1}/2)…", flush=True)
                time.sleep(120)
        # 媒体验证结果落库:ON CONFLICT 只更新本路径字段,保留 ai 列
        # (AI 双轨互验结果,2026-11-11;INSERT OR REPLACE 会整行覆盖丢 ai)
        conn.execute(
            "INSERT INTO korea_verify(period, seg, basis, verdict, evidence,"
            " dom, checked_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(period, seg, basis) DO UPDATE SET "
            "verdict=excluded.verdict, evidence=excluded.evidence, "
            "dom=excluded.dom, checked_at=excluded.checked_at",
            (*r[:3], verdict, ev, dom, time.strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
        vtxt = {"verified": "✓ 数值命中", "semis_only": "△ 仅半导体命中",
                "none": "· 未命中(媒体覆盖/检索词)",
                "mismatch": "✗ 同量级不同数字,待人工复核",
                "unreachable":
                "? RSS 不可达,下轮补验"}.get(verdict, verdict)
        print(f"  ({i + 1}/{len(todo)}) {r[0]} {r[1]}/{r[2]}: {vtxt}"
              + (f" ← {dom}: {ev[:56]}…" if ev else ""), flush=True)
        if verdict == "unreachable":
            print("[koreacustoms] RSS 持续不可达,本轮中止(已验部分已落库,"
                  "重跑续验)", flush=True)
            return
        time.sleep(3.0 if all_rows else 1.5)
    n_ok = conn.execute(
        "SELECT COUNT(*) FROM korea_verify WHERE verdict='verified'").fetchone()[0]
    print(f"[koreacustoms] 本轮完成;korea_verify 累计 {n_ok} 期 verified",
          flush=True)


# ==================== AI 双轨互验(2026-11-11 用户裁决)====================
# 架构:正则仍为入库主通道(确定性、可审计);AI 对同一散文独立提取同
# 字段作**第二意见**——全部可比字段一致=ai_agree,任一不一致=ai_diff
# (标旗待审,**不自动改数**;仲裁=正文留档人工复核+外部媒体验证)。
# 数值不猜红线的延伸:AI 结果只入验证层 korea_verify.ai(JSON 含 AI 值
# 与不一致字段清单),**永不写 korea_flash**——AI 错值必须可溯源审计。
# config korea_ai(base_url/api_key/model,OpenAI 兼容协议)留空=不启用,
# 零 AI 调用零报错;启用后每期新旬报一次调用(月约 3 次)。回溯/测 key
# 用 main.py krverify --ai(窗口=verify_days)。

_AI_SYS = (
    "你是韩国关税厅旬度进出口快报(관세청 수출입 현황)的数据抽取器。"
    "输入是去标签后的公告散文(韩语,可能残留模板噪声)。只输出一个 JSON"
    "对象,不要任何其他文字或代码栏。字段全部为数字或 null——原文没有"
    "或不确定就 null,绝不推断补数:"
    "exp_eok=当期出口额,单位 억 달러(亿美元,如 335);"
    "exp_yoy=出口同比%,증가为正감소为负(如 111.9 或 -10.2);"
    "imp_eok=当期进口额(억 달러);imp_yoy=进口同比%(同符号规则);"
    "balance_eok=贸易收支(억 달러,흑자盈余为正,적자赤字为负);"
    "semis_eok=半导体出口亮点金额(억 달러,导语'반도체 (N억 달러)'句,"
    "没有则 null)。陷阱:正文常同时含当期值与'연간누계'年内累计值,"
    "只取当期值(标题对应覆盖区间);数值带千分位逗号须去掉。")


def _korea_ai_cfg(cfg):
    """AI 双轨互验凭据:仅环境变量注入(根目录 .env 经 make env-split 进入 patient/.env,
    再由 compose env_file 注入),
    不入 config.json(read_runbook 会把 config 节区暴露给 LLM)。"""
    c = dict((cfg or {}).get("korea_ai") or {})
    return {
        "base_url": os.environ.get("KOREA_AI_BASE_URL", "").strip() or c.get("base_url", ""),
        "api_key": os.environ.get("KOREA_AI_API_KEY", "").strip() or c.get("api_key", ""),
        "model": os.environ.get("KOREA_AI_MODEL", "").strip() or c.get("model", ""),
    }


def ai_ready(cfg):
    c = _korea_ai_cfg(cfg)
    return bool(c.get("base_url") and c.get("api_key") and c.get("model"))


def _ensure_ai_col(conn):
    """旧库迁移:korea_verify 加 ai 列(仅 AI 路径需要;CREATE IF NOT
    EXISTS 不会给已存在的表补列,沿 korea_flash 三列迁移同款轻量法)。"""
    try:
        conn.execute("ALTER TABLE korea_verify ADD COLUMN ai TEXT")
        conn.commit()
    except Exception:  # noqa: BLE001 列已存在
        pass


def _ai_call(content, cfg, timeout=60):
    """OpenAI 兼容 chat/completions(温度 0)→ dict 或 None(响应无 JSON)。"""
    c = _korea_ai_cfg(cfg)
    body = json.dumps({
        "model": c["model"], "temperature": 0,
        "messages": [
            {"role": "system", "content": _AI_SYS},
            {"role": "user", "content": content[:4000]}],
    }).encode("utf-8")
    req = urllib.request.Request(
        c["base_url"].rstrip("/") + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {c['api_key']}",
                 "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore"))
    txt = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
    m = re.search(r"\{.*\}", txt or "", re.S)  # 容 markdown 代码栏包裹
    return json.loads(m.group(0)) if m else None


def ai_second_opinion(conn, cfg, period, seg, basis):
    """对已入库的一期跑 AI 第二意见并与正则值比对→korea_verify.ai。
    容差:金额 ±1억(AI 读同句应精确,留四舍五入余量)/YoY ±0.05pp;
    任一侧 null 的字段视为不可比(不构成 diff)。幂等,失败=ai_err 留档。"""
    if not ai_ready(cfg):
        return None
    _ensure_ai_col(conn)
    row = conn.execute(
        "SELECT exp_usd, exp_yoy, imp_usd, imp_yoy, balance_usd, semis_usd,"
        " content FROM korea_flash WHERE period=? AND seg=? AND basis=?",
        (period, seg, basis)).fetchone()
    if not row or not row[6]:
        return None
    try:
        ai = _ai_call(row[6], cfg)
    except Exception as e:  # noqa: BLE001 网络/鉴权/限流
        ai = {"_err": str(e)[:120]}
    if not ai:
        ai = {"_err": "响应无 JSON"}
    if "_err" in ai:
        out = {"verdict": "ai_err", "detail": ai.get("_err")}
    else:
        def _ok(a, b, tol):
            return a is None or b is None or abs(a - b) <= tol
        checks = {
            "exp": _ok(ai.get("exp_eok"), row[0] / 100.0 if row[0] is not None else None, 1.0),
            "exp_yoy": _ok(ai.get("exp_yoy"), row[1], 0.05),
            "imp": _ok(ai.get("imp_eok"), row[2] / 100.0 if row[2] is not None else None, 1.0),
            "imp_yoy": _ok(ai.get("imp_yoy"), row[3], 0.05),
            "balance": _ok(ai.get("balance_eok"),
                           row[4] / 100.0 if row[4] is not None else None, 1.0),
            "semis": _ok(ai.get("semis_eok"),
                         row[5] / 100.0 if row[5] is not None else None, 1.0),
        }
        out = {"verdict": "ai_agree" if all(checks.values()) else "ai_diff",
               "ai": ai, "mismatch": [k for k, v in checks.items() if not v]}
    conn.execute(
        "INSERT INTO korea_verify(period, seg, basis, ai) VALUES(?,?,?,?) "
        "ON CONFLICT(period, seg, basis) DO UPDATE SET ai=excluded.ai",
        (period, seg, basis, json.dumps(out, ensure_ascii=False)))
    conn.commit()
    print(f"  AI 互验 {period} {seg}/{basis}: {out['verdict']}"
          + (f" 不一致字段={out['mismatch']} (AI={out.get('ai')})"
             if out.get("mismatch") else ""), flush=True)
    return out


def ai_over_pending(conn, cfg, days=None):
    """窗口内尚无 AI 意见的期补跑(回溯/测 key;main.py krverify --ai)。"""
    if not ai_ready(cfg):
        print("[korea_ai] 未配置(base_url/api_key/model 均非空才启用),跳过")
        return
    _ensure_ai_col(conn)
    from datetime import date as _date, timedelta as _td
    kc = (cfg or {}).get("koreacustoms") or {}
    days = days or int(kc.get("verify_days", 130))
    cutoff = (_date.today() - _td(days=days)).isoformat()
    rows = conn.execute(
        "SELECT period, seg, basis FROM korea_flash WHERE period >= ? "
        "ORDER BY period DESC", (cutoff,)).fetchall()
    have = {tuple(r) for r in conn.execute(
        "SELECT period, seg, basis FROM korea_verify WHERE ai IS NOT NULL")}
    todo = [r for r in rows if tuple(r) not in have]
    if not todo:
        print("[korea_ai] 窗口内无待跑期")
        return
    print(f"[korea_ai] AI 双轨互验:{len(todo)} 期待跑", flush=True)
    for p, s, b in todo:
        try:
            ai_second_opinion(conn, cfg, p, s, b)
        except Exception as e:  # noqa: BLE001
            print(f"  AI 互验异常 {p} {s}/{b}: {e}", flush=True)
        time.sleep(1.0)
