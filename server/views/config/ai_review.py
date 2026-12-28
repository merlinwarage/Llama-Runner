"""Config tab: AI review dialog. A running local model suggests settings, the app checks them.
Prompt, request and checks: services/ai_review.py"""
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox

from server.constants import GLOBAL
from server.services.ai_review import (SPEED_KEYS, ReviewError, Reviewer, gather, judge, messages, server_key,
                                       test_groups)
from server.views.config.autotune import TuneDialog


class AiReviewMixin:
    """Lets a running model review the selected model's settings. Changes nothing by itself, like Auto-configure."""
    def ai_review(self):
        name = self.selected
        if not name or name == GLOBAL or not self.doc.has(name):
            messagebox.showinfo("Pick a model", "Select a model first: the review covers one model, not the global [*] "
                                                "block.")
            return
        ready = [r for r in self.runners.values() if r.alive() and r.state == "ready" and not r.stopping]
        if not ready:
            messagebox.showinfo("No model is running", "Start the model that should do the review (a capable one, 20B or "
                                "larger works best) and wait until it is ready.\n\nIt can review any model in the list, "
                                "also itself.")
            return
        ready.sort(key=lambda r: r.model != name)
        AiReviewDialog(self, name, self.doc.dict(GLOBAL) if self.doc.has(GLOBAL) else {}, self._form_dict(),
                       self._comment_lines(), ready)


