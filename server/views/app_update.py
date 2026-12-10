"""Llama-Runner self-update: background check on start, sidebar badge, Settings row with progress (AppUpdateMixin)."""
import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox
from tkinter import ttk

from server.netutil import open_url
from server.services import app_update as au

AU_CHECK, AU_BUSY = "⬆ Check for app updates", "⬆ Working…"
AU_START_DELAY_MS = 4000  # let the UI settle before going online
NOTES_MAX = 900


class AppUpdateMixin:
    """Self-update of the app from the latest GitHub release. Network and file work run in a thread (au service)."""
    def _init_app_update(self, version):
        self.app_version = version
        self._au_q = queue.Queue()
        self._au_info = None        # latest release info from the last successful check
        self._au_job = None         # "check" / "install" while a thread runs
        self._au_stage = ""         # install stage: download / extract / install
        self._au_installed = ""     # tag installed in this session (restart pending)
        self._au_manual = False
        self.au_side_btn = None

    def _build_app_update_bar(self, page, row):
        T, F = self.T, self.F
        bar = tk.Frame(page, bg=T["bg"])
        bar.grid(row=row, column=0, sticky="ew", padx=18, pady=(0, 10))
        self.au_btn = self.Btn(bar, AU_CHECK, self.app_update_click, T["panel"], T["hover"], font=F["ui"])
        self.au_btn.pack(side="left")
        tk.Label(bar, text=f"Llama-Runner {self.app_version}", bg=T["bg"], fg=T["warn"], font=F["small"]).pack(side="left", padx=(6, 0))
        self.au_bar = ttk.Progressbar(bar, style="Upd.Horizontal.TProgressbar", length=180, maximum=100)
        self.au_status = tk.Label(bar, text="", bg=T["bg"], fg=T["muted"], font=F["small"], anchor="w")
        self.au_status.pack(side="left", padx=(10, 0))
        self.au_page_lnk = tk.Label(bar, text="release notes", bg=T["bg"], fg=T["accent"], font=F["small"], cursor="hand2")
        self.au_page_lnk.bind("<Button-1>", lambda e: open_url((self._au_info or {}).get("page") or au.RELEASES_URL))

    def attach_app_update_button(self, btn):
        """Sidebar badge, shown only while a newer release is known (or a restart is pending)."""
        self.au_side_btn = btn
        btn.pack_forget()

    def app_update_start(self):
        """On app start: delete leftovers of an earlier update, then check in the background if enabled."""
        threading.Thread(target=au.cleanup_old, args=(self.app_dir,), daemon=True).start()
        if self.s.get("check_updates", "1") == "1":
            self.after(AU_START_DELAY_MS, lambda: self._au_check(manual=False))

    def app_updating(self):
        return self._au_job == "install"

    # --- UI state ---

    def _au_show(self, text, pct=False, color=None):
        """pct: 0-100 = determinate bar, None = busy, False = hide the bar."""
        b = self.au_bar
        if pct is False:
            b.stop()
            b.pack_forget()
        else:
            if not b.winfo_ismapped():
                b.pack(side="left", padx=(12, 0), before=self.au_status)
            if pct is None:
                if str(b.cget("mode")) != "indeterminate":
                    b.config(mode="indeterminate")
                    b.start(15)
            else:
                if str(b.cget("mode")) != "determinate":
                    b.stop()
                    b.config(mode="determinate")
                b["value"] = pct
        self.au_status.config(text=text, fg=color or self.T["muted"])

    def _au_sync(self):
        """Buttons follow the state: busy / newer release known / restart pending / idle."""
        info = self._au_info
        newer = bool(info and au.is_newer(info["tag"], self.app_version))
        if self._au_job:
            text = AU_BUSY
        elif self._au_installed:
            text = f"↻ Restart to finish ({self._au_installed})"
        elif newer:
            text = f"⬆ Update to {info['tag']}"
        else:
            text = AU_CHECK
        self.au_btn.config(text=text, cursor="watch" if self._au_job else "hand2")
        if newer and not self.au_page_lnk.winfo_ismapped():
            self.au_page_lnk.pack(side="left", padx=(8, 0))
        b = self.au_side_btn
        if b is not None:
            if self._au_installed or newer:
                b.config(text="↻ Restart" if self._au_installed else f"⬆ {info['tag']}")
                if not b.winfo_ismapped():
                    b.pack(side="right", padx=(0, 6))
            else:
                b.pack_forget()

    # --- worker plumbing: the thread only puts messages on _au_q, the UI polls it ---

    def _au_run(self, job, fn):
        self._au_job = job
        self._au_sync()

        def work():
            try:
                self._au_q.put(("done", fn()))
            except Exception as e:
                self._au_q.put(("error", e))
        threading.Thread(target=work, daemon=True).start()
        self.after(100, self._au_poll)

    def _au_poll(self):
        try:
            while True:
                kind, data = self._au_q.get_nowait()
                if kind == "progress":
                    self._au_progress(*data)
                    continue
                job, self._au_job = self._au_job, None
                (self._au_check_done if job == "check" else self._au_install_done)(kind, data)
                self._au_sync()
                return
        except queue.Empty:
            pass
        self.after(100, self._au_poll)

    # --- check ---

    def _au_check(self, manual):
        if self._au_job or self._au_installed:
            return
        self._au_manual = manual
        if manual:
            self._au_show("checking GitHub…", None)
        self._au_run("check", lambda: au.fetch_latest(self.app_version))

    def _au_check_done(self, kind, data):
        manual = self._au_manual
        if kind == "error":
            self._au_show(f"update check failed: {data}", False, self.T["err"] if manual else None)
            return
        self._au_info = data
        if au.is_newer(data["tag"], self.app_version):
            self._au_show(f"{data['tag']} is available", False, self.T["accent"])
            if manual:
                self.after_idle(self._au_prompt)
            else:
                self.flash(f"Llama-Runner {data['tag']} is available: Settings → Update", self.T["accent"])
        else:
            self._au_show(f"✓ up to date (latest release: {data['tag'] or '?'})", False, self.T["ok"] if manual else None)

    # --- install ---

    def app_update_click(self):
        if self._au_job:
            return
        if self._au_installed:
            self._au_restart()
        elif self._au_info and au.is_newer(self._au_info["tag"], self.app_version):
            self._au_prompt()
        else:
            self._au_check(manual=True)

    def _au_prompt(self):
        info = self._au_info
        notes = info["notes"].replace("**", "").replace("`", "")
        if len(notes) > NOTES_MAX:
            notes = notes[:NOTES_MAX].rsplit("\n", 1)[0] + "\n…"
        head = f"Llama-Runner {info['tag']} is available (you have {self.app_version}).\n\n{notes}\n\n"
        if not au.frozen():
            if messagebox.askyesno("Update available", head + "Running from source: update with git.\nOpen the release page?"):
                open_url(info["page"])
            return
        if not info["asset"]:
            if messagebox.askyesno("Update available", head + "This release has no download for this build.\nOpen the release page?"):
                open_url(info["page"])
            return
        if self.updating():
            messagebox.showinfo("Update", "llama-server is being updated. Try again when it has finished.")
            return
        if not messagebox.askyesno("Update available", head + "Download and install it now?\nThe config folder is "
                                   "not touched. The app restarts when the files are in place."):
            return
        self.show_tab("settings")
        self._au_stage = ""
        self._au_show("downloading…", 0)
        info = dict(info)
        self._au_run("install", lambda: au.install(info, self.app_dir, self.app_version,
                                                   lambda st, d, t: self._au_q.put(("progress", (st, d, t)))))

    def _au_progress(self, stage, done, total):
        self._au_stage = stage
        if stage == "download":
            mb = lambda n: f"{n / 1048576:.1f}"
            if total:
                self._au_show(f"downloading {done * 100 // total}%  ({mb(done)} / {mb(total)} MB)", done * 100 // total)
            else:
                self._au_show(f"downloading {mb(done)} MB", None)
        elif stage == "extract":
            self._au_show("verifying and extracting…", None)
        else:
            self._au_show(f"installing {done}/{total} files", done * 100 // max(total, 1))

    def _au_install_done(self, kind, data):
        self._au_stage = ""
        if kind == "error":
            msg = str(data)
            if isinstance(data, PermissionError):
                msg = (f"No write access to {self.app_dir}.\nRun Llama-Runner as administrator once, or install the "
                       f"release manually.\n\n{data}")
            self._au_show(f"✗ app update failed: {data}", False, self.T["err"])
            messagebox.showerror("App update failed", msg + "\n\nNothing was changed.")
            return
        tag = self._au_info["tag"]
        self._au_installed = tag
        self._au_show(f"✓ {tag} installed: restart to use it", 100, self.T["ok"])
        self._au_sync()
        self._au_restart()

    def _au_restart(self):
        top = self.winfo_toplevel()
        if messagebox.askyesno("Restart Llama-Runner", f"Llama-Runner {self._au_installed} is installed.\nRestart now?"
                               "\n\n(Closing works as usual: you are asked about running servers and unsaved changes.)"):
            top.restart_app()
        else:
            self.flash(f"Llama-Runner {self._au_installed} is used from the next start", self.T["accent"])
