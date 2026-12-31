"""§九 中国海关板块中文标签字典、计量单位换算与核心锚定品变体归一（纯标准库）。

口径与 runtime/skills/src-china/viz/zh_core.js、zh_commodities.js 保持一致；
同时自带核心词典，即使独立运行或缺少 viz/ 目录也能稳定回退。
"""
from functools import lru_cache
from pathlib import Path
import re

# ---- 计量单位 → (换算至基础自然单位的倍数, 物理量纲, 基础自然单位名) ----
UNIT_MAP = {
    "10000T": (1e4, "mass", "吨"),
    "T": (1.0, "mass", "吨"),
    "KG": (1e-3, "mass", "吨"),
    "100MN": (1e8, "count", "个"),
    "MN": (1e6, "count", "个"),
    "10000N": (1e4, "count", "个"),
    "N": (1.0, "count", "个"),
    "100MP": (1e8, "pair", "双"),
    "10000PR": (1e4, "pair", "双"),
    "MPR": (1e6, "pair", "双"),
    "10000CUM": (1e4, "vol", "立方米"),
    "10000L": (1e4, "liq", "升"),
    "1000L": (1e3, "liq", "升"),
    "10000M": (1e4, "len", "米"),
    "10000SM": (1e4, "area", "平方米"),
    "10000CR": (1e4, "cr", "支"),
    "10000KWH": (1e4, "energy", "千瓦时"),
    "MKWH": (1e6, "energy", "千瓦时"),
}

# ---- 价格雷达与去向崩塌榜剔除的偶发大单/混装计件项（避免无人机混大飞机或单艘船霸榜）----
RADAR_LUMPY_EXCLUDE = frozenset({
    "Aircraft",
    "Aircraft of an unladen weight exceeding 2 tons",
    "Aircraft of an unladen weight exceeding 2T",
    "Unmanned aircraft",
    "Container ships",
    "Oil tankers",
    "Bulk carriers",
    "Motor container vessels",
    "Motor bulk carriers",
    "Motor Ro-Ro carriers",
    "Passenger ships",
    "Liquid cargo vessels",
})
COLLAPSE_LUMPY_HS = frozenset({"88", "89"})  # 航空器、船舶偶发大单交付章

# ---- HS 两位章精简中文名（面向控制台紧凑表格；98 章全覆盖）----
HS2_CN = {
    "01": "01 活动物", "02": "02 肉及杂碎", "03": "03 鱼及水产", "04": "04 乳蛋蜂蜜",
    "05": "05 其他动物品", "06": "06 活植物花卉", "07": "07 食用蔬菜", "08": "08 食用水果坚果",
    "09": "09 咖啡茶香料", "10": "10 谷物", "11": "11 制粉麦芽淀粉", "12": "12 油籽含油果",
    "13": "13 虫胶树胶汁", "14": "14 植物编结料", "15": "15 动植物油脂", "16": "16 肉鱼制品",
    "17": "17 糖及糖食", "18": "18 可可及制品", "19": "19 谷物糕点", "20": "20 蔬果制品",
    "21": "21 杂项食品", "22": "22 饮料酒醋", "23": "23 食品残渣饲料", "24": "24 烟草制品",
    "25": "25 盐硫土石水泥", "26": "26 矿砂矿渣", "27": "27 矿物燃料油煤", "28": "28 无机化学品",
    "29": "29 有机化学品", "30": "30 药品", "31": "31 肥料", "32": "32 染料涂料油墨",
    "33": "33 精油化妆品", "34": "34 洗涤剂润滑剂", "35": "35 蛋白淀粉胶酶", "36": "36 炸药烟火",
    "37": "37 照相电影品", "38": "38 杂项化工品", "39": "39 塑料及制品", "40": "40 橡胶及制品",
    "41": "41 生皮及皮革", "42": "42 皮具箱包", "43": "43 毛皮及制品", "44": "44 木及木制品",
    "45": "45 软木及制品", "46": "46 编结材料制品", "47": "47 木浆废纸", "48": "48 纸及纸板",
    "49": "49 书籍印刷品", "50": "50 蚕丝", "51": "51 羊毛及织物", "52": "52 棉花",
    "53": "53 其他植物纤维", "54": "54 化纤长丝", "55": "55 化纤短纤", "56": "56 无纺织物线绳",
    "57": "57 地毯铺地品", "58": "58 特种机织物", "59": "59 工业用纺织品", "60": "60 针织勾编织物",
    "61": "61 针织服装", "62": "62 非针织服装", "63": "63 其他纺织成品", "64": "64 鞋靴及零件",
    "65": "65 帽类及零件", "66": "66 雨伞手杖", "67": "67 羽绒假发人造花", "68": "68 石料水泥制品",
    "69": "69 陶瓷产品", "70": "70 玻璃及制品", "71": "71 珠宝贵金属", "72": "72 钢铁",
    "73": "73 钢铁制品", "74": "74 铜及制品", "75": "75 镍及制品", "76": "76 铝及制品",
    "78": "78 铅及制品", "79": "79 锌及制品", "80": "80 锡及制品", "81": "81 其他贱金属",
    "82": "82 贱金属工具", "83": "83 贱金属杂项", "84": "84 机械器具(含电脑)",
    "85": "85 电机电气(含芯片)", "86": "86 铁道车辆设备", "87": "87 车辆及零件",
    "88": "88 航空航天器", "89": "89 船舶及浮体", "90": "90 光学精密仪器",
    "91": "91 钟表及零件", "92": "92 乐器及零件", "93": "93 武器弹药",
    "94": "94 家具灯具寝具", "95": "95 玩具游戏体育品", "96": "96 杂项制品",
    "97": "97 艺术品古物", "98": "98 未分类/跨境专码", "99": "99 跨境电商B2B",
}

