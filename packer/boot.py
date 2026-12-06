"""Frozen entry point: the stub runs this as `-m _llr_boot` (stored in lib.zip under that name)."""
import sys

sys.frozen = True
sys._MEIPASS = sys.prefix  # unpacked runtime dir; launcher.set_app_icon finds assets/app.ico here

import runpy

try:
    runpy.run_module("launcher", run_name="__main__", alter_sys=True)
except SystemExit:
    raise
except BaseException:
    import traceback

    msg = traceback.format_exc()
    if sys.stderr is not None:
        sys.stderr.write(msg)
    else:  # windowed: nobody would see the traceback
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, msg[-3000:], "LlamaRunner - fatal error", 0x10)
        except Exception:
            pass
    sys.exit(1)
