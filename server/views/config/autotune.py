"""Config tab: Auto-configure dialog (hardware check -> suggested settings -> optional speed test -> form).
Planning: services/autotune.py, measuring: services/speedtest.py"""
import os
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import messagebox

from server.constants import GLOBAL, PATH_KEYS
from server.ini_doc import parse_kv
from server.services.autotune import MTP, USES, TuneError, analyse
from server.services import drafters
from server.services.speedtest import SpeedTest, Stopped, ladders
from server.widgets.dialogs import _place


class AutotuneMixin:
    """Suggests load settings for the selected model. Only the form is changed; Save writes models.ini as usual."""
    def auto_configure(self):
        name = self.selected
        if not name or name == GLOBAL or not self.doc.has(name):
            messagebox.showinfo("Pick a model", "Select a model first: Auto-configure tunes one model at a time, "
                                                "not the global [*] block.")
            return
        own = self._form_dict()  # unsaved edits count too
        AutotuneDialog(self, name, self.doc.dict(GLOBAL) if self.doc.has(GLOBAL) else {}, own)

    def _apply_tune(self, rows):
        for key, _now, new, _why in rows:
            if key in self.fvars:
                self.fvars[key].set(new)
            else:
                self.advvars[key][1].set(new)
        self.flash(f"{len(rows)} setting(s) filled in \u00B7 Ctrl+S saves, Revert undoes")

    def _tune_copy(self, rows, suffix="auto"):
        """Write the form's settings plus rows to a new '<name>-<suffix>' section; the original section stays as it is
        in models.ini. Unsaved form edits go into the copy. True when written."""
        lines, err = self._collect()
        if err:
            messagebox.showerror("Cannot save", err)
            return False
        name, edited = self.selected, self.dirty
        changed = {key for key, *_rest in rows}
        kept = [ln for ln in lines if (parse_kv(ln) or ("",))[0] not in changed]
        new = self._unique(re.sub(r"-(auto|ai)(-\d+)?$", "", name) + "-" + suffix)
        self.doc.add(new, [f"{key} = {val}" for key, _now, val, _why in rows if val] + kept, self._comment_lines())
        if not self._write_ini():
            self.doc.remove(new)
            return False
        self._after_structure(new)
        self.flash(f"Saved as [{new}]" + (f" with your unsaved edits; [{name}] is unchanged" if edited else ""))
        return True


def _short(key, value):
    """A value as shown in the dialogs: files without their folder."""
    return os.path.basename(value.replace("\\", "/")) if key in PATH_KEYS else value


