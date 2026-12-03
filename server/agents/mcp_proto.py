"""Minimal MCP (JSON-RPC 2.0) server logic shared by the stdio bridge and the hub's Streamable HTTP endpoint.
Only tools are offered. No tkinter imports: the bridge runs this in a child process.
"""
PROTOCOL = "2025-06-18"
KNOWN_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18"}
SERVER_INFO = {"name": "llamarunner-agents", "version": "1.1"}


def handle(msg, list_tools, call_tool):
    """Process one JSON-RPC message. list_tools() -> [tool]; call_tool(name, args) -> (text, is_error).
    Returns the response dict, or None for notifications."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None  # notifications (initialized, cancelled, ...)
    try:
        if method == "initialize":
            want = params.get("protocolVersion") if isinstance(params, dict) else None
            res = {"protocolVersion": want if want in KNOWN_PROTOCOLS else PROTOCOL,
                   "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER_INFO}
        elif method == "tools/list":
            res = {"tools": list_tools()}
        elif method == "tools/call":
            try:
                text, err = call_tool(params.get("name"), params.get("arguments") or {})
            except Exception as e:  # surface as a tool error so the model can react
                text, err = f"LlamaRunner agent hub unreachable or failed: {e}", True
            res = {"content": [{"type": "text", "text": text}], "isError": bool(err)}
        elif method == "ping":
            res = {}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    except Exception as e:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}
    return {"jsonrpc": "2.0", "id": mid, "result": res}
