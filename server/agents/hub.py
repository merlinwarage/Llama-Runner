"""Local agent hub: lists 'ask_<agent>' tools per node and runs delegated tasks against the agents' llama-servers.

The main node's llama-server reaches it through the stdio MCP bridge (server/agents/bridge.py); other MCP clients
can use the bridge too, or the Streamable HTTP endpoint /mcp/<workflow>/<node>. Agents that call
other agents are driven from here with plain OpenAI-style tool calling on /v1/chat/completions.
"""
import itertools
import json
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from server.agents import mcp_proto
from server.agents.store import link_opts, slug

MAX_DEPTH = 4          # main -> a -> b -> c -> d; deeper agents get no tools
MAX_STEPS = 10         # tool-call rounds per agent before it is cut off
CALL_TIMEOUT = 1800    # seconds for one completion request
THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)


class _Server(ThreadingHTTPServer):
    # HTTPServer enables SO_REUSEADDR, which on Windows lets a second socket bind a port that is already in use;
    # bind exclusively so a busy hub port fails and falls back instead of being shared silently
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def approved(verdict, word):
    """True when the first non-empty line of a review contains the approve word (and does not negate it)."""
    first = next((ln for ln in (verdict or "").splitlines() if ln.strip()), "").lower()
    w = word.lower()
    return w in first and not re.search(r"\bnot\s+" + re.escape(w), first)


def tool_name(node):
    return "ask_" + (slug(node["name"]) or node["id"])


def tools_for(wf, nid):
    out = []
    for a, b in wf["edges"]:
        if a != nid or b not in wf["nodes"] or link_opts(wf, a, b)["mode"] != "tool":
            continue  # pipe / review connections run automatically, they are not tools
        t = wf["nodes"][b]
        desc = f"Delegate a task to the agent '{t['name']}' (model {t['model']})."
        if t.get("description"):
            desc += " " + t["description"].strip()
        desc += " It does not see this conversation: give complete, self-contained instructions. Returns its answer."
        out.append({"name": tool_name(t), "description": desc,
                    "inputSchema": {"type": "object", "required": ["task"],
                                    "properties": {"task": {"type": "string", "description": "The full task for the agent."}}}})
    return out


