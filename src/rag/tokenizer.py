"""纯标准库多语种 Sparse 词法编码器（供 Qdrant Modifier.IDF BM25 稀疏向量通道使用）。

特性：
  1. 零重依赖（仅 Python 标准库），无需 jieba / mecab 词典即可覆盖中/繁/韩/英/越跨语种检索；
  2. 简繁字符归一 + 两岸半导体/电子/贸易高频术语规范化，同时保留关键同义别名以兼顾召回与精度；
  3. 中文采用 2-gram + 3-gram（单字仅在词长为 1 时保留）、韩文保留完整词 + 粘着语 2-gram、
     英文/型号/代码/HS 编码/越南语去重音词完整保留；
  4. 确定性 blake2b-32 哈希到 31-bit 正整数槽位 + 子线性 TF（1 + ln(tf)），与服务端 Qdrant Modifier.IDF 配合。
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import math
import re
import unicodedata

# 简繁对照表（305 对唯一有效繁→简映射：完整覆盖 src/mcp/tools.py 基础表并补齐贸易/半导体/炼化/财报高频繁体字）
_SC_TC_PAIRS: tuple[tuple[str, str], ...] = (
    ("积", "積"), ("电", "電"), ("鸿", "鴻"), ("乔", "喬"), ("华", "華"),
    ("创", "創"), ("见", "見"), ("刚", "剛"), ("联", "聯"), ("腾", "騰"),
    ("辉", "輝"), ("导", "導"), ("体", "體"), ("涨", "漲"), ("价", "價"),
    ("陆", "陸"), ("纤", "纖"), ("铜", "銅"), ("记", "記"), ("忆", "憶"),
    ("储", "儲"), ("广", "廣"), ("达", "達"), ("纬", "緯"), ("国", "國"),
    ("兴", "興"), ("亚", "亞"), ("荣", "榮"), ("长", "長"), ("阳", "陽"),
    ("万", "萬"), ("实", "實"), ("业", "業"), ("组", "組"), ("机", "機"),
    ("设", "設"), ("备", "備"), ("资", "資"), ("讯", "訊"), ("网", "網"),
    ("产", "產"), ("厂", "廠"), ("销", "銷"), ("货", "貨"), ("紧", "緊"),
    ("单", "單"), ("订", "訂"), ("车", "車"), ("载", "載"), ("显", "顯"),
    ("驱", "驅"), ("动", "動"), ("测", "測"), ("装", "裝"), ("线", "線"),
    ("锡", "錫"), ("铝", "鋁"), ("镍", "鎳"), ("铁", "鐵"), ("钢", "鋼"),
    ("银", "銀"), ("贵", "貴"), ("属", "屬"), ("类", "類"), ("规", "規"),
    ("阶", "階"), ("应", "應"), ("满", "滿"), ("热", "熱"), ("壳", "殼"),
    ("连", "連"), ("频", "頻"), ("圆", "圓"), ("双", "雙"), ("节", "節"),
    ("周", "週"), ("关", "關"), ("税", "稅"), ("汇", "匯"), ("币", "幣"),
    ("营", "營"), ("进", "進"), ("转", "轉"), ("减", "減"), ("缓", "緩"),
    ("递", "遞"), ("优", "優"), ("强", "強"), ("劲", "勁"), ("际", "際"),
    ("运", "運"), ("经", "經"), ("济", "濟"), ("区", "區"), ("场", "場"),
    ("点", "點"), ("贸", "貿"), ("湾", "灣"), ("苏", "蘇"), ("厦", "廈"),
    ("东", "東"), ("宁", "寧"), ("无", "無"), ("汉", "漢"), ("庆", "慶"),
    ("为", "為"), ("旧", "舊"), ("换", "換"), ("发", "發"), ("开", "開"),
    ("专", "專"), ("门", "門"), ("统", "統"), ("稳", "穩"), ("较", "較"),
    ("与", "與"), ("对", "對"), ("将", "將"), ("从", "從"), ("来", "來"),
    ("后", "後"), ("于", "於"), ("系", "係"), ("该", "該"), ("这", "這"),
    ("个", "個"), ("并", "並"), ("仅", "僅"), ("虽", "雖"), ("处", "處"),
    ("认", "認"), ("调", "調"), ("报", "報"), ("议", "議"), ("计", "計"),
    ("买", "買"), ("卖", "賣"), ("质", "質"), ("数", "數"), ("额", "額"),
    ("总", "總"), ("历", "歷"), ("纪", "紀"), ("录", "錄"), ("验", "驗"),
    ("证", "證"), ("审", "審"), ("药", "藥"), ("医", "醫"), ("疗", "療"),
    ("筑", "築"), ("仓", "倉"), ("环", "環"), ("绿", "綠"), ("风", "風"),
    ("辆", "輛"), ("胶", "膠"), ("纺", "紡"), ("织", "織"), ("纸", "紙"),
    ("气", "氣"), ("观", "觀"), ("饮", "飲"), ("险", "險"), ("云", "雲"),
    ("软", "軟"), ("笔", "筆"), ("顶", "頂"), ("触", "觸"), ("镜", "鏡"),
    ("头", "頭"), ("钻", "鑽"), ("针", "針"), ("树", "樹"), ("极", "極"),
    ("卫", "衛"), ("声", "聲"), ("学", "學"), ("麦", "麥"), ("扬", "揚"),
    ("仪", "儀"), ("齿", "齒"), ("轮", "輪"), ("轴", "軸"),
    ("丝", "絲"), ("铸", "鑄"), ("锻", "鍛"), ("压", "壓"), ("冲", "衝"),
    ("锂", "鋰"), ("镁", "鎂"), ("钛", "鈦"), ("钨", "鎢"), ("钼", "鉬"),
    ("钯", "鈀"), ("铂", "鉑"), ("铅", "鉛"), ("锌", "鋅"), ("锰", "錳"),
    ("钴", "鈷"), ("维", "維"), ("涂", "塗"), ("农", "農"), ("饲", "飼"),
    ("柜", "櫃"), ("游", "遊"), ("饭", "飯"), ("赁", "賃"), ("尘", "塵"),
    ("洁", "潔"), ("净", "淨"), ("颖", "穎"), ("铨", "銓"), ("凯", "凱"),
    ("准", "準"), ("润", "潤"), ("远", "遠"), ("传", "傳"), ("宝", "寶"),
    ("杰", "傑"), ("顺", "順"), ("圣", "聖"), ("丰", "豐"), ("亿", "億"),
    ("硅", "矽"), ("硕", "碩"), ("晖", "暉"), ("伟", "偉"), ("诚", "誠"),
    ("义", "義"), ("乐", "樂"), ("众", "眾"),
    # 补充财报/贸易/半导体高频繁简字对（已去除重复与同字空映射）
    ("扩", "擴"), ("粮", "糧"), ("谷", "穀"), ("峡", "峽"), ("红", "紅"),
    ("乌", "烏"), ("韩", "韓"), ("台", "臺"), ("层", "層"), ("异", "異"),
    ("复", "復"), ("苏", "甦"), ("滞", "滯"), ("缩", "縮"), ("补", "補"),
    ("贴", "貼"), ("罚", "罰"), ("损", "損"), ("亏", "虧"), ("权", "權"),
    ("债", "債"), ("贷", "貸"), ("账", "帳"), ("帐", "賬"), ("签", "簽"),
    ("约", "約"), ("协", "協"), ("标", "標"), ("执", "執"), ("监", "監"),
    ("构", "構"), ("块", "塊"), ("颗", "顆"), ("检", "檢"), ("烧", "燒"),
    ("蚀", "蝕"), ("镀", "鍍"), ("纱", "紗"), ("却", "卻"), ("阀", "閥"),
    ("没", "沒"), ("缆", "纜"), ("断", "斷"), ("滤", "濾"), ("制", "製"),
    ("艺", "藝"), ("护", "護"), ("岁", "歲"), ("复", "複"), ("库", "庫"),
    ("暂", "暫"), ("迟", "遲"), ("张", "張"), ("让", "讓"), ("竞", "競"),
    ("争", "爭"), ("剧", "劇"), ("闲", "閒"), ("迁", "遷"), ("并", "併"),
    ("购", "購"), ("结", "結"), ("绕", "繞"), ("拥", "擁"), ("袭", "襲"),
    ("击", "擊"), ("战", "戰"), ("倾", "傾"), ("垒", "壘"),
    ("炼", "煉"), ("轻", "輕"), ("烃", "烴"), ("馏", "餾"),
)

_TC_TO_SC_MAP: dict[str, str] = {_tc: _sc for _sc, _tc in _SC_TC_PAIRS}
_TC_TO_SC_TABLE = str.maketrans(_TC_TO_SC_MAP)
_TC_ONLY_CHARS = frozenset(_TC_TO_SC_MAP.keys())

# 两岸高频术语映射（于单字简繁归一之后单遍执行，仅保留单字映射无法覆盖的跨岸异名与词组）
_CROSS_STRAIT_PHRASES: tuple[tuple[str, str], ...] = (
    ("记忆体", "内存"),
    ("伺服器", "服务器"),
    ("晶片", "芯片"),
    ("光收发模组", "光模块"),
    ("积体电路", "集成电路"),
    ("货柜", "集装箱"),
    ("散装船", "散货船"),
    ("电子級玻纤", "电子级玻纤"),
    ("电腦", "电脑"),
    ("显示卡", "显卡"),
    ("笔电", "笔记本"),
    ("人工智慧", "人工智能"),
    ("资料中心", "数据中心"),
    ("铜箔基板", "覆铜板"),
    ("水冷", "液冷"),
)

# 同义词桥接表（规范简体 -> 附加检索同义词，保持小而精准的高价值行业术语）
_SYNONYM_EXPANSIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("内存", ("存储器", "dram")),
    ("存储器", ("内存", "dram")),
    ("硅晶圆", ("硅片", "wafer")),
    ("硅片", ("硅晶圆", "wafer")),
    ("服务器", ("server",)),
    ("芯片", ("半导体", "ic")),
    ("光模块", ("光收发", "cpo")),
    ("覆铜板", ("ccl", "铜箔基板")),
    ("玻纤布", ("玻纤", "纤维布")),
    ("液冷", ("水冷", "散热")),
    ("集装箱", ("货柜", "container")),
    ("半导体", ("semiconductor",)),
    ("集成电路", ("ic", "芯片")),
    ("数据中心", ("云端", "datacenter")),
    ("人工智能", ("ai",)),
    ("原油", ("crude", "石油", "oil")),
    ("石油", ("crude", "原油", "oil")),
    ("油轮", ("tanker", "油运")),
    ("液化天然气", ("lng", "天然气")),
    ("霍尔木兹", ("hormuz",)),
    ("炼化", ("炼油", "石化", "refining")),
    ("炼油", ("炼化", "石化", "refining")),
)

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_HANGUL_RUN_RE = re.compile(r"[\uac00-\ud7af]+")
# 匹配英文/型号/代码/HS 编码与越南语拉丁扩展词（含内部 . _ -）
_LATIN_ALNUM_RE = re.compile(
    r"[a-z0-9\u00c0-\u024f\u1e00-\u1eff]+(?:[._-][a-z0-9\u00c0-\u024f\u1e00-\u1eff]+)*"
)
_VI_SPECIFIC_RE = re.compile(r"[ăâđêôơưĂÂĐÊÔƠƯảãạắằẳẵặấầẩẫậẻẽẹếềểễệỉĩịỏõọốồổỗộớờởỡợủũụứừửữựỷỹỵ]")

_EN_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
    "been", "have", "has", "had", "not", "but", "its", "into", "over", "than",
    "then", "will", "would", "could", "should", "about", "after", "before",
    "under", "above", "between", "through", "during", "of", "to", "in", "on",
    "at", "by", "as", "is", "be", "or", "an", "it", "we", "he", "she", "they",
    "them", "their", "our", "your", "my", "his", "her", "all", "can", "may",
    "also", "more", "most", "such", "other", "some", "any", "per", "via",
})
_KEEP_SHORT_ALNUM = frozenset({
    "ai", "ic", "ev", "pc", "fx", "kr", "tw", "vn", "us", "cn", "jp", "eu",
    "hs", "gb", "rf", "5g", "6g", "3d", "ar", "vr", "os", "io", "pm", "ml",
    "ir", "dc", "ac", "em", "bt",
})

_MAX_CJK_RUN_FOR_NGRAM = 160  # 防止极端长无标点串产生过多冗余词元


@dataclass(frozen=True)
class SparseVectorData:
    """稀疏向量紧凑表示（严格递增 indices 与对应子线性 TF values）。"""

    indices: list[int]
    values: list[float]

    @property
    def is_empty(self) -> bool:
        return not self.indices


def strip_diacritics(token: str) -> str:
    """剥离越南语/拉丁语重音符号（含 đ -> d），支持无重音检索命中原文。"""
    if not token or token.isascii():
        return token
    replaced = token.replace("đ", "d").replace("Đ", "d")
    decomposed = unicodedata.normalize("NFD", replaced)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def normalize_chinese(text: str) -> str:
    """将文本执行 NFKC 归一、单字繁体→简体映射及单遍两岸高频术语统一。"""
    out = unicodedata.normalize("NFKC", text or "").lower().translate(_TC_TO_SC_TABLE)
    for src, dst in _CROSS_STRAIT_PHRASES:
        if src in out:
            out = out.replace(src, dst)
    return out


def detect_lang(text: str) -> str:
    """轻量检测文档主语种标签（zh-tw / zh-cn / ko / vi / en / mixed），供元数据索引使用。"""
    s = text or ""
    if not s.strip():
        return "unknown"
    hangul = len(_HANGUL_RUN_RE.findall(s))
    cjk_chars = "".join(_CJK_RUN_RE.findall(s))
    cjk_len = len(cjk_chars)
    vi_hits = len(_VI_SPECIFIC_RE.findall(s))
    ascii_letters = sum(1 for ch in s if "a" <= ch.lower() <= "z")

    if hangul >= 3 and sum(len(x) for x in _HANGUL_RUN_RE.findall(s)) >= max(10, cjk_len):
        return "ko"
    if vi_hits >= 4 and ascii_letters >= cjk_len:
        return "vi"
    if cjk_len >= 6:
        tc_count = sum(1 for ch in cjk_chars if ch in _TC_ONLY_CHARS)
        if tc_count >= max(2, int(cjk_len * 0.06)):
            return "zh-tw"
        return "zh-cn"
    if ascii_letters >= 10:
        return "en"
    if cjk_len > 0:
        tc_count = sum(1 for ch in cjk_chars if ch in _TC_ONLY_CHARS)
        return "zh-tw" if tc_count > 0 else "zh-cn"
    return "mixed"


def hash_term(term: str) -> int:
    """确定性将词项映射到 31-bit 无符号整数槽位（跨进程、跨平台稳定）。"""
    digest = hashlib.blake2b(term.encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(digest, "big") & 0x7FFFFFFF


class SparseTokenizer:
    """多语种零依赖 Sparse 词法编码器（文档与查询共享同一规范化与哈希空间）。"""

    def __init__(self, *, max_terms: int = 512) -> None:
        self.max_terms = max(32, int(max_terms))

    def tokenize(self, text: str, *, expand_synonyms: bool = True) -> list[str]:
        """提取多语种词元序列（保留词频，供 TF 统计）。"""
        raw = unicodedata.normalize("NFKC", text or "").strip()
        if not raw:
            return []
        norm = normalize_chinese(raw)
        tokens: list[str] = []

        # 1. CJK 规范简体 2-gram + 3-gram（单字仅在词长为 1 时保留）
        for m in _CJK_RUN_RE.finditer(norm):
            run = m.group(0)
            n = min(len(run), _MAX_CJK_RUN_FOR_NGRAM)
            if n == 1:
                tokens.append(f"c:{run}")
                continue
            for i in range(n - 1):
                tokens.append(f"c:{run[i:i + 2]}")
            for i in range(n - 2):
                tokens.append(f"c:{run[i:i + 3]}")

        # 2. 两岸术语/行业同义桥接（同时保留原规范词与扩展词）
        if expand_synonyms:
            for trigger, aliases in _SYNONYM_EXPANSIONS:
                if trigger in norm:
                    for alias in aliases:
                        if alias.isascii():
                            tokens.append(f"w:{alias}")
                        elif len(alias) >= 2:
                            tokens.append(f"c:{alias[:2]}")
                            if len(alias) >= 3:
                                tokens.append(f"c:{alias[:3]}")

        # 3. 韩文（Hangul）：整词 + 长词 2-gram（破解助词粘着语形态）
        for m in _HANGUL_RUN_RE.finditer(norm):
            word = m.group(0)
            tokens.append(f"k:{word}")
            if len(word) >= 3:
                limit = min(len(word), 32)
                for i in range(limit - 1):
                    tokens.append(f"k2:{word[i:i + 2]}")

        # 4. 英文 / 型号 / 股票代码 / HS 编码 / 越南语拉丁词
        for m in _LATIN_ALNUM_RE.finditer(norm):
            tok = m.group(0).strip("._-")
            if not tok:
                continue
            if tok in _EN_STOPWORDS:
                continue
            if len(tok) == 1 and not tok.isdigit():
                continue
            if len(tok) == 2 and tok.isalpha() and tok.isascii() and tok not in _KEEP_SHORT_ALNUM:
                continue
            tokens.append(f"w:{tok}")
            # 越南语等带重音词补充去重音 ASCII 形态，兼顾精确与模糊召回
            stripped = strip_diacritics(tok)
            if stripped != tok and len(stripped) >= 2 and stripped not in _EN_STOPWORDS:
                tokens.append(f"w:{stripped}")
            # 复合标识符（如 supply_tight, hs8542, hbm3e, 2025-11）拆出子词元
            if any(sep in tok for sep in ("_", "-", ".")):
                for part in re.split(r"[._-]+", tok):
                    if len(part) >= 2 and part not in _EN_STOPWORDS:
                        tokens.append(f"w:{part}")

        return tokens

    def encode(self, text: str, *, expand_synonyms: bool = True) -> SparseVectorData:
        """将文本编码为按 index 严格递增的稀疏向量（子线性 TF = 1 + ln(tf)）。"""
        tokens = self.tokenize(text, expand_synonyms=expand_synonyms)
        if not tokens:
            return SparseVectorData(indices=[], values=[])

        counts: Counter[int] = Counter()
        for tok in tokens:
            counts[hash_term(tok)] += 1

        # 极端长文本时截断保留最高频的前 max_terms 个槽位，防止稀疏向量膨胀
        items = counts.most_common(self.max_terms) if len(counts) > self.max_terms else list(counts.items())
        items.sort(key=lambda kv: kv[0])
        indices = [idx for idx, _ in items]
        values = [round(1.0 + math.log(cnt), 6) for _, cnt in items]
        return SparseVectorData(indices=indices, values=values)

    def encode_document(self, text: str) -> SparseVectorData:
        return self.encode(text, expand_synonyms=True)

    def encode_query(self, query: str) -> SparseVectorData:
        return self.encode(query, expand_synonyms=True)


def sparse_cosine(a: SparseVectorData, b: SparseVectorData) -> float:
    """计算两个稀疏向量的余弦相似度（供 L2 MMR 零盘读多样性去重使用）。"""
    if a.is_empty or b.is_empty:
        return 0.0
    i = j = 0
    dot = 0.0
    ai, av = a.indices, a.values
    bi, bv = b.indices, b.values
    na, nb = len(ai), len(bi)
    while i < na and j < nb:
        if ai[i] == bi[j]:
            dot += av[i] * bv[j]
            i += 1
            j += 1
        elif ai[i] < bi[j]:
            i += 1
        else:
            j += 1
    if dot <= 0.0:
        return 0.0
    norm_a = math.sqrt(sum(v * v for v in av))
    norm_b = math.sqrt(sum(v * v for v in bv))
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return min(1.0, max(0.0, dot / (norm_a * norm_b)))
