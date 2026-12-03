"""stdio MCP server that llama-server starts for the workflow's main node; forwards tools/list and tools/call
to LlamaRunner's agent hub. Run as:  LlamaRunner.exe --mcp-bridge <hub_url> <workflow> <node>
(from source:  python launcher.py --mcp-bridge ...). The hub token comes from the LLR_HUB_TOKEN env var.
No tkinter imports here: this runs as a short-lived child process.
"""
import io
import json
import os
import signal
import sys
import threading
import urllib.parse
import urllib.request

from server.agents import mcp_proto

_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # the hub is local: bypass system proxies


def _std_streams():
    """Binary stdin/stdout, also in a windowed (no console) frozen build where sys.stdin/stdout can be None."""
    if sys.stdin is not None and sys.stdout is not None:
        return sys.stdin.buffer, sys.stdout.buffer
    import ctypes
    import msvcrt
    k32 = ctypes.windll.kernel32
    k32.GetStdHandle.restype = ctypes.c_void_p
    fin = msvcrt.open_osfhandle(k32.GetStdHandle(-10), os.O_RDONLY | os.O_BINARY)
    fout = msvcrt.open_osfhandle(k32.GetStdHandle(-11), os.O_WRONLY | os.O_BINARY)
    return io.open(fin, "rb", buffering=0), io.open(fout, "wb", buffering=0)


def main(argv):
    if len(argv) < 3:
        print("usage: --mcp-bridge <hub_url> <workflow> <node>", file=sys.stderr)
        return 2
    base, wf, node = argv[0].rstrip("/"), argv[1], argv[2]
    # LlamaRunner stops llama-server with Ctrl+C on its console, which this child shares: ignore it and exit
    # when llama-server closes our stdin, so its own MCP shutdown is not disturbed
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    token = os.environ.get("LLR_HUB_TOKEN", "")
    fin, fout = _std_streams()
    wlock = threading.Lock()

    def send(obj):
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with wlock:
            fout.write(data)
            fout.flush()

    def hub(path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode("utf-8"),
                                     headers={"X-LLR-Token": token, "Content-Type": "application/json"},
                                     method="GET" if body is None else "POST")
        with _LOCAL.open(req, timeout=None) as r:
            return json.loads(r.read())

    def list_tools():
        return hub("/tools?" + urllib.parse.urlencode({"wf": wf, "node": node}))["tools"]

    wait = os.environ.get("LLR_TOOL_WAIT", "")  # seconds before 'still working'; empty = the hub's Settings value

    def call_tool(name, args):
        r = hub("/call", {"wf": wf, "node": node, "name": name, "arguments": args, "wait": wait})
        return r.get("text", ""), r.get("isError")

    def handle(msg):
        out = mcp_proto.handle(msg, list_tools, call_tool)
        if out is not None:
            send(out)

    for raw in iter(fin.readline, b""):
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if isinstance(msg, dict):
            # tool calls can take minutes; keep answering pings meanwhile
            threading.Thread(target=handle, args=(msg,), daemon=True).start()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
