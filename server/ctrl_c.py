"""Graceful stop for console programs on Windows: deliver Ctrl+C to a process running in its own hidden console.

A GUI app cannot send console events to another console directly, so a short-lived helper process
(LlamaRunner.exe --send-ctrl-c <pid>) attaches to the target's console, sends CTRL_C_EVENT to everything on it
and exits. That keeps the app's own console (when run from source) untouched. No tkinter imports here.
"""
import os
import subprocess
import sys
import time

CTRL_C_EVENT = 0
DETACHED_PROCESS = 0x00000008
NO_WINDOW = 0x08000000


def send_ctrl_c_main(argv):
    """Helper entry point: returns 0 when the event was sent."""
    import ctypes
    try:
        pid = int(argv[0])
    except (IndexError, ValueError):
        return 2
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.FreeConsole()
    if not k32.AttachConsole(pid):
        return 3
    k32.SetConsoleCtrlHandler(None, True)        # this helper ignores the Ctrl+C it is about to send
    ok = k32.GenerateConsoleCtrlEvent(CTRL_C_EVENT, 0)  # 0 = every process attached to that console
    time.sleep(0.1)
    k32.FreeConsole()
    return 0 if ok else 4


def allow_ctrl_c_in_children():
    """Children inherit this process's 'ignore Ctrl+C' flag, which some launchers (shells, other programs) set.
    Clear it before starting a server so the server can receive the Ctrl+C that stops it cleanly."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
        except (OSError, AttributeError):
            pass


def helper_command(app_dir, mode="--send-ctrl-c"):
    """Command that runs a launcher.py CLI helper mode in a separate process (frozen exe or from source)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, mode]
    exe = sys.executable
    con = os.path.join(os.path.dirname(exe), "python.exe")
    if os.path.basename(exe).lower() == "pythonw.exe" and os.path.isfile(con):
        exe = con
    return [exe, os.path.join(app_dir, "launcher.py"), mode]


def request_stop(proc, app_dir):
    """Ask `proc` to shut down cleanly (Ctrl+C on Windows, SIGINT elsewhere). Returns True if the request was sent."""
    if proc.poll() is not None:
        return True
    if os.name != "nt":
        import signal
        try:
            proc.send_signal(signal.SIGINT)
            return True
        except OSError:
            return False
    try:
        r = subprocess.run(helper_command(app_dir) + [str(proc.pid)], creationflags=DETACHED_PROCESS | NO_WINDOW,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
