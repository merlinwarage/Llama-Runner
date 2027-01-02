import os, sys, traceback, subprocess

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--mcp-bridge":
    # started by llama-server as a stdio MCP server for an agent workflow; no UI
    from server.agents.bridge import main as _bridge_main
    sys.exit(_bridge_main(sys.argv[2:]))

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--send-ctrl-c":
    # helper for a graceful server stop: delivers Ctrl+C to the console of the given pid; no UI
    from server.ctrl_c import send_ctrl_c_main as _ctrl_c_main
    sys.exit(_ctrl_c_main(sys.argv[2:]))

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--spawn-detached":
    # helper: starts llama-server outside this app's process tree and exits with its pid (see server/detach.py).
    # Kept inline: importing the server package would load the whole UI and slow every start.
    def _spawn_main(argv):
        import msvcrt, _winapi
        if len(argv) < 2:
            return -2
        out = None
        try:
            out = msvcrt.open_osfhandle(_winapi.GetStdHandle(_winapi.STD_OUTPUT_HANDLE), 0)
            p = subprocess.Popen(argv[1:], cwd=argv[0] or None, stdin=subprocess.DEVNULL, stdout=out,
                                 stderr=subprocess.STDOUT, creationflags=0x08000000)  # CREATE_NO_WINDOW: own hidden console
            return p.pid
        except Exception as e:
            if out is not None:
                try:
                    os.write(out, f"Cannot start llama-server: {e}\n".encode("utf-8", "replace"))
                except OSError:
                    pass
            return -1
    sys.exit(_spawn_main(sys.argv[2:]))

if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "--after-update":
    # restarted by the app updater: wait for the old process to exit (files, ports, servers), then start normally
    from server.services.app_update import wait_pid as _wait_pid
    _wait_pid(sys.argv[2])
    del sys.argv[1:3]

import tkinter as tk
from tkinter import messagebox, ttk
import tkinter.font as tkfont

from bench_panel import BenchPanel
from server_panel import ServerPanel

VERSION = "v12.1.0"
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
LOG = os.path.join(APP_DIR, "runner.log")

T = dict(
    bg="#0d1117", side="#010409", panel="#161b22", panel2="#1c2230", border="#30363d",
    text="#e6edf3", muted="#8b949e", accent="#58a6ff", accent_bg="#1f6feb",
    ok="#3fb950", warn="#d29922", err="#f85149", term="#0d1117", hover="#21262d", sel="#1f2a3d",
)
UI = "Segoe UI"
MONO = "Cascadia Code"


def dark_titlebar(win):
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4)
    except Exception:
        pass


def set_app_icon(win):
    # frozen: packer/boot.py sets sys._MEIPASS to the unpacked runtime dir (holds assets/app.ico); from source: assets/
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    ico = os.path.join(base, "assets", "app.ico")
    try:
        if sys.platform == "win32" and not getattr(sys, "frozen", False):
            # own taskbar group when run via py.exe, so the taskbar shows this icon, not Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LlamaRunner.App")
        if os.path.isfile(ico):
            win.iconbitmap(default=ico)  # default= also applies to every later Toplevel/dialog
    except Exception:
        pass


def pick_font(root, wanted, fallback):
    return wanted if wanted in tkfont.families(root) else fallback


