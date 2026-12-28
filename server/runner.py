"""runner (split from server_panel.py)"""
from server.constants import DEFAULT_PORT


class Runner:
    def __init__(self, name, model=None):
        self.name = name            # runner key: the model name, or "model#node" for a dedicated workflow instance
        self.model = model or name  # models.ini section it runs
        self.proc = None
        self.lines = []
        self.state = "idle"
        self.started = None
        self.host, self.port = "127.0.0.1", DEFAULT_PORT
        self.pp = self.tg = ""
        self.stopping = False
        self.probing = False
        self.code = None

    def alive(self):
        return self.proc is not None and self.proc.poll() is None
