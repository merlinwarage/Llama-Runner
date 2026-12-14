"""Settings tab (split from server_panel.py)"""
import os
import queue
import re
import shlex
import subprocess
import threading
import tkinter as tk
from bench_panel import resolve_path
from tkinter import filedialog
from tkinter import messagebox
from tkinter import ttk

from server.constants import GLOBAL, IS_WIN, NO_WINDOW
from server.ini_doc import parse_kv
from server.settings_store import write_setting
from server.widgets.tooltip import Tooltip

UPD_IDLE, UPD_BUSY = "↻ Update llama-server", "↻ Updating…"
UPD_STEP_RE = re.compile(r"^\[(\d+)/(\d+)\]\s*(.*?)\.*$")                      # "[3/4] Main binaries..."
UPD_DL_RE = re.compile(r"Downloading\.\.\.\s*(\d+)%\s*\((.*)\)")             # "Downloading... 45% (159,5 / 354,4 MB)"


class SettingsMixin:
    """Settings tab."""
    def _build_settings(self):
        T, F = self.T, self.F
        page = tk.Frame(self, bg=T["bg"])
        page.grid_columnconfigure(0, weight=1)
        form = tk.Frame(page, bg=T["term"], highlightthickness=1, highlightbackground=T["border"])
        form.grid(row=0, column=0, sticky="ew", padx=18)
        form.grid_columnconfigure(1, weight=1)
        rows = [("server_exe", "llama-server executable", "file", "relative paths are resolved against the app folder, then PATH"),
                ("models_ini", "Models config (models.ini)", "file", "shared with the Benchmark menu"),
                ("models_path", "Models folder", "dir", "if set, scans recursively for .gguf / .safetensors into models.ini"),
                ("extra_args", "Extra args for every server", "text", "raw, appended to every command (e.g. --no-webui --metrics)"),
                ("mcp_config", "MCP config path", "file", "passed as --mcp-servers-config; relative = app folder, then llama-server folder"),
                ("hub_port", "Agent hub port", "text", "keep fixed so copied MCP configs stay valid; 0 = random"),
                ("tool_wait", "Agent tool wait (s)", "text", "keep below your chat client's tool timeout")]
        for i, (key, label, kind, hint) in enumerate(rows):
            var = tk.StringVar(value=self.s[key])
            self.svars[key] = var
            tk.Label(form, text=label, bg=T["term"], fg=T["text"], font=F["ui"], anchor="w").grid(row=i, column=0, sticky="w", padx=(14, 10), pady=6)
            self._entry(form, var).grid(row=i, column=1, sticky="ew", pady=6, ipady=3)
            if kind in ("file", "dir"):
                self.Btn(form, "\u2026", lambda k=key, kd=kind: self._browse_setting(k, kd), T["panel2"], T["hover"], font=F["ui"], padx=10, pady=3).grid(row=i, column=2, padx=(6, 0))
            tk.Label(form, text=hint, bg=T["term"], fg=T["muted"], font=F["small"], anchor="w").grid(row=i, column=3, sticky="w", padx=10)
        checks = (("use_mcp", "Use MCP by default (each model can override this in its Config tab)"),
                  ("open_browser", "Open the WebUI in the browser when a server is ready"),
                  ("stop_on_exit", "Stop the running server when this app closes"),
                  ("check_updates", "Check GitHub for a new Llama-Runner release when the app starts"))
        for j, (key, label) in enumerate(checks):
            var = tk.IntVar(value=1 if self.s[key] == "1" else 0)
            self.svars[key] = var
            var.trace_add("write", self._save_checks)
            tk.Checkbutton(form, text=label, variable=var, bg=T["term"], fg=T["text"], selectcolor=T["panel2"],
                           activebackground=T["term"], activeforeground=T["text"], font=F["ui"], bd=0, highlightthickness=0,
                           cursor="hand2").grid(row=len(rows) + j, column=1, columnspan=3, sticky="w", pady=4)
        # agentic mode is not a settings.ini key: it is [*] models-max in models.ini (0 = on, 1 = off), shown live
        self.agentic_var = tk.IntVar(value=1 if self.multi_mode() else 0)
        r = len(rows) + len(checks)
        tk.Checkbutton(form, text="Agentic mode: run several models side by side and show the Agent graph",
                       variable=self.agentic_var, command=lambda: self.set_agentic(bool(self.agentic_var.get())),
                       bg=T["term"], fg=T["text"], selectcolor=T["panel2"], activebackground=T["term"], activeforeground=T["text"],
                       font=F["ui"], bd=0, highlightthickness=0, cursor="hand2").grid(row=r, column=1, columnspan=3, sticky="w", pady=(4, 0))
        tk.Label(form, text="sets models-max in models.ini [*]: on = 0 (unlimited), off = 1 (one model at a time)", bg=T["term"],
                 fg=T["muted"], font=F["small"], anchor="w").grid(row=r + 1, column=1, columnspan=3, sticky="w", padx=(24, 0), pady=(0, 4))
        tk.Frame(form, height=8, bg=T["term"]).grid(row=r + 2)
        bar = tk.Frame(page, bg=T["bg"])
        bar.grid(row=1, column=0, sticky="ew", padx=18, pady=12)
        self.Btn(bar, "\U0001F4BE Apply & save", self.apply_settings, T["accent_bg"], "#388bfd", fg="white", font=F["bold"]).pack(side="left")
        self.upd_btn = self.Btn(bar, UPD_IDLE, self._update_llama_server, T["panel"], T["hover"], font=F["ui"])
        self.upd_btn.pack(side="left", padx=(6, 0))
        self.llama_version_lbl = tk.Label(bar, text="v" + self._read_llama_version(), bg=T["bg"], fg=T["warn"], font=F["small"])
        self.llama_version_lbl.pack(side="left", padx=(6, 0))
        ttk.Style(self).configure("Upd.Horizontal.TProgressbar", troughcolor=T["panel"], background=T["accent_bg"],
                                  bordercolor=T["border"], lightcolor=T["accent_bg"], darkcolor=T["accent_bg"], thickness=8)
        self.upd_bar = ttk.Progressbar(bar, style="Upd.Horizontal.TProgressbar", length=180, maximum=100)
        self.upd_status = tk.Label(bar, text="", bg=T["bg"], fg=T["muted"], font=F["small"], anchor="w")
        self.upd_status.pack(side="left", padx=(10, 0))
        self.upd_tip = Tooltip([self.upd_status], T, F["mono_s"], wrap=900)
        self._upd_proc, self._upd_hide_job = None, None
        self._build_app_update_bar(page, 2)

        tk.Label(page, justify="left", anchor="w", bg=T["bg"], fg=T["muted"], font=F["small"], text=("Shortcuts:")).grid(row=3, column=0, sticky="w", padx=18, pady=(4, 0))

        page.columnspacing = 6

        shortcuts = [
            ("F5", "start / restart"),
            ("Shift+F5", "stop"),
            ("F6", "open WebUI"),
            ("Ctrl+S", "save"),
            ("Ctrl+F", "filter models"),
            ("Up/Down in filter", "switch model"),
            ("Ctrl+Shift+N", "new from GGUF"),
            ("Ctrl+Shift+D", "duplicate"),
            ("Ctrl+R", "reload models.ini"),
            ("Ctrl+L", "clear log"),
            ("Ctrl+1 / 2 / 3", "tabs"),
        ]
        block = tk.Frame(page, bg=T["bg"])
        block.grid(row=4, column=0, sticky="nw", padx=18, pady=2)
        half = (len(shortcuts) + 1) // 2
        for i, (sc, desc) in enumerate(shortcuts):
            col, row = divmod(i, half)
            c = col * 2
            tk.Label(block, text=sc, bg=T["bg"], fg=T["text"], font=F["small_b"], anchor="w", justify="left").grid(
                row=row, column=c, sticky="w", padx=(0 if col == 0 else 24, 6))
            tk.Label(block, text=desc, bg=T["bg"], fg=T["muted"], font=F["small"], anchor="w", justify="left").grid(
                row=row, column=c + 1, sticky="w", padx=(0, 6))

        return page

    def _browse_setting(self, key, kind="file"):
        cur = resolve_path(self.svars[key].get(), self.app_dir)
        if kind == "dir":
            p = filedialog.askdirectory(initialdir=cur if cur and os.path.isdir(cur) else self.app_dir)
        else:
            p = filedialog.askopenfilename(initialdir=os.path.dirname(cur) if cur and os.path.isdir(os.path.dirname(cur)) else self.app_dir)
        if p:
            self.svars[key].set(os.path.normpath(p))

    def _save_checks(self, *_):
        # checkboxes take effect immediately (no Apply needed)
        keys = ("use_mcp", "open_browser", "stop_on_exit", "check_updates")
        if not self.svars or any(k not in self.svars for k in keys):
            return
        vals = {k: str(int(self.svars[k].get())) for k in keys}
        try:
            write_setting(self.settings_path, "server", vals)
        except OSError as e:
            messagebox.showerror("Save failed", str(e))
            return
        self.s.update(vals)
        self._after_change()
        self.flash("Setting saved")

    def set_agentic(self, on):
        """Agentic mode = [*] models-max in models.ini: 0 (unlimited, Agent graph shown) or 1 (one model at a time)."""
        if on == self.multi_mode():
            return
        if self.dirty and not self._confirm_leave():
            self.agentic_var.set(0 if on else 1)
            return
        want = "0" if on else "1"
        if not self.doc.has(GLOBAL):
            self.doc.add(GLOBAL, [])
        lines, found = self.doc.body(GLOBAL), False
        for i, ln in enumerate(lines):
            kv = parse_kv(ln)
            if kv and kv[0].lstrip("-") == "models-max":
                lines[i], found = f"models-max = {want}", True
        if not found:
            while lines and not lines[-1].strip():
                lines.pop()
            lines.append(f"models-max = {want}")
        self.doc.set_body(GLOBAL, lines)
        if not self._write_ini():
            self.reload_ini()  # drop the unsaved change, keep the checkbox truthful
            self.agentic_var.set(1 if self.multi_mode() else 0)
            return
        if self.selected == GLOBAL:
            self._load_form()
        for n in self.items:
            self._refresh_item(n)
        if self.on_ini_changed:
            self.on_ini_changed(self.ini_path)
        if on:
            self.console_mode = "graph"
        else:
            self.stop_hub()  # no agents without several servers; the graph poll restarts it when turned back on
        self._sync_console_mode()
        running = self.running_count()
        if not on and running > 1:
            self.flash(f"Agentic mode off (models-max = 1). {running} servers are still running until you stop them.",
                       self.T["warn"])
        else:
            self.flash(f"Agentic mode {'on' if on else 'off'}: models-max = {want} in [*]")

    def apply_settings(self):
        v = {k: (var.get() if isinstance(var, tk.IntVar) else var.get().strip()) for k, var in self.svars.items()}
        if v["extra_args"]:
            try:
                shlex.split(v["extra_args"], posix=False)
            except ValueError as e:
                messagebox.showerror("Invalid extra args", str(e))
                return
        hub_port = v["hub_port"] or "0"
        if not hub_port.isdigit() or int(hub_port) > 65535:
            messagebox.showerror("Invalid agent hub port", "Use a port number (1-65535), or 0 for a random port.")
            return
        tool_wait = v["tool_wait"] or "50"
        if not tool_wait.isdigit() or not 5 <= int(tool_wait) <= 3600:
            messagebox.showerror("Invalid agent tool wait", "Use a number of seconds between 5 and 3600.")
            return
        hub_changed = hub_port != self.s.get("hub_port")
        old_ini = self.s["models_ini"]
        # ask before anything is written: cancelling afterwards would leave settings.ini half-applied
        if (v["models_ini"] or "models.ini") != old_ini and self.dirty and not self._confirm_leave():
            return
        try:
            write_setting(self.settings_path, "server", {"server_exe": v["server_exe"] or "llama-server.exe", "extra_args": v["extra_args"],
                                                         "open_browser": int(v["open_browser"]), "stop_on_exit": int(v["stop_on_exit"]),
                                                         "mcp_config": v["mcp_config"] or "mcp.json", "use_mcp": int(v["use_mcp"]),
                                                         "hub_port": hub_port, "tool_wait": tool_wait})
            write_setting(self.settings_path, "paths", {"models_ini": v["models_ini"] or "models.ini",
                                                        "models_path": v["models_path"]})
        except OSError as e:
            messagebox.showerror("Save failed", str(e))
            return
        self.s.update(server_exe=v["server_exe"] or "llama-server.exe", extra_args=v["extra_args"], models_ini=v["models_ini"] or "models.ini",
                      models_path=v["models_path"],
                      open_browser=str(int(v["open_browser"])), stop_on_exit=str(int(v["stop_on_exit"])),
                      mcp_config=v["mcp_config"] or "mcp.json", use_mcp=str(int(v["use_mcp"])), hub_port=hub_port, tool_wait=tool_wait)
        if self.hub:
            self.hub.tool_wait = int(tool_wait)
        hub_was_running = hub_changed and self.hub
        if hub_was_running:
            self.stop_hub()  # restarted on the new port by the graph view; running main servers need a restart
        if self.s["models_ini"] != old_ini:
            self.reload_ini()
            if self.on_ini_changed:
                self.on_ini_changed(self.ini_path)
        added, scan_err = self.scan_models_path()
        self._after_change()
        if hub_was_running:
            self.flash("Agent hub port changed: restart the main server and re-copy MCP configs", self.T["warn"])
        elif scan_err:
            self.flash(f"Settings saved ({scan_err})", self.T["warn"])
        elif added:
            self.flash(f"Settings saved \u00B7 added {added} model(s) from folder")
        else:
            self.flash("Settings saved")

    def _llama_version_path(self):
        return os.path.join(self.app_dir, "llama-server", ".llama_cpp-version")

    def _read_llama_version(self):
        try:
            with open(self._llama_version_path(), "r") as f:
                return f.read().strip()
        except OSError:
            return ""

    # --- llama-server update: runs the script hidden and turns its output into a progress bar + status line ---

    def updating(self):
        return self._upd_proc is not None and self._upd_proc.poll() is None

    def _update_llama_server(self):
        if self.updating():
            return
        script = os.path.join(self.app_dir, "llama-server", "update-llama-server.ps1")
        if not os.path.isfile(script):
            messagebox.showerror("Update failed", f"Update script not found:\n{script}")
            return
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script]
        try:
            proc = subprocess.Popen(cmd, cwd=os.path.dirname(script), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except OSError as e:
            messagebox.showerror("Update failed", str(e))
            return
        self._upd_proc, self._upd_q, self._upd_log, self._upd_step = proc, queue.Queue(), [], ""
        self._upd_before = self._read_llama_version()
        if self._upd_hide_job:
            self.after_cancel(self._upd_hide_job)
            self._upd_hide_job = None
        self.upd_btn.config(text=UPD_BUSY, cursor="watch")
        self.upd_tip.text = ""
        self._upd_show("starting…", None)
        threading.Thread(target=self._upd_reader, args=(proc, self._upd_q), daemon=True).start()
        self.after(100, self._upd_poll)

    @staticmethod
    def _upd_reader(proc, q):
        enc = "oem" if IS_WIN else "utf-8"         # Windows PowerShell writes redirected output in the OEM code page
        try:
            for raw in iter(proc.stdout.readline, b""):
                q.put(raw.decode(enc, "replace").rstrip("\r\n"))
        except Exception:
            pass
        q.put(None)

    def _upd_show(self, text, pct, color=None):
        """pct: 0-100 = determinate bar, None = busy (indeterminate), False = hide the bar."""
        if pct is False:
            self.upd_bar.stop()
            self.upd_bar.pack_forget()
        else:
            if not self.upd_bar.winfo_ismapped():
                self.upd_bar.pack(side="left", padx=(12, 0), before=self.upd_status)
            if pct is None:
                if str(self.upd_bar.cget("mode")) != "indeterminate":
                    self.upd_bar.config(mode="indeterminate")
                    self.upd_bar.start(15)
            else:
                if str(self.upd_bar.cget("mode")) != "determinate":
                    self.upd_bar.stop()
                    self.upd_bar.config(mode="determinate")
                self.upd_bar["value"] = pct
        self.upd_status.config(text=text, fg=color or self.T["muted"])

    def _upd_poll(self):
        try:
            for _ in range(200):
                line = self._upd_q.get_nowait()
                if line is None:
                    self._upd_finish(self._upd_proc.wait())
                    return
                self._upd_line(line)
        except queue.Empty:
            pass
        self.after(100, self._upd_poll)

    def _upd_line(self, line):
        s = line.strip()
        if not s:
            return
        self._upd_log = (self._upd_log + [line.rstrip()])[-40:]
        self.upd_tip.text = "\n".join(self._upd_log)
        sep = "  ·  "
        m = UPD_STEP_RE.match(s)
        if m:
            self._upd_step = f"{m.group(1)}/{m.group(2)}  {m.group(3)}"
            self._upd_show(self._upd_step, None)
            return
        m = UPD_DL_RE.search(s)
        if m:
            self._upd_show(f"{self._upd_step}{sep}downloading {m.group(1)}%  ({m.group(2)})", int(m.group(1)))
        elif s.startswith("Extracting"):
            self._upd_show(f"{self._upd_step}{sep}extracting…", None)
        elif line.startswith("   "):                      # the script's indented detail lines
            self._upd_show(f"{self._upd_step}{sep}{s}", None)

    def _upd_error(self, limit=160):
        """The script's error message: PowerShell prints it as '<script>.ps1 : msg', wrapped over several lines."""
        log = self._upd_log
        i = next((i for i, ln in enumerate(log) if ".ps1 : " in ln), None)
        if i is None:
            err = next((ln.strip() for ln in reversed(log) if not ln.lstrip().startswith(("+", "At "))), "")
        else:
            parts = [log[i].split(".ps1 : ", 1)[1]]
            for ln in log[i + 1:]:
                if ln.lstrip().startswith(("+", "At ")):
                    break
                parts.append(ln.strip())
            err = "".join(parts)
        return err if len(err) <= limit else err[:limit - 1] + "…"

    def _upd_finish(self, code):
        self._upd_proc = None
        self.upd_btn.config(text=UPD_IDLE, cursor="hand2")
        ver = self._read_llama_version()
        if ver:
            self.llama_version_lbl.config(text="v" + ver)
        if code == 0:
            msg = f"updated to {ver}" if ver and ver != self._upd_before else f"already up to date ({ver or '?'})"
            self._upd_show("✓ " + msg, 100, self.T["ok"])
            self.flash("llama-server " + msg)
            self._upd_hide_job = self.after(5000, lambda: self.upd_bar.pack_forget())
            return
        err = self._upd_error()
        if self.running_count():
            err += "  (a server is running: stop it and retry if its files were locked)"
        self._upd_show(f"✗ update failed (exit {code}): {err}  – hover for the log", False, self.T["err"])
        self.flash("llama-server update failed", self.T["err"])
