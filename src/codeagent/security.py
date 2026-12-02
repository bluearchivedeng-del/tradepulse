"""Code Agent 补丁静态安全闸（AST 审计 + JSON 校验 + 新增出站域名白名单）。

在沙箱执行 LLM 修改后的采集器（闸①）之前运行，防御外部数据源经 Prompt Injection
诱使模型注入窃取环境变量、执行系统命令或外发数据至未知域名的恶意代码。
"""
import ast
from collections import Counter
import json
import re
from urllib.parse import urlparse

from .. import config, registry

# 采集器允许新增导入的安全标准库根模块（纯标准库，无系统命令/进程/任意套接字能力）
_SAFE_STDLIB_IMPORTS: frozenset[str] = frozenset({
    "re", "json", "math", "time", "datetime", "html", "csv", "io", "hashlib",
    "urllib", "collections", "itertools", "functools", "decimal", "statistics",
    "email", "xml", "string", "typing", "calendar",
})

# 禁止在补丁中新增的高危模块导入
_FORBIDDEN_IMPORTS: frozenset[str] = frozenset({
    "os", "sys", "subprocess", "socket", "shutil", "ctypes", "importlib",
    "pickle", "marshal", "pty", "fcntl", "resource", "signal", "webbrowser",
    "http", "ftplib", "smtplib", "telnetlib", "xmlrpc", "multiprocessing",
    "concurrent", "asyncio", "base64", "codecs", "builtins", "pathlib",
    "tempfile", "glob", "requests", "httpx", "playwright", "selenium",
    "urllib3", "aiohttp",
})

# 禁止在补丁中新增调用的危险内建/函数名
_FORBIDDEN_CALLS: frozenset[str] = frozenset({
    "eval", "exec", "compile", "__import__", "getattr", "setattr", "delattr",
    "globals", "locals", "vars", "open", "breakpoint", "input",
})

# 禁止在补丁中新增访问的危险属性名（防 os.environ / subprocess.Popen / 反射逃逸）
_FORBIDDEN_ATTRS: frozenset[str] = frozenset({
    "environ", "getenv", "putenv", "system", "popen", "fork", "spawnl",
    "spawnv", "execl", "execv", "execve", "remove", "unlink", "rmdir",
    "rmtree", "Popen", "check_output", "check_call",
    "__subclasses__", "__builtins__", "__globals__", "__code__", "__import__",
})

# 现役采集器合法使用的额外官方主机（除 registry.HOSTS 主端点外的次级合法主机）
_EXTRA_COLLECTOR_HOSTS: frozenset[str] = frozenset({
    "www.fas.usda.gov",
    "apps.fas.usda.gov",
    "api.fas.usda.gov",
    "clients5.google.com",
    "api.mymemory.translated.net",
    # 东亚外贸快源(taiwan/taiwanitem 月表静态域;koreaten wayback 回填段)
    "service.mof.gov.tw",
    "web.archive.org",
})

_URL_RE = re.compile(r"https?://[^\s\"'<>`]+")


def _extract_imports(tree: ast.AST) -> set[str]:
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.level == 0:
                mods.add(node.module.split(".", 1)[0])
    return mods


def _count_calls_and_attrs(tree: ast.AST) -> tuple[Counter[str], Counter[str]]:
    calls: Counter[str] = Counter()
    attrs: Counter[str] = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                calls[node.func.id] += 1
            elif isinstance(node.func, ast.Attribute):
                calls[node.func.attr] += 1
        if isinstance(node, ast.Attribute):
            attrs[node.attr] += 1
        elif isinstance(node, ast.Name) and node.id in _FORBIDDEN_ATTRS:
            attrs[node.id] += 1
    return calls, attrs


def _extract_urls(tree: ast.AST) -> set[str]:
    urls: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for m in _URL_RE.finditer(node.value):
                urls.add(m.group(0))
    return urls


def _allowed_hosts() -> set[str]:
    return set(registry.HOSTS.values()) | set(config.PROBE_EXTRA_HOSTS) | set(_EXTRA_COLLECTOR_HOSTS)


def audit_patch(target: str, orig_text: str, patched_text: str) -> tuple[bool, list[str]]:
    """审计补丁后的目标文件内容。返回 (是否通过, 违规原因列表)。"""
    reasons: list[str] = []

    if target.endswith(".json"):
        try:
            json.loads(patched_text)
        except json.JSONDecodeError as e:
            return False, [f"JSON 语法无效: {e}"]
        orig_urls = set(_URL_RE.findall(orig_text))
        new_urls = set(_URL_RE.findall(patched_text)) - orig_urls
        allowed = _allowed_hosts()
        for u in sorted(new_urls):
            host = (urlparse(u).hostname or "").lower()
            if host and host not in allowed:
                reasons.append(f"新增未在白名单内的 URL 主机: {host}")
        return not reasons, reasons

    if not target.endswith(".py"):
        return True, []

    try:
        orig_tree = ast.parse(orig_text)
    except SyntaxError:
        orig_tree = ast.parse("")
    try:
        patched_tree = ast.parse(patched_text)
    except SyntaxError as e:
        return False, [f"Python 语法错误: {e}"]

    orig_imports = _extract_imports(orig_tree)
    new_imports = _extract_imports(patched_tree) - orig_imports
    for mod in sorted(new_imports):
        if mod in _FORBIDDEN_IMPORTS or mod not in _SAFE_STDLIB_IMPORTS:
            reasons.append(f"禁止新增高危或非白名单模块导入: {mod}")

    orig_calls, orig_attrs = _count_calls_and_attrs(orig_tree)
    new_calls, new_attrs = _count_calls_and_attrs(patched_tree)
    for name in sorted(_FORBIDDEN_CALLS):
        if new_calls[name] > orig_calls[name]:
            reasons.append(f"禁止新增高危调用: {name}()")
    for attr in sorted(_FORBIDDEN_ATTRS):
        if new_attrs[attr] > orig_attrs[attr]:
            reasons.append(f"禁止新增高危属性/符号访问: {attr}")

    orig_urls = _extract_urls(orig_tree)
    new_urls = _extract_urls(patched_tree) - orig_urls
    allowed = _allowed_hosts()
    for u in sorted(new_urls):
        host = (urlparse(u).hostname or "").lower()
        if host and host not in allowed:
            reasons.append(f"禁止新增非白名单出站 URL 主机: {host}")

    return not reasons, reasons