class TuneDialog:
    """Modal frame shared by Auto-configure and AI review: a table of ticked suggestions, fill in / save as copy."""
    SUFFIX = "auto"  # of the section name that 'Save as copy' creates

    def __init__(self, panel, title, glob, own):
        self.p, self.T, self.F = panel, panel.T, panel.F
        self.glob, self.own, self.ticks, self.test = glob, own, [], None
        self.merged = dict(glob, **own)
        T, F, top = self.T, self.F, panel.winfo_toplevel()
        dlg = self.dlg = tk.Toplevel(top)
        dlg.title(title)
        dlg.configure(bg=T["bg"])
        dlg.transient(top)
        dlg.resizable(False, False)
        self.body = tk.Frame(dlg, bg=T["bg"])
        self.body.pack(fill="both", expand=True, padx=18, pady=(16, 4))
        bar = self.bar = tk.Frame(dlg, bg=T["bg"])
        bar.pack(fill="x", padx=18, pady=14)
        self.cancel = panel.Btn(bar, "Cancel", dlg.destroy, T["panel2"], T["hover"], font=F["bold"])
        self.cancel.pack(side="right", padx=(6, 0))
        self.ok = panel.Btn(bar, "Fill in settings", self._apply, T["accent_bg"], "#388bfd", fg="white", font=F["bold"])
        self.copy = panel.Btn(bar, "Save as copy", self._save_copy, T["panel2"], T["hover"], font=F["bold"])
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        dlg.bind("<Destroy>", self._closed)  # also when the app closes: never leave a test server behind
        dlg.focus_set()

    def _closed(self, e):
        if e.widget is self.dlg and self.test:
            self.test.stop()

    def _label(self, parent, text, color="text", font="ui", **kw):
        return tk.Label(parent, text=text, bg=self.T["bg"], fg=self.T[color], font=self.F[font], anchor="w",
                        justify="left", **kw)

    def _clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def _place(self):
        _place(self.dlg, self.p.winfo_toplevel())

    def _table(self, rows, notes, empty, off=()):
        """Fill self.table; keys in off start unticked."""
        T, F = self.T, self.F
        for w in self.table.winfo_children():
            w.destroy()
        self.ticks = []
        if rows:
            for col, text in enumerate(("Setting", "Now", "Suggested", "Why")):
                self._label(self.table, text, "muted", "small_b").grid(row=0, column=col, sticky="w", padx=(0, 18))
        else:
            self._label(self.table, empty, "ok", "bold").grid(row=0, column=0, columnspan=4, sticky="w")
        for i, r in enumerate(rows, 1):
            var = tk.BooleanVar(self.dlg, r[0] not in off)
            tk.Checkbutton(self.table, text=r[0], variable=var, bg=T["bg"], fg=T["text"], selectcolor=T["panel2"],
                           activebackground=T["bg"], activeforeground=T["text"], font=F["ui"], bd=0,
                           highlightthickness=0, cursor="hand2", anchor="w").grid(row=i, column=0, sticky="w", padx=(0, 18))
            now, new = (v if len(v) <= 32 else v[:31] + "\u2026" for v in (_short(r[0], r[1]), _short(r[0], r[2])))
            self._label(self.table, now, "muted").grid(row=i, column=1, sticky="w", padx=(0, 18))
            self._label(self.table, new or "(remove)", "ok", "bold").grid(row=i, column=2, sticky="w", padx=(0, 18))
            self._label(self.table, r[3], wraplength=430).grid(row=i, column=3, sticky="w")
            self.ticks.append((var, r))
        for j, n in enumerate(notes, len(rows) + 1):
            self._label(self.table, "\u2022 " + n, "warn", wraplength=780).grid(row=j, column=0, columnspan=4,
                                                                               sticky="w", pady=(6, 0))
        if rows:
            self.ok.pack(side="right")
            self.copy.pack(side="right", padx=(0, 6))
        else:
            self.ok.pack_forget()
            self.copy.pack_forget()

    def _save_copy(self):
        rows = [r for v, r in self.ticks if v.get()]
        if rows and self.p._tune_copy(rows, self.SUFFIX):
            self.dlg.destroy()

    def _apply(self):
        rows = [r for v, r in self.ticks if v.get()]
        self.dlg.destroy()
        if rows:
            self.p._apply_tune(rows)


    def _with(self, rows, cfg):
        """cfg with the suggested rows applied, as llama-server would see it ([*] counts again for removed keys)."""
        cfg = dict(cfg)
        for key, _now, new, _why in rows:
            cfg.pop(key, None)
            if new or key in self.glob:
                cfg[key] = new or self.glob[key]
        return cfg

    # --- speed test: run(test) works in a thread, _test_done(kind, data) gets ("done", its result) or ("failed", text) ---
    def _begin_test(self, exe, hw, run):
        self._clear()
        self.ok.pack_forget()
        self.copy.pack_forget()
        self.cancel.config(text="Stop")
        self._label(self.body, "Testing the speed with the real llama-server. Usually 4 to 12 runs; each one loads the "
                               "model again, so large models take several minutes. Best not to use the PC meanwhile.",
                    "muted", wraplength=760).pack(anchor="w")
        self.table = tk.Frame(self.body, bg=self.T["bg"])
        self.table.pack(fill="x", pady=(12, 0))
        for col, text in enumerate(("Variant", "Prompt tokens/s", "Answer tokens/s", "VRAM left", "Typical answer")):
            self._label(self.table, text, "muted", "small_b").grid(row=0, column=col, sticky="w", padx=(0, 22))
        self.status = self._label(self.body, "")
        self.status.pack(anchor="w", pady=(10, 0))
        self.results, self.t_all, self.t_run, self.running = [], time.time(), time.time(), ""
        q = self.tq = queue.Queue()
        test = self.test = SpeedTest(exe, self.p.base_dir(), self.p.s["extra_args"], lambda *a: q.put(a),
                                     hw["gpus"][0]["total"] if len(hw["gpus"]) == 1 and not hw["gpus"][0]["shared"] else 0)

        def work():
            try:
                q.put(("done", run(test)))
            except Stopped:
                pass
            except Exception as e:
                test.stop()
                q.put(("failed", f"{type(e).__name__}: {e}"))
        threading.Thread(target=work, daemon=True).start()
        self._place()
        self._poll_test()

    def _poll_test(self):
        if not self.dlg.winfo_exists():
            return
        try:
            while True:
                kind, data = self.tq.get_nowait()
                if kind == "start":
                    self.running, self.t_run = data, time.time()
                elif kind == "result":
                    self._add_result(data)
                else:
                    self._test_done(kind, data)
                    return
        except queue.Empty:
            pass
        now = time.time()
        self.status.config(text=f"Run {len(self.results) + 1}: {self.running}  \u00B7  {now - self.t_run:.0f} s  "
                                f"\u00B7  {int(now - self.t_all) // 60}:{int(now - self.t_all) % 60:02d} in total")
        self.dlg.after(200, self._poll_test)

    def _add_result(self, r):
        self.results.append(r)
        row = len(self.results)
        self._label(self.table, r["label"]).grid(row=row, column=0, sticky="w", padx=(0, 22))
        if r.get("error"):
            self._label(self.table, r["error"], "warn", wraplength=480).grid(row=row, column=1, columnspan=4, sticky="w")
            return
        free = "" if r["free"] is None else f"{r['free']} MB"
        for col, text in enumerate((f"{r['pp']:.0f}", f"{r['tg']:.1f}", free, f"{r['seconds']:.1f} s"), 1):
            self._label(self.table, text).grid(row=row, column=col, sticky="w", padx=(0, 22))


