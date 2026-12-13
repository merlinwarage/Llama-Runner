"""Start llama-server so it is NOT a descendant of this app's window (Windows).

Windows 11 derives the QoS of "processes which directly own a window (or are descendants of window owning
processes)" from that window's state: focused = High, visible but unfocused = Medium, minimized/occluded = Low.
A llama-server started straight from the launcher therefore slows down whenever the launcher loses focus.
A short-lived helper (LlamaRunner.exe --spawn-detached, see launcher.py) starts the server and exits at once,
returning the server's pid as its exit code; the server keeps the pipe and its own hidden console (Ctrl+C stop).
No tkinter imports here.
"""
import subprocess

from server.ctrl_c import DETACHED_PROCESS, helper_command

SYNCHRONIZE = 0x00100000
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WAIT_OBJECT_0, WAIT_TIMEOUT, INFINITE = 0, 0x102, 0xFFFFFFFF
HELPER_TIMEOUT = 30.0


class PidProc:
    """The part of the Popen interface the panel uses, for a process started by the helper."""

    def __init__(self, pid, handle, stdout, args):
        self.pid, self._h, self.stdout, self.args, self.returncode = pid, handle, stdout, args, None

    def poll(self):
        import _winapi
        if self.returncode is None and _winapi.WaitForSingleObject(self._h, 0) == WAIT_OBJECT_0:
            self.returncode = _winapi.GetExitCodeProcess(self._h)
        return self.returncode

    def wait(self, timeout=None):
        import _winapi
        if self.returncode is not None:
            return self.returncode
        ms = INFINITE if timeout is None else max(0, int(timeout * 1000))
        if _winapi.WaitForSingleObject(self._h, ms) == WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired(self.args, timeout)
        self.returncode = _winapi.GetExitCodeProcess(self._h)
        return self.returncode

    def kill(self):
        import _winapi
        try:
            _winapi.TerminateProcess(self._h, 1)
        except OSError:  # already gone
            pass

    terminate = kill

    def __del__(self):
        try:
            import _winapi
            _winapi.CloseHandle(self._h)
        except Exception:
            pass


def spawn_detached(cmd, cwd, app_dir):
    """Start `cmd` through the helper. Returns (proc, error): proc is a PidProc on success; on failure it is the
    exited helper (its output, e.g. the reason, still comes through proc.stdout) and error says what went wrong."""
    import _winapi
    helper = subprocess.Popen(helper_command(app_dir, "--spawn-detached") + [cwd or ""] + list(cmd),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              creationflags=DETACHED_PROCESS)
    try:
        code = helper.wait(HELPER_TIMEOUT)
    except subprocess.TimeoutExpired:
        helper.kill()
        helper.wait()
        return helper, "start helper did not finish in time"
    if 8 <= code < 1 << 31:  # pid; error exits are 1 (exception) or > 2^31 (negative)
        try:
            h = _winapi.OpenProcess(SYNCHRONIZE | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, False, code)
        except OSError:
            h = None
        if h:
            return PidProc(code, h, helper.stdout, cmd), None
    return helper, f"start helper failed (exit code {code})"