# ---- 贸易伙伴（集团/大洲/核心国家地区）----
PARTNER_CN = {
    "APEC": "APEC", "BRI": "一带一路", "RCEP": "RCEP", "ASEAN": "东盟", "EU": "欧盟",
    "Asia": "亚洲", "Europe": "欧洲", "North America": "北美洲",
    "Latin America": "拉丁美洲", "Africa": "非洲", "Oceania": "大洋洲",
    "United States": "美国", "Hong Kong, China": "中国香港", "Viet Nam": "越南",
    "Republic of Korea": "韩国", "India": "印度", "Japan": "日本",
    "Malaysia": "马来西亚", "Thailand": "泰国", "Germany": "德国",
    "Russia": "俄罗斯", "Taiwan, China": "中国台湾", "Netherlands": "荷兰",
    "Singapore": "新加坡", "United Kingdom": "英国", "Indonesia": "印尼",
    "Mexico": "墨西哥", "Australia": "澳大利亚", "Brazil": "巴西",
    "United Arab Emirates": "阿联酋", "Philippines": "菲律宾", "Canada": "加拿大",
    "Saudi Arabia": "沙特", "Poland": "波兰", "Italy": "意大利", "Spain": "西班牙",
    "France": "法国", "Türkiye": "土耳其", "Belgium": "比利时",
    "Kazakhstan": "哈萨克斯坦", "Nigeria": "尼日利亚", "Bangladesh": "孟加拉国",
    "South Africa": "南非", "Congo": "刚果(布)", "Pakistan": "巴基斯坦",
    "Chile": "智利", "Egypt": "埃及", "Kyrgyzstan": "吉尔吉斯斯坦",
    "Liberia": "利比里亚", "Colombia": "哥伦比亚", "Cambodia": "柬埔寨",
    "Peru": "秘鲁", "Czechia(Czech Republic)": "捷克", "Czechia(CzechRepublic)": "捷克",
    "Israel": "以色列", "Iraq": "伊拉克", "Hungary": "匈牙利",
    "Uzbekistan": "乌兹别克斯坦", "Myanmar": "缅甸", "Algeria": "阿尔及利亚",
    "Argentina": "阿根廷", "Tanzania": "坦桑尼亚", "Panama": "巴拿马",
    "Iran": "伊朗", "Greece": "希腊", "Ghana": "加纳", "Kenya": "肯尼亚",
    "Denmark": "丹麦", "Morocco": "摩洛哥", "Marshall Islands": "马绍尔群岛",
    "Romania": "罗马尼亚", "Ukraine": "乌克兰", "Sweden": "瑞典",
    "Angola": "安哥拉", "Oman": "阿曼", "Qatar": "卡塔尔", "Ecuador": "厄瓜多尔",
    "Ireland": "爱尔兰", "Norway": "挪威", "New Zealand": "新西兰",
    "Jordan": "约旦", "Venezuela": "委内瑞拉", "Portugal": "葡萄牙",
    "Switzerland": "瑞士", "Malta": "马耳他", "Slovenia": "斯洛文尼亚",
    "Belarus": "白俄罗斯", "Bulgaria": "保加利亚", "Kuwait": "科威特",
    "Democratic Republic of Congo": "刚果(金)", "Finland": "芬兰",
    "Sri Lanka": "斯里兰卡", "Guinea": "几内亚", "Austria": "奥地利",
    "Mongolia": "蒙古", "Macao, China": "中国澳门", "Slovakia": "斯洛伐克",
    "Lao": "老挝", "Uruguay": "乌拉圭", "Azerbaijan": "阿塞拜疆",
    "Turkmenistan": "土库曼斯坦", "Brunei": "文莱", "Zambia": "赞比亚",
    "Countries(Territories)Unknown": "国家(地区)不详",
}

