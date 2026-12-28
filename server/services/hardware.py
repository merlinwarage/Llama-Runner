"""What this PC has: GPUs as llama.cpp sees them, RAM, CPU cores, drive type. No tkinter imports here."""
import ctypes
import os
import re
import subprocess

from server.constants import IS_WIN, NO_WINDOW

DEVICE_RE = re.compile(r"^\s+(\S+): (.+) \((\d+) MiB, (\d+) MiB free\)\s*$")
BUS_NVME = 17


def _own_vram():
    """{adapter name: MiB of its own memory} from the display drivers' registry entries."""
    res = {}
    if not IS_WIN:
        return res
    import winreg
    root = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    for i in range(64):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{root}\\{i:04d}") as k:
                size = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0]
                name = winreg.QueryValueEx(k, "DriverDesc")[0]
        except OSError:
            continue
        if isinstance(size, int):
            res[name.strip().lower()] = max(size >> 20, res.get(name.strip().lower(), 0))
    return res


def used_vram():
    """MiB of dedicated GPU memory in use by all programs (busiest adapter), None when unknown. From the Windows
    performance counters, so it works for every GPU brand."""
    if not IS_WIN:
        return None
    from ctypes import wintypes

    class Value(ctypes.Structure):
        _fields_ = [("status", wintypes.DWORD), ("large", ctypes.c_longlong)]

    class Item(ctypes.Structure):
        _fields_ = [("name", wintypes.LPWSTR), ("value", Value)]
    try:
        pdh = ctypes.WinDLL("pdh")
        query, counter = ctypes.c_void_p(), ctypes.c_void_p()
        if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
            return None
        try:
            if (pdh.PdhAddEnglishCounterW(query, "\\GPU Adapter Memory(*)\\Dedicated Usage", None, ctypes.byref(counter))
                    or pdh.PdhCollectQueryData(query)):
                return None
            size, n = wintypes.DWORD(0), wintypes.DWORD(0)  # first call only asks for the size; 0x400 = PDH_FMT_LARGE
            pdh.PdhGetFormattedCounterArrayW(counter, 0x400, ctypes.byref(size), ctypes.byref(n), None)
            buf = ctypes.create_string_buffer(size.value)
            if not size.value or pdh.PdhGetFormattedCounterArrayW(counter, 0x400, ctypes.byref(size), ctypes.byref(n), buf):
                return None
            return max((i.value.large >> 20 for i in (Item * n.value).from_buffer(buf)), default=None)
        finally:
            pdh.PdhCloseQuery(query)
    except (OSError, AttributeError):
        return None


def gpus(exe, timeout=30):
    """[{id, name, total, free, shared, hidden}] in MiB from 'llama-server --list-devices': only what this build can use.
    shared = integrated graphics: the reported memory is mostly system RAM.
    hidden = memory other programs hold although llama.cpp counts it as free. On Windows the CUDA figure does not
    change when another process fills the VRAM, so with one GPU it is checked against the Windows counters."""
    p = subprocess.run([exe, "--list-devices"], capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout,
                       cwd=os.path.dirname(exe) or None, creationflags=NO_WINDOW)
    out = (p.stdout + b"\n" + p.stderr).decode("utf-8", "replace")
    if "Available devices" not in out:
        raise RuntimeError("llama-server --list-devices gave no device list (build too old or damaged?)")
    own, res = _own_vram(), []
    for m in map(DEVICE_RE.match, out.splitlines()):
        if m:
            total = int(m.group(3))
            res.append({"id": m.group(1), "name": m.group(2), "total": total, "free": int(m.group(4)), "hidden": 0,
                        "shared": own.get(m.group(2).strip().lower(), total) < total * 0.5})
    used = used_vram() if len(res) == 1 and not res[0]["shared"] else None
    if used is not None:
        real = max(0, res[0]["total"] - used)
        res[0]["hidden"] = max(0, res[0]["free"] - real)
        res[0]["free"] = min(res[0]["free"], real)
    return res


def ram():
    """(total, available) physical memory in MiB, (0, 0) when unknown."""
    if not IS_WIN:
        return 0, 0

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("total", "avail", "page_total", "page_avail", "virt_total",
                                              "virt_avail", "ext")]
    st = Status()
    st.length = ctypes.sizeof(st)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return 0, 0
    return st.total >> 20, st.avail >> 20


def cpu():
    """{name, cores, perf, logical}: perf = physical cores of the fastest class (all of them on non-hybrid CPUs)."""
    logical = os.cpu_count() or 0
    res = {"name": "CPU", "cores": 0, "perf": 0, "logical": logical}
    if not IS_WIN:
        return res
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            res["name"] = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except OSError:
        pass
    fn = ctypes.windll.kernel32.GetLogicalProcessorInformationEx
    size = ctypes.c_ulong(0)
    fn(0, None, ctypes.byref(size))  # 0 = RelationProcessorCore; first call only asks for the size
    buf = ctypes.create_string_buffer(size.value)
    if not size.value or not fn(0, buf, ctypes.byref(size)):
        return res
    raw, pos, classes = buf.raw[:size.value], 0, []
    while pos + 10 <= len(raw):  # record: DWORD relationship, DWORD size, BYTE flags, BYTE efficiency class, ...
        step = int.from_bytes(raw[pos + 4:pos + 8], "little")
        if step <= 0:
            break
        classes.append(raw[pos + 9])
        pos += step
    if classes:
        res["cores"], res["perf"] = len(classes), classes.count(max(classes))
    return res


def drive(path):
    """'NVMe SSD' / 'SSD' / 'HDD' / 'network drive' / 'unknown' for the volume that holds path. Needs no admin rights."""
    if not IS_WIN:
        return "unknown"
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    root = ctypes.create_unicode_buffer(1024)
    if not k32.GetVolumePathNameW(os.path.abspath(path), root, 1024):
        return "unknown"
    if k32.GetDriveTypeW(root) == 4:
        return "network drive"
    vol = ctypes.create_unicode_buffer(64)
    if not k32.GetVolumeNameForVolumeMountPointW(root, vol, 64):
        return "unknown"
    h = k32.CreateFileW(vol.value.rstrip("\\"), 0, 3, None, 3, 0, None)  # access 0 = query only
    if h in (None, wintypes.HANDLE(-1).value):
        return "unknown"

    def query(prop):
        ask = (ctypes.c_ulong * 3)(prop, 0, 0)  # STORAGE_PROPERTY_QUERY
        out, got = ctypes.create_string_buffer(1024), wintypes.DWORD()
        ok = k32.DeviceIoControl(h, 0x2D1400, ask, ctypes.sizeof(ask), out, 1024, ctypes.byref(got), None)
        return out.raw[:got.value] if ok else b""
    try:
        dev, seek = query(0), query(7)  # StorageDeviceProperty, StorageDeviceSeekPenaltyProperty
    finally:
        k32.CloseHandle(h)
    if len(dev) >= 32 and int.from_bytes(dev[28:32], "little") == BUS_NVME:
        return "NVMe SSD"
    if len(seek) >= 9:
        return "HDD" if seek[8] else "SSD"
    return "unknown"