class AiReviewDialog(TuneDialog):
    SUFFIX = "ai"

    def __init__(self, panel, name, glob, own, comment, ready):
        super().__init__(panel, f"AI review [{name}]", glob, own)
        T, F = self.T, self.F
        self.name, self.comment, self.rev, self.closed = name, comment, None, False
        self.by = {r.name: r for r in ready}
        self._label(self.body, f"A running model reads the settings of [{name}], your comment above the section and the "
                               "hardware facts, and suggests changes. Everything stays on this PC; API keys and tokens "
                               "are not sent. The app checks each suggestion before you see it.",
                    "muted", wraplength=640).pack(anchor="w")
        row = tk.Frame(self.body, bg=T["bg"])
        row.pack(anchor="w", fill="x", pady=(12, 0))
        self._label(row, "Reviewed by", font="bold").pack(side="left", padx=(0, 10))
        self.who = tk.StringVar(self.dlg, ready[0].name)
        if len(ready) > 1:
            panel._combo(row, self.who, list(self.by), state="readonly", width=44).pack(side="left")
        else:
            self._label(row, ready[0].name).pack(side="left")
        self._label(self.body, "What do you use this model for, or what should improve? (optional)", font="bold").pack(
            anchor="w", pady=(12, 4))
        self.focus = tk.StringVar(self.dlg)
        ent = panel._entry(self.body, self.focus, width=80)
        ent.pack(fill="x", ipady=4)
        ent.bind("<Return>", lambda e: self._start())
        self.go = panel.Btn(self.bar, "Start review", self._start, T["accent_bg"], "#388bfd", fg="white", font=F["bold"])
        self.go.pack(side="right")
        self._place()
        ent.focus_set()

    def _closed(self, e):
        super()._closed(e)
        if e.widget is self.dlg:
            self.closed = True
            if self.rev:  # closing the connection makes llama-server stop generating
                threading.Thread(target=self.rev.stop, daemon=True).start()

    def _start(self):
        r = self.by[self.who.get()]
        if not r.alive() or r.state != "ready":
            messagebox.showinfo("Not running", f"{r.name} is not running any more.", parent=self.dlg)
            return
        focus, p = self.focus.get(), self.p
        self._clear()
        self.go.pack_forget()
        self.cancel.config(text="Stop")
        self.status = self._label(self.body, "", width=70)
        self.status.pack(anchor="w")
        self._place()
        self.q, self.t0, self.stage = queue.Queue(), time.time(), "Collecting the facts"
        q, merged, own, base = self.q, self.merged, self.own, p.base_dir()
        _shown, exe, _own = p.server_exe(merged)
        self.exe = exe
        rev = self.rev = Reviewer(r.host, r.port, server_key(p.merged(r.model), p.s["extra_args"]))
        name, comment = self.name, self.comment

        def work():
            try:
                facts = gather(exe, base, name, comment, merged, own)
                if rev.stopped:
                    return
                summary, raw = rev.ask(messages(facts, focus), lambda kind, n: q.put(("progress", (kind, n))))
                q.put(("progress", ("checking", 0)))
                q.put(("done", (summary,) + judge(facts, raw, facts["options"]) + (facts["hw"],)))
            except ReviewError as e:
                q.put(("error", str(e)))
            except Exception as e:  # a worker crash must not leave the dialog waiting forever
                q.put(("error", f"Unexpected error: {type(e).__name__}: {e}"))
        threading.Thread(target=work, daemon=True).start()
        self._poll()

    def _poll(self):
        if self.closed or not self.dlg.winfo_exists():
            return
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind == "progress":
                    what, n = data
                    self.stage = {"reading": "The model is reading", "thinking": f"The model is thinking ({n} tokens)",
                                  "writing": f"The model is writing ({n} tokens)", "checking": "Checking the suggestions"}[what]
                    continue
                self.rev = None
                self.cancel.config(text="Close")
                self._clear()
                if kind == "error":
                    self._label(self.body, "No review", "err", "bold").pack(anchor="w")
                    self._label(self.body, data, wraplength=640).pack(anchor="w", pady=(6, 0))
                else:
                    self._show(*data)
                self._place()
                return
        except queue.Empty:
            pass
        self.status.config(text=f"{self.stage}\u2026  {time.time() - self.t0:.0f} s")
        self.dlg.after(150, self._poll)

    def _show(self, summary, rows, risky, notes, hw=None, tested=False):
        """The suggestions; again after a speed test (tested), with the measured values in the reasons."""
        if not tested:
            self.found = (summary, rows, risky, notes, hw)
        if summary:
            self._label(self.body, summary[:900], wraplength=780).pack(anchor="w", pady=(0, 10))
        self.table = tk.Frame(self.body, bg=self.T["bg"])
        self.table.pack(fill="x")
        if rows:
            speed = [r[0] for r in rows if r[0] in SPEED_KEYS]
            if speed and not tested:
                notes = notes + [f"Not ticked, because only Test speed can tell whether it helps: {', '.join(speed)}."]
            notes = notes + ["This is a model's opinion, and it can be wrong."]
        self._table(rows, notes, "No changes suggested.", risky)
        self.groups = test_groups(rows, risky)
        if self.groups and not tested:
            self.run_btn = self.p.Btn(self.bar, "\u23F1 Test speed\u2026", self._test, self.T["panel2"], self.T["hover"],
                                      font=self.F["bold"])
            self.run_btn.pack(side="left")

    # --- speed test of the suggestions ---
    def _test(self):
        names = [r.name for r in self.p.runners.values() if r.alive()]
        if names and not messagebox.askyesno(
                "Stop the running model?", "The test needs the graphics card for itself. Stop " + ", ".join(names) +
                " and start the test?\n\nIt is not started again afterwards.", parent=self.dlg):
            return
        # remember the ticks of settings that have nothing to do with speed
        self.unticked = {r[0] for v, r in self.ticks if not v.get()}
        self.run_btn.pack_forget()
        self.ok.pack_forget()
        self.copy.pack_forget()
        for n in names:
            self.p.stop(n)
        self._clear()
        self._label(self.body, "Waiting for the running model to stop\u2026").pack(anchor="w")
        self._wait_stopped()

    def _wait_stopped(self):
        if self.closed or not self.dlg.winfo_exists():
            return
        if self.p.running_count():
            self.dlg.after(200, self._wait_stopped)
            return
        text = lambda g: ", ".join(f"{r[0]} = {r[2]}" if r[2] else f"{r[0]} removed" for r in g)
        groups = [(text(g), lambda cfg, g=g: self._with(g, cfg), any(r[0] in SPEED_KEYS for r in g)) for g in self.groups]
        self._begin_test(self.exe, self.found[4], lambda test: test.run_changes(self.merged, groups))

    def _test_done(self, kind, data):
        self.test = None
        self.cancel.config(text="Close")
        if kind == "failed":
            self.status.config(text=f"The test failed: {data}", fg=self.T["err"])
            return
        _summary, rows, _risky, notes, hw = self.found
        off, why = set(self.unticked), {}
        say = lambda r: f"{r['seconds']:.1f} s" if r["seconds"] else r["error"]
        for group, (kept, before, after) in zip(self.groups, data):
            for r in group:
                (off.discard if kept else off.add)(r[0])
                tight = " (too little VRAM left)" if not kept and after["seconds"] and before["seconds"] and \
                    after["seconds"] < before["seconds"] / 1.05 else ""
                why[r[0]] = f"  Measured, typical answer: {say(before)} before, {say(after)} with it{tight}."
        rows = [r[:3] + (r[3] + why.get(r[0], ""),) for r in rows]
        self._clear()
        kept = sum(k for k, _b, _a in data)
        self._show(f"Speed test finished: {kept} of {len(data)} tested change(s) kept. A change for speed is ticked only if "
                   "it was at least 5% faster, any other change only if it was not slower.", rows, off, notes, hw, True)
        self._place()
