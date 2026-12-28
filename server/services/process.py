"""llama-server process lifecycle, log reader, health probe (split from server_panel.py)"""
import os
import queue
import subprocess
import threading
import time
import urllib.request
from bench_panel import resolve_path
from tkinter import messagebox

from server.args import browse_host, join_base, server_addr, server_args, unquote
from server.constants import DEFAULT_PORT, EXE_KEY, GLOBAL, IS_WIN, NO_WINDOW, OK_RE, PP_RE, TG_RE
from server.ctrl_c import allow_ctrl_c_in_children, request_stop
from server.detach import spawn_detached
from server.winqos import disable_throttling

# Own hidden console, but NOT a new process group: CREATE_NEW_PROCESS_GROUP disables Ctrl+C in the child,
# and Ctrl+C is how llama-server shuts down cleanly (see server/ctrl_c.py).
SPAWN_FLAGS = NO_WINDOW
DEFAULT_STOP_TIMEOUT = 10.0   # s; per model / [*] key 'stop-timeout'
SHUTDOWN_WAIT = 15.0          # s at most that closing the app waits for clean exits
from server.netutil import open_url, port_busy

# local calls must not go through HTTP_PROXY / the Windows system proxy (127.0.0.1 is usually not bypassed)
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ProcessMixin:
    """llama-server process lifecycle, log reader, health probe."""
    def toggle_start(self):
        name = self.selected
        if not name or name == GLOBAL:
            messagebox.showinfo("Pick a model", "Select a model section first (the global [*] block is not startable).")
            return
        if self.runner(name).alive():
            self.restart.add(name)
            self.stop(name)
        else:
            self.start(name)

    def server_exe(self, merged):
        """(as configured, resolved path, overridden): a model's 'server-exe' wins over the Settings path."""
        own = unquote(merged.get(EXE_KEY, ""))
        if own:
            return own, resolve_path(own, self.base_dir()), True
        return self.s["server_exe"] or "llama-server", resolve_path(self.s["server_exe"], self.app_dir), False

    def _fail(self, name, msg):
        self._log(name, msg + "\n", "err")
        self.runner(name).state = "failed"
        self._refresh_item(name)
        if name == self.selected:
            self.show_tab("console")
            self._flush()
            self._set_chip()

    def start(self, name, model=None):
        """name = runner key (a model name, or 'model#node' for a dedicated workflow instance)."""
        r = self.runner(name, model)
        if r.alive():
            return
        if self.dirty and r.model == self.selected and not self.save():
            return
        if not self.doc.has(r.model):
            self._fail(name, f"[{r.model}] does not exist in models.ini.")
            return
        merged = self.merged(r.model)
        if r.lines and r.state != "waiting":
            r.lines.append(("\n", None))
        _shown, exe, own = self.server_exe(merged)
        if not os.path.isfile(exe):
            where = f"Fix '{EXE_KEY}' for this model (General page)" if own else "Set its path in the Settings tab"
            self._fail(name, f"llama-server not found: {exe}\n{where}.")
            if name == self.selected and not own:
                self.show_tab("settings")
            return
        mp = unquote(merged.get("model", ""))
        if mp:
            full = join_base(mp, self.base_dir())
            if not os.path.isfile(full):
                self._fail(name, f"Model file not found: {full}")
                return
        elif not any(k in merged for k in ("hf", "hf-repo", "model-url", "hf-file")):
            self._fail(name, f"[{r.model}] has no 'model' (or hf) entry.")
            return
        mcp, mcp_err = self.mcp_args(exe, merged, name)
        if mcp_err:
            self._fail(name, mcp_err + "\nFix the path in Settings, or set this model's MCP to 'off'.")
            return
        if self.multi_mode():
            self._start_multi(name, r, exe, merged, mcp)
            return
        # models-max = 1: one model at a time; stop whatever else is running, then start this one when it has exited
        others = [o for o, rr in self.runners.items() if o != name and rr.alive()]
        if others:
            prev = self.runners.get(self.pending_start) if self.pending_start != name else None
            if prev and prev.state == "waiting" and not prev.alive():  # superseded queued start
                prev.state = "idle"
                self._log(prev.name, "[start cancelled: another model was started]\n", "info")
                self._refresh_item(prev.name)
            self.pending_start = name
            r.state = "waiting"
            self._log(name, f"[stopping {', '.join('[' + o + ']' for o in others)} first...]\n", "info")
            for o in others:
                self.stop(o)
            self._refresh_item(name)
            if name == self.selected:
                self.show_tab("console")
                self._flush()
                self._set_chip()
            return
        host, port = server_addr(merged, self.s["extra_args"])
        if port_busy(port, host) and not messagebox.askyesno("Port in use", f"Something is already listening on port {port}.\nStart anyway?"):
            r.state = "idle"
            self._refresh_item(name)
            return
        self._spawn(name, r, exe, merged, mcp, host, port)

    def first_port(self):
        """Where the ports of several servers start: --port of the extra args, else the [*] port."""
        port = server_addr(self.merged(GLOBAL), self.s["extra_args"])[1]
        return int(port if port.isdecimal() else DEFAULT_PORT)

    def _free_port(self, r, host, probe=True):
        """Lowest port from first_port upwards that no other runner of ours uses and nothing listens on at host
        (probe=False skips that slow check, for the command preview)."""
        base = self.first_port()
        used = {str(o.port) for o in self.runners.values() if o is not r and o.alive()}
        for p in range(base, min(base + 500, 65536)):
            if str(p) not in used and not (probe and port_busy(p, host)):
                return str(p)
        return None

    def _start_multi(self, name, r, exe, merged, mcp):
        cap = self.models_max()
        if cap and self.running_count() >= cap:
            self._fail(name, f"models-max = {cap} in [*]: {cap} server(s) already running. "
                             "Stop one, or raise models-max (0 = unlimited).")
            return
        host, _ = server_addr(merged, self.s["extra_args"])
        port = self._free_port(r, host)  # a per-model 'port' is ignored while several servers may run
        if not port:
            self._fail(name, f"No free port found from {self.first_port()} upwards.")
            return
        self._spawn(name, r, exe, merged, mcp, host, port)

    def _spawn(self, name, r, exe, merged, mcp, host, port):
        cmd = [exe] + server_args(merged, self.base_dir(), self.s["extra_args"], port) + mcp
        r.state, r.started, r.host, r.port = "loading", time.time(), host, port
        r.pp = r.tg = ""
        r.stopping, r.code, r.probing = False, None, False
        self._log(name, f"\u276F {subprocess.list2cmdline(cmd)}\n", "cmd")
        allow_ctrl_c_in_children()
        err = None
        try:
            if IS_WIN:  # outside our process tree, or its speed follows this window's focus (server/detach.py)
                r.proc, err = spawn_detached(cmd, os.path.dirname(exe), self.app_dir)
            else:
                r.proc = subprocess.Popen(cmd, cwd=os.path.dirname(exe) or None, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=SPAWN_FLAGS)
        except Exception as e:
            r.proc = None
            self._fail(name, f"Cannot start llama-server: {e}")
            return
        if err:  # the helper's own output (the reason) and its exit code follow through the reader
            self._log(name, f"[{err}]\n", "err")
        elif IS_WIN and not disable_throttling(r.proc.pid):
            self._log(name, "[could not opt llama-server out of Windows power throttling; it may slow down while the app is in the background]\n", "warn")
        threading.Thread(target=self._reader, args=(name, r.proc), daemon=True).start()
        self._refresh_item(name)
        if name == self.selected:
            self.show_tab("console")
            self._flush()
            self._set_chip()

    def _reader(self, name, proc):
        try:
            for raw in iter(proc.stdout.readline, b""):
                self.q.put((name, proc, "log", raw.decode("utf-8", "replace").rstrip("\r\n")))
        except Exception:
            pass
        self.q.put((name, proc, "exit", proc.wait()))

    @staticmethod
    def _kill(proc):
        try:
            if IS_WIN:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], creationflags=NO_WINDOW,
                               capture_output=True, timeout=10)
            else:
                proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(3)
        except Exception:
            try:  # taskkill failed (access denied, timeout): kill the process itself at least
                proc.kill()
            except Exception:
                pass

    def stop(self, name=None):
        name = name or self.selected
        r = self.runners.get(name)
        if not r:
            return
        if r.state == "waiting" and not r.alive():
            if self.pending_start == name:
                self.pending_start = None
            r.state = "idle"
            self._log(name, "[start cancelled]\n", "info")
            self._refresh_item(name)
            self._set_chip()
            return
        if not r.alive():
            return
        if r.stopping:  # second Stop while waiting for a clean exit: force it now
            self._log(name, "[force-stopping]\n", "warn")
            threading.Thread(target=self._kill, args=(r.proc,), daemon=True).start()
            return
        r.stopping = True
        timeout = self.stop_timeout(r.model)
        self._log(name, f"[stopping... Ctrl+C sent, waiting up to {timeout:g}s for a clean exit; Stop again to force]\n"
                  if timeout else "[stopping...]\n", "info")
        threading.Thread(target=self._graceful_stop, args=(name, r.proc, timeout), daemon=True).start()

    def stop_timeout(self, model):
        """Seconds to wait for a clean exit: 'stop-timeout' of the model (or [*]); 0 = force-kill at once."""
        try:
            return max(0.0, float(unquote(self.merged(model).get("stop-timeout", "")) or DEFAULT_STOP_TIMEOUT))
        except ValueError:
            return DEFAULT_STOP_TIMEOUT

    def _graceful_stop(self, name, proc, timeout):
        """Worker thread: Ctrl+C, wait, then force. Messages go through the queue to the Tk thread."""
        if timeout and request_stop(proc, self.app_dir):
            try:
                proc.wait(timeout)
                return
            except subprocess.TimeoutExpired:
                self.q.put((name, proc, "log", f"[no clean exit after {timeout:g}s, force-stopping]"))
        elif timeout:
            self.q.put((name, proc, "log", "[could not send Ctrl+C, force-stopping]"))
        self._kill(proc)

    def shutdown(self):
        """App exit: ask every server to stop cleanly in parallel, force the ones still running at the deadline."""
        procs = [(r.proc, self.stop_timeout(r.model)) for r in self.runners.values() if r.alive()]
        sent = []
        threads = [threading.Thread(target=lambda p=p, t=t: sent.append(p) if t and request_stop(p, self.app_dir) else None,
                                    daemon=True) for p, t in procs]
        for t in threads:
            t.start()
        # one overall deadline (the window is frozen meanwhile): Ctrl+C helpers + clean exits share SHUTDOWN_WAIT
        deadline = time.time() + min(SHUTDOWN_WAIT, max((t for _p, t in procs), default=0))
        for t in threads:
            t.join(max(0.5, deadline - time.time()))
        for p, _t in procs:
            if p in sent:
                try:
                    p.wait(max(0.0, deadline - time.time()))
                    continue
                except subprocess.TimeoutExpired:
                    pass
            self._kill(p)
        self.stop_hub()

    def open_webui(self):
        name = self.selected
        if not name or name == GLOBAL:
            return
        r = self.runners.get(name)
        host, port = (r.host, r.port) if r and r.alive() else server_addr(self.merged(name), self.s["extra_args"])
        open_url(f"http://{browse_host(host)}:{port}")

    def _mark_ready(self, r):
        if r.state != "loading":
            return
        r.state = "ready"
        self._refresh_item(r.name)
        if self.s.get("open_browser") == "1":
            url = f"http://{browse_host(r.host)}:{r.port}"
            ok = open_url(url)
            self._log(r.name, f"[ready - opening {url} in the browser{'' if ok else ' FAILED, open it manually'}]\n", "ok" if ok else "err")

    def _on_line(self, r, line):
        tag = self._classify(line)
        self._log(r.name, line + "\n", tag)
        if r.state == "loading" and OK_RE.search(line):
            self._mark_ready(r)
        m = PP_RE.search(line)
        if m:
            r.pp = f"{float(m.group(1)):.0f}"
        m = TG_RE.search(line)
        if m:
            r.tg = f"{float(m.group(1)):.1f}"

    def _on_exit(self, r, code):
        r.code = code
        if r.stopping:
            r.state = "stopped"
        else:
            r.state = "done" if code == 0 else "failed"
        self._log(r.name, f"\n[exit code {code}]\n", "ok" if code == 0 or r.stopping else "err")
        self._refresh_item(r.name)
        if r.name in self.restart:
            self.restart.discard(r.name)
            self.after(150, lambda n=r.name: self.start(n))
        elif self.pending_start and not any(x.alive() for x in self.runners.values()):
            n, self.pending_start = self.pending_start, None
            self.after(150, lambda n=n: self.start(n))

    def _pump(self):
        try:
            for _ in range(600):
                name, proc, kind, data = self.q.get_nowait()
                r = self.runners.get(name)
                if r is None or r.proc is not proc:
                    continue
                if kind == "log":
                    self._on_line(r, data)
                elif kind == "ready":
                    self._mark_ready(r)
                else:
                    self._on_exit(r, data)
        except queue.Empty:
            pass
        finally:
            self._flush()
            self.after(40, self._pump)

    def _tick(self):
        try:
            self._set_chip()
            for r in self.runners.values():
                if r.alive() and r.state == "loading" and not r.probing:
                    r.probing = True
                    threading.Thread(target=self._probe, args=(r, r.proc, r.host, r.port), daemon=True).start()
        finally:
            self.after(1000, self._tick)

    def _probe(self, r, proc, host, port):
        ok = False
        try:
            with _LOCAL.open(f"http://{browse_host(host)}:{port}/health", timeout=1.5) as resp:
                ok = resp.status == 200
        except Exception:
            pass
        r.probing = False
        if ok:
            self.q.put((r.name, proc, "ready", None))
