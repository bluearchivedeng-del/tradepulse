"""纯标准库 MCP (Model Context Protocol) JSON-RPC 2.0 stdio 服务端。

特性：
  - 零新增第三方依赖，直接暴露 AtomicToolkit 的固定 6 个只读原子工具；
  - 兼容 MCP 2024-11-05 / 2025-03-26 规范，自动识别 newline-delimited JSON 与 Content-Length 帧；
  - 严格只读：不接触模型密钥、不写生产库、stdout 仅输出协议消息。
"""
from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO

from .tools import AtomicToolkit

SERVER_NAME = "tradepulse-mcp"
SERVER_VERSION = "1.0.0"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

SERVER_INSTRUCTIONS = (
    "tradepulse 只读贸易流研究 MCP 服务：工具数量固定为 6 个。"
    "回答问题前请先调用 search_skills 定位研究方法论 Skill，再按需用 load_skill 读取其口径与 SQL 模板，"
    "最后组合 get_data_catalog / get_console_snapshot / query_db / search_texts 核实数据并标明数据截止日期。"
)


class MCPServer:
    """无状态 JSON-RPC 2.0 MCP 消息处理器（便于单元测试直接调用 handle_message）。"""

    def __init__(self, toolkit: AtomicToolkit | None = None) -> None:
        self.toolkit = toolkit or AtomicToolkit()

    def handle_message(self, msg: Any) -> dict[str, Any] | None:
        """处理单条 JSON-RPC 消息；若为通知消息则返回 None。"""
        if not isinstance(msg, dict):
            return self._error(None, -32600, "Invalid Request: expected JSON object")

        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        if not isinstance(method, str) or not method:
            return self._error(msg_id, -32600, "Invalid Request: missing method")

        # JSON-RPC 通知无 id（或以 notifications/ 开头），不返回响应
        if method.startswith("notifications/") or ("id" not in msg):
            return None

        if method == "initialize":
            req_ver = str(params.get("protocolVersion") or "")
            ver = req_ver if req_ver in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
            return self._ok(
                msg_id,
                {
                    "protocolVersion": ver,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": SERVER_INSTRUCTIONS,
                },
            )

        if method == "ping":
            return self._ok(msg_id, {})

        if method == "tools/list":
            return self._ok(msg_id, {"tools": self.toolkit.mcp_tool_schemas()})

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            arguments = params.get("arguments")
            if not tool_name:
                return self._error(msg_id, -32602, "Invalid params: missing tool name")
            if arguments is not None and not isinstance(arguments, dict):
                return self._error(msg_id, -32602, "Invalid params: arguments must be an object")
            text, is_error = self.toolkit.call_as_text(tool_name, arguments or {})
            return self._ok(
                msg_id,
                {
                    "content": [{"type": "text", "text": text}],
                    "isError": is_error,
                },
            )

        return self._error(msg_id, -32601, f"Method not found: {method}")

    @staticmethod
    def _ok(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _read_framed_message(stream: BinaryIO) -> tuple[dict[str, Any] | None, str]:
    """从二进制流读取一条 MCP 消息，自动兼容 NDJSON 与 Content-Length 帧。"""
    while True:
        line = stream.readline()
        if not line:
            return None, "ndjson"
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(b"{") or stripped.startswith(b"["):
            return json.loads(stripped.decode("utf-8")), "ndjson"

        # Content-Length 头帧模式
        headers: dict[str, str] = {}
        cur = line
        while cur and cur.strip():
            decoded = cur.decode("ascii", errors="ignore")
            if ":" in decoded:
                k, v = decoded.split(":", 1)
                headers[k.strip().lower()] = v.strip()
            cur = stream.readline()
        length_raw = headers.get("content-length")
        if not length_raw:
            raise ValueError("Missing Content-Length header")
        length = int(length_raw)
        if length < 0 or length > 4 * 1024 * 1024:
            raise ValueError(f"Invalid Content-Length: {length}")
        body = stream.read(length)
        if len(body) < length:
            return None, "lsp"
        return json.loads(body.decode("utf-8")), "lsp"


def _write_framed_message(stream: BinaryIO, payload: dict[str, Any], framing: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "lsp":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def run_stdio_server(
    toolkit: AtomicToolkit | None = None,
    *,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    """运行 MCP stdio 事件循环，直到 stdin EOF。"""
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer
    server = MCPServer(toolkit=toolkit)

    while True:
        try:
            msg, framing = _read_framed_message(in_stream)
        except (ValueError, UnicodeDecodeError) as e:
            _write_framed_message(
                out_stream,
                MCPServer._error(None, -32700, f"Parse error: {e}"),
                "ndjson",
            )
            continue
        if msg is None:
            return 0
        resp = server.handle_message(msg)
        if resp is not None:
            _write_framed_message(out_stream, resp, framing)
