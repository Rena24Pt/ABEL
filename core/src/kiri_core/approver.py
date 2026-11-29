"""The permission helper Claude Code calls in full mode (``--permission-prompt-tool``).

Claude Code starts this file as a tiny MCP server (one JSON-RPC message per line on stdin and
stdout). It offers one tool, ``approve``. For every permission prompt Claude Code calls it with
``{"tool_name", "input", "tool_use_id"}``; this helper passes that to Mr. Kiri's core over a
private Unix socket and returns the core's verdict, ``{"behavior": "allow"}`` or
``{"behavior": "deny", "message": ...}``, as one text block (the form Claude Code requires).

It decides nothing itself and fails closed: no socket, no answer, a broken answer, anything
unexpected is a deny. It uses only the standard library and imports nothing of Mr. Kiri's, so it
starts fast and cannot be confused by the folder it is started in.
"""

from __future__ import annotations

import json
import os
import socket
import sys

SERVER = "kiri"
TOOL = "approve"
TOOL_NAME = f"mcp__{SERVER}__{TOOL}"
ASK_TIMEOUT_S = 330.0  # a little longer than the core waits for the user's answer
DENY = {"behavior": "deny", "message": "Mr. Kiri could not ask the user, so the answer is no."}


def ask_core(arguments: dict, path: str | None, token: str | None, timeout: float = ASK_TIMEOUT_S) -> dict:
    """The core's verdict for one permission request. Anything that goes wrong is a deny."""
    if not path or not token or not isinstance(arguments, dict):
        return DENY
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(path)
            message = {"token": token, "tool_name": arguments.get("tool_name"), "input": arguments.get("input")}
            sock.sendall(json.dumps(message).encode("utf-8") + b"\n")
            data = b""
            while b"\n" not in data and len(data) < 65536:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
        verdict = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
    except (OSError, ValueError):
        return DENY
    if isinstance(verdict, dict) and verdict.get("behavior") == "allow":
        return {"behavior": "allow"}
    reason = verdict.get("message") if isinstance(verdict, dict) else None
    return {"behavior": "deny", "message": reason if isinstance(reason, str) and reason else DENY["message"]}


def reply_to(message: dict, path: str | None, token: str | None) -> dict | None:
    """The JSON-RPC answer to one message, or None for a notification."""
    method, number = message.get("method"), message.get("id")
    if number is None:
        return None  # a notification: nothing to answer
    if method == "initialize":
        version = (message.get("params") or {}).get("protocolVersion") or "2024-11-05"
        result = {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": {"name": SERVER, "version": "1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": TOOL, "description": "Ask the user whether this step may be taken.",
                             "inputSchema": {"type": "object", "additionalProperties": True}}]}  # fmt: skip
    elif method == "tools/call":
        params = message.get("params") or {}
        verdict = ask_core(params.get("arguments"), path, token) if params.get("name") == TOOL else DENY
        result = {"content": [{"type": "text", "text": json.dumps(verdict)}]}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": number, "error": {"code": -32601, "message": "unknown method"}}
    return {"jsonrpc": "2.0", "id": number, "result": result}


def main() -> int:
    path, token = os.environ.get("KIRI_APPROVE_SOCKET"), os.environ.get("KIRI_APPROVE_TOKEN")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        answer = reply_to(message, path, token)
        if answer is not None:
            sys.stdout.write(json.dumps(answer) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