REGIME_CN = {
    "Ordinary Trade": "一般贸易",
    "Processing with Imported Materials": "进料加工贸易",
    "Processing and Assembling": "来料加工装配",
    "Logistics Goods by Customs Special Control Area": "特殊监管区物流",
    "Customs Warehousing Trade": "保税仓库进出境",
    "Border Trade": "边境小额贸易",
    "Goods on Lease": "租赁贸易",
    "Contracting Projects": "对外承包工程",
    "Aid or Donation Between Governments or by International Organizations": "政府/国际组织援助",
    "Other Donation": "其他捐赠",
    "Duty-Free Goods": "免税品",
    "Duty-free Commodities on Payment of Foreign Currency": "免税外汇商品",
    "Equipment Imported into Customs Special Control Area": "特殊监管区进口设备",
    "Equipment for Processing Trade": "加工贸易设备",
    "Equipment or Materials Imported as Investment by Foreign-Invested Enterprises": "外企投资进口设备",
    "Outward Processing": "出料加工",
    "Other": "其他",
}

PROVINCE_CN = {
    "Guangdong Province": "广东", "Jiangsu Province": "江苏", "Zhejiang Province": "浙江",
    "Shandong Province": "山东", "Fujian Province": "福建", "Anhui Province": "安徽",
    "Shaanxi Province": "陕西", "Henan Province": "河南", "Hunan Province": "湖南",
    "Sichuan Province": "四川", "Jiangxi Province": "江西", "Hebei Province": "河北",
    "Hubei Province": "湖北", "Liaoning Province": "辽宁", "Yunnan Province": "云南",
    "Hainan Province": "海南", "Shanxi Province": "山西", "Guizhou Province": "贵州",
    "Jilin Province": "吉林", "Heilongjiang Province": "黑龙江", "Qinghai Province": "青海",
    "Gansu Province": "甘肃", "Xinjiang Uygur Autonomous Region": "新疆",
    "Inner Mongolia Autonomous Region": "内蒙古", "Guangxi Zhuang Autonomous Region": "广西",
    "Ningxia Hui Autonomous Region": "宁夏", "Tibet Autonomous Region": "西藏",
    "Beijing": "北京", "Tianjin": "天津", "Shanghai": "上海", "Chongqing": "重庆",
}

