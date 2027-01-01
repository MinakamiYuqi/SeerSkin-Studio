"""MCP (Model Context Protocol) JSON-RPC 2.0 stdio server for SeerSkin Studio.

Supports:
- Protocol versions: 2024-11-05 and 2025-03-26 (echoes negotiated version).
- Dual framing: standard NDJSON (newline-delimited JSON) and legacy LSP-style
  `Content-Length: N\\r\\n\\r\\n{...}` headers, automatically mirroring the
  client's framing format on responses.
- Strict stdout isolation: captures the raw binary stdout handle for JSON-RPC
  output and redirects `sys.stdout` to `sys.stderr` so stray `print()` calls in
  submodules can never corrupt the MCP transport stream.
- Read-only resources (`seerskin://status`, `seerskin://active`,
  `seerskin://profiles`) and full tool registry bridged from `core.agent_tools`.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from typing import Any, BinaryIO, Dict, List, Optional, Tuple

from . import app_updater as app_upd

SERVER_NAME = "seerskin-studio"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

# Standard JSON-RPC 2.0 error codes
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603

MCP_RESOURCES: List[Dict[str, str]] = [
    {
        "uri": "seerskin://status",
        "name": "SeerSkin Studio 状态",
        "description": "SeerSkin Studio 当前运行状态、游戏目录有效性、游戏进程状态与版本信息",
        "mimeType": "application/json",
    },
    {
        "uri": "seerskin://active",
        "name": "当前已生效修改清单",
        "description": "当前已生效的精灵换肤、大招视频、外观装扮、界面与玩法修改清单",
        "mimeType": "application/json",
    },
    {
        "uri": "seerskin://profiles",
        "name": "本地整装方案清单",
        "description": "本地保存的多套整装方案（Profiles）列表与配置摘要",
        "mimeType": "application/json",
    },
]


def _jsonrpc_result(req_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"code": int(code), "message": str(message)}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _read_exact(stream: BinaryIO, n: int) -> bytes:
    """Read exactly n bytes from a binary stream unless EOF is reached."""
    chunks: List[bytes] = []
    remaining = n
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_framed_message(stream: BinaryIO) -> Tuple[Optional[bytes], Optional[str]]:
    """Read one JSON-RPC message from stdin in either NDJSON or Content-Length format.

    Returns:
        (payload_bytes, mode) where mode is "ndjson" or "content-length",
        or (None, None) on EOF.
    """
    while True:
        line = stream.readline()
        if not line:
            return None, None
        stripped = line.strip()
        if not stripped:
            # Skip blank separator lines
            continue

        # Standard MCP stdio: single-line NDJSON object or array
        if stripped.startswith(b"{") or stripped.startswith(b"["):
            return stripped, "ndjson"

        # Legacy header-framed transport: Content-Length: <N>\r\n...\r\n<body>
        lower = stripped.lower()
        if lower.startswith(b"content-length:") or b":" in stripped:
            headers: Dict[str, str] = {}
            cur_line = stripped
            while True:
                if b":" in cur_line:
                    k, v = cur_line.split(b":", 1)
                    headers[k.decode("ascii", errors="ignore").strip().lower()] = (
                        v.decode("ascii", errors="ignore").strip()
                    )
                next_line = stream.readline()
                if not next_line:
                    return None, None
                if next_line in (b"\r\n", b"\n") or not next_line.strip():
                    break
                cur_line = next_line.strip()

            cl_raw = headers.get("content-length")
            if cl_raw is None:
                # Malformed header without Content-Length: return raw bytes so JSON parser emits -32700
                return stripped, "ndjson"
            try:
                content_length = int(cl_raw)
            except ValueError:
                return stripped, "ndjson"
            if content_length < 0:
                return stripped, "ndjson"
            body = _read_exact(stream, content_length)
            if not body:
                return None, None
            return body, "content-length"

        # Unrecognized non-JSON line: pass through to trigger JSON-RPC Parse Error (-32700)
        return stripped, "ndjson"


def write_framed_message(stream: BinaryIO, payload: Dict[str, Any], use_content_length: bool = False) -> None:
    """Serialize and flush one JSON-RPC response frame onto the raw binary stdout stream."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    if use_content_length:
        header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        stream.write(header)
        stream.write(body)
    else:
        stream.write(body)
        stream.write(b"\n")
    stream.flush()