class AutotuneDialog(TuneDialog):
    def __init__(self, panel, name, glob, own):
        super().__init__(panel, f"Auto-configure [{name}]", glob, own)
        merged = self.merged
        self.q, self.res = queue.Queue(), None
        self.use = tk.StringVar(panel, "mixed")
        self.run_btn = panel.Btn(self.bar, "\u23F1 Test speed\u2026", self._test, self.T["panel2"], self.T["hover"],
                                 font=self.F["bold"])
        self._label(self.body, "Checking the hardware and the model\u2026 this takes a few seconds.").pack(anchor="w")
        self._place()
        _shown, exe, _own = panel.server_exe(merged)
        self.exe, base = exe, panel.base_dir()

        def work():
            try:
                self.q.put(("ok", analyse(exe, merged, own, base)))
            except TuneError as e:
                self.q.put(("error", str(e)))
            except Exception as e:  # a worker crash must not leave the dialog waiting forever
                self.q.put(("error", f"Unexpected error: {type(e).__name__}: {e}"))
        threading.Thread(target=work, daemon=True).start()
        self._poll()

    def _poll(self):
        if not self.dlg.winfo_exists():
            return
        try:
            kind, data = self.q.get_nowait()
        except queue.Empty:
            self.dlg.after(100, self._poll)
            return
        for w in self.body.winfo_children():
            w.destroy()
        if kind == "error":
            self._label(self.body, "No suggestion possible", "err", "bold").pack(anchor="w")
            self._label(self.body, data, wraplength=640).pack(anchor="w", pady=(6, 0))
            self.cancel.config(text="Close")
        else:
            self.res = data
            self._show()
            self.run_btn.pack(side="left")
        _place(self.dlg, self.p.winfo_toplevel())

    def _show(self):
        T, F, hw = self.T, self.F, self.res["hw"]
        gb = lambda mib: f"{mib / 1024:.1f} GB"
        lines = [f"{g['name']}: {gb(g['total'])} VRAM, {gb(g['free'])} free" for g in hw["gpus"]] or \
                ["No GPU that this llama-server build can use: everything runs on the CPU"]
        c = hw["cpu"]
        cores = f"{c['cores']} cores" + (f" ({c['perf']} performance)" if c["perf"] != c["cores"] else "")
        lines += [f"{c['name']}: {cores}", f"RAM: {gb(hw['ram'][0])}, {gb(hw['ram'][1])} free  \u00B7  "
                                          f"model drive: {hw['drive']}"]
        self._label(self.body, "\n".join(lines), "muted").pack(anchor="w")
        if self.p.running_count():
            self._label(self.body, "A server is running and its VRAM counts as used. Stop it and check again, unless "
                                   "both should run at the same time.", "warn", wraplength=760).pack(anchor="w", pady=(6, 0))
        self._label(self.body, "What do you use this model for?", font="bold").pack(anchor="w", pady=(12, 0))
        row = tk.Frame(self.body, bg=T["bg"])
        row.pack(anchor="w", pady=(4, 0))
        for val, text, _hint in USES:
            if val not in self.res["plans"]:
                continue
            tk.Radiobutton(row, text=text, value=val, variable=self.use, command=self._fill, bg=T["bg"], fg=T["text"],
                           selectcolor=T["panel2"], activebackground=T["bg"], activeforeground=T["text"],
                           font=F["bold"], bd=0, highlightthickness=0, cursor="hand2").pack(side="left", padx=(0, 16))
        self.hint = self._label(self.body, "", "muted")
        self.hint.pack(anchor="w", pady=(0, 10))
        self.table = tk.Frame(self.body, bg=T["bg"])
        self.table.pack(fill="x")
        self._fill()

    def _fill(self):
        use = self.use.get()
        _c, rows, notes, off = self.res["plans"][use]
        self.hint.config(text=next(hint for u, _text, hint in USES if u == use))
        self._table(rows, notes, "The current settings already suit this use.", off)

    # --- speed test ---
    def _test(self):
        if self.p.running_count():
            messagebox.showinfo("Server running", "Stop the running server(s) first: the test needs the free VRAM.",
                                parent=self.dlg)
            return
        choice = self.res["plans"][self.use.get()][0]
        rows = [r for v, r in self.ticks if v.get()]
        # sampling is not a matter of speed: both sides get the ticked values, so they are kept whichever wins
        self.sampling = [r for r in rows if r[0] in self.res["info"]["sampling"]]
        current, suggested = self._with(self.sampling, self.merged), self._with(rows, self.merged)
        hw, drafts, mtp = self.res["hw"], choice["tests"], MTP if self.res["mtp"] else None
        base = self.p.base_dir()
        cached, spill = bool(choice.get("cache")), choice["spill"] > 0
        self.run_btn.pack_forget()

        def others(cfg):
            return [(label, self._with([(k, "", v, "") for k, v in keys.items()], cfg))
                    for label, keys in drafters.variants(
                        cfg, self.glob, mtp, drafts, base, choice["tests_room"])]
        self._begin_test(self.exe, hw, lambda test: test.run(current, suggested,
                                                             lambda c: ladders(c, hw, self.res["drafts"], cached, spill,
                                                                               base), others))

    def _test_done(self, kind, data):
        self.test = None
        self.cancel.config(text="Close")
        if kind == "failed":
            self.status.config(text=f"The test failed: {data}", fg=self.T["err"])
            return
        best, res = data
        if best is None:
            self.status.config(text="No variant worked, so there is nothing to compare. Start the model once and look at "
                                    "the Console for the reason.", fg=self.T["err"], wraplength=760)
            return
        for w in self.table.grid_slaves(row=next(i for i, r in enumerate(self.results, 1) if r["label"] == res["label"])):
            w.config(fg=self.T["ok"], font=self.F["bold"])
        keys = [k for k in dict.fromkeys(list(best) + list(self.merged)) if best.get(k) != self.merged.get(k)]
        rows = [(k, "", best.get(k, ""), "") for k in keys]
        first = self.results[0]
        gain = f" ({first['seconds'] / res['seconds']:.1f}x your settings)" if first["seconds"] else ""
        if not rows:
            self.status.config(text="Your settings are already the fastest of these.", fg=self.T["ok"])
            return
        same = {r[0] for r in self.sampling}
        say = lambda part: ", ".join(f"{k} = {_short(k, n)}" if n else f"{k} removed" for k, _o, n, _w in part) or "none"
        text = f"Fastest: {res['label']}{gain}.  Changes: " + say([r for r in rows if r[0] not in same])
        if same:
            text += ".  Recommended in the model file, not tested for speed: " + say([r for r in rows if r[0] in same])
        self.status.config(text=text, fg=self.T["ok"], wraplength=760, justify="left")
        self.ticks = [(tk.BooleanVar(self.dlg, True), r) for r in rows]
        self.ok.config(text="Fill in the fastest")
        self.ok.pack(side="right")
        self.copy.pack(side="right", padx=(0, 6))
        _place(self.dlg, self.p.winfo_toplevel())
