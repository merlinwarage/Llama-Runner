"""Results tab: progress, best values, bar chart and table of the last benchmark of the selected model."""
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from bench.constants import TEST
from bench.results import fmt_delta, fmt_time, fmt_ts, measure_title
from bench.widgets import HoverTip

BAR, BAR_BEST = "#3d6ea8", "#58a6ff"  # one hue: the best bar is the bright step, the rest the dim one
ROW, HEAD, TOP = 28, 34, 30  # chart row / group heading / column heading heights


class ResultsMixin:
    """Results tab."""
    def _build_results(self):
        T, F = self.T, self.F
        page = tk.Frame(self, bg=T["bg"])
        page.grid_rowconfigure(3, weight=1)
        page.grid_columnconfigure(0, weight=1)

        bar = tk.Frame(page, bg=T["bg"])
        bar.grid(row=0, column=0, sticky="ew", padx=18)
        self.res_status = tk.Label(bar, text="", bg=T["bg"], fg=T["text"], font=F["ui"], anchor="w")
        for text, cmd in (("\U0001F4C2 Reports", self.open_reports), ("Copy table", self.copy_table)):
            self.Btn(bar, text, cmd, T["panel2"], T["hover"], font=F["ui"], padx=10, pady=4).pack(side="right", padx=(6, 0))
        self.res_view, self.res_btns = "chart", {}
        for name, text in (("table", "Table"), ("chart", "Chart")):
            b = self.Btn(bar, text, lambda n=name: self._set_res_view(n), T["panel2"], T["hover"], font=F["ui"], padx=10, pady=4)
            b.pack(side="right", padx=(6, 12) if name == "table" else 0)
            self.res_btns[name] = b
        self.res_status.pack(side="left", fill="x", expand=True)  # last: in a narrow window the text gives way, not the buttons
        track = tk.Frame(page, bg=T["panel2"], height=4)
        track.grid(row=1, column=0, sticky="ew", padx=18, pady=(8, 10))
        self.res_bar = tk.Frame(track, bg=T["accent"])

        self.tiles = tk.Frame(page, bg=T["bg"])
        self.tiles.grid(row=2, column=0, sticky="ew", padx=(18, 12))

        box = tk.Frame(page, bg=T["panel"], highlightthickness=1, highlightbackground=T["border"])
        box.grid(row=3, column=0, sticky="nsew", padx=18, pady=(4, 14))
        box.grid_rowconfigure(0, weight=1)
        box.grid_columnconfigure(0, weight=1)
        self.chart_box = tk.Frame(box, bg=T["panel"])
        self.table_box = tk.Frame(box, bg=T["panel"])
        for fr in (self.chart_box, self.table_box):
            fr.grid(row=0, column=0, sticky="nsew")
            fr.grid_rowconfigure(0, weight=1)
            fr.grid_columnconfigure(0, weight=1)
        self.chart = tk.Canvas(self.chart_box, bg=T["panel"], highlightthickness=0, bd=0)
        sy = ttk.Scrollbar(self.chart_box, orient="vertical", command=self.chart.yview)
        self.chart.config(yscrollcommand=sy.set)
        self.chart.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        self.chart.bind("<Configure>", lambda e: self._draw_chart())
        self.chart.bind("<MouseWheel>", self._chart_wheel)
        self.chart.bind("<Motion>", self._chart_hover)
        self.chart_tip = HoverTip(self, T, F["small"])
        self.chart.bind("<Leave>", self.chart_tip.hide)
        self.chart.bind("<Unmap>", self.chart_tip.hide)
        self.chart_rows = []

        st = ttk.Style(self)
        st.configure("Bench.Treeview", background=T["panel"], fieldbackground=T["panel"], foreground=T["text"], font=F["ui"],
                     rowheight=int(tkfont.Font(font=F["ui"]).metrics("linespace") * 1.6), borderwidth=0, relief="flat")
        st.layout("Bench.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        st.map("Bench.Treeview", background=[("selected", T["sel"])], foreground=[("selected", T["text"])])
        st.configure("Bench.Treeview.Heading", background=T["panel2"], foreground=T["muted"], font=F["small_b"], relief="flat",
                     borderwidth=0, padding=(8, 6))
        st.map("Bench.Treeview.Heading", background=[("active", T["hover"])])
        self.table = ttk.Treeview(self.table_box, style="Bench.Treeview", show="headings", selectmode="browse")
        self.table.tag_configure("best", foreground=T["accent"])
        ty = ttk.Scrollbar(self.table_box, orient="vertical", command=self.table.yview)
        tx = ttk.Scrollbar(self.table_box, orient="horizontal", command=self.table.xview)
        self.table.config(yscrollcommand=ty.set, xscrollcommand=tx.set)
        self.table.grid(row=0, column=0, sticky="nsew")
        ty.grid(row=0, column=1, sticky="ns")
        tx.grid(row=1, column=0, sticky="ew")
        self.sort = None  # (column, descending)
        self._set_res_view("chart")
        return page

    def _set_res_view(self, name):
        self.res_view = name
        for n, b in self.res_btns.items():
            b._bg = self.T["accent_bg"] if n == name else self.T["panel2"]
            b.config(bg=b._bg, fg="white" if n == name else self.T["text"])
        (self.chart_box if name == "chart" else self.table_box).tkraise()

    def render_results(self):
        self._res_status()
        self._render_tiles()
        self._draw_chart()
        self._fill_table()

    def _res_status(self):
        T, r = self.T, self.results.get(self.selected)
        if not r:
            self.res_status.config(text="", fg=T["muted"])
            self.res_bar.place_forget()
            return
        n, total = len({c.run for c in r.configs} | set(r.failed)), len(r.plan)
        if r.state == "running":
            text, col = (f"Run {r.current + 1} of {total}  \u00B7  {TEST[r.plan[r.current].test].title}  \u00B7  "
                         f"{fmt_time(r.seconds())}"), "accent"
            frac = r.current / total
        else:
            word = {"done": "Finished", "failed": f"Finished, {len(r.failed)} failed", "stopped": "Stopped"}[r.state]
            text = f"{word}  \u00B7  {n} of {total} runs in {fmt_time(r.seconds())}  \u00B7  {r.started:%Y-%m-%d %H:%M}"
            text += f"  \u00B7  {r.backend}" if r.backend else ""
            col, frac = {"done": "ok", "failed": "warn" if r.configs else "err", "stopped": "warn"}[r.state], 1.0 if r.state != "stopped" else n / total
        self.res_status.config(text=text, fg=T["text"])
        self.res_bar.config(bg=T[col])
        self.res_bar.place(x=0, y=0, relheight=1, relwidth=max(frac, 0.01))

    def _render_tiles(self):
        T, F, r = self.T, self.F, self.results.get(self.selected)
        for w in self.tiles.winfo_children():
            w.destroy()
        measures = r.measures()[:4] if r else []
        if not measures:
            self.tiles.grid_remove()  # an emptied frame would keep its height
            return
        self.tiles.grid()
        for i in range(4):
            self.tiles.grid_columnconfigure(i, weight=1 if i < len(measures) else 0, uniform="t" if i < len(measures) else "")
        for i, m in enumerate(measures):
            best = r.best(m)
            t = tk.Frame(self.tiles, bg=T["panel"], highlightthickness=1, highlightbackground=T["border"])
            t.grid(row=0, column=i, sticky="nsew", padx=(0, 6), pady=(0, 6))
            tk.Label(t, text=measure_title(m), bg=T["panel"], fg=T["muted"], font=F["small"], anchor="w").pack(
                fill="x", padx=14, pady=(10, 0))
            line = tk.Frame(t, bg=T["panel"])
            line.pack(fill="x", padx=14)
            tk.Label(line, text=fmt_ts(best.values[m].ts), bg=T["panel"], fg=T["text"], font=(F["ui"][0], 20, "bold")).pack(side="left")
            tk.Label(line, text="tokens/s", bg=T["panel"], fg=T["muted"], font=F["small"]).pack(side="left", padx=6, pady=(10, 0))
            d = r.delta(best, m)
            if d is not None:
                same = r.same_as_baseline(best)
                tk.Label(line, text="same settings as baseline" if same else f"{fmt_delta(d)} vs baseline", bg=T["panel"],
                         fg=T["ok"] if d > 0 and not same else T["muted"], font=F["small_b"]).pack(side="right", pady=(10, 0))
            tk.Label(t, text="Fastest with " + r.full_label(best), bg=T["panel"], fg=T["muted"], font=F["small"], anchor="w").pack(
                fill="x", padx=14, pady=(0, 10))

    # -- chart: one row per configuration, one bar column with its own scale per measurement --
    def _draw_chart(self):
        cv, T, F, r = self.chart, self.T, self.F, self.results.get(self.selected)
        self.chart_tip.hide()
        cv.delete("all")
        self.chart_rows = []
        width = cv.winfo_width()
        if width < 50:
            return
        if not r or not (r.configs or r.failed):
            text = "Loading the model\u2026" if r and r.state == "running" else (
                "No measurements were made. The Log tab shows what llama-bench printed." if r else
                "Pick a model in the list on the left." if not self.selected else
                "No results for this model yet.\nTick the tests you want and press Run.")
            cv.create_text(width // 2, max(cv.winfo_height() // 2, 40), text=text, fill=T["muted"], font=F["ui"], justify="center")
            cv.config(scrollregion=(0, 0, width, cv.winfo_height()))
            return
        ui, small = tkfont.Font(font=F["ui"]), tkfont.Font(font=F["small"])
        groups, measures = r.groups(), r.measures()
        labels = {id(c): r.label(c, g) for _t, g, _f in groups for c in g}
        lab_w = min(max([ui.measure(x) for x in labels.values()] + [120]) + 44, max(width // 3, 160))
        val_w = max([ui.measure(fmt_ts(c.values[m].ts)) for c in r.configs for m in c.values] + [40]) + 18
        col_w = (width - lab_w - 14) / max(1, len(measures))
        top = {m: max(c.values[m].ts for c in r.configs if m in c.values) or 1 for m in measures}
        best = {m: r.best(m) for m in measures}
        for i, m in enumerate(measures):
            head = f"{measure_title(m)}  (tokens/s)"
            if small.measure(head) > col_w - 10:
                head = f"{m} t/s"  # cut off, two prompt lengths would read the same
            cv.create_text(lab_w + i * col_w, 18, text=clip(head, small, col_w - 10), anchor="w", fill=T["muted"], font=F["small"])
        y = TOP
        for test, configs, failed in groups:
            cv.create_text(16, y + HEAD // 2 + 2, text=TEST[test].title, anchor="w", fill=T["text"], font=F["bold"])
            y += HEAD
            y0 = y
            for c in configs:
                mid = y + ROW // 2
                cv.create_text(28, mid, text=clip(labels[id(c)], ui, lab_w - 36), anchor="w", fill=T["muted"], font=F["ui"])
                for i, m in enumerate(measures):
                    if m not in c.values:
                        continue
                    x, ts, win = lab_w + i * col_w, c.values[m].ts, c is best[m]
                    w = max((col_w - val_w - 14) * ts / top[m], 2)
                    rounded_bar(cv, x, mid - 7, w, 14, BAR_BEST if win else BAR)
                    cv.create_text(x + w + 8, mid, text=fmt_ts(ts), anchor="w", fill=T["text"], font=F["bold"] if win else F["ui"])
                self.chart_rows.append((y, y + ROW, c))
                y += ROW
            if configs:
                for i in range(len(measures)):
                    cv.create_line(lab_w + i * col_w - 1, y0, lab_w + i * col_w - 1, y, fill=T["border"])
            for i in failed:
                cv.create_text(28, y + ROW // 2, text=clip(f"\u2715 {r.plan[i].label} failed: {r.failed[i]}", ui, width - 40), anchor="w", fill=T["err"], font=F["ui"])
                y += ROW
        cv.config(scrollregion=(0, 0, width, max(y + 12, cv.winfo_height())))

    def _chart_wheel(self, e):
        self.chart_tip.hide()
        self.chart.yview_scroll(int(-e.delta / 120), "units")
        return "break"

    def _chart_hover(self, e):
        y, r = self.chart.canvasy(e.y), self.results.get(self.selected)
        c = next((c for y0, y1, c in self.chart_rows if y0 <= y < y1), None)
        if not r or not c:
            self.chart_tip.hide()
            return
        lines = [r.full_label(c), ""]
        for m in r.measures():
            if m in c.values:
                v, d = c.values[m], r.delta(c, m)
                lines.append(f"{measure_title(m)}: {v.ts:,.2f} t/s" + (f" \u00B1 {v.sd:,.2f}" if v.sd is not None else "")
                             + (f"  ({fmt_delta(d)} vs baseline)" if d is not None else ""))
        if r.same_as_baseline(c):
            lines.append("Same settings as the baseline: the difference is variation between runs.")
        lines += [""] + [f"{k} = {v}" for k, v in c.settings.items()]
        self.chart_tip.show(e.x_root, e.y_root, "\n".join(lines))

    # -- table --
    def _table_data(self):
        """(headings, rows); a row is ([(shown text, sort key)], is a best value). Sort key None = always last."""
        r = self.results.get(self.selected)
        if not r:
            return [], []
        measures, has_base = r.measures(), r.baseline() is not None
        heads = ["Test", "Configuration"]
        for m in measures:
            heads += [f"{m} t/s", "\u00B1"] + (["vs baseline"] if has_base else [])
        rows, n = [], 0
        for test, configs, _failed in r.groups():
            for c in configs:
                cells = [(TEST[test].title, n), (r.label(c, configs), n)]
                n += 1
                for m in measures:
                    v = c.values.get(m)
                    cells += [(f"{v.ts:,.2f}", v.ts) if v else ("", None),
                              (f"{v.sd:,.2f}", v.sd) if v and v.sd is not None else ("", None)]
                    if has_base:
                        d = r.delta(c, m)
                        cells.append((fmt_delta(d), d))
                rows.append((cells, any(r.best(m) is c for m in measures)))
        return heads, rows

    def _fill_table(self):
        tv, F = self.table, self.F
        heads, rows = self._table_data()
        tv.delete(*tv.get_children())
        cols = [str(i) for i in range(len(heads))]
        if tuple(tv["columns"]) != tuple(cols) or [tv.heading(c, "text").rstrip(" \u25B4\u25BE") for c in cols] != heads:
            self.sort = None
            tv.config(columns=cols)
        font = tkfont.Font(font=F["ui"])
        for i, h in enumerate(heads):
            arrow = ("" if not self.sort or self.sort[0] != i else (" \u25BE" if self.sort[1] else " \u25B4"))
            side = "w" if i < 2 else "e"
            tv.heading(str(i), text=h + arrow, anchor=side, command=lambda i=i: self._sort_by(i))
            need = max([font.measure(h) + 24] + [font.measure(cells[i][0]) + 24 for cells, _b in rows])
            tv.column(str(i), anchor=side, width=need, minwidth=need, stretch=i == 1)
        if self.sort and self.sort[0] < len(heads):
            i, desc = self.sort
            known = sorted((x for x in rows if x[0][i][1] is not None), key=lambda x: x[0][i][1], reverse=desc)
            rows = known + [x for x in rows if x[0][i][1] is None]
        for cells, win in rows:
            tv.insert("", "end", values=[t for t, _k in cells], tags=("best",) if win else ())

    def _sort_by(self, i):
        self.sort = (i, not self.sort[1]) if self.sort and self.sort[0] == i else (i, i >= 2)
        self._fill_table()

    def copy_table(self):
        heads, rows = self._table_data()
        if rows:
            self.clipboard_clear()
            # numbers without separators or signs a spreadsheet would read as text
            lines = [[h + " %" if h == "vs baseline" else h for h in heads]] + [[text if i < 2 else ("" if key is None else f"{key:.2f}") for i, (text, key) in enumerate(cells)]
                               for cells, _b in rows]
            self.clipboard_append("\n".join("\t".join(x) for x in lines) + "\n")
            self.res_status.config(text="Table copied (tab separated, pastes into a spreadsheet)", fg=self.T["ok"])


def clip(text, font, width):
    if font.measure(text) <= width:
        return text
    while text and font.measure(text + "\u2026") > width:
        text = text[:-1]
    return text + "\u2026"

def rounded_bar(cv, x, y, w, h, color):
    """Square at the baseline, 4 px corners at the data end."""
    if w < 9:
        cv.create_rectangle(x, y, x + w, y + h, fill=color, width=0)
        return
    cv.create_rectangle(x, y, x + w - 4, y + h, fill=color, width=0)
    cv.create_rectangle(x + w - 8, y + 4, x + w, y + h - 4, fill=color, width=0)
    for cy in (y, y + h - 9):
        cv.create_oval(x + w - 9, cy, x + w - 1, cy + 8, fill=color, outline=color)
