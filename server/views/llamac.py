"""Header buttons that need a running server: WebUI and LlamaC (downloaded on first use) (LlamacMixin)."""
import os
import queue
import threading
from tkinter import messagebox

from server.constants import IS_WIN
from server.netutil import open_url
from server.services import llamac

LC_TEXT = "\U0001F4AC LlamaC"


class LlamacMixin:
    """WebUI / LlamaC header buttons. The download runs in a thread that only puts messages on _lc_q."""
    def _build_client_buttons(self, parent):
        T, F = self.T, self.F
        self._lc_q = queue.Queue()
        self._lc_busy = False
        self._client_shown = ()
        self.btn_webui = self.Btn(parent, "\U0001F310 WebUI", self.open_webui, T["panel2"], T["hover"], font=F["bold"])
        self.btn_llamac = self.Btn(parent, LC_TEXT, self.open_llamac, T["panel2"], T["hover"], font=F["bold"])

    def _sync_client_buttons(self):
        """WebUI: the selected model's server runs (it opens that one). LlamaC: any server runs."""
        r = self.runners.get(self.selected)
        shown = ((self.btn_webui,) if r and r.alive() else ()) + \
                ((self.btn_llamac,) if IS_WIN and (self._lc_busy or self.running_count()) else ())
        if shown == self._client_shown:
            return
        self._client_shown = shown
        for b in (self.btn_webui, self.btn_llamac):
            b.pack_forget()
        for b in shown:
            b.pack(side="left", padx=3)

    def open_llamac(self):
        if self._lc_busy:
            return
        exe = llamac.exe_path(self.app_dir)
        if os.path.isfile(exe):
            self._lc_run(exe)
            return
        self._lc_busy = True
        self.btn_llamac.config(text="\u2B07 LlamaC\u2026", cursor="watch")
        self.flash("Downloading LlamaC\u2026", self.T["accent"])

        def work():
            try:
                self._lc_q.put(("done", llamac.install(self.app_dir, self.app_version,
                                                       lambda d, t: self._lc_q.put(("progress", (d, t))))))
            except Exception as e:
                self._lc_q.put(("error", e))
        threading.Thread(target=work, daemon=True).start()
        self.after(100, self._lc_poll)

    def _lc_poll(self):
        try:
            while True:
                kind, data = self._lc_q.get_nowait()
                if kind == "progress":
                    done, total = data
                    if total:
                        self.btn_llamac.config(text=f"\u2B07 LlamaC {done * 100 // total}%")
                    continue
                self._lc_busy = False
                self.btn_llamac.config(text=LC_TEXT, cursor="hand2")
                self._sync_client_buttons()
                if kind == "done":
                    self._lc_run(data)
                else:
                    self._lc_failed(data)
                return
        except queue.Empty:
            pass
        self.after(100, self._lc_poll)

    def _lc_failed(self, err):
        hint = f"No write access to {self.app_dir}.\n\n" if isinstance(err, PermissionError) else ""
        if messagebox.askyesno("LlamaC download failed", f"{hint}{err}\n\nOpen the release page to download it by hand?\n"
                               f"Unpack it into {self.app_dir}"):
            open_url(llamac.RELEASES_URL)

    def _lc_run(self, exe):
        try:
            os.startfile(exe, cwd=self.app_dir)
            self.flash("LlamaC started")
        except OSError as e:
            messagebox.showerror("Cannot start LlamaC", f"{exe}\n\n{e}")