# ---- 重点商品内置核心中译（用于锚定品与常见异动品回退）----
COMMODITY_CN_BUILTIN = {
    "Mechanical and electrical products*": "机电产品",
    "Hi-tech products*": "高新技术产品",
    "Agriculture products*": "农产品",
    "Crude petroleum oils": "原油",
    "Crude petroleum oil": "原油",
    "Refined petroleum products": "成品油",
    "Natural gases": "天然气",
    "Natural gases in liquefied state": "液化天然气(LNG)",
    "Natural gases in gaseous state": "管道天然气",
    "Coal and lignite": "煤及褐煤",
    "Iron ores and concentrates": "铁矿砂",
    "Copper ores and concentrates": "铜矿砂",
    "Unwrought copper and copper products": "未锻轧铜及铜材",
    "Aluminium ores and concentrates": "铝矿砂",
    "Aluminum ores and concentrates": "铝矿砂",
    "Unwrought aluminium and aluminium products": "未锻轧铝及铝材",
    "Natural and synthetic rubber(including Latex)": "天然及合成橡胶",
    "Paper pulp": "纸浆",
    "Plastics in primary forms": "初级形状塑料",
    "Soya beans": "大豆",
    "Soya bean": "大豆",
    "Grain food": "谷物及谷物粉",
    "Wheat and wheat flour": "小麦及小麦粉",
    "Maize and maize flour": "玉米及玉米粉",
    "Grain sorghum": "高粱",
    "Meat(including meat offal)": "肉及杂碎",
    "Electronic integrated circuits": "集成电路",
    "Diodes and similar semiconductors": "二极管及类似半导体",
    "Storage units": "存储部件",
    "Semiconductor Manufacturing Equipments": "半导体制造设备",
    "Parts and accessories of automatic data processing machines": "电脑/服务器零部件",
    "Parts of automatic data processing machines": "电脑/服务器零部件",
    "Automatic data processing machines": "自动数据处理设备(电脑)",
    "Automatic data processing machines and units": "自动数据处理设备(电脑)",
    "Automatic data processing machines and parts thereof": "电脑及其零部件",
    "Mobile phones": "手机",
    "Wireless telephone handsets(incl. installed in the vehicle)": "手机",
    "Motor vehicles(including chassis fitted with engines)": "汽车(含底盘)",
    "Motor vehicles": "汽车(含底盘)",
    "Passenger cars": "乘用车",
    "Electric vehicles for transport of persons": "载人电动车辆",
    "Electric vehicles for transport of persons*": "载人电动车辆",
    "Electric vehicles*": "电动汽车",
    "Battery electric passenger cars": "纯电动乘用车",
    "Lithium-ion batteries": "锂离子蓄电池",
    "Electric accumulators": "蓄电池",
    "Solar cells": "太阳能电池",
    "Transformers": "变压器",
    "Insulated wires and cables": "电线及电缆",
    "Ships": "船舶",
    "Ship": "船舶",
    "Products, of steel or iron": "钢材",
    "Fertilizers": "肥料",
    "Fertilizer": "肥料",
    "Mineral and chemical fertilizers": "矿物及化学肥料",
    "Rare-earth ore, metals, compounds and articles thereof": "稀土及其制品",
    "Rare-earth ore, metals, compounds": "稀土",
    "Electric appliances of household type": "家用电器",
    "Household appliances": "家用电器",
    "Flat panel display": "平板显示模组",
    "Flat panel display modules of organic light-emitting diode(OLED)": "OLED显示模组",
    "Garments and clothing accessories": "服装及衣着附件",
    "Textile yarn, fabrics and articles thereof": "纺织纱线织物及制品",
    "Plastic articles": "塑料制品",
    "Parts and accessories of vehicle": "汽车零配件",
    "Furniture and parts thereof": "家具及其零件",
    "Basic organic chemicals": "基础有机化学品",
    "Aviation kerosene": "航空煤油",
    "Liquid crystal display": "液晶显示板",
}

