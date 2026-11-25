"""配置:.env → 环境变量 → 默认值。

容器内路径由 compose.yaml 注入(TPA_TP_ROOT=/srv/trade-pulse,
TPA_SCRATCH=/work/scratch);宿主机直跑时自动回退到仓内 patient/ 子树
(被诊目标自含本仓,2026-11-16 继任落地)——两边行为一致,这是沙箱内外
可互换的前提。
"""
import os
from pathlib import Path

from dotenv import load_dotenv

from .registry import NEED_PROXY  # noqa: F401  单一事实源在 registry.py,保持导出兼容

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _clean_env(key: str, default: str = "") -> str:
    """读取环境变量并剥离行内注释与首尾空白(防 .env 手工编辑带 # 注释导致解析崩溃)。"""
    raw = os.environ.get(key)
    if raw is None:
        return default
    return raw.split("#", 1)[0].strip()


def _env_num(key: str, default, cast):
    """数值型环境变量:空串/非法值回退默认(cast=int|float)。"""
    val = _clean_env(key)
    try:
        return cast(val) if val else default
    except ValueError:
        return default


def _env_int(key: str, default: int) -> int:
    return _env_num(key, default, int)


def _env_float(key: str, default: float) -> float:
    return _env_num(key, default, float)


def _resolve_tp_root() -> Path:
    p = Path(_clean_env("TPA_TP_ROOT", "/srv/trade-pulse"))
    if p.exists():
        return p
    internal = PROJECT_ROOT / "patient"            # 被诊目标自含本仓(继任落地)
    if (internal / "tp" / "__init__.py").exists():
        return internal
    return p   # 不存在也原样返回,让工具层报可读的错误


TP_ROOT = _resolve_tp_root()
SCRATCH = Path(_clean_env("TPA_SCRATCH", str(PROJECT_ROOT / "scratch")))
REPORTS = SCRATCH / "reports"
_DEFAULT_REPORTS = REPORTS   # 导入期快照:reports_dir() 据此判断 REPORTS 是否被显式改写

API_KEY = _clean_env("DEEPSEEK_API_KEY", "")
BASE_URL = _clean_env("TPA_BASE_URL", "https://api.deepseek.com")
MODEL = _clean_env("TPA_MODEL", "deepseek-chat")
# 可选 HTTP 代理(空串 = 直连形态,适用于 Actions/Codespace 及海外网络;有代理时填可达 URL)
PROXY = _clean_env("TPA_PROXY", "")
MAX_STEPS = _env_int("TPA_MAX_STEPS", 6)

# token 成本换算(可选,单位:货币/百万 token;不填则只报 token 数不算钱)
PRICE_IN_MTOK = _env_float("TPA_PRICE_IN_MTOK", 0.0)
PRICE_OUT_MTOK = _env_float("TPA_PRICE_OUT_MTOK", 0.0)

# 出站探针白名单之外的额外主机(逗号分隔;E 级找镜像时放行候选源)
PROBE_EXTRA_HOSTS = [
    h.strip() for h in _clean_env("TPA_PROBE_EXTRA_HOSTS", "").split(",") if h.strip()
]

# —— Code Agent(改码执行人)——
CODE_AGENT = _clean_env("TPA_CODE_AGENT", "journal").lower()  # journal|api|off
CODE_API_KEY = _clean_env("TPA_CODE_API_KEY", "")
CODE_BASE_URL = _clean_env("TPA_CODE_BASE_URL", "")
CODE_MODEL = _clean_env("TPA_CODE_MODEL", "")


def auto_repair_enabled() -> bool:
    """诊断后遇到强 bug 是否直接触发自动修复(默认关闭;daily.yml 配齐 key 时置 1 开启)。"""
    return _clean_env("TPA_AUTO_REPAIR", "0").lower() in ("1", "true", "on", "yes")


def casebook_md() -> Path:
    """人类可读的历史病历本 Markdown(随 SCRATCH 动态解析,便于单测隔离)。"""
    return SCRATCH / "casebook.md"


def ready_patch_manifest() -> Path:
    """闸① verify + 闸②对拍通过后落盘的待应用补丁清单(供 CI 闸③闸④消费)。"""
    return SCRATCH / "patches" / "READY-AUTO-APPLY.json"


def reports_dir() -> Path:
    """动态解析报告目录:单测 monkeypatch SCRATCH 时无需同步 patch REPORTS 亦不串目录;
    REPORTS 被显式改写时以其为准。"""
    return SCRATCH / "reports" if REPORTS == _DEFAULT_REPORTS else REPORTS


def llm_traces_dir() -> Path:
    """AI 调用完整输入输出 Markdown 记录目录(随 SCRATCH 动态解析,便于单测隔离)。"""
    return SCRATCH / "llm-traces"


def llm_trace_enabled() -> bool:
    """是否将每次真实 API 调用的完整输入输出落盘 Markdown(默认开启;TPA_LLM_TRACE=0/off 关闭)。"""
    return _clean_env("TPA_LLM_TRACE", "1").lower() not in ("0", "false", "off", "no")


def llm_trace_tag(default: str = "local") -> str:
    """当前运行的 trace 分类标签(daily/repair/local),决定文件名 llm-<tag>-YYYYMMDD.md。"""
    raw = _clean_env("TPA_LLM_TRACE_TAG", "") or default
    clean = "".join(c for c in raw.lower() if c.isalnum() or c in "-_")
    return clean or "local"


# —— 被诊目标路径(函数而非常量:单测 monkeypatch TP_ROOT 时随之生效)——
def live_db() -> Path:
    """生产库(容器内只读挂载)。"""
    return TP_ROOT / "data" / "trade_pulse.db"


def daily_log() -> Path:
    """采集日志(不轮转)。"""
    return TP_ROOT / "data" / "logs" / "daily.log"


def collectors_md() -> Path:
    """采集器速查表 + 停采档案。"""
    return TP_ROOT / "skills" / "tp-collect" / "collectors.md"


def sandboxed() -> bool:
    """是否运行在 Docker 沙箱内(compose 注入 TPA_SANDBOX=1)。

    code agent 强制沙箱内运行(用户裁决 2026-11-08):改码能力只在容器里
    存在,宿主机路径下直接拒绝。"""
    return _clean_env("TPA_SANDBOX", "") == "1"


def mode() -> str:
    """deepseek(真实模型) | mock(规则剧本,开发/评测基线)。"""
    return "deepseek" if API_KEY else "mock"


def mtime_of(path: Path) -> float:
    """安全取文件 mtime(并行清理时文件可能已被另一 worker 删除,回退 0.0)。"""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def ensure_dirs() -> None:
    for p in (SCRATCH, reports_dir()):
        p.mkdir(parents=True, exist_ok=True)
