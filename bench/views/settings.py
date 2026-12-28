"""Settings tab (paths, log detail) and the settings behind all forms: every change is checked and saved by itself."""
import os
import tkinter as tk
from tkinter import filedialog, messagebox

from bench.models_ini import resolve_path
from bench.settings_store import save_settings, validate


class SettingsMixin:
    """Settings tab and autosave."""
    PATHS = (("bench_exe", "llama-bench executable", "file"), ("output_dir", "Report folder (one Markdown file per run)", "dir"))

    def _init_vars(self):
        for sec, kv in self.cfg.items():
            for key, v in kv.items():
                self.vars[(sec, key)] = var = tk.StringVar(value=v)
                var.trace_add("write", self._changed)

    def _build_settings(self):
        T, F = self.T, self.F
        page = tk.Frame(self, bg=T["bg"])
        page.grid_columnconfigure(0, weight=1)
        box = tk.Frame(page, bg=T["panel"], highlightthickness=1, highlightbackground=T["border"])
        box.grid(row=0, column=0, sticky="ew", padx=18)
        for key, label, kind in self.PATHS:
            var = self.vars[("paths", key)]
            tk.Label(box, text=label, bg=T["panel"], fg=T["muted"], font=F["small"], anchor="w").pack(fill="x", padx=12, pady=(10, 0))
            line = tk.Frame(box, bg=T["panel"])
            line.pack(fill="x", padx=12)
            self._entry(line, var).pack(side="left", fill="x", expand=True, ipady=4)
            self.Btn(line, "\u2026", lambda v=var, k=kind: self._browse(v, k), T["panel2"], T["hover"], font=F["ui"],
                     padx=10, pady=3).pack(side="left", padx=(6, 0))
        tk.Checkbutton(box, text="Show llama-bench diagnostics in the log while it runs (always shown after a failure)",
                       variable=self.vars[("bench", "show-diagnostics")], onvalue="1", offvalue="0", bg=T["panel"], fg=T["text"],
                       selectcolor=T["panel2"], activebackground=T["panel"], activeforeground=T["text"], font=F["ui"], bd=0,
                       highlightthickness=0, cursor="hand2", anchor="w").pack(fill="x", padx=8, pady=12)
        self.save_lbl = tk.Label(page, text="", bg=T["bg"], fg=T["muted"], font=F["small"], anchor="w", justify="left")
        self.save_lbl.grid(row=1, column=0, sticky="ew", padx=18, pady=10)
        return page

    def _browse(self, var, kind):
        cur = resolve_path(var.get(), self.app_dir)
        if kind == "dir":
            p = filedialog.askdirectory(initialdir=cur if os.path.isdir(cur) else self.app_dir)
        else:
            p = filedialog.askopenfilename(initialdir=os.path.dirname(cur) if cur else self.app_dir)
        if p:
            var.set(os.path.normpath(p))

    def bench_exe(self):
        return resolve_path(self.cfg["paths"]["bench_exe"], self.app_dir)

    def _changed(self, *_a):
        """Any field changed: collect and check once typing pauses."""
        if self._apply_job:
            self.after_cancel(self._apply_job)
        self._apply_job = self.after(250, self._apply)

    def _apply(self):
        if self._apply_job:
            self.after_cancel(self._apply_job)
        self._apply_job = None
        for (sec, key), var in self.vars.items():
            self.cfg[sec][key] = var.get().strip()
        self.errors = validate(self.cfg)
        if not self.errors and self.cfg != self.saved:
            try:
                save_settings(self.settings_path, self.cfg)
                self.saved = {s: dict(kv) for s, kv in self.cfg.items()}
                self._save_status()
            except OSError as e:
                self._save_status(str(e))
        self._refresh_tests()
        self._refresh_note()

    def _save_status(self, error=""):
        self.save_lbl.config(text=f"Not saved: {error}" if error else f"Changes are saved automatically to {self.settings_path}",
                             fg=self.T["err"] if error else self.T["muted"])

    def open_reports(self):
        d = resolve_path(self.cfg["paths"]["output_dir"], self.app_dir)
        try:
            os.makedirs(d, exist_ok=True)
            os.startfile(d)
        except OSError as e:
            messagebox.showerror("Cannot open the report folder", str(e))