class MCPServer:
    """Stateful JSON-RPC 2.0 dispatcher for SeerSkin Studio MCP requests."""

    def __init__(self, ctrl: Any):
        self.ctrl = ctrl
        self.initialized = False
        self.protocol_version = DEFAULT_PROTOCOL_VERSION

    def _try_tool_candidates(self, names: Tuple[str, ...]) -> Tuple[bool, Any]:
        """Try executing the first registered tool name in `names` via core.agent_tools."""
        from . import agent_tools as atools

        for tname in names:
            try:
                if atools.get_tool(tname) is not None:
                    return True, atools.execute_tool(self.ctrl, tname, {})
            except KeyError:
                continue
            except Exception:
                # Tool exists or failed during lookup; re-raise if tool actually existed
                try:
                    exists = atools.get_tool(tname) is not None
                except Exception:
                    exists = False
                if exists:
                    raise
        return False, None

    def _read_resource_data(self, uri: str) -> Any:
        if uri == "seerskin://status":
            ok, data = self._try_tool_candidates(("get_studio_status", "get_status", "studio_status"))
            if ok:
                return data
            state = self.ctrl.get_state()
            return {
                "version": getattr(app_upd, "APP_VERSION", "2.1.0"),
                "game_root": state.get("game_root", ""),
                "game_root_valid": bool(state.get("game_root_valid", False)),
                "game_running": bool(state.get("game_running", False)),
                "catalog_count": state.get("catalog_count", 0),
                "active_count": len(state.get("active", []) or []),
                "extra_active_count": len(state.get("extra_active", []) or []),
                "inactive_count": state.get("inactive_count", 0),
            }

        if uri == "seerskin://active":
            ok, data = self._try_tool_candidates(
                ("get_active_mods", "list_active_swaps", "get_active_swaps", "list_active_mods")
            )
            if ok:
                return data
            state = self.ctrl.get_state()
            return {
                "active": state.get("active", []),
                "extra_active": state.get("extra_active", []),
                "skill_fx": state.get("skill_fx", {}),
                "inactive_count": state.get("inactive_count", 0),
            }

        if uri == "seerskin://profiles":
            ok, data = self._try_tool_candidates(("list_profiles", "get_profiles"))
            if ok:
                return data
            from . import profile_manager as prof_m

            return {
                "profiles": prof_m.list_profiles(self.ctrl.engine.data_root),
            }

        raise ValueError(f"Unknown resource URI: {uri}")

    def handle_message(self, msg: Any) -> Optional[Dict[str, Any]]:
        """Process one parsed JSON-RPC 2.0 message dict.

        Returns a JSON-RPC response dict for requests (with `id`), or None for notifications.
        """
        if not isinstance(msg, dict):
            return _jsonrpc_error(None, ERR_INVALID_REQUEST, "Invalid Request: expected JSON object")

        has_id = "id" in msg
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params")

        if not isinstance(method, str) or not method:
            if not has_id:
                return None
            return _jsonrpc_error(req_id, ERR_INVALID_REQUEST, "Invalid Request: missing method")

        # Notifications: no response should be emitted
        if method in ("notifications/initialized", "notifications/cancelled"):
            if method == "notifications/initialized":
                self.initialized = True
            return None if not has_id else _jsonrpc_result(req_id, {})

        if not has_id:
            # Any other notification is silently accepted
            if method == "initialized":
                self.initialized = True
            return None

        if params is None:
            params = {}
        elif not isinstance(params, dict):
            return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Invalid params: expected object")

        try:
            if method == "initialize":
                req_ver = str(params.get("protocolVersion") or "").strip()
                if req_ver in SUPPORTED_PROTOCOL_VERSIONS:
                    negotiated = req_ver
                else:
                    negotiated = DEFAULT_PROTOCOL_VERSION
                self.protocol_version = negotiated
                version = str(getattr(app_upd, "APP_VERSION", "2.1.0"))
                return _jsonrpc_result(
                    req_id,
                    {
                        "protocolVersion": negotiated,
                        "capabilities": {
                            "tools": {},
                            "resources": {},
                        },
                        "serverInfo": {
                            "name": SERVER_NAME,
                            "version": version,
                        },
                    },
                )

            if method == "ping":
                return _jsonrpc_result(req_id, {})

            if method == "tools/list":
                from . import agent_tools as atools

                tools = atools.get_mcp_tools_schema()
                return _jsonrpc_result(req_id, {"tools": tools})

            if method == "tools/call":
                from . import agent_tools as atools

                tool_name = params.get("name")
                tool_args = params.get("arguments")
                if not isinstance(tool_name, str) or not tool_name.strip():
                    return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Invalid params: missing tool name")
                if tool_args is None:
                    tool_args = {}
                elif not isinstance(tool_args, dict):
                    return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Invalid params: arguments must be an object")

                try:
                    res = atools.execute_tool(self.ctrl, tool_name.strip(), tool_args)
                    text = json.dumps(res, ensure_ascii=False, indent=2, default=str)
                    return _jsonrpc_result(
                        req_id,
                        {
                            "content": [{"type": "text", "text": text}],
                            "isError": False,
                        },
                    )
                except Exception as exc:
                    err_payload = {
                        "ok": False,
                        "tool": tool_name.strip(),
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                    }
                    return _jsonrpc_result(
                        req_id,
                        {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(err_payload, ensure_ascii=False, indent=2),
                                }
                            ],
                            "isError": True,
                        },
                    )

            if method == "resources/list":
                return _jsonrpc_result(req_id, {"resources": list(MCP_RESOURCES)})

            if method == "resources/read":
                uri = params.get("uri")
                if not isinstance(uri, str) or not uri.strip():
                    return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Invalid params: missing resource uri")
                uri = uri.strip()
                try:
                    data = self._read_resource_data(uri)
                except ValueError as ve:
                    return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, str(ve))
                text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
                return _jsonrpc_result(
                    req_id,
                    {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "application/json",
                                "text": text,
                            }
                        ]
                    },
                )

            return _jsonrpc_error(req_id, ERR_METHOD_NOT_FOUND, f"Method not found: {method}")

        except Exception as exc:
            sys.stderr.write(f"[seerskin-mcp] unhandled error in {method}: {exc}\n{traceback.format_exc()}\n")
            sys.stderr.flush()
            return _jsonrpc_error(req_id, ERR_INTERNAL, f"Internal error: {exc}")


