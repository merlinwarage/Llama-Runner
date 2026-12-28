"""Benchmark worker thread: start / stop / output pump."""
import os
import queue
import re
import subprocess
import threading
from datetime import datetime

from bench.constants import NO_WINDOW
from bench.models_ini import resolve_path
from bench.results import BenchResult, TableParser


class RunnerMixin:
    """Benchmark worker thread: start / stop / output pump."""
    def start(self):
        if self.running:
            return
        for c in self.chip_edits:
            c.commit()  # a value typed but not confirmed with Enter still counts
        self._apply()
        m = self.models.get(self.selected)
        if self.errors or not m or not self.plan:
            self.show_tab("tests")  # the page already says what is missing
            return
        exe = self.bench_exe()
        out_dir = resolve_path(self.cfg["paths"]["output_dir"], self.app_dir)
        problem = ""
        if not os.path.isfile(m["model"]):
            problem = f"Model file not found: {m['model']}"
        elif not os.path.isfile(exe):
            problem = f"llama-bench not found: {exe}\nSet the path in the Settings tab."
        else:
            try:
                os.makedirs(out_dir, exist_ok=True)
            except OSError as e:
                problem = f"Cannot create the report folder: {e}"
        if problem:
            self.write(problem + "\n", "err")
            self.show_tab("log")
            return
        self.running, self.stop_flag = True, False
        self.active = self.results[self.selected] = BenchResult(self.selected, self.plan)
        diag = self.cfg["bench"]["show-diagnostics"] == "1"
        self.write(f"\n=== {self.selected} \u00B7 {len(self.plan)} run(s) ===\n", "info")
        self.btn_run._bg = self.T["panel2"]
        self.btn_run.config(bg=self.T["panel2"], fg=self.T["muted"])
        self._refresh_chip()
        self._refresh_note()
        self.show_tab("results")
        threading.Thread(target=self._worker, args=(self.selected, m["model"], exe, self.plan, out_dir, diag), daemon=True).start()

    def _drain(self, stream, sink, show):
        for line in stream:
            sink.append(line)
            if show:
                self.q.put(("log", line, "dim"))

    def _worker(self, name, model_path, exe, plan, out_dir, diag):
        total, failed = len(plan), False
        try:
            for i, run in enumerate(plan, 1):
                if self.stop_flag:
                    break
                label, cmd = run.label, [exe] + run.args
                self.q.put(("run", i - 1))
                self.q.put(("log", f"\n[{i}/{total}] {label}\n> {subprocess.list2cmdline(cmd)}\n", "cmd"))
                started = datetime.now()
                out_lines, err_lines, parser = [], [], TableParser()
                try:
                    self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                                 encoding="utf-8", errors="replace", cwd=os.path.dirname(exe) or None,
                                                 creationflags=NO_WINDOW)
                except Exception as e:
                    self.q.put(("log", f"Cannot start llama-bench: {e}\n", "err"))
                    self.q.put(("failed", i - 1, "llama-bench could not be started"))
                    failed = True
                    break
                from server.winqos import disable_throttling  # lazy: server/__init__ imports bench_panel (cycle at import time)
                disable_throttling(self.proc.pid)
                if self.stop_flag:  # stop() ran between the check above and Popen and saw the old proc
                    self._kill(self.proc)
                    self.proc.wait()
                    break
                t = threading.Thread(target=self._drain, args=(self.proc.stderr, err_lines, diag), daemon=True)
                t.start()
                for line in self.proc.stdout:
                    out_lines.append(line)
                    self.q.put(("log", line, None))
                    row = parser.feed(line)
                    if row:
                        self.q.put(("row", i - 1, row))
                code = self.proc.wait()
                t.join(3)
                if self.stop_flag:
                    break
                if code != 0:
                    failed = True
                    self.q.put(("log", f"exit code {code}\n" + "".join(err_lines[-15:]), "err"))
                    self.q.put(("failed", i - 1, error_line(err_lines) or f"exit code {code}"))
                secs = (datetime.now() - started).total_seconds()
                try:
                    safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", f"{name}_{label}")
                    path = os.path.join(out_dir, f"{safe}_{started:%Y%m%d_%H%M%S}.md")
                    rep = [f"# llama-bench results: {name} / {label}", "", f"- **Model:** `{model_path}`",
                           f"- **Date:** {started:%Y-%m-%d %H:%M:%S}", f"- **Duration:** {secs:.1f} seconds",
                           f"- **Exit code:** {code}", f"- **Command:** `{subprocess.list2cmdline(cmd)}`", "", "## Results", "",
                           "".join(out_lines).rstrip() or "_No standard output was produced._"]
                    if err_lines:
                        rep += ["", "<details>", "<summary>Diagnostics / standard error</summary>", "", "```text",
                                "".join(err_lines).rstrip(), "```", "</details>"]
                    with open(path, "w", encoding="utf-8") as f:
                        f.write("\n".join(rep) + "\n")
                    self.q.put(("log", f"saved {path}  ({secs:.0f}s)\n", "ok" if code == 0 else "err"))
                except OSError as e:
                    self.q.put(("log", f"report write failed: {e}\n", "err"))
        except Exception as e:
            failed = True
            self.q.put(("log", f"internal error: {e}\n", "err"))
        self.q.put(("end", "stopped" if self.stop_flag else ("failed" if failed else "done")))

    def stop(self):
        if self.running:
            self.stop_flag = True
            self._kill(self.proc)
            self.write("[stopped]\n", "err")

    @staticmethod
    def _kill(p):
        if p and p.poll() is None:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], creationflags=NO_WINDOW, capture_output=True)

    def _pump(self):
        # coalesce consecutive log lines with the same tag into one Text insert per tick
        buf, tag, redraw = [], None, False

        def flush():
            if buf:
                self.write("".join(buf), tag)
                buf.clear()
        try:
            for _ in range(2000):
                item = self.q.get_nowait()
                if item[0] == "log":
                    if buf and item[2] != tag:
                        flush()
                    buf.append(item[1])
                    tag = item[2]
                    continue
                flush()
                res, redraw = self.active, True
                if item[0] == "run":
                    res.current = item[1]
                elif item[0] == "row":
                    res.add(item[1], *item[2])
                elif item[0] == "failed":
                    res.failed[item[1]] = item[2]
                elif item[0] == "end":
                    self._finished(item[1])
        except queue.Empty:
            pass
        finally:
            try:
                flush()
                if redraw:
                    self._refresh_chip()
                    if self.tab == "results" and self.active.model == self.selected:
                        self.render_results()
            finally:
                self.after(50, self._pump)

    def _finished(self, state):
        self.running = False
        self.active.state, self.active.ended = state, datetime.now()
        summary = self.active.summary()
        if summary:
            self.write("\n" + summary, "ok")
        self.btn_run._bg = self.T["accent_bg"]
        self.btn_run.config(bg=self.T["accent_bg"], fg="white")
        self._refresh_note()


def error_line(lines):
    """The most telling stderr line of a failed run, or ''."""
    return next((ln.strip() for ln in reversed(lines) if "error" in ln.lower()), "")
