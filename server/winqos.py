"""Keep spawned llama-server / llama-bench processes out of Windows background throttling.

Windows 11 lowers the QoS of processes whose app is not in the foreground (EcoQoS: lower clocks, E-cores on
hybrid CPUs) and ignores their timer-resolution requests. A windowless child started by an unfocused launcher
gets that treatment, which shows up as slower prompt processing / generation. Opting the child out of power
throttling keeps it at full speed regardless of focus. No tkinter imports here.
"""
import os

PROCESS_SET_INFORMATION = 0x0200
PROCESS_POWER_THROTTLING = 4                       # PROCESS_INFORMATION_CLASS.ProcessPowerThrottling
THROTTLE_EXECUTION_SPEED = 0x1                     # EcoQoS
THROTTLE_IGNORE_TIMER_RESOLUTION = 0x4             # Windows 11+: honour timeBeginPeriod while in background


def disable_throttling(pid):
    """Opt process `pid` out of EcoQoS (and timer coalescing where supported). Returns True on success."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class State(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
        if not h:
            return False
        try:
            # ControlMask bit set + StateMask bit clear = "never throttle this", system heuristics off
            for mask in (THROTTLE_EXECUTION_SPEED | THROTTLE_IGNORE_TIMER_RESOLUTION, THROTTLE_EXECUTION_SPEED):
                st = State(1, mask, 0)
                if k32.SetProcessInformation(h, PROCESS_POWER_THROTTLING, ctypes.byref(st), ctypes.sizeof(st)):
                    return True
            return False
        finally:
            k32.CloseHandle(h)
    except (OSError, AttributeError):
        return False
