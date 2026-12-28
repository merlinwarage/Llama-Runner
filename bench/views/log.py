"""Log tab: what llama-bench prints."""
import tkinter as tk
from tkinter import ttk


class LogMixin:
    """Log tab."""
    def _build_log(self):
        T, F = self.T, self.F
        page = tk.Frame(self, bg=T["bg"])
        page.grid_rowconfigure(0, weight=1)
        page.grid_columnconfigure(0, weight=1)
        box = tk.Frame(page, bg=T["term"], highlightthickness=1, highlightbackground=T["border"])
        box.grid(row=0, column=0, sticky="nsew", padx=18)
        box.grid_rowconfigure(0, weight=1)
        box.grid_columnconfigure(0, weight=1)
        self.out = tk.Text(box, bg=T["term"], fg=T["text"], font=F["mono"], wrap="none", state="disabled",
                           relief="flat", bd=0, padx=12, pady=8, selectbackground="#264f78")
        sy = ttk.Scrollbar(box, orient="vertical", command=self.out.yview)
        sx = ttk.Scrollbar(box, orient="horizontal", command=self.out.xview)
        self.out.config(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.out.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        for tag, col in (("info", T["warn"]), ("err", T["err"]), ("ok", T["ok"]), ("cmd", T["accent"]), ("dim", T["muted"])):
            self.out.tag_config(tag, foreground=col)
        bar = tk.Frame(page, bg=T["bg"])
        bar.grid(row=1, column=0, sticky="ew", padx=18, pady=10)
        for text, cmd in (("\u2715 Clear  Ctrl+L", self.clear), ("\u2750 Copy", self.copy_log), ("\U0001F4C2 Reports", self.open_reports)):
            self.Btn(bar, text, cmd, T["panel2"], T["hover"], font=F["ui"]).pack(side="left", padx=(0, 6))
        return page

    def write(self, s, tag=None):
        follow = self.out.yview()[1] >= 0.999  # don't pull the view down while the user reads further up
        self.out.config(state="normal")
        self.out.insert("end", s, tag)
        if int(self.out.index("end-1c").split(".")[0]) > 8000:
            self.out.delete("1.0", "2000.0")
        if follow:
            self.out.see("end")
        self.out.config(state="disabled")

    def clear(self):
        self.out.config(state="normal")
        self.out.delete("1.0", "end")
        self.out.config(state="disabled")

    def copy_log(self):
        self.clipboard_clear()
        self.clipboard_append(self.out.get("1.0", "end-1c"))