class HoverButton(tk.Label):
    def __init__(self, master, text, command, bg, hover, fg=None, padx=14, pady=6, **kw):
        super().__init__(master, text=text, bg=bg, fg=fg or T["text"], padx=padx, pady=pady, cursor="hand2", **kw)
        self._bg, self._hover, self._cmd = bg, hover, command
        self.bind("<Enter>", lambda e: self.config(bg=self._hover))
        self.bind("<Leave>", lambda e: self.config(bg=self._bg))
        self.bind("<Button-1>", lambda e: self._cmd())


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"llama-server runner {VERSION}")
        w, h = 1400, 860
        x = (self.winfo_screenwidth() - w) // 2
        y = (self.winfo_screenheight() - h) // 3
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(900, 600)
        self.configure(bg=T["bg"])
        set_app_icon(self)
        global UI, MONO
        UI = pick_font(self, "Segoe UI", "TkDefaultFont")
        MONO = pick_font(self, "Cascadia Code", pick_font(self, "Consolas", "Courier New"))
        self.f_ui, self.f_bold, self.f_small = (UI, 10), (UI, 10, "bold"), (UI, 8)
        self.f_title, self.f_mono = (UI, 15, "bold"), (MONO, 10)
        self._style()
        self._layout()
        self._bind_keys()
        self.after(100, lambda: dark_titlebar(self))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(300, self._first_run_update)
        self.srv.app_update_start()

    def _first_run_update(self):
        """First run (no llama-server yet): fetch it with the in-app updater, so it is tracked (progress in Settings,
        on_close warns). The script writes its version file next to itself, in llama-server/."""
        if os.name != "nt":
            return
        d = os.path.join(APP_DIR, "llama-server")
        if os.path.exists(os.path.join(d, ".llama_cpp-version")) or not os.path.isfile(os.path.join(d, "update-llama-server.ps1")):
            return
        try:
            _shown, exe, _own = self.srv.server_exe({})
            if os.path.isfile(exe):
                return  # a llama-server is already configured
            self.srv._update_llama_server()
        except Exception:
            pass

    def _style(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        for o in ("Vertical", "Horizontal"):
            st.configure(f"{o}.TScrollbar", background=T["panel2"], troughcolor=T["term"], bordercolor=T["term"],
                         arrowcolor=T["muted"], lightcolor=T["panel2"], darkcolor=T["panel2"], gripcount=0, relief="flat")
            st.map(f"{o}.TScrollbar", background=[("disabled", T["panel2"]), ("active", T["border"])])
        st.configure("Vertical.TScrollbar", width=10)
        st.configure("TCombobox", fieldbackground=T["panel"], background=T["panel2"], foreground=T["text"],
                     arrowcolor=T["muted"], bordercolor=T["border"], lightcolor=T["panel"], darkcolor=T["panel"],
                     insertcolor=T["text"], selectbackground=T["panel"], selectforeground=T["text"])
        st.map("TCombobox", fieldbackground=[("readonly", T["panel"])], foreground=[("readonly", T["text"])],
               selectbackground=[("readonly", T["panel"])], selectforeground=[("readonly", T["text"])],
               bordercolor=[("focus", T["accent"])])
        self.option_add("*TCombobox*Listbox.background", T["panel"])
        self.option_add("*TCombobox*Listbox.foreground", T["text"])
        self.option_add("*TCombobox*Listbox.selectBackground", T["accent_bg"])
        self.option_add("*TCombobox*Listbox.selectForeground", "white")

    def _layout(self):
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)
        side = tk.Frame(self, bg=T["side"], width=280)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        side.pack_propagate(False)
        head = tk.Frame(side, bg=T["side"])
        head.pack(fill="x", padx=16, pady=(18, 4))
        tk.Label(head, text="\u26A1 Llama-Runner", bg=T["side"], fg=T["text"], font=self.f_title).pack(side="left")

        switch = tk.Frame(side, bg=T["panel"], highlightthickness=1, highlightbackground=T["border"])
        switch.pack(fill="x", padx=14, pady=(8, 0))
        self.mode_btns = {}
        for i, (name, text, cmd) in enumerate((("servers", "Servers", self.show_servers), ("bench", "Benchmark", self.show_bench))):
            switch.grid_columnconfigure(i, weight=1, uniform="m")
            self.mode_btns[name] = HoverButton(switch, text, cmd, T["panel"], T["hover"], font=self.f_bold, pady=5)
            self.mode_btns[name].grid(row=0, column=i, sticky="ew", padx=2, pady=2)

        fonts = dict(ui=self.f_ui, bold=self.f_bold, small=self.f_small, small_b=(UI, 8, "bold"),
                     mono=self.f_mono, mono_s=(MONO, 9), h=(UI, 13, "bold"))
        self.srv = ServerPanel(self, T, HoverButton, fonts, APP_DIR, on_ini_changed=self.sync_bench, on_activate=self.sync_bench,
                               app_version=VERSION, on_show=self.show_servers, on_bench=self.show_bench)
        self.bench = BenchPanel(self, T, HoverButton, fonts, APP_DIR, servers_running=self.srv.running_count)
        self.srv.grid(row=0, column=1, sticky="nsew")
        self.bench.grid(row=0, column=1, sticky="nsew")
        self.bench.grid_remove()
        self._paint_mode()

        foot = tk.Frame(side, bg=T["side"])
        foot.pack(fill="x", padx=14, pady=12, side="bottom")
        HoverButton(foot, "\uFF0B New from GGUF\u2026", self.new_model, T["accent_bg"], "#388bfd", fg="white",
                    font=self.f_bold, anchor="w").pack(fill="x", pady=(0, 6))
        HoverButton(foot, "\u21BB Reload models.ini  Ctrl+R", self.reload, T["panel"], T["hover"], font=self.f_ui, anchor="w").pack(fill="x")
        self.srv.build_sidebar(side)
        hf_btn = HoverButton(head, "⌕ HF", self.srv.open_hf_search, T["panel"], T["hover"], font=(UI, 9, "bold"),
                             padx=10, pady=4)
        self.srv.attach_hf_button(hf_btn)  # packed to the right only while huggingface.co is reachable
        au_btn = HoverButton(head, "\u2B06", self.srv.app_update_click, T["accent_bg"], "#388bfd", fg="white",
                             font=(UI, 9, "bold"), padx=8, pady=4)
        self.srv.attach_app_update_button(au_btn)  # shown only while a newer release is known

    def _bind_keys(self):
        def srv(fn, bench=None):
            """Shortcut of the visible panel: fn for the servers, bench (if any) for the benchmark."""
            def h(e=None):
                f = fn if self.srv.winfo_ismapped() else bench
                if f:
                    f()
                    return "break"
            return h
        b = self.bind
        b("<F5>", srv(self.srv.toggle_start, self.bench.start))
        b("<Shift-F5>", srv(self.srv.stop, self.bench.stop))
        b("<F6>", srv(self.srv.open_webui))
        for k in ("<Control-s>", "<Control-S>"):
            b(k, srv(self.srv.save))
        b("<Control-r>", lambda e: self.reload())
        b("<Control-f>", lambda e: (self.srv.focus_filter(), "break")[-1])
        b("<Control-l>", srv(self.srv.clear_log, self.bench.clear))
        b("<Control-N>", srv(self.srv.new_from_gguf))
        b("<Control-D>", srv(self.srv.duplicate))
        for i, (n, bn) in enumerate((("console", "tests"), ("config", "results"), ("settings", "log"), (None, "settings")), 1):
            b(f"<Control-Key-{i}>", srv(n and (lambda n=n: self.srv.show_tab(n)), lambda n=bn: self.bench.show_tab(n)))
        b("<FocusIn>", self._focus_in)

    def _focus_in(self, e):
        if e.widget is self and self.srv.winfo_ismapped():
            self.srv.check_external()

    def reload(self):
        if self.srv.dirty and not messagebox.askyesno("Unsaved changes", "Discard unsaved changes and reload models.ini?"):
            return
        self.srv.reload_ini()
        self.sync_bench()
        added, _err = self.srv.scan_models_path()
        if added:
            self.srv.flash(f"Reloaded \u00B7 added {added} model(s) from folder")

    def sync_bench(self, _path=None):
        """models.ini or the selection changed: a visible benchmark view follows (a hidden one is refreshed when shown).
        A click in the model list keeps the current view: both work on the selected model."""
        if self.bench.winfo_manager():
            self.bench.set_model(None if self.srv.selected == "*" else self.srv.selected, self.srv.ini_path)

    def new_model(self):
        self.show_servers()  # the new model is configured there
        self.srv.new_from_gguf()

    def _paint_mode(self):
        for name, on in (("servers", self.srv.winfo_manager()), ("bench", self.bench.winfo_manager())):
            b = self.mode_btns[name]
            b._bg, b._hover = (T["accent_bg"],) * 2 if on else (T["panel"], T["hover"])
            b.config(bg=b._bg, fg="white" if on else T["muted"])

    def show_bench(self):
        if not self.bench.winfo_manager():
            self.srv.grid_remove()
            self.bench.grid()
            self._paint_mode()
            self.sync_bench()

    def show_servers(self):
        if not self.srv.winfo_manager():
            self.bench.grid_remove()
            self.srv.grid()
            self._paint_mode()

    def report_callback_exception(self, exc, val, tb):
        msg = "".join(traceback.format_exception(exc, val, tb))
        try:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except Exception:
            pass
        try:
            self.srv.flash("internal error - see runner.log", T["err"])
        except Exception:
            pass

    def on_close(self):
        if self._prepare_close():
            self.destroy()

    def restart_app(self):
        """After an app update: close as usual (same questions), then start the new exe, which waits for this pid."""
        if not getattr(sys, "frozen", False) or not self._prepare_close():
            return
        try:
            flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            subprocess.Popen([sys.executable, "--after-update", str(os.getpid())], cwd=APP_DIR, close_fds=True,
                             creationflags=flags)
        except OSError as e:
            messagebox.showerror("Restart failed", f"{e}\n\nStart Llama-Runner again by hand.")
        self.destroy()

    def _prepare_close(self):
        """Ask everything, then stop servers/bench. False = the user cancelled, nothing was stopped."""
        if self.srv.app_updating():
            messagebox.showinfo("App update running", "Llama-Runner is being updated. Wait until it has finished.")
            return False
        if self.srv.updating() and not messagebox.askyesno(
                "Update running", "llama-server is being updated.\nQuitting now can leave a half-installed build. Quit anyway?"):
            return False
        try:  # agent inspector edits are saved on a 500 ms timer / on focus-out: flush them now
            self.srv._g_apply_name()
            self.srv._g_flush_save()
        except Exception:
            pass
        # ask everything first: once servers are stopped, answering No would leave the app open with them dead
        if self.srv.dirty and not messagebox.askyesno("Unsaved changes", "Exit and discard unsaved config changes?"):
            return False
        n = self.srv.running_count()
        if n and self.srv.s.get("stop_on_exit", "1") == "1":
            if not messagebox.askyesno("Server running", "A llama-server process is still running.\nStop it and exit?"):
                return False
            self.srv.shutdown()
        self.bench.stop()
        return True


if __name__ == "__main__":
    App().mainloop()
