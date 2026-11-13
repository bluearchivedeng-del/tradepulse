"""MockLLM:规则剧本模型(确定性,判例驱动)。

三个用途:
  1. 开发期无 key 跑通全图(用户裁决:key 以后给,开发阶段用你就可以);
  2. 评测基线——"剧本 agent"的判定是真模型必须追平的下限;
  3. 回归锚点——图结构改动后,Mock 全绿说明编排没坏,再测真模型。

规则即 tp-collect 修复阶梯 + 附录 C 判例的代码化,每条 rationale 注明出处。
"""


class MockLLM:
    name = "mock"

    def __init__(self):
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0,
                      "total_tokens": 0, "calls": 0}   # 规则决策不耗 token,只计调用数

    def decide(self, node: str, payload: dict) -> dict:
        self.usage["calls"] += 1
        if node == "classify":
            return self._classify(payload)
        if node == "propose":
            return self._propose(payload)
        raise ValueError(f"未知决策点: {node}")

    # —— 分级:复现结果 + 错误形态 → 修复阶梯假设 ——
    # 规则序 = 判例特异度从高到低(模块专属判例先于通用 4xx 形态)
    def _classify(self, p: dict) -> dict:
        mod = p.get("module", "")
        blob = (p.get("error", "") + "\n" + p.get("reproduce_tail", "")).lower()

        if p.get("kind") == "data_quality":
            return {"hypothesis": "unknown",
                    "rationale": "数据质量事件(缺口/覆盖异常)与错误形态阶梯正交——"
                                 "采集器此刻能跑通不等于数据完整,不能以复现成功关闭;"
                                 "按 docstring 内洞判例走人工回补评估"}
        if p.get("reproduce_ok"):
            return {"hypothesis": "T_transient",
                    "rationale": "单跑即成功:夜间批量失败但现已恢复 → 瞬时故障"
                                 "(判例:USDA/FGIS 端点对云机房时通时断,失败先重跑再判死,附录 C)"}
        if "403" in blob or "x-security" in blob or "access denied" in blob:
            if mod == "market":
                return {"hypothesis": "B_config",
                        "rationale": "market(Yahoo FRO)专属判例:直连 403=区域同意墙,"
                                     "代理下仅偶发 429 且重试即过——403 复现说明代理腿"
                                     "未生效(环境/配置级,非站点死亡,附录 C)"}
            if mod == "exportsales":
                return {"hypothesis": "A_endpoint",
                        "rationale": "FAS Akamai 判例:官网裸 curl 403,但完整浏览器头"
                                     "三件套(UA+Accept+Accept-Language,无 cookie 无挑战)"
                                     "即 200=合法 B 类请求——403 属请求形态级,非站点边界"}
            return {"hypothesis": "E_dead",
                    "rationale": "403/访问拒绝 = 站点边界信号(判例:乌债法兰克福 API "
                                 "X-Security 签名头,止步不绕墙,附录 C/D)"}
        if "429" in blob:
            return {"hypothesis": "A_endpoint",
                    "rationale": "持续限流(复现仍 429)——请求频率/配额形态:"
                                 "核对退避参数与配额(判例:ESR 429 递增退避+断点续跑,"
                                 "DEMO_KEY 标称 30 次/时;Yahoo FRO 429 重试即过属偶发形态)"}
        if "404" in blob or "301" in blob or "400" in blob:
            return {"hypothesis": "A_endpoint",
                    "rationale": "4xx = 端点/请求参数级(判例:portwatch 深分页 offset>1万 "
                                 "必 400,单块≤3千行;或端点迁移,附录 C)"}
        if "timeout" in blob or "timed out" in blob or "urlerror" in blob:
            if mod == "context":
                return {"hypothesis": "T_transient",
                        "rationale": "FGIS(装载名 context)超时属云机房抖动形态,"
                                     "重跑优先(判例:失败先重跑再判死,附录 C)"}
            return {"hypothesis": "unknown",
                    "rationale": "超时但复现仍失败,需探针取证后再分级"}
        if "0 行" in blob or "rows=0" in blob or "parse" in blob or "expected" in blob:
            return {"hypothesis": "C_parser",
                    "rationale": "疑似 200 但解析落空/错乱(判例:乌债 kerning 散空格、"
                                 "表头星号/列位漂移,详见该模块 docstring)"}
        return {"hypothesis": "unknown",
                "rationale": "错误形态不匹配已知判例,进入取证循环"}

    # —— 方案:分级 → 修复建议(v1 一律只出方案不执行,代码级修复需人审)——
    def _propose(self, p: dict) -> dict:
        hyp = p.get("hypothesis", "unknown")
        mod = p.get("module", "")
        if hyp == "T_transient":
            return {"proposal": "瞬时故障:单跑已恢复,无需改码。维持现状(daily.sh 次日 "
                                "12 天重叠窗自愈可兜底);若 7 日内复发≥3 次再升级排查。",
                    "verdict": "diagnosed"}
        if hyp == "A_endpoint":
            if mod == "exportsales" and "403" in p.get("error", "").lower():
                return {"proposal": "按 FAS Akamai 判例处置:补全浏览器头三件套"
                                    "(UA+Accept+Accept-Language,无 cookie 无挑战)后重试"
                                    "——这是官方认可的合法 B 类请求形态;若头三件套仍 403 "
                                    "再按站点边界升级评估。改码需人审,改后单跑验证。",
                        "verdict": "needs_human"}
            return {"proposal": f"端点/请求参数级:按判例处置——{mod} 先以探针结果区分"
                                "「端点迁移」(改 collector.py 顶部 API_BASE 常量,需人审 diff)"
                                "与「请求形态越界」(对照 docstring 回退链改参数,如 portwatch "
                                "深分页 400 → 单块 ≤3 千行/单港单查,附录 C)。",
                    "verdict": "needs_human"}
        if hyp == "B_config":
            return {"proposal": f"配置/环境级:{mod} 按判例核对环境与 config——"
                                "需代理的腿(newswatch/market FRO/ukrbonds MI)依赖 "
                                "https_proxy(daily.sh ②②b②c 补跑段负责);"
                                "确认代理进程在位、run_one --proxy 等价环境变量已套;"
                                "config.json 只用编辑器改(禁 checkout/reset 判例)。需人审。",
                    "verdict": "needs_human"}
        if hyp == "C_parser":
            return {"proposal": f"解析级:dump 原始响应到 /tmp 对照真实结构,再按 {mod} "
                                "docstring 内判例(kerning 散空格/表头星号/列位漂移)修正则;"
                                "改码需人审,改后必须单跑验证+accept.sh 基线 diff。",
                    "verdict": "needs_human"}
        if hyp == "D_spa":
            return {"proposal": "SPA/JS 渲染端点:按 browser-to-curl 技能流程攻坚"
                                "(渲染→抓 XHR→curl 复放分级);判为会话绑定/反爬墙即放弃该端点,"
                                "走镜像或声明盲区。需人审。",
                    "verdict": "needs_human"}
        if hyp == "E_dead":
            return {"proposal": "站点边界(403/签名头):与法兰克福签名墙止步判例同款,"
                                "按判例找官方镜像(AGMARKNET 403 → FAO GIEWS 先例)"
                                "或按附录 D 声明盲区,不硬扛。",
                    "verdict": "blind_spot"}
        return {"proposal": "证据不足,转人工。附全部证据链,建议从单跑复现的完整异常栈"
                            "开始;若涉及数据缺口(新鲜度正常但区间有洞),参考手动 since "
                            "回补先例(2026-11-03 实案:189 港缺一周,手动补齐 2702 行)。",
                "verdict": "needs_human"}
