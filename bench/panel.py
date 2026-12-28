"""BenchPanel: llama-bench view, composed from per-view mixins."""
import os
import queue
import tkinter as tk

from bench.constants import SETTINGS_FILE
from bench.models_ini import load_models
from bench.settings_store import load_settings

from bench.views.shell import ShellMixin
from bench.views.tests import TestsMixin
from bench.views.results import ResultsMixin
from bench.views.log import LogMixin
from bench.views.settings import SettingsMixin
from bench.services.runner import RunnerMixin


class BenchPanel(
    ShellMixin,
    TestsMixin,
    ResultsMixin,
    LogMixin,
    SettingsMixin,
    RunnerMixin,
    tk.Frame,
):
    """The model comes from the app's sidebar (set_model); servers_running() counts the llama-servers that are up."""
    def __init__(self, master, T, Btn, fonts, app_dir, servers_running=lambda: 0):
        super().__init__(master, bg=T["bg"])
        self.T, self.Btn, self.F, self.app_dir = T, Btn, fonts, app_dir
        self.servers_running = servers_running
        self.settings_path = os.path.join(app_dir, SETTINGS_FILE)
        self.cfg = load_settings(self.settings_path)
        self.saved = {s: dict(kv) for s, kv in self.cfg.items()}
        self.models, self.selected, self.ini_err = {}, None, ""
        self.results = {}    # model name -> BenchResult of its last benchmark
        self.active = None   # BenchResult of the current or last benchmark
        self.errors, self.plan = {}, []
        self.vars, self.fields, self.hints = {}, {}, {}
        self._apply_job = None
        self.q = queue.Queue()
        self.proc = None
        self.running = False
        self.stop_flag = False
        self._init_vars()
        self._build()
        self._save_status()
        self._apply()
        self.after(50, self._pump)
        self.after(1000, self._tick)

    def set_model(self, name, ini_path):
        """Show `name`; models.ini is re-read, so edits made in the Config tab count."""
        try:
            self.models, self.ini_err = load_models(ini_path)[1], ""
        except Exception as e:
            self.models, self.ini_err = {}, f"Cannot read {ini_path}: {e}"
        self.selected = name
        self._refresh_header()
        self._apply()
        if self.tab == "results":
            self.render_results()

    def _tick(self):
        if self.running:
            self._refresh_chip()
            if self.tab == "results":
                self._res_status()
        if self.winfo_ismapped():
            self._refresh_note()
        self.after(1000, self._tick)
