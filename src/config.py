"""配置:.env → 环境变量 → 默认值。

容器内路径由 compose.yaml 注入(TPA_TP_ROOT=/srv/trade-pulse,
TPA_SCRATCH=/work/scratch);宿主机直跑时自动回退到仓内 runtime/ 子树——
两边行为一致,这是沙箱内外可互换的前提。
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _raw_env(key: str, default: str = "") -> str:
    """读取环境变量原值并仅剥离首尾空白（用于 API Key / URL / 代理等可能含 # 的字段）。"""
    raw = os.environ.get(key)
    if raw is None:
        return default
    return raw.strip()


def _clean_env(key: str, default: str = "") -> str:
    """读取标量/开关类环境变量并剥离行内注释与首尾空白。"""
    raw = os.environ.get(key)
    if raw is None:
        return default
    return raw.split("#", 1)[0].strip()


def _resolve_tp_root() -> Path:
    p = Path(_clean_env("TPA_TP_ROOT", "/srv/trade-pulse"))
    if p.exists():
        return p
    internal = PROJECT_ROOT / "runtime"            # 宿主机直跑回退到仓内 runtime/
    if (internal / "tp" / "__init__.py").exists():
        return internal
    return p   # 不存在也原样返回,让工具层报可读的错误


TP_ROOT = _resolve_tp_root()
SCRATCH = Path(_clean_env("TPA_SCRATCH", str(PROJECT_ROOT / "scratch")))

API_KEY = _raw_env("DEEPSEEK_API_KEY", "")
BASE_URL = _raw_env("TPA_BASE_URL", "https://api.deepseek.com")
MODEL = _raw_env("TPA_MODEL", "deepseek-chat")
# 编排规划器(select_skills)可选独立快模型与低推理深度，留空则沿用主模型
FAST_MODEL = _raw_env("TPA_FAST_MODEL", "")
FAST_REASONING_EFFORT = _clean_env("TPA_FAST_REASONING_EFFORT", "low").lower()
# 可选 HTTP 代理(空串 = 直连形态,适用于 Actions/Codespace 及海外网络;有代理时填可达 URL)
PROXY = _raw_env("TPA_PROXY", "")