class AgentHub:
    """Listens on `host` (the [*] host) and `port` (Settings; 0 = random). Every request needs the token, sent as
    'Authorization: Bearer <token>' or 'X-LLR-Token'. `endpoint(node)` returns (host, port) of a ready server or None.

    Endpoints:  GET /tools, POST /call        internal, used by the stdio bridge
                POST /mcp/<workflow>/<node>   MCP Streamable HTTP for external clients (JSON responses, no SSE)
    """

    def __init__(self, store, endpoint, on_event, host, port=0, token=None):
        self.store, self.endpoint, self.on_event, self.host = store, endpoint, on_event, host
        self.want_port = int(port or 0)
        self.token = token or secrets.token_urlsafe(24)
        self.port = None
        self.fallback = False      # True when the wanted port was taken and a random one is used
        self._ids = itertools.count(1)
        self._srv = None

    # ---- server ----
    def start(self):
        if self._srv:
            return self.port
        hub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _cors(self):
                # browser MCP clients (e.g. llama-server's WebUI) need CORS; the token still guards every call
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers",
                                 "Authorization, Content-Type, Accept, Mcp-Session-Id, Mcp-Protocol-Version, X-LLR-Token")
                self.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id")

            def _send(self, code, obj=None, extra=None):
                data = b"" if obj is None else json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self._cors()
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                if obj is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _auth(self):
                got = self.headers.get("X-LLR-Token", "")
                bearer = self.headers.get("Authorization", "")
                if bearer.lower().startswith("bearer "):
                    got = got or bearer[7:].strip()
                if not secrets.compare_digest(got.encode(), hub.token.encode()):
                    self._send(401, {"error": "missing or wrong token"}, {"WWW-Authenticate": "Bearer"})
                    return False
                return True

            def _mcp_target(self, path):
                """(workflow name, snapshot, node id) for /mcp/<workflow>/<node>, else None."""
                parts = [unquote(p) for p in path.strip("/").split("/")]
                if len(parts) != 3 or parts[0] != "mcp":
                    return None
                wf = hub.store.snapshot(parts[1])
                return (parts[1], wf, parts[2]) if parts[2] in wf["nodes"] else None

            def do_OPTIONS(self):
                self._send(204)

            def do_DELETE(self):
                self._send(405, None, {"Allow": "POST, OPTIONS"})  # no sessions to end

            def do_GET(self):
                if not self._auth():
                    return
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if u.path == "/tools":
                    wf = hub.store.snapshot(q.get("wf"))
                    self._send(200, {"tools": tools_for(wf, q.get("node"))})
                elif u.path.startswith("/mcp/"):
                    self._send(405, None, {"Allow": "POST, OPTIONS"})  # no server-initiated SSE stream
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                if not self._auth():
                    return
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                except Exception:
                    self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                    return
                path = urlparse(self.path).path
                if path == "/call":
                    wf = hub.store.snapshot(body.get("wf"))
                    text, err = hub.call_tool(body.get("wf"), wf, body.get("node"), body.get("name"), body.get("arguments") or {}, 1)
                    self._send(200, {"text": text, "isError": err})
                    return
                target = self._mcp_target(path)
                if not target:
                    self._send(404, {"error": "unknown workflow or node; use /mcp/<workflow>/<node id>"})
                    return
                wf_name, wf, node = target
                list_tools = lambda: tools_for(hub.store.snapshot(wf_name), node)
                call = lambda name, args: hub.call_tool(wf_name, hub.store.snapshot(wf_name), node, name, args, 1)
                msgs = body if isinstance(body, list) else [body]
                out = [r for r in (mcp_proto.handle(m, list_tools, call) for m in msgs) if r is not None]
                if not out:
                    self._send(202)  # only notifications / responses
                else:
                    self._send(200, out if isinstance(body, list) else out[0])

        try:
            self._srv = _Server((self.host, self.want_port), H)
        except OSError:
            if not self.want_port:
                raise
            self._srv = _Server((self.host, 0), H)
            self.fallback = True
        self.port = self._srv.server_address[1]
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        return self.port

    def stop(self):
        if self._srv:
            self._srv.shutdown()
            self._srv = None

    # ---- delegation ----
    def call_tool(self, wf_name, wf, caller, name, args, depth):
        """A tool call from `caller` (the model chose it). Returns (text, is_error)."""
        target = next((b for a, b in wf["edges"] if a == caller and b in wf["nodes"] and link_opts(wf, a, b)["mode"] == "tool"
                       and tool_name(wf["nodes"][b]) == name), None)
        if not target:
            return f"Unknown tool '{name}' for this agent.", True
        task = args.get("task") if isinstance(args, dict) else None
        if not task:
            return "Missing 'task' argument.", True
        return self._delegate(wf_name, wf, caller, target, str(task), depth)

    def _delegate(self, wf_name, wf, caller, target, task, depth, via=None):
        """Run `target` on `task` with start/end events for the graph. Returns (text, is_error)."""
        cid = next(self._ids)
        t0 = time.time()
        self.on_event({"kind": "start", "id": cid, "wf": wf_name, "from": caller, "to": target, "text": task, "via": via})
        try:
            text, err = self.run_agent(wf_name, wf, target, task, depth)
        except Exception as e:
            text, err = f"Agent '{wf['nodes'][target]['name']}' failed: {e}", True
        self.on_event({"kind": "end", "id": cid, "wf": wf_name, "from": caller, "to": target, "text": text,
                       "error": err, "secs": time.time() - t0, "via": via})
        return text, err

    def run_agent(self, wf_name, wf, nid, task, depth):
        """Run one agent on a task, then its automatic (pipe / review) connections in graph order."""
        node = wf["nodes"][nid]
        ep = self.endpoint(node)
        if not ep:
            return f"Agent '{node['name']}' is not running. Start it in LlamaRunner's graph view.", True
        tools = tools_for(wf, nid) if depth < MAX_DEPTH else []
        system = node.get("system_prompt", "").strip() or f"You are '{node['name']}', a helpful agent. Complete the task you are given."
        messages = [{"role": "system", "content": system + self._protocol_note(tools)}, {"role": "user", "content": task}]
        result, err = self._loop(wf_name, wf, nid, ep, messages, tools, depth)
        if err or depth >= MAX_DEPTH:
            return result, err
        for a, b in wf["edges"]:
            if a != nid or b not in wf["nodes"]:
                continue
            o = link_opts(wf, a, b)
            if o["mode"] == "pipe":
                out, e = self._delegate(wf_name, wf, nid, b, self._pipe_text(node, task, result), depth + 1, via="pipe")
                if e:
                    return f"{result}\n\n(Passing the result to '{wf['nodes'][b]['name']}' failed: {out})", False
                result = out
            elif o["mode"] == "review":
                result = self._review(wf_name, wf, nid, b, o, task, result, messages, ep, tools, depth)
        return result, False

    def _review(self, wf_name, wf, nid, rid, o, task, result, messages, ep, tools, depth):
        """Reviewer `rid` checks the result; the agent revises in the same conversation until approved or out of rounds."""
        node, reviewer, word, rounds = wf["nodes"][nid], wf["nodes"][rid]["name"], o["approve"], o["rounds"]
        for r in range(1, rounds + 1):
            verdict, e = self._delegate(wf_name, wf, nid, rid, self._review_text(node, task, result, word), depth + 1,
                                        via=f"review {r}/{rounds}")
            if e:
                return f"{result}\n\n(Review by '{reviewer}' failed: {verdict})"
            if approved(verdict, word):
                return result
            if r == rounds:
                return f"{result}\n\n(Not approved by '{reviewer}' after {rounds} round(s). Last review:\n{verdict})"
            messages.append({"role": "user", "content": f"'{reviewer}' reviewed your result and found problems:\n\n{verdict}\n\n"
                                                        "Fix them and reply with your complete, revised result."})
            result, e = self._loop(wf_name, wf, nid, ep, messages, tools, depth)
            if e:
                return result
        return result

    @staticmethod
    def _pipe_text(node, task, result):
        return (f"Task given to '{node['name']}':\n{task}\n\nResult from '{node['name']}':\n{result}\n\n"
                "Do your part with this result.")

    @staticmethod
    def _review_text(node, task, result, word):
        return (f"Review the result below.\n\nTask given to '{node['name']}':\n{task}\n\nResult from '{node['name']}':\n{result}\n\n"
                f"If the result fully and correctly completes the task, reply with {word} on the first line, optionally "
                f"followed by short remarks. Otherwise do not write {word}: list the concrete problems that must be fixed.")

    def _loop(self, wf_name, wf, nid, ep, messages, tools, depth):
        """Chat until the agent answers without tool calls; appends to `messages`. Returns (text, is_error)."""
        node = wf["nodes"][nid]
        host, port = ep
        content = ""
        for _ in range(MAX_STEPS):
            body = {"messages": messages, "stream": False}
            if tools:
                body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                                   "parameters": t["inputSchema"]}} for t in tools]
            msg = self._complete(host, port, body)
            content = THINK_RE.sub("", msg.get("content") or "").strip()
            calls = msg.get("tool_calls") or []
            if not calls:
                missed = [t["name"] for t in tools if re.search(r"\b" + re.escape(t["name"]) + r"\b", content)]
                if missed:
                    self.on_event({"kind": "warn", "wf": wf_name, "node": nid, "text": (
                        f"'{node['name']}' wrote {', '.join(missed)} as text instead of making a tool call, so nothing was "
                        "delegated. Check jinja = true and that the model's chat template supports tools, or use a "
                        "stronger tool-calling model.")})
                messages.append({"role": "assistant", "content": content})
                return content or "(the agent returned no text)", False
            messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for c in calls:
                fn = c.get("function") or {}
                try:
                    a = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    a = {}
                res, err = self.call_tool(wf_name, wf, nid, fn.get("name"), a, depth + 1)
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": ("ERROR: " if err else "") + res})
        return (content + "\n\n" if content else "") + f"(stopped after {MAX_STEPS} tool rounds)", False

    @staticmethod
    def _protocol_note(tools):
        """Appended to every agent's system prompt: how handing off and reporting back work (small models need it)."""
        note = ("\n\nYour final reply is returned automatically to whoever gave you this task. "
                "You do not need a tool to report back: just answer.")
        if tools:
            names = ", ".join(t["name"] for t in tools)
            note += (f" To hand work to another agent, call one of your tools ({names}) with a complete task. "
                     "Actually call the tool; saying that you will is not enough. You get its answer back and can continue.")
        return note

    @staticmethod
    def _complete(host, port, body):
        req = urllib.request.Request(f"http://{host}:{port}/v1/chat/completions", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=CALL_TIMEOUT) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read()[:500].decode('utf-8', 'replace')}") from None
        return (data.get("choices") or [{}])[0].get("message") or {}
