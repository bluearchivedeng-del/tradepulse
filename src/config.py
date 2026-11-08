"""配置:.env → 环境变量 → 默认值。

容器内路径由 compose.yaml 注入(TPD_TP_ROOT=/srv/trade-pulse,
TPD_SCRATCH=/work/scratch);宿主机直跑时自动回退到 ../trade-pulse 与
项目内 scratch/ 目录——两边行为一致,这是沙箱内外可互换的前提。
"""
import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _resolve_tp_root() -> Path:
    p = Path(os.environ.get("TPD_TP_ROOT", "/srv/trade-pulse"))
    if p.exists():
        return p
    local = PROJECT_ROOT.parent / "trade-pulse"   # 宿主机直跑回退
    if local.exists():
        return local
    return p   # 不存在也原样返回,让工具层报可读的错误


TP_ROOT = _resolve_tp_root()
SCRATCH = Path(os.environ.get("TPD_SCRATCH", str(PROJECT_ROOT / "scratch")))
REPORTS = SCRATCH / "reports"

API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
BASE_URL = os.environ.get("TPD_BASE_URL", "https://api.deepseek.com")
MODEL = os.environ.get("TPD_MODEL", "deepseek-chat")
PROXY = os.environ.get("TPD_PROXY", "http://host.docker.internal:7897")
NEED_PROXY = {"newswatch", "market"}   # 判例:Google News 与 Yahoo 腿必须代理
MAX_STEPS = int(os.environ.get("TPD_MAX_STEPS", "6"))

# token 成本换算(可选,单位:货币/百万 token;不填则只报 token 数不算钱)
PRICE_IN_MTOK = float(os.environ.get("TPD_PRICE_IN_MTOK", "0") or 0)
PRICE_OUT_MTOK = float(os.environ.get("TPD_PRICE_OUT_MTOK", "0") or 0)

# 出站探针白名单之外的额外主机(逗号分隔;E 级找镜像时放行候选源)
PROBE_EXTRA_HOSTS = [h.strip() for h in
                     os.environ.get("TPD_PROBE_EXTRA_HOSTS", "").split(",") if h.strip()]


def mode() -> str:
    """deepseek(真实模型) | mock(规则剧本,开发/评测基线)。"""
    return "deepseek" if API_KEY else "mock"


def ensure_dirs() -> None:
    for p in (SCRATCH, REPORTS):
        p.mkdir(parents=True, exist_ok=True)
