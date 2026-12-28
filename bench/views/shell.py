"""Header, tab bar and tab switching; same structure as the server panel."""
import os
import tkinter as tk

from bench.results import fmt_time


class ShellMixin:
    """Header, tab bar and tab switching."""
    TABS = (("tests", "\u2611 Tests  (Ctrl+1)"), ("results", "\U0001F4CA Results  (Ctrl+2)"),
            ("log", "\u25B6 Log  (Ctrl+3)"), ("settings", "\u2699 Settings  (Ctrl+4)"))

    def _build(self):
        T, F = self.T, self.F
        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)

        head = tk.Frame(self, bg=T["bg"])
        head.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 6))
        right = tk.Frame(head, bg=T["bg"])
        right.pack(side="right")
        left = tk.Frame(head, bg=T["bg"])
        left.pack(side="left", fill="x", expand=True)
        self.h_title = tk.Label(left, text="", bg=T["bg"], fg=T["text"], font=F["h"], anchor="w")
        self.h_title.pack(fill="x")
        self.h_sub = tk.Label(left, text="", bg=T["bg"], fg=T["muted"], font=F["small"], anchor="w")
        self.h_sub.pack(fill="x")
        self.chip = tk.Label(right, text="\u25CF Idle", bg=T["panel2"], fg=T["muted"], font=F["bold"], padx=12, pady=4)
        self.chip.pack(side="left", padx=(0, 10))
        self.btn_run = self.Btn(right, "\u25B6 Run  F5", self.start, T["accent_bg"], "#388bfd", fg="white", font=F["bold"])
        self.btn_run.pack(side="left", padx=3)
        self.Btn(right, "\u25A0 Stop", self.stop, T["panel2"], "#3b1d1f", fg=T["err"], font=F["bold"]).pack(side="left", padx=3)

        tabs = tk.Frame(self, bg=T["bg"])
        tabs.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 8))
        self.tab_btns = {}
        for name, text in self.TABS:
            b = self.Btn(tabs, text, lambda n=name: self.show_tab(n), T["panel2"], T["hover"], font=F["ui"])
            b.pack(side="left", padx=(0, 6))
            self.tab_btns[name] = b
        self.note = tk.Label(tabs, text="", bg=T["bg"], fg=T["warn"], font=F["small_b"], anchor="e")
        self.note.pack(side="right")

        self.pages = {"tests": self._build_tests(), "results": self._build_results(), "log": self._build_log(),
                      "settings": self._build_settings()}
        self.show_tab("tests")

    def show_tab(self, name):
        self.tab = name
        for n, p in self.pages.items():
            p.grid_remove()
            active = n == name
            b = self.tab_btns[n]
            b._bg = self.T["accent_bg"] if active else self.T["panel2"]
            b.config(bg=b._bg, fg="white" if active else self.T["text"])
        self.pages[name].grid(row=2, column=0, sticky="nsew")
        if name == "results":
            self.render_results()

    def _refresh_header(self):
        T, m = self.T, self.models.get(self.selected)
        self.h_title.config(text=self.selected if m else "Benchmark")
        if m:
            ok = os.path.isfile(m["model"])
            self.h_sub.config(text=m["model"] + ("" if ok else "  (FILE NOT FOUND)"), fg=T["muted"] if ok else T["err"])
        elif self.ini_err:
            self.h_sub.config(text=self.ini_err, fg=T["err"])
        elif self.selected:
            self.h_sub.config(text=f"[{self.selected}] has no local model file to benchmark", fg=T["warn"])
        else:
            self.h_sub.config(text="Pick a model in the list on the left", fg=T["muted"])

    def _refresh_chip(self):
        T, r = self.T, self.active
        if r is None:
            bg, fg, text = T["panel2"], T["muted"], "Idle"
        elif r.state == "running":
            bg, fg, text = "#12261a", T["ok"], f"Running {r.current + 1}/{len(r.plan)} \u00B7 {fmt_time(r.seconds())}"
        elif r.state == "failed" and r.configs:
            bg, fg, text = "#2b2111", T["warn"], f"Finished, {len(r.failed)} failed"
        else:
            bg, fg, text = {"done": ("#12261a", T["ok"], "Finished"), "failed": ("#2d1517", T["err"], "Failed"),
                            "stopped": ("#2b2111", T["warn"], "Stopped")}[r.state]
        self.chip.config(bg=bg, fg=fg, text="\u25CF " + text)

    def _refresh_note(self):
        """One line next to the tabs: what stands in the way of a good run."""
        if self.errors:
            text, col = "Fix the marked values first", "err"
        elif self.running and self.active.model != self.selected:
            text, col = f"Benchmark of {self.active.model} is running", "warn"
        elif not self.running and self.servers_running():
            text, col = "\u26A0 A llama-server is running: it takes memory and lowers the results", "warn"
        else:
            text, col = "", "muted"
        self.note.config(text=text, fg=self.T[col])
