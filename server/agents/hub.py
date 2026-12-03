"""Local agent hub: lists 'ask_<agent>' tools per node and runs delegated tasks against the agents' llama-servers.

The main node's llama-server reaches it through the stdio MCP bridge (server/agents/bridge.py); other MCP clients
can use the bridge too, or the Streamable HTTP endpoint /mcp/<workflow>/<node>. Agents that call
other agents are driven from here with plain OpenAI-style tool calling on /v1/chat/completions.
"""
import itertools
import json
import math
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
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # agents' servers are local: no proxy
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


MAX_WAIT = 3600        # cap for a client-supplied wait (Event.wait rejects nan/inf/huge values)
MAX_BODY = 32 << 20    # largest accepted request body


def _num(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return min(v, MAX_WAIT) if math.isfinite(v) else None


NEGATION_RE = re.compile(r"\b(not|no|never|none|cannot|can't|isn't|aren't|wasn't|won't|don't|doesn't|without|unless|but|"
                         r"however|except|although|until)\b|n't\b", re.I)


def approved(verdict, word):
    """True only when the first non-empty line STARTS with the approve word and the rest of that line does not
    negate or qualify it: 'APPROVED', '**Approved.** looks good' -> True; 'APPROVED is not warranted', 'Not approved',
    'Approved, but fix X' -> False."""
    first = next((ln for ln in (verdict or "").splitlines() if ln.strip()), "")
    first = re.sub(r"^[\s*_#>`~\-:.\[\]()]+", "", first)  # markdown / list decoration before the word
    w = word.strip()
    if not w or not first.lower().startswith(w.lower()):
        return False
    rest = first[len(w):]
    if rest[:1].isalnum():
        return False  # 'APPROVEDX' is another word
    return not NEGATION_RE.search(rest)


CHECK_TOOL = "check_agent_job"
DEFAULT_WAIT = 50      # seconds an outside tool call blocks before answering "still working" (clients often stop at 60)
JOB_TTL = 3600         # finished results nobody fetched are dropped after this many seconds


def check_tool():
    return {"name": CHECK_TOOL,
            "description": "Wait for a delegated task that is still running and get its result. Use the job_id from an "
                           "earlier 'still working' answer. If it is still not done, call this again with the same job_id.",
            "inputSchema": {"type": "object", "required": ["job_id"],
                            "properties": {"job_id": {"type": "integer", "description": "Job number from the earlier answer."}}}}


def entry_tools(wf, nid):
    """Tools offered to an outside MCP client acting as node `nid`: its ask_<agent> tools plus the job check."""
    tools = tools_for(wf, nid)
    return tools + [check_tool()] if tools else tools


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
        self.tool_wait = DEFAULT_WAIT
        self._ids = itertools.count(1)
        self._srv = None
        self._jobs, self._job_ids, self._jobs_lock = {}, itertools.count(1), threading.Lock()

    # ---- jobs: outside tool calls that may outlast the client's timeout ----
    def entry_call(self, wf_name, node, name, args, wait=None):
        """Tool call from an outside MCP client. Waits up to `wait` seconds (default: the Settings value), then answers
        'still working' with a job id; check_agent_job picks the result up later. Returns (text, is_error)."""
        wait = self.tool_wait if not wait or wait <= 0 else min(wait, MAX_WAIT)
        if not isinstance(args, dict):
            args = {}
        if name == CHECK_TOOL:
            try:
                return self._await_job(int(args.get("job_id")), wait)
            except (TypeError, ValueError, OverflowError):
                return "check_agent_job needs a numeric job_id.", True
        jid = next(self._job_ids)
        job = {"done": threading.Event(), "result": None, "started": time.time(), "tool": name}

        def run():
            try:
                job["result"] = self.call_tool(wf_name, self.store.snapshot(wf_name), node, name, args or {}, 1)
            except Exception as e:
                job["result"] = (f"Agent call failed: {e}", True)
            job["finished"] = time.time()
            job["done"].set()
        with self._jobs_lock:
            self._expire_jobs()
            self._jobs[jid] = job
        threading.Thread(target=run, daemon=True).start()
        return self._await_job(jid, wait)

    def _await_job(self, jid, wait):
        with self._jobs_lock:
            job = self._jobs.get(jid)
        if not job:
            return f"No job {jid}: it is unknown, or its result was already returned or expired.", True
        if job["done"].wait(wait):
            with self._jobs_lock:
                self._jobs.pop(jid, None)
            return job["result"]
        secs = int(time.time() - job["started"])
        return (f"The agent is still working on it (job_id {jid}, {secs} s so far). Call {CHECK_TOOL} with job_id {jid} "
                "to wait for the result. Do not start the task again."), False

    def _expire_jobs(self):
        now = time.time()
        for jid in [j for j, job in self._jobs.items() if job["done"].is_set() and now - job.get("finished", now) > JOB_TTL]:
            self._jobs.pop(jid, None)

    # ---- server ----
    def start(self):
        if self._srv:
            return self.port
        hub = self

        class H(BaseHTTPRequestHandler):
            timeout = 60  # socket read timeout: a client that connects and sends nothing must not hold a thread forever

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
                    self._send(200, {"tools": entry_tools(wf, q.get("node"))})
                elif u.path.startswith("/mcp/"):
                    self._send(405, None, {"Allow": "POST, OPTIONS"})  # no server-initiated SSE stream
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                if not self._auth():
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if n < 0 or n > MAX_BODY:
                    self._send(400 if n < 0 else 413, {"error": "bad Content-Length"})
                    return
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except Exception:
                    self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                    return
                path = urlparse(self.path).path
                if path == "/call":
                    if not isinstance(body, dict):
                        self._send(400, {"error": "JSON object expected"})
                        return
                    text, err = hub.entry_call(body.get("wf"), body.get("node"), body.get("name"), body.get("arguments") or {},
                                               _num(body.get("wait")))
                    self._send(200, {"text": text, "isError": err})
                    return
                target = self._mcp_target(path)
                if not target:
                    self._send(404, {"error": "unknown workflow or node; use /mcp/<workflow>/<node id>"})
                    return
                wf_name, wf, node = target
                wait = _num((parse_qs(urlparse(self.path).query).get("wait") or [None])[0])  # optional ?wait=<s> per client
                list_tools = lambda: entry_tools(hub.store.snapshot(wf_name), node)
                call = lambda name, args: hub.entry_call(wf_name, node, name, args, wait)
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
        threading.Thread(target=self._srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
        return self.port

    def stop(self):
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()  # release the port now, not when in-flight handler threads finish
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
            say = lambda text: self.on_event({"kind": "info", "wf": wf_name, "node": nid, "text": text})
            if approved(verdict, word):
                say(f"{reviewer} approved {node['name']}'s result (round {r}/{rounds})")
                return result
            if r == rounds:
                say(f"{reviewer} did not approve after {rounds} round(s); returning the last version with its notes")
                return f"{result}\n\n(Not approved by '{reviewer}' after {rounds} round(s). Last review:\n{verdict})"
            say(f"{reviewer} requested changes: {node['name']} revises (round {r + 1}/{rounds} next)")
            messages.append({"role": "user", "content": f"'{reviewer}' reviewed your result and found problems:\n\n{verdict}\n\n"
                                                        "Fix them and reply with your complete, revised result."})
            try:
                revised, e = self._loop(wf_name, wf, nid, ep, messages, tools, depth)
            except Exception as ex:  # e.g. context full after several rounds: keep the last good version
                say(f"{node['name']}'s revision failed: {ex}")
                return f"{result}\n\n(Revision after review by '{reviewer}' failed: {ex})"
            if e:
                return result
            result = revised
        return result

    @staticmethod
    def _pipe_text(node, task, result):
        return (f"Task given to '{node['name']}':\n{task}\n\nResult from '{node['name']}':\n{result}\n\n"
                "Do your part with this result.")

    @staticmethod
    def _review_text(node, task, result, word):
        return (f"Review the result below.\n\nTask given to '{node['name']}':\n{task}\n\nResult from '{node['name']}':\n{result}\n\n"
                f"If the result fully and correctly completes the task, reply with the single word {word} alone on the "
                f"first line, optionally followed by short remarks on the next lines.\n"
                f"Otherwise do not use the word {word} anywhere in your reply. Start with 'CHANGES NEEDED' and list the "
                f"concrete problems that must be fixed, each with its location and the fix.")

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
            with _LOCAL.open(req, timeout=CALL_TIMEOUT) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read()[:500].decode('utf-8', 'replace')}") from None
        return (data.get("choices") or [{}])[0].get("message") or {}