_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"([?&]api_key=)[^&\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Authorization\s*:\s*Basic\s+)[^\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(\bBearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"(X-Api-Key\s*:\s*)[^\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Ocp-Apim-Subscription-Key\s*:\s*)[^\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(https?://)([^/\s:@]+):([^/\s:@]+)@"), r"\1[REDACTED]@"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\b[0-9a-f]{32}\.[A-Za-z0-9]{10,}\b"), "[REDACTED]"),
)


def redact_url(url: str) -> str:
    """脱敏 URL 中的账密与 api_key 参数，用于日志与终端显示。"""
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        netloc = f"[REDACTED]@{host}" if (parts.username or parts.password) else parts.netloc
        cleaned = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
        return redact_secrets(cleaned)
    except Exception:  # noqa: BLE001
        return redact_secrets(url)


def redact_secrets(text: str, extra: tuple[str, ...] = ()) -> str:
    """对日志、报告与 LLM 留档做纵深脱敏：擦除当前运行期密钥值及常见密钥模式。"""
    if not text:
        return text
    out = text
    candidates = [
        API_KEY,
        os.environ.get("DEEPSEEK_API_KEY", "").strip(),
        os.environ.get("FAS_API_KEY", "").strip(),
        os.environ.get("EIA_API_KEY", "").strip(),
        os.environ.get("COMTRADE_KEY", "").strip(),
        os.environ.get("KOREA_AI_API_KEY", "").strip(),
        os.environ.get("GH_TOKEN", "").strip(),
        os.environ.get("GITHUB_TOKEN", "").strip(),
        os.environ.get("TPA_RUNNER_TOKEN", "").strip(),
        os.environ.get("TPA_SANDBOX_TOKEN", "").strip(),
        os.environ.get("LANGFUSE_SECRET_KEY", "").strip(),
        os.environ.get("DEEPINFRA_API_KEY", "").strip(),
        os.environ.get("TPA_EMBEDDING_API_KEY", "").strip(),
        os.environ.get("TPA_RERANK_API_KEY", "").strip(),
        os.environ.get("TPA_QDRANT_API_KEY", "").strip(),
        *extra,
    ]
    for secret in candidates:
        if secret and len(secret) >= 6 and secret != "DEMO_KEY" and secret in out:
            out = out.replace(secret, "[REDACTED]")
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def reports_dir() -> Path:
    """动态解析报告目录:随 SCRATCH 动态解析,便于单测隔离。"""
    return SCRATCH / "reports"


def evals_dir() -> Path:
    """离线量化评测报告目录(随 SCRATCH 动态解析,便于单测隔离)。"""
    return SCRATCH / "evals"


def run_usage_file() -> Path:
    """当次编排运行全进程 Token 汇总快照（供 verifier 只读渲染至控制台 §〇）。"""
    return reports_dir() / "run-usage.json"


def failures_file() -> Path:
    """近期未恢复失败记忆文件路径(随 SCRATCH 动态解析,便于单测隔离)。"""
    return SCRATCH / "recent_failures.json"


def llm_traces_dir() -> Path:
    """AI 调用完整输入输出 Markdown 记录目录(随 SCRATCH 动态解析,便于单测隔离)。"""
    return SCRATCH / "llm-traces"


def llm_trace_enabled() -> bool:
    """是否将每次真实 API 调用的完整输入输出落盘 Markdown(默认开启;TPA_LLM_TRACE=0/off 关闭)。"""
    return _clean_env("TPA_LLM_TRACE", "1").lower() not in ("0", "false", "off", "no")


def llm_trace_tag(default: str = "local") -> str:
    """当前运行的 trace 分类标签(如 daily/orchestrate/local),决定文件名 llm-<tag>-YYYYMMDD.md。"""
    raw = _clean_env("TPA_LLM_TRACE_TAG", "") or default
    clean = "".join(c for c in raw.lower() if c.isalnum() or c in "-_")
    return clean or "local"


def default_trace_tag(tag: str) -> None:
    """未显式设 TPA_LLM_TRACE_TAG 时按子命令设置默认留档标签。"""
    if not _clean_env("TPA_LLM_TRACE_TAG"):
        os.environ["TPA_LLM_TRACE_TAG"] = tag


# —— 运行时观测面路径(函数而非常量:单测 monkeypatch TP_ROOT 时随之生效)——
def live_db() -> Path:
    """生产库(容器内只读挂载)。"""
    return TP_ROOT / "data" / "trade_pulse.db"


def collectors_md() -> Path:
    """采集器速查表 + 停采档案。"""
    return TP_ROOT / "skills" / "tp-collect" / "collectors.md"


def sandboxed() -> bool:
    """是否运行在 Docker 沙箱内(compose 注入 TPA_SANDBOX=1，供 cli check 识别)。"""
    return _clean_env("TPA_SANDBOX", "") == "1"


def code_sandbox_url() -> str:
    """独立科学计算沙箱容器（code-sandbox）内网 RPC 地址。"""
    return _raw_env("TPA_CODE_SANDBOX_URL", "").rstrip("/")


def code_sandbox_token() -> str:
    """独立科学计算沙箱容器（code-sandbox）内网 Bearer Token。"""
    return _raw_env("TPA_SANDBOX_TOKEN", "")


def langfuse_host() -> str:
    """可选 Langfuse 服务地址（留空即完全关闭可观测上报）。"""
    return _raw_env("LANGFUSE_HOST", "").rstrip("/")


def langfuse_public_key() -> str:
    """可选 Langfuse 项目 Public Key（pk-lf-*）。"""
    return _raw_env("LANGFUSE_PUBLIC_KEY", "")


def langfuse_secret_key() -> str:
    """可选 Langfuse 项目 Secret Key（sk-lf-*，严禁打印或落盘）。"""
    return _raw_env("LANGFUSE_SECRET_KEY", "")


def langfuse_enabled() -> bool:
    """仅当 LANGFUSE_HOST / PUBLIC_KEY / SECRET_KEY 三项皆非空时激活，默认关闭零开销。"""
    return bool(langfuse_host() and langfuse_public_key() and langfuse_secret_key())


def qdrant_url() -> str:
    """可选 Qdrant 向量数据库服务地址（留空则 Hybrid RAG 自动降级）。"""
    return _raw_env("TPA_QDRANT_URL", "").rstrip("/")


def qdrant_api_key() -> str:
    """可选 Qdrant API Key（本地回环默认无需配置，严禁打印或落盘）。"""
    return _raw_env("TPA_QDRANT_API_KEY", "")


def qdrant_collection() -> str:
    """Qdrant 主文本检索 Collection 名称（带版本后缀，支持换模型蓝绿切换）。"""
    return _clean_env("TPA_QDRANT_COLLECTION", "tradepulse_texts_v1") or "tradepulse_texts_v1"


def qdrant_quant_profile() -> str:
    """Qdrant 量化策略档位：fp32 | sq8 | bq（默认 sq8：Int8 标量量化 + 盘上原向量 Rescore）。"""
    val = _clean_env("TPA_QDRANT_QUANT_PROFILE", "sq8").lower()
    return val if val in ("fp32", "sq8", "bq") else "sq8"


def qdrant_prefer_grpc() -> bool:
    """是否优先通过 Qdrant gRPC 二进制协议（端口 6334）执行向量读写与检索（默认关闭，设 1/true 启用）。"""
    return _clean_env("TPA_QDRANT_PREFER_GRPC", "0").lower() in ("1", "true", "on", "yes")


def embedding_api_key() -> str:
    """Embedding 模型 API Key（优先 TPA_EMBEDDING_API_KEY，回退 DEEPINFRA_API_KEY）。"""
    return _raw_env("TPA_EMBEDDING_API_KEY", "") or _raw_env("DEEPINFRA_API_KEY", "")


def embedding_base_url() -> str:
    """Embedding OpenAI 兼容端点 Base URL。"""
    return _raw_env("TPA_EMBEDDING_BASE_URL", "https://api.deepinfra.com/v1/openai").rstrip("/")


def embedding_model() -> str:
    """Embedding 模型名称（默认 Qwen/Qwen3-Embedding-8B）。"""
    return _clean_env("TPA_EMBEDDING_MODEL", "Qwen/Qwen3-Embedding-8B") or "Qwen/Qwen3-Embedding-8B"


def embedding_dim() -> int:
    """Embedding MRL 目标输出维度（默认 1024，范围 64~4096）。"""
    raw = _clean_env("TPA_EMBEDDING_DIM", "1024")
    try:
        return max(64, min(4096, int(raw)))
    except ValueError:
        return 1024


def rerank_api_key() -> str:
    """Reranker 模型 API Key（优先 TPA_RERANK_API_KEY，回退 DEEPINFRA_API_KEY）。"""
    return _raw_env("TPA_RERANK_API_KEY", "") or _raw_env("DEEPINFRA_API_KEY", "")


def rerank_base_url() -> str:
    """Reranker 推理端点 URL。"""
    return _raw_env(
        "TPA_RERANK_BASE_URL",
        "https://api.deepinfra.com/v1/inference/Qwen/Qwen3-Reranker-8B",
    ).rstrip("/")


def rerank_model() -> str:
    """Reranker 模型名称（默认 Qwen/Qwen3-Reranker-8B）。"""
    return _clean_env("TPA_RERANK_MODEL", "Qwen/Qwen3-Reranker-8B") or "Qwen/Qwen3-Reranker-8B"


def rerank_provider() -> str:
    """Reranker 协议适配器：deepinfra | standard（兼容 /v1/rerank）。"""
    val = _clean_env("TPA_RERANK_PROVIDER", "deepinfra").lower()
    return val if val in ("deepinfra", "standard") else "deepinfra"


def mode() -> str:
    """deepseek(真实模型) | deterministic(无 API Key 确定性降级)。"""
    return "deepseek" if API_KEY else "deterministic"


def md_fence(text: str) -> str:
    """选用比正文最长连续反引号多 1 个的围栏，防源码/Markdown 破坏代码块。"""
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text or "")), default=0)
    return "`" * max(3, longest + 1)