# ---- 宏观锚定商品定义 ----
# price_kind: "pure" = 大宗标准品均价(≈市场价); "mix" = 制成品均价(含产品结构升级 Mix Shift)
ANCHOR_IMPORT = (
    # 能源链
    {
        "key": "imp_crude", "group": "能源链", "label": "原油", "price_kind": "pure",
        "variants": ("Crude petroleum oils", "Crude petroleum oil"),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
        "chart_slug": "imp_crude_vp", "chart_primary": True,
    },
    {
        "key": "imp_natgas", "group": "能源链", "label": "天然气(合计)", "price_kind": "pure",
        "variants": ("Natural gases",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    {
        "key": "imp_lng", "group": "能源链", "label": "└ 液化天然气(LNG)", "price_kind": "pure",
        "variants": ("Natural gases in liquefied state",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
        "chart_slug": "imp_lng_vp", "chart_primary": False,
    },
    {
        "key": "imp_coal", "group": "能源链", "label": "煤及褐煤", "price_kind": "pure",
        "variants": ("Coal and lignite",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    # 黑色与有色金属链
    {
        "key": "imp_iron", "group": "金属链", "label": "铁矿砂", "price_kind": "pure",
        "variants": ("Iron ores and concentrates",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
        "chart_slug": "imp_iron_vp", "chart_primary": False,
    },
    {
        "key": "imp_copper_ore", "group": "金属链", "label": "铜矿砂", "price_kind": "pure",
        "variants": ("Copper ores and concentrates",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    {
        "key": "imp_copper", "group": "金属链", "label": "未锻轧铜及铜材", "price_kind": "pure",
        "variants": ("Unwrought copper and copper products",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
        "chart_slug": "imp_copper_vp", "chart_primary": False,
    },
    {
        "key": "imp_bauxite", "group": "金属链", "label": "铝矿砂", "price_kind": "pure",
        "variants": ("Aluminium ores and concentrates", "Aluminum ores and concentrates"),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    # 工业原料与化工链
    {
        "key": "imp_plastics", "group": "工业原料", "label": "初级形状塑料", "price_kind": "pure",
        "variants": ("Plastics in primary forms",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    {
        "key": "imp_pulp", "group": "工业原料", "label": "纸浆", "price_kind": "pure",
        "variants": ("Paper pulp",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    {
        "key": "imp_rubber", "group": "工业原料", "label": "天然及合成橡胶", "price_kind": "pure",
        "variants": ("Natural and synthetic rubber(including Latex)",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    # 农食链
    {
        "key": "imp_soya", "group": "农食链", "label": "大豆", "price_kind": "pure",
        "variants": ("Soya beans", "Soya bean"),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
        "chart_slug": "imp_soya_vp", "chart_primary": True,
    },
    {
        "key": "imp_grain", "group": "农食链", "label": "谷物及谷物粉", "price_kind": "pure",
        "variants": ("Grain food", "Cereals and cereal flour"),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    {
        "key": "imp_meat", "group": "农食链", "label": "肉及杂碎", "price_kind": "pure",
        "variants": ("Meat(including meat offal)",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    # 硬科技上游
    {
        "key": "imp_ic", "group": "硬科技上游", "label": "集成电路", "price_kind": "mix",
        "variants": ("Electronic integrated circuits",),
        "qty_div": 1e8, "qty_unit": "亿个", "price_mult": 1.0, "price_unit": "$/个",
        "chart_slug": "imp_ic_vp", "chart_primary": True,
    },
    {
        "key": "imp_storage", "group": "硬科技上游", "label": "存储部件", "price_kind": "mix",
        "variants": ("Storage units",),
        "qty_div": 1e4, "qty_unit": "万个", "price_mult": 1.0, "price_unit": "$/个",
    },
    {
        "key": "imp_adp_parts", "group": "硬科技上游", "label": "电脑/服务器零件", "price_kind": "mix",
        "variants": ("Parts and accessories of automatic data processing machines",
                     "Parts of automatic data processing machines"),
        "qty_div": 1.0, "qty_unit": "吨", "price_mult": 1e-4, "price_unit": "万$/吨",
    },
    {
        "key": "imp_semi_eq", "group": "硬科技上游", "label": "半导体制造设备", "price_kind": "mix",
        "variants": ("Semiconductor Manufacturing Equipments",),
        "qty_div": 1.0, "qty_unit": "台", "price_mult": 1e-4, "price_unit": "万$/台",
    },
)

ANCHOR_EXPORT = (
    # 算力与电子链
    {
        "key": "exp_ic", "group": "算力与电子", "label": "集成电路", "price_kind": "mix",
        "variants": ("Electronic integrated circuits",),
        "qty_div": 1e8, "qty_unit": "亿个", "price_mult": 1.0, "price_unit": "$/个",
        "chart_slug": "exp_ic_vp", "chart_primary": True,
    },
    {
        "key": "exp_adp_parts", "group": "算力与电子", "label": "电脑/服务器零件", "price_kind": "mix",
        "variants": ("Parts and accessories of automatic data processing machines",
                     "Parts of automatic data processing machines"),
        "qty_div": 1.0, "qty_unit": "吨", "price_mult": 1e-4, "price_unit": "万$/吨",
    },
    {
        "key": "exp_adp", "group": "算力与电子", "label": "自动数据处理设备(电脑)", "price_kind": "mix",
        "variants": ("Automatic data processing machines",
                     "Automatic data processing machines and units"),
        "qty_div": 1e4, "qty_unit": "万台", "price_mult": 1.0, "price_unit": "$/台",
    },
    {
        "key": "exp_phone", "group": "算力与电子", "label": "手机", "price_kind": "mix",
        "variants": ("Mobile phones",
                     "Wireless telephone handsets(incl. installed in the vehicle)"),
        "qty_div": 1e4, "qty_unit": "万台", "price_mult": 1.0, "price_unit": "$/台",
    },
    {
        "key": "exp_display", "group": "算力与电子", "label": "平板显示模组", "price_kind": "mix",
        "variants": ("Flat panel display",),
        "qty_div": 1e8, "qty_unit": "亿个", "price_mult": 1.0, "price_unit": "$/个",
    },
    # 新能源、汽车与电网出海
    {
        "key": "exp_auto", "group": "新能源·汽车·电网", "label": "汽车(含底盘)", "price_kind": "mix",
        "variants": ("Motor vehicles(including chassis fitted with engines)", "Motor vehicles"),
        "qty_div": 1e4, "qty_unit": "万辆", "price_mult": 1e-4, "price_unit": "万$/辆",
        "chart_slug": "exp_auto_vp", "chart_primary": True,
    },
    {
        "key": "exp_ev", "group": "新能源·汽车·电网", "label": "└ 载人电动车辆", "price_kind": "mix",
        "variants": ("Electric vehicles for transport of persons",
                     "Electric vehicles for transport of persons*"),
        "qty_div": 1e4, "qty_unit": "万辆", "price_mult": 1e-4, "price_unit": "万$/辆",
    },
    {
        "key": "exp_lithium", "group": "新能源·汽车·电网", "label": "锂离子蓄电池", "price_kind": "mix",
        "variants": ("Lithium-ion batteries",),
        "qty_div": 1e8, "qty_unit": "亿个", "price_mult": 1.0, "price_unit": "$/个",
        "chart_slug": "exp_lithium_vp", "chart_primary": False,
    },
    {
        "key": "exp_solar", "group": "新能源·汽车·电网", "label": "太阳能电池", "price_kind": "mix",
        "variants": ("Solar cells",),
        "qty_div": 1e8, "qty_unit": "亿个", "price_mult": 1.0, "price_unit": "$/个",
        "chart_slug": "exp_solar_vp", "chart_primary": False,
    },
    {
        "key": "exp_cables", "group": "新能源·汽车·电网", "label": "电线及电缆(电网)", "price_kind": "pure",
        "variants": ("Insulated wires and cables",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    {
        "key": "exp_transformers", "group": "新能源·汽车·电网", "label": "变压器(电网)", "price_kind": "mix",
        "variants": ("Transformers",),
        "qty_div": 1e8, "qty_unit": "亿个", "price_mult": 1.0, "price_unit": "$/个",
    },
    # 重工、材料与周期出海
    {
        "key": "exp_ships", "group": "重工与周期", "label": "船舶", "price_kind": "mix",
        "variants": ("Ships", "Ship"),
        "qty_div": 1.0, "qty_unit": "艘", "price_mult": 1e-4, "price_unit": "万$/艘",
        "chart_slug": "exp_ships_vp", "chart_primary": False,
    },
    {
        "key": "exp_steel", "group": "重工与周期", "label": "钢材", "price_kind": "pure",
        "variants": ("Products, of steel or iron",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
        "chart_slug": "exp_steel_vp", "chart_primary": True,
    },
    {
        "key": "exp_alum", "group": "重工与周期", "label": "未锻轧铝及铝材", "price_kind": "pure",
        "variants": ("Unwrought aluminium and aluminium products",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    {
        "key": "exp_oil_prod", "group": "重工与周期", "label": "成品油", "price_kind": "pure",
        "variants": ("Refined petroleum products",),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    {
        "key": "exp_fert", "group": "重工与周期", "label": "肥料", "price_kind": "pure",
        "variants": ("Fertilizers", "Fertilizer"),
        "qty_div": 1e4, "qty_unit": "万吨", "price_mult": 1.0, "price_unit": "$/吨",
    },
    {
        "key": "exp_rare_earth", "group": "重工与周期", "label": "稀土及其制品", "price_kind": "pure",
        "variants": ("Rare-earth ore, metals, compounds and articles thereof",),
        "qty_div": 1.0, "qty_unit": "吨", "price_mult": 1e-4, "price_unit": "万$/吨",
    },
    {
        "key": "exp_appliance", "group": "重工与周期", "label": "家用电器", "price_kind": "mix",
        "variants": ("Electric appliances of household type", "Household appliances"),
        "qty_div": 1e4, "qty_unit": "万台", "price_mult": 1.0, "price_unit": "$/台",
    },
)

# 出口「算力链」口径：量价表「占出口同比增量」列下方的汇总行只合计这三项
# （手机/平板显示模组虽同在「算力与电子」组，但属消费电子，不计入）
COMPUTE_CHAIN_KEYS = ("exp_ic", "exp_adp_parts", "exp_adp")
COMPUTE_CHAIN_CAPTION = "算力链（集成电路 + 电脑/服务器零件 + 电脑）"

# ---- 无数量列（纯金额）重磅大类清单（补齐量价表覆盖不到的消费/化工/大类/贵金属）----
VALUE_ONLY_ANCHORS = (
    ("exp", "comm", "Mechanical and electrical products*", "机电产品(总类)"),
    ("exp", "comm", "Hi-tech products*", "高新技术产品(总类)"),
    ("exp", "comm", "Textile yarn, fabrics and articles thereof", "纺织纱线织物及制品"),
    ("exp", "comm", "Garments and clothing accessories", "服装及衣着附件"),
    ("exp", "comm", "Plastic articles", "塑料制品"),
    ("exp", "comm", "Parts and accessories of vehicle", "汽车零配件"),
    ("exp", "comm", "Basic organic chemicals", "基础有机化学品"),
    ("exp", "comm", "Furniture and parts thereof", "家具及其零件"),
    ("imp", "comm", "Mechanical and electrical products*", "机电产品(进口总类)"),
    ("imp", "comm", "Hi-tech products*", "高新技术产品(进口总类)"),
    ("imp", "comm", "Agriculture products*", "农产品(进口总类)"),
    ("imp", "comm", "Basic organic chemicals", "基础有机化学品(进口)"),
    ("imp", "hs2", "71", "HS71 珠宝贵金属(含黄金)"),
)

# ---- 可选只读加载 src-china/viz/zh_commodities.js 与 zh_core.js 补齐长尾中译（纯正则，绝不执行代码）----
_JS_KV_RE = re.compile(
    r"""(?:'((?:[^'\\]|\\.)+)'|"((?:[^"\\]|\\.)+)"|\b([A-Za-z][A-Za-z0-9_]*)\b)\s*:\s*'((?:[^'\\]|\\.)+)'"""
)


@lru_cache(maxsize=1)
def _viz_dicts() -> tuple[dict[str, str], dict[str, str]]:
    """安全静态扫描 viz/zh_commodities.js & zh_core.js 补充长尾品名/伙伴中译。"""
    comm = dict(COMMODITY_CN_BUILTIN)
    part = dict(PARTNER_CN)
    viz_dir = Path(__file__).resolve().parents[3] / "src-china" / "viz"
    c_path = viz_dir / "zh_commodities.js"
    if c_path.is_file():
        try:
            text = c_path.read_text(encoding="utf-8")
            for m in _JS_KV_RE.finditer(text):
                k = (m.group(1) or m.group(2) or m.group(3) or "").replace("\\'", "'").replace('\\"', '"')
                v = m.group(4).replace("\\'", "'")
                if k and k not in comm:
                    comm[k] = v
        except OSError:
            pass
    p_path = viz_dir / "zh_core.js"
    if p_path.is_file():
        try:
            text = p_path.read_text(encoding="utf-8")
            i0 = text.find("const ZH_PARTNER")
            i1 = text.find("const ZH_HS")
            if i0 >= 0 and i1 > i0:
                for m in _JS_KV_RE.finditer(text[i0:i1]):
                    k = (m.group(1) or m.group(2) or m.group(3) or "").replace("\\'", "'").replace('\\"', '"')
                    v = m.group(4).replace("\\'", "'")
                    if k and k not in part:
                        part[k] = v
        except OSError:
            pass
    return comm, part


def partner_cn(name: str) -> str:
    if not name:
        return "—"
    return _viz_dicts()[1].get(name, name)


def hs2_cn(code: str, fallback: str = "") -> str:
    if not code:
        return "—"
    if code in HS2_CN:
        return HS2_CN[code]
    return f"{code} {fallback[:14]}" if fallback else code


def regime_cn(name: str) -> str:
    return REGIME_CN.get(name, name or "—")


def province_cn(name: str) -> str:
    return PROVINCE_CN.get(name, name or "—")


def commodity_cn(name: str) -> str:
    if not name:
        return "—"
    return _viz_dicts()[0].get(name, name)
