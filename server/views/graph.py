"""Agent workflow graph (Console tab when models-max != 1): nodes = agent roles bound to a model section,
edges = 'may delegate to'. The main node is the one you chat with in its WebUI; it gets an 'agents' MCP server.
"""
import json
import os
import queue
import secrets
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, ttk
from urllib.parse import quote

from server.agents.hub import DEFAULT_WAIT, AgentHub, tool_name
from server.agents.store import MAX_ROUNDS, WorkflowStore, link_opts, runner_key, slug
from server.args import browse_host, server_addr, unquote
from server.constants import GLOBAL
from server.netutil import open_url
from server.services.mcp import RUNTIME_DIR
from server.widgets.dialogs import ask_text

NW, NH = 214, 80          # node size
PORT_R = 7                # connector radius
BRIDGE_TIMEOUT_MS = 1800000
INF = "∞"
ENV_KEEP = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "USERPROFILE", "LOCALAPPDATA", "APPDATA")


def _rrect(c, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
           x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


def _short(text, n):
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


class GraphMixin:
    """Workflow graph editor, agent hub lifecycle, workflow start/stop."""

    # ------------------------------------------------------------------ hub
    def _init_agents(self):
        self.wstore = WorkflowStore(self.app_dir)
        self.hub = None
        self.hub_q = queue.Queue()
        self.g_sel = None            # ("node", nid) | ("edge", (a, b)) | None
        self.g_drag = None
        self.g_active = {}           # (wf, a, b) -> in-flight calls
        self.g_sig = None
        self.g_runcount = 0
        self.g_queue = []            # sequential workflow start: [(key, model)]
        self.g_started = set()
        self.g_form_nid = None       # node the inspector form was loaded from
        self._g_save_job = None
        self._g_loading = False
        self._g_poll_n = 0

    def _hub_token(self):
        """Persistent hub token in config/runtime/hub_token (git-ignored); delete the file to issue a new one."""
        path = os.path.join(self.app_dir, RUNTIME_DIR, "hub_token")
        try:
            with open(path, encoding="utf-8") as f:
                tok = f.read().strip()
            if len(tok) >= 24:
                return tok
        except OSError:
            pass
        tok = secrets.token_urlsafe(32)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(tok)
        except OSError as e:
            self.flash(f"Cannot save hub token ({e}); it changes on every start", self.T["warn"])
        return tok

    def _hub_port_setting(self):
        v = str(self.s.get("hub_port", "")).strip()
        return int(v) if v.isdigit() and int(v) <= 65535 else 0

    def ensure_hub(self):
        """Start the hub on the [*] host and the Settings port (recreated if either changed); returns its base URL."""
        host, _ = server_addr(self.merged(GLOBAL))
        want = self._hub_port_setting()
        if self.hub and (self.hub.host != host or self.hub.want_port != want):
            self.stop_hub()
        if not self.hub:
            hub = AgentHub(self.wstore, self._hub_endpoint, self.hub_q.put, host, want, self._hub_token())
            port = hub.start()  # OSError (bad host, ...) propagates and leaves no half-started hub behind
            self.hub = hub
            if self.hub.fallback:
                self.flash(f"Agent hub port {want} is in use, using {port} for now: copied MCP configs will not match",
                           self.T["warn"])
        self.hub.tool_wait = self._tool_wait_setting()
        return f"http://{browse_host(host)}:{self.hub.port}"

    def _tool_wait_setting(self):
        v = str(self.s.get("tool_wait", "")).strip()
        return int(v) if v.isdigit() and 5 <= int(v) <= 3600 else DEFAULT_WAIT

    def stop_hub(self):
        if self.hub:
            self.hub.stop()
            self.hub = None

    def _bridge_command(self):
        """(command, leading args) that runs LlamaRunner's stdio MCP bridge."""
        if getattr(sys, "frozen", False):
            return sys.executable, []
        cmd = sys.executable
        con = os.path.join(os.path.dirname(cmd), "python.exe")
        if os.path.basename(cmd).lower() == "pythonw.exe" and os.path.isfile(con):
            cmd = con  # stdio needs the console interpreter
        return cmd, [os.path.join(self.app_dir, "launcher.py")]

    def mcp_client_config(self, nid, kind):
        """Ready-to-paste {"mcpServers": {...}} that gives an external MCP client node `nid`'s ask_<agent> tools."""
        base = self.ensure_hub()
        wf_name, node = self.wstore.active, self._g_node(nid)
        name = "llamarunner-" + "-".join(x for x in (slug(wf_name), slug(node["name"])) if x)
        if kind == "http":
            entry = {"type": "http", "url": f"{base}/mcp/{quote(wf_name, safe='')}/{quote(nid, safe='')}",
                     "headers": {"Authorization": f"Bearer {self.hub.token}"}}
        else:
            cmd, args = self._bridge_command()
            entry = {"command": cmd, "args": args + ["--mcp-bridge", base, wf_name, nid], "env": {"LLR_HUB_TOKEN": self.hub.token}}
        return {"mcpServers": {name: entry}}

    def _hub_endpoint(self, node):
        """Called from hub threads."""
        r = self.runners.get(runner_key(node))
        if r and r.alive() and r.state == "ready":
            return browse_host(r.host), r.port
        return None

    def agent_bridge_entry(self, key):
        """MCP server entry for the runner hosting the active workflow's main node, else None."""
        if not self.multi_mode():
            return None
        wf = self.wstore.wf()
        main = wf["nodes"].get(wf["main"] or "")
        if not main or runner_key(main) != key:
            self.runner(key).bridge = None
            return None
        hub_url = self.ensure_hub()
        cmd, args = self._bridge_command()
        env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
        env["LLR_HUB_TOKEN"] = self.hub.token
        env["LLR_TOOL_WAIT"] = str(BRIDGE_TIMEOUT_MS // 1000 - 60)  # llama-server waits long: no job polling needed
        self.runner(key).bridge = (self.wstore.active, main["id"])
        return {"command": cmd, "args": args + ["--mcp-bridge", hub_url, self.wstore.active, main["id"]],
                "env": env, "timeout_ms": BRIDGE_TIMEOUT_MS}

    # ------------------------------------------------------------------ build
    def _build_graph(self, parent):
        T, F = self.T, self.F
        g = tk.Frame(parent, bg=T["bg"])
        g.grid_rowconfigure(1, weight=1)
        g.grid_columnconfigure(0, weight=1)

        bar = tk.Frame(g, bg=T["bg"])
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        tk.Label(bar, text="Workflow", bg=T["bg"], fg=T["muted"], font=F["small_b"]).pack(side="left", padx=(0, 6))
        self.g_wf_var = tk.StringVar(value=self.wstore.active)
        self.g_wf_combo = self._combo(bar, self.g_wf_var, self.wstore.names(), state="readonly", width=18)
        self.g_wf_combo.pack(side="left")
        self.g_wf_combo.bind("<<ComboboxSelected>>", lambda e: self._g_switch_wf())
        for text, cmd in (("＋", self._g_new_wf_menu), ("✎", self._g_rename_wf), ("\U0001F5D1", self._g_delete_wf)):
            b = self.Btn(bar, text, cmd, T["panel2"], T["hover"], font=F["ui"], padx=8, pady=3)
            b.pack(side="left", padx=(4, 0))
            if cmd == self._g_new_wf_menu:
                self.g_new_btn = b
        self.g_add_btn = self.Btn(bar, "＋ Add agent", self._g_add_menu_btn, T["accent_bg"], "#388bfd", fg="white", font=F["bold"])
        self.g_add_btn.pack(side="left", padx=(14, 0))
        self.Btn(bar, "▶ Start all", self.wf_start_all, T["panel2"], T["hover"], font=F["ui"]).pack(side="left", padx=(6, 0))
        self.Btn(bar, "■ Stop all", self.wf_stop_all, T["panel2"], "#3b1d1f", fg=T["err"], font=F["ui"]).pack(side="left", padx=(6, 0))
        self.Btn(bar, "\U0001F310 Chat (main)", self.wf_open_main, T["panel2"], T["hover"], font=F["ui"]).pack(side="left", padx=(6, 0))
        self.g_info = tk.Label(bar, text="", bg=T["bg"], fg=T["muted"], font=F["small"])
        self.g_info.pack(side="right")

        wrap = tk.Frame(g, bg=T["term"], highlightthickness=1, highlightbackground=T["border"])
        wrap.grid(row=1, column=0, sticky="nsew")
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        c = self.g_canvas = tk.Canvas(wrap, bg=T["term"], highlightthickness=0, bd=0)
        c.grid(row=0, column=0, sticky="nsew")
        c.bind("<Button-1>", self._g_press)
        c.bind("<B1-Motion>", self._g_motion)
        c.bind("<ButtonRelease-1>", self._g_release)
        c.bind("<Double-Button-1>", self._g_double)
        c.bind("<Button-3>", self._g_context)
        c.bind("<Delete>", lambda e: self._g_delete_sel())
        c.bind("<Configure>", lambda e: self._g_draw())
        self.g_menu = tk.Menu(self, tearoff=0, bg=T["panel"], fg=T["text"], activebackground=T["accent_bg"],
                              activeforeground="white", bd=0)

        self._build_inspector(g).grid(row=1, column=1, sticky="ns", padx=(8, 0))

        act = tk.Frame(g, bg=T["term"], highlightthickness=1, highlightbackground=T["border"])
        act.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        act.grid_columnconfigure(0, weight=1)
        self.g_act = tk.Text(act, height=7, bg=T["term"], fg=T["text"], font=F["mono_s"], wrap="word", state="disabled",
                             relief="flat", bd=0, padx=10, pady=6, selectbackground="#264f78")
        sy = ttk.Scrollbar(act, orient="vertical", command=self.g_act.yview)
        self._g_act_follow = True  # stick to the newest entry until the user scrolls up

        def on_scroll(first, last):
            sy.set(first, last)
            self._g_act_follow = float(last) >= 0.999
        self.g_act.config(yscrollcommand=on_scroll)
        self.g_act.grid(row=0, column=0, sticky="ew")
        sy.grid(row=0, column=1, sticky="ns")
        for tag, col in (("muted", T["muted"]), ("ok", T["ok"]), ("err", T["err"]), ("call", T["accent"]), ("warn", T["warn"])):
            self.g_act.tag_config(tag, foreground=col)
        # wrapped lines start under the message, not under the timestamp
        indent = tkfont.Font(font=F["mono_s"]).measure("00:00:00  ")
        self.g_act.tag_config("entry", lmargin2=indent, spacing1=2)
        self._g_activity([("Agent activity appears here.", "muted")])
        self.after(150, self._g_poll)
        return g

    def _build_inspector(self, parent):
        T, F = self.T, self.F
        ins = tk.Frame(parent, bg=T["panel"], width=320, highlightthickness=1, highlightbackground=T["border"])
        ins.pack_propagate(False)
        self.g_help = tk.Label(ins, bg=T["panel"], fg=T["muted"], font=F["small"], justify="left", anchor="nw", wraplength=290, text=(
            "How it works\n\n"
            "• ＋ Add agent places a model from models.ini as a node. The same model can be added several times "
            "with different roles: those nodes share one llama-server unless 'Dedicated instance' is on.\n\n"
            "• Drag from a node's right ● connector onto another node: the first may delegate tasks to the second. "
            "Several connections per node are fine.\n\n"
            "• Click a connection to set its mode: Tool (the agent decides when to call), Pipe (the result always goes on) "
            "or Review (the target checks the result until it approves). Pipe and Review do not depend on the model "
            "choosing to call a tool, so they suit small models.\n\n"
            "• ★ Main is the model you chat with (Chat (main) opens its WebUI). Its server gets an 'agents' MCP server "
            "with one ask_<agent> tool per connection. Enable those tools in the WebUI if it asks.\n\n"
            "• Agents do not see your chat: each call is a fresh conversation with that node's system prompt.\n\n"
            "• Ports: servers get the [*] port, then the next free ones (+1, +2…). Start all loads them one after another.\n\n"
            "Mouse: drag node = move, drag empty space = pan, double-click = log, right-click = menu, Del = delete."))
        self.g_help.pack(fill="both", expand=True, padx=14, pady=12)
        form = self.g_form = tk.Frame(ins, bg=T["panel"])

        def lbl(text):
            tk.Label(form, text=text, bg=T["panel"], fg=T["muted"], font=F["small_b"], anchor="w").pack(fill="x", pady=(8, 2))

        lbl("NAME (tool: ask_<name>)")
        self.gv_name = tk.StringVar()
        e = self._entry(form, self.gv_name)
        e.pack(fill="x", ipady=3)
        e.bind("<Return>", lambda ev: self._g_apply_name())
        e.bind("<FocusOut>", lambda ev: self._g_apply_name())
        lbl("MODEL")
        self.gv_model = tk.StringVar()
        self.g_model_combo = self._combo(form, self.gv_model, [], state="readonly")
        self.g_model_combo.pack(fill="x")
        self.g_model_combo.bind("<<ComboboxSelected>>", lambda ev: self._g_apply_field(model=self.gv_model.get()))
        lbl("ROLE (shown to agents that can call it)")
        self.gv_desc = tk.StringVar()
        self.gv_desc.trace_add("write", lambda *a: self._g_queue_save())
        self._entry(form, self.gv_desc).pack(fill="x", ipady=3)
        lbl("SYSTEM PROMPT")
        self.g_prompt = tk.Text(form, height=9, bg=T["term"], fg=T["text"], insertbackground=T["text"], font=F["ui"], wrap="word",
                                relief="flat", highlightthickness=1, highlightbackground=T["border"], highlightcolor=T["accent"],
                                padx=6, pady=4, undo=True)
        self.g_prompt.pack(fill="both", expand=True)
        self.g_prompt.bind("<KeyRelease>", lambda ev: self._g_queue_save())
        self.gv_ded = tk.IntVar()
        tk.Checkbutton(form, text="Dedicated instance (own process + port, more VRAM)", variable=self.gv_ded,
                       command=lambda: self._g_apply_field(dedicated=bool(self.gv_ded.get())), bg=T["panel"], fg=T["text"],
                       selectcolor=T["panel2"], activebackground=T["panel"], activeforeground=T["text"], font=F["small"], bd=0,
                       highlightthickness=0, cursor="hand2", anchor="w").pack(fill="x", pady=(8, 0))
        self.g_status = tk.Label(form, text="", bg=T["panel"], fg=T["muted"], font=F["small"], anchor="w", justify="left", wraplength=290)
        self.g_status.pack(fill="x", pady=(6, 0))
        for row in ((("★ Set main", self._g_set_main), ("▶ Start", self._g_start_sel), ("■ Stop", self._g_stop_sel)),
                    (("▤ Log", self._g_log_sel), ("\U0001F310 WebUI", self._g_webui_sel), ("\U0001F5D1 Delete", self._g_delete_sel)),
                    (("⎘ MCP stdio", lambda: self._g_copy_mcp("stdio")), ("⎘ MCP HTTP", lambda: self._g_copy_mcp("http")))):
            fr = tk.Frame(form, bg=T["panel"])
            fr.pack(fill="x", pady=(6, 0))
            for text, cmd in row:
                self.Btn(fr, text, cmd, T["panel2"], T["hover"], font=F["small"], padx=8, pady=4).pack(side="left", padx=(0, 4))
        self._build_edge_form(ins)
        return ins

    def _build_edge_form(self, ins):
        """Inspector for a selected connection: how a -> b is used."""
        T, F = self.T, self.F
        ef = self.g_eform = tk.Frame(ins, bg=T["panel"])
        self.g_etitle = tk.Label(ef, text="", bg=T["panel"], fg=T["text"], font=F["bold"], anchor="w", justify="left", wraplength=290)
        self.g_etitle.pack(fill="x", pady=(8, 6))
        tk.Label(ef, text="MODE", bg=T["panel"], fg=T["muted"], font=F["small_b"], anchor="w").pack(fill="x", pady=(4, 2))
        self.gv_mode = tk.StringVar(value="tool")
        self.g_mode_texts = {}
        for mode, title in (("tool", "Tool"), ("pipe", "Pipe"), ("review", "Review")):
            tk.Radiobutton(ef, text=title, value=mode, variable=self.gv_mode, command=self._g_apply_link, bg=T["panel"], fg=T["text"],
                           selectcolor=T["panel2"], activebackground=T["panel"], activeforeground=T["text"], font=F["bold"],
                           bd=0, highlightthickness=0, cursor="hand2", anchor="w").pack(fill="x")
            self.g_mode_texts[mode] = tk.Label(ef, text="", bg=T["panel"], fg=T["muted"], font=F["small"], anchor="w",
                                               justify="left", wraplength=270)
            self.g_mode_texts[mode].pack(fill="x", padx=(22, 0), pady=(0, 6))
        rv = self.g_review_box = tk.Frame(ef, bg=T["panel"])
        tk.Label(rv, text="APPROVE WORD", bg=T["panel"], fg=T["muted"], font=F["small_b"], anchor="w").grid(row=0, column=0, sticky="w")
        tk.Label(rv, text="MAX ROUNDS", bg=T["panel"], fg=T["muted"], font=F["small_b"], anchor="w").grid(row=0, column=1, sticky="w",
                                                                                                           padx=(10, 0))
        self.gv_approve, self.gv_rounds = tk.StringVar(), tk.StringVar()
        ent = self._entry(rv, self.gv_approve, width=16)
        ent.grid(row=1, column=0, sticky="ew", ipady=3)
        for ev in ("<Return>", "<FocusOut>"):
            ent.bind(ev, lambda e: self._g_apply_link())
        sp = tk.Spinbox(rv, from_=1, to=MAX_ROUNDS, textvariable=self.gv_rounds, width=5, command=self._g_apply_link, bg=T["panel"],
                        fg=T["text"], buttonbackground=T["panel2"], insertbackground=T["text"], relief="flat", font=F["ui"],
                        highlightthickness=1, highlightbackground=T["border"], highlightcolor=T["accent"])
        sp.grid(row=1, column=1, sticky="w", padx=(10, 0), ipady=2)
        for ev in ("<Return>", "<FocusOut>"):
            sp.bind(ev, lambda e: self._g_apply_link())
        self.g_ehint = tk.Label(ef, text="", bg=T["panel"], fg=T["warn"], font=F["small"], anchor="w", justify="left", wraplength=290)
        self.g_ehint.pack(fill="x", pady=(10, 0), side="bottom")
        self.Btn(ef, "\U0001F5D1 Delete connection", self._g_delete_sel, T["panel2"], "#3b1d1f", fg=T["err"], font=F["small"],
                 padx=8, pady=4).pack(anchor="w", pady=(12, 0), side="bottom")

    def _g_sel_edge(self):
        if not (self.g_sel and self.g_sel[0] == "edge"):
            return None
        a, b = self.g_sel[1]
        wf = self.wstore.wf()
        return (a, b) if [a, b] in wf["edges"] else None

    def _g_load_edge(self):
        e = self._g_sel_edge()
        if not e:
            return
        a, b = e
        wf = self.wstore.wf()
        an, bn = wf["nodes"][a]["name"], wf["nodes"][b]["name"]
        o = link_opts(wf, a, b)
        self._g_loading = True
        self.g_etitle.config(text=f"{an}  →  {bn}")
        self.gv_mode.set(o["mode"])
        self.gv_approve.set(o["approve"])
        self.gv_rounds.set(str(o["rounds"]))
        self._g_loading = False
        self.g_mode_texts["tool"].config(text=f"{an} gets an {tool_name(wf['nodes'][b])} tool and decides itself when to use it.")
        self.g_mode_texts["pipe"].config(text=f"{an}'s finished result always goes to {bn}; {bn}'s output is what {an}'s caller gets.")
        self.g_mode_texts["review"].config(text=f"{bn} always checks {an}'s result. Unless {bn} answers with the approve word, "
                                                f"{an} gets the notes and revises, up to the max rounds. The caller gets {an}'s final result.")
        if o["mode"] == "review":
            self.g_review_box.pack(fill="x", pady=(2, 0), after=self.g_mode_texts["review"])
        else:
            self.g_review_box.pack_forget()
        hint = ""
        if o["mode"] != "tool" and wf["main"] == a:
            hint = (f"{an} is the main node. Pipe and Review run only when the hub runs {an} as an agent, "
                    "not while you chat with it directly. Use them between agents.")
        self.g_ehint.config(text=hint)

    def _g_apply_link(self):
        e = self._g_sel_edge()
        if not e or self._g_loading:
            return
        try:
            rounds = int(self.gv_rounds.get())
        except ValueError:
            rounds = None
        kw = {"mode": self.gv_mode.get(), "approve": self.gv_approve.get().strip()}
        if rounds:
            kw["rounds"] = rounds
        self.wstore.set_link(*e, **kw)
        self._g_save()
        self._g_load_edge()
        self._g_draw()

    # ------------------------------------------------------------------ helpers
    def _g_node(self, nid):
        return self.wstore.wf()["nodes"].get(nid)

    def _g_sel_node(self):
        return self._g_node(self.g_sel[1]) if self.g_sel and self.g_sel[0] == "node" else None

    def _g_runner(self, node):
        return self.runners.get(runner_key(node))

    def _g_leave_form(self):
        """Commit pending inspector edits and detach the form from its node. Must run BEFORE the active workflow
        changes: node ids repeat across workflows (n1, n2, ...), so a late flush would write into the wrong node."""
        self._g_apply_name()
        self._g_flush_save()
        self.g_form_nid = None
        self.g_sel = None

    def _g_stop_orphans(self):
        """Stop running dedicated instances ('model#node') that no node of any workflow refers to any more: they have
        no sidebar entry and no graph node, so nothing else could stop them."""
        used = {runner_key(n) for wf in self.wstore.data["workflows"].values() for n in wf["nodes"].values()}
        for k, r in list(self.runners.items()):
            if "#" in k and k not in used and (r.alive() or r.state == "waiting"):
                self.stop(k)

    def _g_save(self):
        try:
            self.wstore.save()
        except OSError as e:
            self.flash(f"Cannot save workflows: {e}", self.T["err"])

    def _g_activity(self, parts):
        t = self.g_act
        follow = self._g_act_follow  # yview() is unreliable here: wrapped lines are laid out lazily
        t.config(state="normal")
        if t.index("end-1c") != "1.0":
            t.insert("end", "\n", "entry")
        for text, tag in parts:
            t.insert("end", text, ("entry", tag) if tag else "entry")
        if int(t.index("end-1c").split(".")[0]) > 400:
            t.delete("1.0", "101.0")
        if follow:
            t.yview_moveto(1.0)
        t.config(state="disabled")

    def _g_hit(self, x, y):
        """('out'|'node', nid) or ('edge', (a, b)) of the top item under canvas point x, y; nodes win over edges."""
        c = self.g_canvas
        edge = None
        for it in reversed(c.find_overlapping(x - 4, y - 4, x + 4, y + 4)):
            tags = c.gettags(it)
            nid = next((t[2:] for t in tags if t.startswith("n:")), None)
            if nid:
                return ("out" if "out" in tags else "node", nid)
            eid = next((t[2:] for t in tags if t.startswith("e:")), None)
            if eid and not edge:
                edge = ("edge", tuple(eid.split(">", 1)))
        return edge

    # ------------------------------------------------------------------ drawing
    def _g_draw(self):
        if not hasattr(self, "g_canvas"):
            return
        T, F, c = self.T, self.F, self.g_canvas
        self._g_draw_job = None
        c.delete("all")
        wf = self.wstore.wf()
        name = self.wstore.active
        nodes = wf["nodes"]
        have = set(self.doc.names())
        key_count = {}
        for o in nodes.values():
            key_count[runner_key(o)] = key_count.get(runner_key(o), 0) + 1
        busy = {b for (w, a, b), n in self.g_active.items() if w == name and n > 0}
        for a, b in wf["edges"]:
            na, nb = nodes[a], nodes[b]
            x1, y1 = na["x"] + NW, na["y"] + NH / 2
            x2, y2 = nb["x"] - PORT_R, nb["y"] + NH / 2
            # forward edges bend with the gap; backward edges get a bounded loop so they stay near the nodes
            dx = max(50, (x2 - x1) / 2) if x2 >= x1 else 70 + min(90, (x1 - x2) / 6)
            active = self.g_active.get((name, a, b), 0) > 0
            sel = self.g_sel == ("edge", (a, b))
            o = link_opts(wf, a, b)
            base = {"tool": "#4b5563", "pipe": "#2f6f4a", "review": "#7a5a1e"}[o["mode"]]
            col = T["warn"] if sel else T["accent"] if active else base
            etag = ("edge", f"e:{a}>{b}")
            c.create_line(x1, y1, x1 + dx, y1, x2 - dx, y2, x2, y2, smooth=True, splinesteps=30, arrow="last",
                          arrowshape=(10, 12, 4), width=3 if (active or sel) else 2, fill=col, tags=etag,
                          dash=(6, 4) if o["mode"] == "review" else None)
            if o["mode"] != "tool":
                # label at the curve's midpoint (cubic Bezier, t = 0.5); also a bigger click target
                mx, my = (x1 + 3 * (x1 + dx) + 3 * (x2 - dx) + x2) / 8, (y1 + 3 * y1 + 3 * y2 + y2) / 8
                text = "pipe" if o["mode"] == "pipe" else f"review ×{o['rounds']}"
                t_id = c.create_text(mx, my, text=text, fill=T["warn"] if sel else T["text"], font=F["small"], tags=etag)
                x0, y0, x9, y9 = c.bbox(t_id)
                bg = _rrect(c, x0 - 6, y0 - 2, x9 + 6, y9 + 2, 6, fill=T["panel2"], outline=col, tags=etag)
                c.tag_raise(t_id, bg)
        for nid, n in nodes.items():
            x, y = n["x"], n["y"]
            tag = ("node", f"n:{nid}")
            r = self._g_runner(n)
            st = r.state if r else "idle"
            alive = bool(r and r.alive())
            missing = n["model"] not in have
            sel = self.g_sel == ("node", nid)
            outline = T["accent"] if sel else T["warn"] if nid in busy else T["border"]
            _rrect(c, x, y, x + NW, y + NH, 12, fill=T["panel"], outline=outline, width=2 if (sel or nid in busy) else 1, tags=tag)
            dot = {"ready": T["ok"], "loading": T["warn"], "failed": T["err"]}.get(st if alive or st == "failed" else "idle", T["border"])
            c.create_oval(x + 12, y + 14, x + 22, y + 24, fill=dot, outline="", tags=tag)
            star = "★ " if wf["main"] == nid else ""
            c.create_text(x + 30, y + 19, text=_short(star + n["name"], 24), anchor="w", fill=T["text"], font=F["bold"], tags=tag)
            c.create_text(x + 12, y + 41, text=_short(("⚠ missing: " if missing else "") + n["model"], 32), anchor="w",
                          fill=T["err"] if missing else T["muted"], font=F["small"], tags=tag)
            if alive:
                info = ("ready" if st == "ready" else "loading…") + f"  :{r.port}"
                if wf["main"] == nid and getattr(r, "bridge", None) != (name, nid):
                    info += "  · restart to attach agents"
            elif st == "failed":
                info = "failed – double-click for log"
            else:
                info = "stopped"
            if n.get("dedicated"):
                info += "  · dedicated"
            elif key_count.get(runner_key(n), 0) > 1:
                info += "  · shared"
            c.create_text(x + 12, y + 61, text=_short(info, 40), anchor="w", fill=T["muted"], font=F["small"], tags=tag)
            c.create_oval(x - PORT_R, y + NH / 2 - PORT_R, x + PORT_R, y + NH / 2 + PORT_R, fill=T["panel2"], outline=T["border"], tags=tag)
            c.create_oval(x + NW - PORT_R, y + NH / 2 - PORT_R, x + NW + PORT_R, y + NH / 2 + PORT_R, fill=T["accent_bg"],
                          outline=T["accent"], tags=("node", "out", f"n:{nid}"))
        if not nodes:
            w, h = max(c.winfo_width(), 400), max(c.winfo_height(), 300)
            c.create_text(c.canvasx(w / 2), c.canvasy(h / 2), fill=T["muted"], font=F["ui"], justify="center",
                          text="No agents yet.\n＋ Add agent (or right-click here) to place a model from models.ini.")
        if self.g_drag and self.g_drag[0] == "link":
            _, a, mx, my = self.g_drag
            na = nodes.get(a)
            if na:
                c.create_line(na["x"] + NW, na["y"] + NH / 2, mx, my, fill=T["accent"], width=2, dash=(4, 3), arrow="last")

    def _g_draw_soon(self):
        """Redraw once when Tk is idle: mouse motion fires far faster than a full redraw needs."""
        if not getattr(self, "_g_draw_job", None):
            self._g_draw_job = self.after_idle(self._g_draw)

    # ------------------------------------------------------------------ mouse
    def _g_xy(self, e):
        return self.g_canvas.canvasx(e.x), self.g_canvas.canvasy(e.y)

    def _g_press(self, e):
        self.g_canvas.focus_set()
        x, y = self._g_xy(e)
        hit = self._g_hit(x, y)
        if hit and hit[0] == "out":
            self.g_drag = ("link", hit[1], x, y)
        elif hit and hit[0] == "node":
            n = self._g_node(hit[1])
            self._g_select(("node", hit[1]))
            self.g_drag = ("move", hit[1], x - n["x"], y - n["y"], False)
        elif hit:
            self._g_select(hit)
            self.g_drag = None
        else:
            self._g_select(None)
            self.g_canvas.scan_mark(e.x, e.y)
            self.g_drag = ("pan",)
        self._g_draw()

    def _g_motion(self, e):
        d = self.g_drag
        if not d:
            return
        x, y = self._g_xy(e)
        if d[0] == "pan":
            self.g_canvas.scan_dragto(e.x, e.y, gain=1)
            return
        if d[0] == "move":
            n = self._g_node(d[1])
            if n:
                n["x"], n["y"] = int(x - d[2]), int(y - d[3])
                self.g_drag = d[:4] + (True,)
        elif d[0] == "link":
            self.g_drag = ("link", d[1], x, y)
        self._g_draw_soon()

    def _g_release(self, e):
        d, self.g_drag = self.g_drag, None
        if not d:
            return
        if d[0] == "move" and d[4]:
            self._g_save()
        elif d[0] == "link":
            x, y = self._g_xy(e)
            hit = self._g_hit(x, y)
            if hit and hit[0] in ("node", "out") and hit[1] != d[1]:
                if self.wstore.add_edge(d[1], hit[1]):
                    self._g_save()
                    a, b = self._g_node(d[1]), self._g_node(hit[1])
                    self.flash(f"{a['name']} can now call {b['name']} ({tool_name(b)})")
        self._g_draw()

    def _g_double(self, e):
        hit = self._g_hit(*self._g_xy(e))
        if hit and hit[0] in ("node", "out"):
            self._g_select(("node", hit[1]))
            self._g_log_sel()

    def _g_context(self, e):
        x, y = self._g_xy(e)
        hit = self._g_hit(x, y)
        m = self.g_menu
        m.delete(0, "end")
        if hit and hit[0] in ("node", "out"):
            self._g_select(("node", hit[1]))
            for label, cmd in (("★ Set as main", self._g_set_main), ("Start", self._g_start_sel), ("Stop", self._g_stop_sel),
                               ("Show log", self._g_log_sel), ("Open WebUI", self._g_webui_sel), (None, None),
                               ("Copy MCP config (stdio)", lambda: self._g_copy_mcp("stdio")),
                               ("Copy MCP config (HTTP)", lambda: self._g_copy_mcp("http")), (None, None),
                               ("Duplicate", self._g_duplicate_sel), ("Delete", self._g_delete_sel)):
                m.add_separator() if label is None else m.add_command(label=label, command=cmd)
        elif hit and hit[0] == "edge":
            self._g_select(hit)
            m.add_command(label="Delete connection", command=self._g_delete_sel)
        else:
            self._g_fill_add_menu(m, x - NW / 2, y - NH / 2)
        self._g_draw()
        m.tk_popup(e.x_root, e.y_root)

    # ------------------------------------------------------------------ selection / inspector
    def _g_form_node(self):
        return self._g_node(self.g_form_nid) if self.g_form_nid else None

    def _g_select(self, sel):
        self._g_apply_name()
        self._g_flush_save()
        self.g_sel = sel
        n = self._g_sel_node()
        self.g_form_nid = n["id"] if n else None
        self.g_eform.pack_forget()
        if self._g_sel_edge():
            self.g_form.pack_forget()
            self.g_help.pack_forget()
            self.g_eform.pack(fill="both", expand=True, padx=14, pady=(4, 12))
            self._g_load_edge()
            return
        if not n:
            self.g_form.pack_forget()
            self.g_help.pack(fill="both", expand=True, padx=14, pady=12)
            return
        self.g_help.pack_forget()
        self.g_form.pack(fill="both", expand=True, padx=14, pady=(4, 12))
        self._g_loading = True
        self.gv_name.set(n["name"])
        self.g_model_combo.config(values=self.model_names())
        self.gv_model.set(n["model"])
        self.gv_desc.set(n.get("description", ""))
        self.g_prompt.delete("1.0", "end")
        self.g_prompt.insert("1.0", n.get("system_prompt", ""))
        self.g_prompt.edit_reset()
        self.gv_ded.set(1 if n.get("dedicated") else 0)
        self._g_loading = False
        self._g_status()

    def _g_status(self):
        n = self._g_sel_node()
        if not n:
            return
        wf = self.wstore.wf()
        out = {"tool": [], "pipe": [], "review": []}
        for a, b in wf["edges"]:
            if a == n["id"]:
                out[link_opts(wf, a, b)["mode"]].append(wf["nodes"][b]["name"])
        callers = [wf["nodes"][a]["name"] for a, b in wf["edges"] if b == n["id"] and link_opts(wf, a, b)["mode"] == "tool"]
        r = self._g_runner(n)
        run = f"running on :{r.port}" if r and r.alive() else "not running"
        lines = [f"Server: {runner_key(n)} – {run}", f"Can call: {', '.join(out['tool']) or 'nobody'}"]
        if out["review"]:
            lines.append(f"Reviewed by: {', '.join(out['review'])}")
        if out["pipe"]:
            lines.append(f"Passes result to: {', '.join(out['pipe'])}")
        lines.append(f"Called by: {', '.join(callers) or 'nobody'}")
        if wf["main"] == n["id"]:
            lines.append("Main: when you chat with it, set this system prompt in your chat client (WebUI Settings or the "
                         "external client); here it applies only when another agent calls it.")
        self.g_status.config(text="\n".join(lines))

    def _g_queue_save(self):
        if self._g_loading or not self._g_form_node():
            return
        if self._g_save_job:
            self.after_cancel(self._g_save_job)
        self._g_save_job = self.after(500, self._g_flush_save)

    def _g_flush_save(self):
        if self._g_save_job:
            self.after_cancel(self._g_save_job)
            self._g_save_job = None
        n = self._g_form_node()
        if not n or self._g_loading:
            return
        desc, prompt = self.gv_desc.get().strip(), self.g_prompt.get("1.0", "end-1c")
        if desc != n.get("description", "") or prompt != n.get("system_prompt", ""):
            self.wstore.update_node(n["id"], description=desc, system_prompt=prompt)
            self._g_save()

    def _g_apply_field(self, **kw):
        n = self._g_form_node()
        if not n or self._g_loading:
            return
        self.wstore.update_node(n["id"], **kw)
        self._g_save()
        if "model" in kw or "dedicated" in kw:
            self._g_stop_orphans()
        self._g_status()
        self._g_draw()

    def _g_apply_name(self):
        n = self._g_form_node()
        if not n or self._g_loading:
            return
        new = self.gv_name.get().strip()
        if new == n["name"]:
            return
        clash = any(slug(o["name"]) == slug(new) for o in self.wstore.wf()["nodes"].values() if o["id"] != n["id"])
        if not slug(new) or clash:
            self.flash("Name must be unique and contain letters or digits", self.T["err"])
            self.gv_name.set(n["name"])
            return
        self._g_apply_field(name=new)

    # ------------------------------------------------------------------ node actions
    def _g_fill_add_menu(self, m, x, y):
        names = self.model_names()
        if not names:
            m.add_command(label="No models in models.ini", state="disabled")
        for mn in names:
            m.add_command(label=f"Add agent: {mn}", command=lambda mn=mn: self._g_add(mn, x, y))

    def _g_add_menu_btn(self):
        c = self.g_canvas
        n = len(self.wstore.wf()["nodes"])
        x = c.canvasx(40) + (n % 4) * (NW + 60)
        y = c.canvasy(30) + (n // 4) * (NH + 50)
        m = self.g_menu
        m.delete(0, "end")
        self._g_fill_add_menu(m, x, y)
        b = self.g_add_btn
        m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def _g_add(self, model, x, y):
        nid = self.wstore.add_node(model, max(10, x), max(10, y))
        self._g_save()
        self._g_select(("node", nid))
        self._g_draw()

    def _g_duplicate_sel(self):
        n = self._g_sel_node()
        if not n:
            return
        nid = self.wstore.add_node(n["model"], n["x"] + 30, n["y"] + NH + 30)
        self.wstore.update_node(nid, name=self.wstore.unique_name(n["name"]), description=n.get("description", ""),
                                system_prompt=n.get("system_prompt", ""))
        self._g_save()
        self._g_select(("node", nid))
        self._g_draw()

    def _g_delete_sel(self):
        s = self.g_sel
        if not s:
            return
        if s[0] == "edge":
            self.wstore.delete_edge(*s[1])
        else:
            n = self._g_node(s[1])
            note = "its dedicated server is stopped" if n.get("dedicated") else "its server keeps running"
            if not messagebox.askyesno("Delete agent", f"Remove '{n['name']}' from this workflow?\n({note})"):
                return
            self.g_form_nid = None
            self.wstore.delete_node(s[1])
        self._g_save()
        self._g_stop_orphans()
        self._g_select(None)
        self._g_draw()

    def _g_set_main(self):
        n = self._g_sel_node()
        if n:
            self.wstore.set_main(n["id"])
            self._g_save()
            self._g_draw()
            r = self._g_runner(n)
            if r and r.alive():
                self.flash("Restart this server to attach the agents MCP server", self.T["warn"])

    def _g_start_sel(self):
        n = self._g_sel_node()
        if n:
            self._g_start_node(n)

    def _g_start_node(self, n):
        if not self.multi_mode() and self.running_count() and not (self._g_runner(n) and self._g_runner(n).alive()):
            if not messagebox.askyesno("models-max = 1", "[*] models-max = 1 allows one server at a time, so the running one "
                                       "will be stopped.\nSet models-max to 0 (unlimited) or higher to run agents side by side.\n\nContinue?"):
                return
        self.start(runner_key(n), n["model"])
        self._g_draw()

    def _g_stop_sel(self):
        n = self._g_sel_node()
        if n:
            self.stop(runner_key(n))

    def _g_log_sel(self):
        n = self._g_sel_node()
        if n:
            self.runner(runner_key(n), n["model"])
            self.show_log(runner_key(n))

    def _g_copy_mcp(self, kind):
        """Clipboard: MCP config that lets another chat client act as this node (its connections become tools)."""
        n = self._g_sel_node()
        if not n:
            return
        try:
            cfg = self.mcp_client_config(n["id"], kind)
        except OSError as e:
            self.flash(f"Agent hub could not start: {e}", self.T["err"])
            return
        self.clipboard_clear()
        self.clipboard_append(json.dumps(cfg, indent=2))
        wf = self.wstore.wf()
        if not any(a == n["id"] and link_opts(wf, a, b)["mode"] == "tool" for a, b in wf["edges"]):
            self.flash(f"Copied, but '{n['name']}' has no outgoing connections, so the client will see no tools", self.T["warn"])
        else:
            self.flash(f"MCP config ({kind}) for '{n['name']}' copied: the client gets its ask_<agent> tools")

    def _g_webui_sel(self):
        n = self._g_sel_node()
        r = self._g_runner(n) if n else None
        if r and r.alive():
            open_url(f"http://{browse_host(r.host)}:{r.port}")
        else:
            self.flash("That agent's server is not running", self.T["warn"])

    # ------------------------------------------------------------------ workflows
    def _g_refresh_wf_combo(self):
        self.g_wf_combo.config(values=self.wstore.names())
        self.g_wf_var.set(self.wstore.active)

    def _g_switch_wf(self):
        self._g_leave_form()
        self.wstore.set_active(self.g_wf_var.get())
        self._g_save()
        self._g_select(None)
        self._g_draw()

    def _g_ask_wf_name(self, title, initial):
        name = ask_text(self, self.T, self.F, title, "Workflow name:", initial)
        if not name:
            return None
        if name in self.wstore.names() and name != initial:
            messagebox.showerror("Name taken", f"A workflow named '{name}' already exists.")
            return None
        return name

    def _g_new_wf_menu(self):
        m = self.g_menu
        m.delete(0, "end")
        m.add_command(label="Blank workflow…", command=self._g_new_wf)
        ex = self.wstore.examples()
        if ex:
            m.add_separator()
            for name in ex:
                m.add_command(label=f"Example: {name}", command=lambda n=name: self._g_add_example(n))
        b = self.g_new_btn
        m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def _g_new_wf(self):
        name = self._g_ask_wf_name("New workflow", "")
        if name:
            self._g_leave_form()
            self.wstore.add_workflow(name)
            self._g_save()
            self._g_refresh_wf_combo()
            self._g_select(None)
            self._g_draw()

    def _g_add_example(self, name):
        wf = self.wstore.examples().get(name)
        if not wf:
            return
        self._g_leave_form()
        used = self.wstore.import_workflow(name, wf)
        self._g_fix_models()
        self._g_save()
        self._g_refresh_wf_combo()
        self._g_select(None)
        self._g_draw()
        self.flash(f"Added example workflow '{used}'. Set the main node's system prompt in your chat client too.")

    def _g_fix_models(self):
        """Example nodes name a model that may not exist here: use the last-used (or first) model instead."""
        names = self.model_names()
        if not self.wstore.unfixed or not names:
            return 0
        last = self.s.get("last_model")
        return self.wstore.fix_models(set(names), last if last in names else names[0])

    def _g_rename_wf(self):
        old = self.wstore.active
        name = self._g_ask_wf_name("Rename workflow", old)
        if name and name != old:
            self.wstore.rename_workflow(old, name)
            self._g_save()
            self._g_refresh_wf_combo()
            self.flash("Renamed. Restart the main server so its agents tool points at the new name", self.T["warn"])

    def _g_delete_wf(self):
        if not messagebox.askyesno("Delete workflow", f"Delete workflow '{self.wstore.active}'?\n"
                                   "(shared servers keep running; its dedicated instances are stopped)"):
            return
        self._g_leave_form()
        self.wstore.delete_workflow(self.wstore.active)
        self._g_save()
        self._g_stop_orphans()
        self._g_refresh_wf_combo()
        self._g_select(None)
        self._g_draw()

    def _wf_keys(self):
        """Unique (runner key, model) of the active workflow, main node first."""
        wf = self.wstore.wf()
        order = ([wf["main"]] if wf["main"] else []) + [nid for nid in wf["nodes"] if nid != wf["main"]]
        seen, out = set(), []
        for nid in order:
            n = wf["nodes"][nid]
            k = runner_key(n)
            if k not in seen:
                seen.add(k)
                out.append((k, n["model"]))
        return out

    def wf_start_all(self):
        keys = self._wf_keys()
        if not keys:
            self.flash("Add agents first", self.T["warn"])
            return
        if not self.multi_mode():
            messagebox.showinfo("models-max = 1", "[*] models-max = 1 allows one server at a time.\n"
                                "Set models-max = 0 (unlimited) or to the number of servers you need, then try again.")
            return
        todo = [(k, m) for k, m in keys if not (self.runners.get(k) and self.runners[k].alive())]
        cap = self.models_max()
        if cap and self.running_count() + len(todo) > cap and not messagebox.askyesno(
                "models-max", f"This needs {self.running_count() + len(todo)} servers but models-max = {cap}.\n"
                              "Start as many as fit?"):
            return
        missing = [m for _k, m in todo if not self.doc.has(m)]
        if missing:
            messagebox.showerror("Missing model", "Not in models.ini: " + ", ".join(sorted(set(missing))))
            return
        self.g_queue, self.g_started = todo, set()
        self._g_activity([(time.strftime("%H:%M:%S  "), "muted"), (f"starting {len(todo)} server(s) one after another", "call")])
        self._g_next_start()

    def _g_next_start(self):
        """Load servers one at a time so each sees the VRAM left by the previous one (matters with fit = on)."""
        while self.g_queue:
            key, model = self.g_queue[0]
            r = self.runners.get(key)
            if key in self.g_started:
                if r and r.alive() and r.state == "loading":
                    return                      # still loading: wait
                self.g_queue.pop(0)             # ready, failed or stopped: move on
                continue
            if r and r.alive():
                self.g_queue.pop(0)
                continue
            cap = self.models_max()
            if cap and self.running_count() >= cap:
                self.g_queue = []
                self.flash(f"models-max = {cap} reached", self.T["warn"])
                return
            self.g_started.add(key)
            self.start(key, model)
            return

    def wf_stop_all(self):
        self.g_queue = []
        for k, _m in self._wf_keys():
            r = self.runners.get(k)
            if r and (r.alive() or r.state == "waiting"):
                self.stop(k)
        self._g_stop_orphans()

    def wf_open_main(self):
        wf = self.wstore.wf()
        n = wf["nodes"].get(wf["main"] or "")
        if not n:
            self.flash("No main node in this workflow", self.T["warn"])
            return
        r = self._g_runner(n)
        if not (r and r.alive()):
            self.flash(f"Main node '{n['name']}' is not running", self.T["warn"])
            return
        open_url(f"http://{browse_host(r.host)}:{r.port}")

    # ------------------------------------------------------------------ polling
    def _g_poll(self):
        try:
            changed = False
            try:
                for _ in range(200):
                    ev = self.hub_q.get_nowait()
                    self._g_event(ev)
                    changed = True
            except queue.Empty:
                pass
            if self.g_queue:
                self._g_next_start()
            sig = tuple(sorted((k, r.state, str(r.port), r.alive()) for k, r in list(self.runners.items())))
            if sig != self.g_sig:
                self.g_sig = sig
                changed = True
                n = sum(1 for _k, _s, _p, a in sig if a)
                if n >= 2 > self.g_runcount and self.multi_mode():
                    self.set_console_mode("graph")
                self.g_runcount = n
            self._g_poll_n += 1
            if self.wstore.unfixed and self.model_names():
                # first run with the bundled examples: match their models to this models.ini, then save
                self._g_fix_models()
                self._g_save()
                changed = True
            if self._g_poll_n % 7 == 0:
                self._sync_console_mode()
                av = getattr(self, "agentic_var", None)
                if av is not None and av.get() != (1 if self.multi_mode() else 0):
                    av.set(1 if self.multi_mode() else 0)  # follows models.ini edits made elsewhere
                if self.multi_mode():
                    try:
                        self.ensure_hub()  # keep the hub up so external MCP clients work without a main server
                    except OSError as e:
                        if self._g_poll_n % 140 == 0:
                            self.flash(f"Agent hub could not start: {e}", self.T["err"])
                elif self.hub:
                    self.stop_hub()  # agentic mode off (also via a models.ini edit elsewhere): stop listening
                g = self.doc.dict(GLOBAL) if self.doc.has(GLOBAL) else {}
                mm = self.models_max()
                self.g_info.config(text=f"models-max {mm or INF}  ·  ports from {unquote(g.get('port', '')) or '8080'}"
                                        + ("" if self.multi_mode() else "  ·  one at a time")
                                        + (f"  ·  ⚠ {self.wstore.error}" if self.wstore.error else ""),
                                   fg=self.T["warn"] if not self.multi_mode() or self.wstore.error else self.T["muted"])
            if changed and self.tab == "console" and self.g_canvas.winfo_ismapped() and not self.g_drag:
                self._g_draw()
                self._g_status()
        finally:
            self.after(150, self._g_poll)

    def _g_event(self, ev):
        nodes = (self.wstore.data["workflows"].get(ev["wf"]) or {}).get("nodes", {})
        nm = lambda nid: nodes.get(nid, {}).get("name", nid)
        ts = time.strftime("%H:%M:%S  ")
        if ev["kind"] == "warn":
            self._g_activity([(ts, "muted"), ("⚠ " + ev["text"], "err")])
            return
        if ev["kind"] == "info":
            self._g_activity([(ts, "muted"), ("ℹ " + ev["text"], "warn")])
            return
        k = (ev["wf"], ev["from"], ev["to"])
        if ev["kind"] == "start":
            self.g_active[k] = self.g_active.get(k, 0) + 1
            via = f"[{ev['via']}] " if ev.get("via") else ""
            self._g_activity([(ts, "muted"), (f"{nm(ev['from'])} → {nm(ev['to'])} {via} ", "call"), (_short(ev["text"], 600), None)])
        else:
            self.g_active[k] = max(0, self.g_active.get(k, 0) - 1)
            via = f"[{ev['via']}] " if ev.get("via") else ""
            self._g_activity([(ts, "muted"), (f"{nm(ev['to'])} → {nm(ev['from'])} {via} ", "err" if ev["error"] else "ok"),
                              (("✗" if ev["error"] else "✓") + f" {ev['secs']:.1f}s  ", "muted"), (_short(ev["text"], 600), None)])