def _set_windows_binary_stdio() -> None:
    """Prevent Windows CRLF text-mode translation on stdin/stdout pipes."""
    if os.name != "nt":
        return
    try:
        import msvcrt

        for stream in (sys.stdin, sys.stdout):
            if stream is not None and hasattr(stream, "fileno"):
                try:
                    msvcrt.setmode(stream.fileno(), os.O_BINARY)
                except Exception:
                    pass
    except Exception:
        pass


def run_mcp_stdio_server(
    game_root_override: Optional[str] = None,
    data_root: Optional[str] = None,
) -> int:
    """Run SeerSkin Studio as an MCP JSON-RPC 2.0 server over stdio.

    Captures the raw stdout binary stream for protocol frames and redirects
    `sys.stdout` to `sys.stderr` before instantiating `StudioController`,
    guaranteeing the MCP transport stream stays 100% free of stray logs.
    """
    _set_windows_binary_stdio()

    if sys.stdin is None or sys.stdout is None:
        return 1

    raw_in: BinaryIO = getattr(sys.stdin, "buffer", sys.stdin)  # type: ignore[assignment]
    raw_out: BinaryIO = getattr(sys.stdout, "buffer", sys.stdout)  # type: ignore[assignment]

    # Protect protocol stdout: redirect all Python print() output to stderr (or devnull)
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = sys.stderr

    # Lazy import to avoid circular dependency with web.server
    from web.server import StudioController

    ctrl = StudioController(data_root=data_root, game_root_override=game_root_override)

    # Stop background replay polling thread immediately — MCP server does not need it
    replay_watcher = getattr(ctrl, "replay_watcher", None)
    if replay_watcher is not None and hasattr(replay_watcher, "stop"):
        try:
            replay_watcher.stop()
        except Exception:
            pass

    server = MCPServer(ctrl)
    use_content_length = False

    try:
        while True:
            raw_bytes, mode = read_framed_message(raw_in)
            if raw_bytes is None:
                break
            if mode == "content-length":
                use_content_length = True

            try:
                text = raw_bytes.decode("utf-8")
                parsed = json.loads(text)
            except Exception as exc:
                err_resp = _jsonrpc_error(None, ERR_PARSE, f"Parse error: {exc}")
                write_framed_message(raw_out, err_resp, use_content_length=use_content_length)
                continue

            # Support single JSON-RPC message or JSON-RPC batch array
            if isinstance(parsed, list):
                if not parsed:
                    write_framed_message(
                        raw_out,
                        _jsonrpc_error(None, ERR_INVALID_REQUEST, "Invalid Request: empty batch"),
                        use_content_length=use_content_length,
                    )
                    continue
                batch_responses: List[Dict[str, Any]] = []
                for item in parsed:
                    resp = server.handle_message(item)
                    if resp is not None:
                        batch_responses.append(resp)
                if batch_responses:
                    body = json.dumps(batch_responses, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
                    if use_content_length:
                        raw_out.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii"))
                        raw_out.write(body)
                    else:
                        raw_out.write(body + b"\n")
                    raw_out.flush()
            else:
                resp = server.handle_message(parsed)
                if resp is not None:
                    write_framed_message(raw_out, resp, use_content_length=use_content_length)

        return 0
    except (KeyboardInterrupt, BrokenPipeError):
        return 0
    finally:
        try:
            ctrl.shutdown_event.set()
        except Exception:
            pass
        if replay_watcher is not None and hasattr(replay_watcher, "stop"):
            try:
                replay_watcher.stop()
            except Exception:
                pass


def build_mcp_client_snippets() -> Dict[str, Any]:
    """Generate ready-to-paste MCP client config snippets for Antigravity / Claude / Cursor / Cline."""
    is_frozen = bool(getattr(sys, "frozen", False))
    command = os.path.abspath(sys.executable)

    if is_frozen:
        args: List[str] = ["--mcp"]
        cli_hint = f'"{command}" --mcp'
    else:
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        app_py_path = os.path.abspath(os.path.join(project_root, "app.py"))
        args = [app_py_path, "--mcp"]
        cli_hint = f'"{command}" "{app_py_path}" --mcp'

    mcp_config = {
        "mcpServers": {
            SERVER_NAME: {
                "command": command,
                "args": args,
            }
        }
    }
    mcp_json_text = json.dumps(mcp_config, ensure_ascii=False, indent=2)

    return {
        "server_name": SERVER_NAME,
        "command": command,
        "args": args,
        "is_frozen": is_frozen,
        "mcp_json_text": mcp_json_text,
        "cli_hint": cli_hint,
    }
