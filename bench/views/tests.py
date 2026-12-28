"""Tests tab: which tests to run, their values, the shared parameters and the resulting commands."""
import subprocess
import tkinter as tk
from tkinter import ttk

from bench.cmdline import build_plan, count_measurements
from bench.constants import CUSTOM_KEYS, INHERIT, PARAM, PARAMS, TEST, TESTS
from bench.models_ini import inherited
from bench.settings_store import check_sweep, default_cfg, enabled_tests, norm
from bench.widgets import CheckBox, ScrollFrame, ValueChips

NARROW = 820  # px: below this the test cards use one column and the parameters three


class TestsMixin:
    """Tests tab."""
    def _entry(self, parent, var, **kw):
        T = self.T
        return tk.Entry(parent, textvariable=var, bg=T["bg"], fg=T["text"], insertbackground=T["text"], relief="flat",
                        font=self.F["ui"], highlightthickness=1, highlightbackground=T["border"], highlightcolor=T["accent"], **kw)

    def _section(self, parent, text, row, buttons=()):
        T, F = self.T, self.F
        hd = tk.Frame(parent, bg=T["bg"])
        hd.grid(row=row, column=0, sticky="ew", padx=18, pady=(0 if row == 0 else 14, 6))
        tk.Label(hd, text=text, bg=T["bg"], fg=T["muted"], font=F["small_b"], anchor="w").pack(side="left")
        for label, cmd in buttons:
            self.Btn(hd, label, cmd, T["panel2"], T["hover"], font=F["small"], padx=8, pady=2).pack(side="right", padx=(6, 0))
        return hd

    def _build_tests(self):
        T, F = self.T, self.F
        page = ScrollFrame(self, T["bg"])
        body = page.body
        body.grid_columnconfigure(0, weight=1)

        self._section(body, "TESTS  \u00B7  tick what to run, click a value to add or remove it", 0)
        self.cards_box = tk.Frame(body, bg=T["bg"])
        self.cards_box.grid(row=1, column=0, sticky="ew", padx=(18, 12))
        self.cards, self.chip_edits = {}, []
        for t in TESTS:
            self.cards[t.key] = self._test_card(self.cards_box, t)

        self._section(body, "PARAMETERS  \u00B7  used by every test unless the test varies them; a comma list tries every value", 2,
                      (("Reset", self.reset_params), ("Use the model's own values", self.inherit_params)))
        box = tk.Frame(body, bg=T["panel"], highlightthickness=1, highlightbackground=T["border"])
        box.grid(row=3, column=0, sticky="ew", padx=18)
        self.param_grid = tk.Frame(box, bg=T["panel"])
        self.param_grid.pack(fill="x", padx=(12, 4), pady=(10, 4))
        self.param_cells = [self._param_cell(self.param_grid, p) for p in PARAMS]
        ex = tk.Frame(box, bg=T["panel"])
        ex.pack(fill="x", padx=12, pady=(0, 12))
        self._field_head(ex, ("bench", "extra-args"), "Extra llama-bench arguments",
                         "Appended to every command as typed, for example --no-warmup")
        self.fields[("bench", "extra-args")] = w = self._entry(ex, self.vars[("bench", "extra-args")])
        w.pack(fill="x", ipady=3)

        hd = self._section(body, "RUN PLAN", 4, (("Copy commands", self.copy_commands),))
        self.plan_lbl = tk.Label(hd, text="", bg=T["bg"], fg=T["text"], font=F["small"], anchor="w")
        self.plan_lbl.pack(side="left", padx=10)
        pv = tk.Frame(body, bg=T["panel"], highlightthickness=1, highlightbackground=T["border"])
        pv.grid(row=5, column=0, sticky="ew", padx=18, pady=(0, 14))
        self.plan_txt = tk.Text(pv, bg=T["panel"], fg=T["muted"], font=F["mono_s"], wrap="word", relief="flat", bd=0, padx=10,
                                pady=8, height=1, state="disabled", selectbackground="#264f78", spacing3=3)
        self.plan_txt.tag_config("name", foreground=T["accent"])
        self.plan_txt.pack(fill="x")
        self.plan_txt.bind("<Configure>", lambda e: self._fit_plan())
        self.cols = None
        body.bind("<Configure>", self._layout_tests, add="+")
        return page

    # -- test cards --
    def _test_card(self, parent, t):
        T, F = self.T, self.F
        card = tk.Frame(parent, bg=T["panel"], highlightthickness=1, highlightbackground=T["border"])
        head = tk.Frame(card, bg=T["panel"], cursor="hand2")
        head.pack(fill="x", padx=12, pady=9)
        box = CheckBox(head, T, T["panel"])
        box.pack(side="left", padx=(0, 10))
        title = tk.Label(head, text=t.title, bg=T["panel"], fg=T["text"], font=F["bold"], cursor="hand2")
        title.pack(side="left")
        desc = tk.Label(head, text=t.desc, bg=T["panel"], fg=T["muted"], font=F["small"], anchor="w", cursor="hand2")
        desc.pack(side="left", padx=10, pady=(2, 0))
        for w in (head, box, title, desc):
            w.bind("<Button-1>", lambda e, k=t.key: self.toggle_test(k))
        c = {"card": card, "box": box, "body": None}
        if t.lists:
            c["body"] = body = tk.Frame(card, bg=T["panel"])
            body.grid_columnconfigure(1, weight=1)
            r = 0
            if t.key == "custom":
                tk.Label(body, text="Parameter", bg=T["panel"], fg=T["muted"], font=F["small"], anchor="w").grid(
                    row=0, column=0, sticky="w", padx=(0, 10), pady=(0, 8))
                names = {PARAM[k].label: k for k in CUSTOM_KEYS}
                var = self.vars[("sweeps", "custom-key")]
                cb = ttk.Combobox(body, values=list(names), state="readonly", font=F["ui"], width=22)
                cb.set(PARAM[var.get()].label)
                cb.grid(row=0, column=1, sticky="w", pady=(0, 8), ipady=2)
                cb.bind("<<ComboboxSelected>>", lambda e: self._custom_key(names[cb.get()]))
                cb.bind("<MouseWheel>", lambda e: (page_wheel(self, e), "break")[1])
                r = 1
            for key, label, _default, sugg in t.lists:
                tk.Label(body, text=label, bg=T["panel"], fg=T["muted"], font=F["small"], anchor="w").grid(
                    row=r, column=0, sticky="nw", padx=(0, 10), pady=(5, 8))
                chips = ValueChips(body, T, F, self.vars[("sweeps", key)], sugg,
                                   lambda v, k=key: check_sweep(k, v, self.vars[("sweeps", "custom-key")].get()), T["panel"])
                chips.grid(row=r, column=1, sticky="ew", pady=(0, 8))
                self.chip_edits.append(chips)
                if key == "custom-values":
                    self.custom_chips = chips
                    self._custom_suggest()
                r += 1
        return c

    def _custom_suggest(self):
        key = self.vars[("sweeps", "custom-key")].get()
        sugg = {"n-gpu-layers": ["0", "20", "40", "99"], "n-prompt": ["128", "512", "2048", "8192"], "n-gen": ["64", "128", "512"],
                "batch-size": ["512", "1024", "2048"], "ubatch-size": ["128", "256", "512", "1024"],
                "threads": ["4", "6", "8", "12"], "n-cpu-moe": ["10", "20", "30"], "n-depth": ["0", "4096", "16384"]}
        self.custom_chips.set_suggestions(sugg.get(key) or PARAM[key].choices or [])

    def _custom_key(self, key):
        if key != self.vars[("sweeps", "custom-key")].get():
            self.vars[("sweeps", "custom-values")].set("")  # values of the other parameter make no sense here
            self.vars[("sweeps", "custom-key")].set(key)
            self._custom_suggest()

    def toggle_test(self, key):
        on = set(enabled_tests(self.cfg)) ^ {key}
        self.vars[("bench", "tests")].set(",".join(t.key for t in TESTS if t.key in on))
        self._apply()

    # -- parameters --
    def _field_head(self, parent, key, label, tip):
        T, F = self.T, self.F
        hd = tk.Frame(parent, bg=T["panel"])
        hd.pack(fill="x")
        lbl = tk.Label(hd, text=label, bg=T["panel"], fg=T["muted"], font=F["small"], anchor="w")
        lbl.pack(side="left")
        self.hints[key] = tk.Label(hd, text="", bg=T["panel"], fg=T["muted"], font=F["small"], anchor="e")
        self.hints[key].pack(side="right")
        from server.widgets.tooltip import Tooltip  # lazy: server/__init__ imports bench_panel (cycle at import time)
        Tooltip([lbl], T, F["small"], wrap=380).text = tip

    def _param_cell(self, parent, p):
        cell = tk.Frame(parent, bg=self.T["panel"])
        key = ("bench", p.key)
        self._field_head(cell, key, p.label, f"{p.help}\nllama-bench {p.flag}")
        if p.choices:
            w = ttk.Combobox(cell, textvariable=self.vars[key], values=[""] + p.choices, font=self.F["ui"])
            w.pack(fill="x", ipady=2)
            w.bind("<MouseWheel>", lambda e: (page_wheel(self, e), "break")[1])  # scroll the page, don't step the value
        else:
            w = self._entry(cell, self.vars[key])
            w.pack(fill="x", ipady=3)
        self.fields[key] = w
        return cell

    def inherit_params(self):
        for key in INHERIT:
            self.vars[("bench", key)].set("")

    def reset_params(self):
        for key, v in default_cfg()["bench"].items():
            if key in PARAM or key == "extra-args":
                self.vars[("bench", key)].set(v)

    # -- layout and refresh --
    def _layout_tests(self, _e=None):
        narrow = self.pages["tests"].body.winfo_width() < NARROW if hasattr(self, "pages") else False
        if narrow == self.cols:
            return
        self.cols = narrow
        n = 1 if narrow else 2
        for i in range(2):
            self.cards_box.grid_columnconfigure(i, weight=1 if i < n else 0, uniform="c" if i < n else "")
        for i, c in enumerate(self.cards.values()):
            c["card"].grid(row=i // n, column=i % n, sticky="nsew", padx=(0, 6), pady=(0, 6))
        n = 3 if narrow else 4
        for i in range(4):
            self.param_grid.grid_columnconfigure(i, weight=1 if i < n else 0, uniform="p" if i < n else "")
        for i, c in enumerate(self.param_cells):
            c.grid(row=i // n, column=i % n, sticky="ew", padx=(0, 8), pady=(0, 8))

    def _refresh_tests(self):
        """Ticks, hints, error marks and the run plan, from self.cfg / self.errors."""
        T, on = self.T, enabled_tests(self.cfg)
        for key, c in self.cards.items():
            act = key in on
            c["box"].set(act)
            c["card"].config(highlightbackground=T["accent_bg"] if act else T["border"])
            if c["body"]:
                if act and not c["body"].winfo_manager():
                    c["body"].pack(fill="x", padx=(38, 12), pady=(0, 2))
                elif not act:
                    c["body"].pack_forget()
        m = self.models.get(self.selected)
        for p in PARAMS:
            key = ("bench", p.key)
            own = inherited(p.key, m) if m else ""
            blank = not norm(self.cfg["bench"][p.key])
            if key in self.errors:
                text, col = self.errors[key], T["err"]
            elif blank:
                text, col = (f"model: {own}", T["accent"]) if own else ("llama-bench default", T["muted"])
            else:
                text, col = (f"model: {own}" if own and own != norm(self.cfg["bench"][p.key]) else ""), T["muted"]
            self.hints[key].config(text=text, fg=col)
        self.hints[("bench", "extra-args")].config(text=self.errors.get(("bench", "extra-args"), ""), fg=T["err"])
        for key, w in self.fields.items():
            if isinstance(w, tk.Entry) and not isinstance(w, ttk.Combobox):
                w.config(highlightbackground=T["err"] if key in self.errors else T["border"])
        self._refresh_plan()

    def _refresh_plan(self):
        m, on = self.models.get(self.selected), enabled_tests(self.cfg)
        plan = build_plan(on, self.cfg, m) if m and not self.errors else []
        self.plan = plan
        idle = [TEST[k].title for k in on if k not in {r.test for r in plan}]
        if self.errors:
            text = "fix the marked values to see the plan"
        elif not m:
            text = "no model selected"
        elif not on:
            text = "tick at least one test"
        else:
            n = sum(count_measurements(r) for r in plan)
            reps = norm(self.cfg["bench"]["repeats"])
            text = (f"{len(plan)} run{'s' * (len(plan) != 1)}  \u00B7  {n} measurement{'s' * (n != 1)}"
                    + (f", each repeated {reps}\u00D7" if reps and reps != "1" else ""))
            if idle:
                text += "  \u00B7  no usable values picked for: " + ", ".join(idle)
        self.plan_lbl.config(text=text, fg=self.T["warn"] if idle and not self.errors and m else self.T["text"])
        t = self.plan_txt
        t.config(state="normal")
        t.delete("1.0", "end")
        for i, r in enumerate(plan):
            t.insert("end", ("\n" if i else "") + r.label + "  ", "name")
            t.insert("end", "llama-bench " + subprocess.list2cmdline(r.args[2:]))
        if not plan:
            t.insert("end", "Nothing to run yet")
        t.config(state="disabled")
        self._fit_plan()

    def _fit_plan(self):
        self.plan_txt.update_idletasks()
        n = self.plan_txt.count("1.0", "end", "displaylines")
        n = (n[0] if isinstance(n, tuple) else n) or 1
        if int(self.plan_txt.cget("height")) != n:
            self.plan_txt.config(height=n)

    def copy_commands(self):
        if self.plan:
            exe = self.bench_exe()
            self.clipboard_clear()
            self.clipboard_append("\n".join(subprocess.list2cmdline([exe] + r.args) for r in self.plan) + "\n")
            self.plan_lbl.config(text="Commands copied", fg=self.T["ok"])


def page_wheel(panel, e):
    panel.pages["tests"]._wheel(e)
