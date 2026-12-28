"""Widgets the benchmark views are built from."""
import tkinter as tk
from tkinter import ttk

from bench.settings_store import norm, split_list


class HoverTip:
    """Tooltip for canvas items: the owner decides when and with what text."""
    def __init__(self, master, T, font):
        self.master, self.T, self.font = master, T, font
        self.tip = self.text = None

    def show(self, x, y, text):
        if self.tip is None or self.text != text:
            self.hide()
            self.tip, self.text = tk.Toplevel(self.master), text
            self.tip.wm_overrideredirect(True)
            self.tip.attributes("-topmost", True)
            tk.Label(self.tip, text=text, justify="left", bg=self.T["panel2"], fg=self.T["text"], font=self.font, padx=10,
                     pady=7, highlightthickness=1, highlightbackground=self.T["border"]).pack()
        self.tip.geometry(f"+{x + 16}+{y + 18}")

    def hide(self, _e=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


class ScrollFrame(tk.Frame):
    """Vertically scrolling page; put children into .body. Wheel events are bound app-wide and filtered by position."""
    def __init__(self, master, bg):
        super().__init__(master, bg=bg)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.cv = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.cv.yview)
        self.cv.config(yscrollcommand=self.sb.set)
        self.cv.grid(row=0, column=0, sticky="nsew")
        self.sb.grid(row=0, column=1, sticky="ns")
        self.body = tk.Frame(self.cv, bg=bg)
        self.win = self.cv.create_window((0, 0), window=self.body, anchor="nw")
        self.cv.bind("<Configure>", self._fit)
        self.body.bind("<Configure>", self._fit)
        self.cv.bind_all("<MouseWheel>", self._wheel, add="+")

    def _fit(self, _e=None):
        self.cv.itemconfig(self.win, width=self.cv.winfo_width())
        self.cv.config(scrollregion=(0, 0, self.cv.winfo_width(), self.body.winfo_reqheight()))
        if self.body.winfo_reqheight() <= self.cv.winfo_height():
            self.cv.yview_moveto(0)

    def _wheel(self, e):
        w = self.winfo_containing(e.x_root, e.y_root)
        if w is not None and str(w).startswith(str(self.cv)) and self.body.winfo_reqheight() > self.cv.winfo_height():
            self.cv.yview_scroll(int(-e.delta / 120), "units")


class CheckBox(tk.Canvas):
    """Small drawn tick box; the owner handles clicks and calls set()."""
    def __init__(self, master, T, bg):
        super().__init__(master, width=16, height=16, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.T = T
        self.set(False)

    def set(self, on):
        T = self.T
        self.delete("all")
        self.create_rectangle(0, 0, 15, 15, fill=T["accent_bg"] if on else T["bg"], outline=T["accent"] if on else T["muted"])
        if on:
            self.create_line(4, 8, 7, 11, 12, 5, fill="white", width=2)


class ValueChips(tk.Frame):
    """Edits a comma list by clicking: suggested values are toggles, anything else is typed into the small field.
    The StringVar keeps the plain comma list, exactly as it is stored in settings.ini."""
    def __init__(self, master, T, F, var, suggestions, check, bg):
        super().__init__(master, bg=bg, height=28)
        self.T, self.F, self.var, self.check = T, F, var, check
        self.suggestions, self.chips = list(suggestions), []
        self.new = tk.StringVar()
        self.entry = tk.Entry(self, textvariable=self.new, width=9, bg=T["bg"], fg=T["muted"], insertbackground=T["text"],
                              relief="flat", font=F["ui"], highlightthickness=1, highlightbackground=T["border"],
                              highlightcolor=T["accent"])
        self._hint()
        self.entry.bind("<FocusIn>", self._focus)
        self.entry.bind("<FocusOut>", self.commit)
        self.entry.bind("<Return>", lambda e: (self.commit(), self._focus()))
        self.entry.bind("<Escape>", lambda e: self.new.set(""))
        self.bind("<Configure>", lambda e: self._flow())
        self.trace = var.trace_add("write", lambda *a: self.render())
        self.bind("<Destroy>", self._gone)
        self.render()

    def _gone(self, e):
        if e.widget is self:
            self.var.trace_remove("write", self.trace)

    def set_suggestions(self, values):
        self.suggestions = list(values)
        self.render()

    def _hint(self):
        self.hinting = True
        self.new.set("+ add")
        self.entry.config(fg=self.T["muted"], highlightbackground=self.T["border"])

    def _focus(self, _e=None):
        if self.hinting:
            self.hinting = False
            self.new.set("")
            self.entry.config(fg=self.T["text"])

    def commit(self, _e=None):
        if self.hinting:
            return
        typed = norm(self.new.get()).strip(",")
        if typed and self.check(typed):
            self.entry.config(highlightbackground=self.T["err"], highlightcolor=self.T["err"])
            return
        self.entry.config(highlightcolor=self.T["accent"])
        self._hint()
        if typed:
            self._store(split_list(self.var.get()) + split_list(typed))

    def _toggle(self, value):
        cur = split_list(self.var.get())
        self._store([v for v in cur if v != value] if value in cur else cur + [value])

    def _store(self, values):
        self.var.set(",".join(self._sorted(values)))

    def _sorted(self, values):
        values = list(dict.fromkeys(values))
        if all(v.isdigit() for v in values):
            return sorted(values, key=int)
        return sorted(values, key=lambda v: self.suggestions.index(v) if v in self.suggestions else len(self.suggestions))

    def render(self):
        T, on = self.T, split_list(self.var.get())
        for c in self.chips:
            c.destroy()
        self.chips = []
        for v in self._sorted(self.suggestions + on):
            act = v in on
            c = tk.Label(self, text=v.replace(":", " : "), font=self.F["ui"], padx=9, pady=2, cursor="hand2", highlightthickness=1,
                         bg=T["sel"] if act else T["bg"], fg=T["text"] if act else T["muted"],
                         highlightbackground=T["accent"] if act else T["border"])
            c.bind("<Button-1>", lambda e, v=v: self._toggle(v))
            self.chips.append(c)
        self._flow()

    def _flow(self):
        items = self.chips + [self.entry]
        width, x, y, h = max(self.winfo_width(), 120), 0, 0, max(w.winfo_reqheight() for w in items)
        for w in items:
            rw = w.winfo_reqwidth()
            if x and x + rw > width:
                x, y = 0, y + h + 6
            w.place(x=x, y=y, height=h)
            x += rw + 6
        if int(self.cget("height")) != y + h:
            self.config(height=y + h)