def md_code_block(text: str, lang: str = "", *, redact: bool = False) -> str:
    """渲染动态防逃逸 Markdown 代码块（runlog / llm trace 共用）。"""
    safe = redact_secrets(text or "") if redact else (text or "")
    fence = md_fence(safe)
    body = safe if safe.endswith("\n") else safe + "\n"
    return f"{fence}{lang}\n{body}{fence}"


TW_REMARK_PLACEHOLDERS: tuple[str, ...] = (
    "", "-", "—", "無", "无", "不適用", "N/A", "n/a", "NA", "0",
)


def load_twse_segment_map(tp_root: Path | None = None) -> dict[str, Any]:
    """统一只读加载 runtime/skills/tp-console/company_segment_map.json（供 mcp / rag 共用）。"""
    roots: list[Path] = []
    for base in (tp_root, TP_ROOT):
        if base is not None and base not in roots:
            roots.append(base)
    for base in roots:
        path = base / "skills" / "tp-console" / "company_segment_map.json"
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                segs = data.get("segments", data) if isinstance(data, dict) else {}
                return segs if isinstance(segs, dict) else {}
            except (OSError, ValueError):
                return {}
    return {}


def load_twse_labels_module(tp_root: Path | None = None) -> Any:
    """统一只读加载 runtime/skills/tp-extract/twse_labels.py（供 menu / executor / mcp 共用）。"""
    cached = sys.modules.get("_tp_twse_labels") or sys.modules.get("twse_labels")
    if cached is not None:
        return cached
    roots: list[Path] = []
    for base in (tp_root, TP_ROOT):
        if base is not None and base not in roots:
            roots.append(base)
    for base in roots:
        path = base / "skills" / "tp-extract" / "twse_labels.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location("_tp_twse_labels", path)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                sys.modules["_tp_twse_labels"] = mod
                spec.loader.exec_module(mod)
                return mod
    return None


def load_twse_label_window(tp_root: Path | None = None, helper: Any = None) -> int:
    """统一读取 runtime/config.json 的 twse_label.window_months（安全边界夹紧，供 menu / mcp 共用）。"""
    mod = helper if helper is not None else load_twse_labels_module(tp_root)
    roots: list[Path] = []
    for base in (tp_root, TP_ROOT):
        if base is not None and base not in roots:
            roots.append(base)
    data: dict[str, Any] = {}
    for base in roots:
        cfg_path = base / "config.json"
        if cfg_path.is_file():
            try:
                parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    data = parsed
                break
            except (OSError, ValueError):
                break
    if mod is not None and hasattr(mod, "load_label_config"):
        return int(mod.load_label_config(data)["window_months"])
    return 6


def ensure_dirs() -> None:
    for p in (SCRATCH, reports_dir()):
        p.mkdir(parents=True, exist_ok=True)
