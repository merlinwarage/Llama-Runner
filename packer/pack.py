"""LlamaRunner packer: builds a single-file LlamaRunner.exe without PyInstaller. Stdlib only.

Needs Windows, 64-bit python.org Python (with tcl/tk) and Visual Studio (Build Tools) with the C++ workload.

The exe = packer/stub.c compiled with MSVC + resources (icon, version info, manifest) + one RCDATA payload:
an LZMS-compressed archive (Windows Compression API, cabinet.dll) holding
    lib.zip       app + reachable stdlib as .pyc (stored; the outer LZMS does the compression)
    *.dll, *.pyd  python3X.dll, the extension modules the app reaches, and the DLLs they import
    tcl/          Tcl/Tk script library (pruned), only if tkinter is used
    assets/app.ico
The stub unpacks it once per build to %LOCALAPPDATA%\\LlamaRunner\\runtime\\<hash>\\ and embeds Python
in-process; later starts only check a marker file.

Module selection: modulefinder over every app file, then whole top-level stdlib packages for anything it
reaches (covers lazy/dynamic imports inside the stdlib, e.g. concurrent.futures, encodings).
If the app ever loads a stdlib module only by name (importlib.import_module("x")), add it to FORCE.

Usage: py packer\\pack.py [--out dist\\LlamaRunner.exe] [--onedir] [-v]
  --onedir  no payload: the same files go to a "runtime" folder next to the exe (build.bat default). A
            self-extracting exe trips antivirus ML heuristics far more often (dropper-like shape).
"""
import argparse
import ctypes
import hashlib
import importlib.util
import io
import marshal
import modulefinder
import os
import re
import shutil
import struct
import subprocess
import sys
import sysconfig
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = ROOT / "build"
PY = Path(sys.base_prefix)
LIB = Path(sysconfig.get_paths()["stdlib"]).resolve()
DLLS = PY / "DLLs"
PYDLL = "python%d%d.dll" % sys.version_info[:2]

APP_FILES = ["launcher.py", "bench_panel.py", "server_panel.py"]
APP_PKGS = ["server", "bench"]
FORCE = ["encodings", "runpy", "traceback", "ctypes"]  # always shipped (startup + boot.py)
# never ship these stdlib parts, even if something optional refers to them
EXCLUDE_TOP = {"test", "idlelib", "lib2to3", "ensurepip", "venv", "turtledemo", "pydoc_data", "site-packages",
               "tkinter.test", "unittest", "pydoc", "doctest", "turtle", "__phello__", "__hello__", "this", "antigravity"}
EXCLUDE_DIRS = {"__pycache__", "test", "tests", "idle_test"}
TCL_KEEP = ["tcl8", "tcl8.6", "tk8.6"]
TCL_SKIP = {"tcl8.6/tzdata", "tcl8.6/msgs", "tk8.6/demos", "tk8.6/images"}
PAYLOAD_ID = 101
LZMS = 5  # COMPRESS_ALGORITHM_LZMS


def log(*a):
    print("[pack]", *a, flush=True)


# ---------------------------------------------------------------- modules

def app_sources():
    files = [ROOT / f for f in APP_FILES]
    for pkg in APP_PKGS:
        files += sorted(p for p in (ROOT / pkg).rglob("*.py") if "__pycache__" not in p.parts)
    return files


def find_modules(verbose):
    mf = modulefinder.ModuleFinder(path=[str(ROOT), str(LIB), str(DLLS)], excludes=sorted(EXCLUDE_TOP))
    mf.run_script(str(HERE / "boot.py"))
    for f in app_sources():  # by dotted name, so relative imports inside the packages resolve
        parts = f.relative_to(ROOT).with_suffix("").parts
        mf.import_hook(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    for name in FORCE:
        mf.import_hook(name)
    # whole packages ship, so their other modules' imports must ship too (e.g. encodings.idna -> stringprep):
    # follow every module of each newly reached package until nothing new turns up
    done = set()
    while True:
        tops, exts = set(), set()
        for mod in list(mf.modules.values()):
            f = mod.__file__
            if not f:
                continue  # builtin (compiled into python3X.dll)
            p = Path(f).resolve()
            if p.suffix.lower() == ".pyd":
                exts.add(p)
            elif p.is_relative_to(LIB):
                tops.add(p.relative_to(LIB).parts[0])
        new = sorted(tops - done)
        if not new:
            break
        done.update(new)
        for _f, rel in stdlib_files(new):
            name = rel[:-3].replace("/", ".")
            try:
                mf.import_hook(name[:-9] if name.endswith(".__init__") else name)
            except Exception:  # module that cannot import on this platform; ships anyway, harmless
                pass
    if verbose:
        missing, maybe = mf.any_missing_maybe()
        log("missing (usually optional / non-Windows):", ", ".join(missing))
    return tops, exts


def stdlib_files(tops):
    out = []
    for top in sorted(tops):
        p = LIB / top
        if top.removesuffix(".py") in EXCLUDE_TOP:
            continue
        if p.is_file():
            out.append((p, top))
        elif p.is_dir():
            for f in sorted(p.rglob("*.py")):
                rel = f.relative_to(LIB)
                if EXCLUDE_DIRS.intersection(rel.parts[:-1]) or ".".join(rel.parts[:2]) in EXCLUDE_TOP:
                    continue
                out.append((f, rel.as_posix()))
    return out


def pyc(src_path, arcname, strict):
    """Unchecked .pyc (no source in the zip, so zipimport never validates the header): deterministic."""
    try:
        code = compile(src_path.read_bytes(), arcname, "exec", dont_inherit=True, optimize=0)
    except SyntaxError:
        if strict:
            raise
        log("skip (syntax error):", arcname)
        return None
    return importlib.util.MAGIC_NUMBER + struct.pack("<III", 0, 0, 0) + marshal.dumps(code)


def build_lib_zip(tops):
    items = []
    for f, rel in stdlib_files(tops):
        items.append((rel[:-3] + ".pyc", pyc(f, rel, strict=False)))
    for f in app_sources():
        rel = f.relative_to(ROOT).as_posix()
        items.append((rel[:-3] + ".pyc", pyc(f, rel, strict=True)))
    items.append(("_llr_boot.pyc", pyc(HERE / "boot.py", "_llr_boot.py", strict=True)))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for name, data in sorted(i for i in items if i[1] is not None):
            zi = zipfile.ZipInfo(name, date_time=(2000, 1, 1, 0, 0, 0))
            z.writestr(zi, data)
    return buf.getvalue(), sum(1 for i in items if i[1] is not None)


# ---------------------------------------------------------------- native files

def pe_imports(path):
    """DLL names from a PE file's import directory."""
    d = path.read_bytes()
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    nsec, optsz = struct.unpack_from("<H", d, pe + 6)[0], struct.unpack_from("<H", d, pe + 20)[0]
    opt = pe + 24
    ddir = opt + (112 if struct.unpack_from("<H", d, opt)[0] == 0x20B else 96)
    imp_rva = struct.unpack_from("<I", d, ddir + 8)[0]
    secs = [struct.unpack_from("<IIII", d, opt + optsz + i * 40 + 8) for i in range(nsec)]

    def off(rva):
        for vsize, va, rsize, raw in secs:
            if va <= rva < va + max(vsize, rsize):
                return rva - va + raw
        raise ValueError("RVA outside sections: %s" % path)

    names, p = [], off(imp_rva) if imp_rva else None
    while p is not None:
        name_rva = struct.unpack_from("<I", d, p + 12)[0]
        if not name_rva:
            break
        o = off(name_rva)
        names.append(d[o:d.index(b"\0", o)].decode("ascii"))
        p += 20
    return names


def native_files(exts):
    """python3X.dll + extension modules + every DLL they import that ships with Python (transitively)."""
    local = {}
    for d in (DLLS, PY):
        for f in d.iterdir():
            if f.suffix.lower() == ".dll":
                local.setdefault(f.name.lower(), f)
    todo, seen = [PY / PYDLL] + sorted(exts), {}
    while todo:
        f = todo.pop()
        if f.name.lower() in seen:
            continue
        seen[f.name.lower()] = f
        todo += [local[n.lower()] for n in pe_imports(f) if n.lower() in local]
    return sorted(seen.values(), key=lambda f: f.name.lower())


def tcl_files():
    out = []
    for top in TCL_KEEP:
        for f in sorted((PY / "tcl" / top).rglob("*")):
            rel = f.relative_to(PY / "tcl").as_posix()
            if f.is_file() and not any(rel == s or rel.startswith(s + "/") for s in TCL_SKIP):
                out.append((f, "tcl/" + rel))
    return out


# ---------------------------------------------------------------- payload

def archive(entries):
    parts = []
    for name, data in entries:
        b = name.encode("utf-8")
        parts += [struct.pack("<H", len(b)), b, struct.pack("<I", len(data)), data]
    return b"".join(parts)


def lzms(data):
    cab = ctypes.WinDLL("cabinet", use_last_error=True)
    vp, sz = ctypes.c_void_p, ctypes.c_size_t
    cab.CreateCompressor.argtypes = [ctypes.c_uint32, vp, ctypes.POINTER(vp)]
    cab.Compress.argtypes = [vp, ctypes.c_char_p, sz, vp, sz, ctypes.POINTER(sz)]
    cab.CloseCompressor.argtypes = [vp]
    h = vp()
    if not cab.CreateCompressor(LZMS, None, ctypes.byref(h)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        need = sz()
        cab.Compress(h, data, len(data), None, 0, ctypes.byref(need))  # size query
        out = ctypes.create_string_buffer(need.value)
        if not cab.Compress(h, data, len(data), out, need.value, ctypes.byref(need)):
            raise ctypes.WinError(ctypes.get_last_error())
        return out.raw[:need.value]
    finally:
        cab.CloseCompressor(h)


# ---------------------------------------------------------------- resources + compile

def app_version():
    src = (ROOT / "launcher.py").read_text(encoding="utf-8")
    m = re.search(r'^VERSION\s*=\s*["\']v?([\d.]+)', src, re.M)
    if not m:
        sys.exit("VERSION not found in launcher.py")
    nums = [int(x) for x in m.group(1).split(".")[:4]]
    return nums + [0] * (4 - len(nums))


def write_rc(path, payload_path):
    v = app_version()
    vc, vs = ",".join(map(str, v)), ".".join(map(str, v))
    q = lambda p: '"%s"' % Path(p).as_posix()
    strings = [("CompanyName", "MerlinWarage"),
               ("FileDescription", "LlamaRunner - launcher for llama.cpp llama-server and llama-bench"),
               ("FileVersion", vs), ("InternalName", "LlamaRunner"),
               ("LegalCopyright", "Copyright (c) 2026 MerlinWarage. MIT License."),
               ("OriginalFilename", "LlamaRunner.exe"), ("ProductName", "LlamaRunner"), ("ProductVersion", vs)]
    rc = ["1 ICON " + q(ROOT / "assets" / "app.ico"),
          "1 24 " + q(HERE / "app.manifest"),
          "1 VERSIONINFO", "FILEVERSION " + vc, "PRODUCTVERSION " + vc,
          "FILEFLAGSMASK 0x3f", "FILEFLAGS 0x0", "FILEOS 0x40004", "FILETYPE 0x1", "FILESUBTYPE 0x0",
          "BEGIN", ' BLOCK "StringFileInfo"', " BEGIN", '  BLOCK "040904B0"', "  BEGIN"]
    rc += ['   VALUE "%s", "%s"' % kv for kv in strings]
    rc += ["  END", " END", ' BLOCK "VarFileInfo"', " BEGIN", '  VALUE "Translation", 0x409, 1200', " END", "END"]
    if payload_path:  # single-file build only; the folder build has no payload
        rc.append("%d RCDATA %s" % (PAYLOAD_ID, q(payload_path)))
    path.write_text("\n".join(rc) + "\n", encoding="utf-8")
    return vs


def msvc_env():
    """Environment with cl/rc on PATH: the current one (Developer prompt) or vcvars64.bat via vswhere."""
    if subprocess.run("where cl rc", shell=True, capture_output=True).returncode == 0:
        return None
    vswhere = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                   "Microsoft Visual Studio", "Installer", "vswhere.exe")
    inst = ""
    if vswhere.is_file():
        inst = subprocess.run([str(vswhere), "-latest", "-products", "*", "-requires",
                               "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
                              capture_output=True, text=True).stdout.strip()
    vcvars = Path(inst, "VC", "Auxiliary", "Build", "vcvars64.bat") if inst else None
    if not vcvars or not vcvars.is_file():
        sys.exit("MSVC not found: install Visual Studio Build Tools with 'Desktop development with C++'.")
    out = subprocess.run('cmd /d /c "call "%s" >nul && set"' % vcvars, capture_output=True, text=True)
    env = dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line)
    if out.returncode or "INCLUDE" not in env:
        sys.exit("vcvars64.bat failed:\n" + out.stdout[-2000:] + out.stderr[-2000:])
    return env


def run(cmd, env):
    exe = shutil.which(cmd[0], path=(env or os.environ).get("PATH") or (env or os.environ).get("Path"))
    if not exe:
        sys.exit("%s not found on PATH" % cmd[0])
    r = subprocess.run([exe] + cmd[1:], env=env, capture_output=True, text=True)
    if r.returncode:
        sys.exit("%s failed:\n%s%s" % (cmd[0], r.stdout, r.stderr))


def compile_stub(rc_path, out, env):
    res, obj_dir = BUILD / "stub.res", str(BUILD) + "\\"
    run(["rc", "/nologo", "/fo", str(res), str(rc_path)], env)
    run(["cl", "/nologo", "/O1", "/MT", "/W3", "/GS", "/DUNICODE", "/D_UNICODE", "/I", str(PY / "include"),
         str(HERE / "stub.c"), str(res), "/Fo" + obj_dir, "/Fe" + str(out),
         "/link", "/SUBSYSTEM:WINDOWS", "/LIBPATH:" + str(PY / "libs"), "/DELAYLOAD:" + PYDLL,
         "/OPT:REF", "/OPT:ICF", "/DYNAMICBASE", "/NXCOMPAT", "/HIGHENTROPYVA"], env)


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="Build LlamaRunner.exe (own bundler, no PyInstaller).")
    ap.add_argument("--out", default=str(ROOT / "dist" / "LlamaRunner.exe"))
    ap.add_argument("--onedir", action="store_true",
                    help="folder build: exe + 'runtime' folder next to it, no self-extraction "
                         "(far fewer antivirus ML false positives)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    if sys.platform != "win32" or struct.calcsize("P") != 8:
        sys.exit("Needs 64-bit Python on Windows.")
    if not (PY / "include" / "Python.h").is_file() or not (PY / "libs").is_dir():
        sys.exit("Python headers/libs missing in %s (use a python.org install)." % PY)
    t0 = time.time()
    BUILD.mkdir(exist_ok=True)
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    env = msvc_env()

    tops, exts = find_modules(a.verbose)
    lib, nmods = build_lib_zip(tops)
    natives = native_files(exts)
    entries = [("lib.zip", lib)] + [(f.name, f.read_bytes()) for f in natives]
    if any(f.stem.lower() == "_tkinter" for f in natives):
        entries += [(rel, f.read_bytes()) for f, rel in tcl_files()]
    entries.append(("assets/app.ico", (ROOT / "assets" / "app.ico").read_bytes()))
    log("%d modules (%d stdlib packages), %d native files: %s" % (
        nmods, len(tops), len(natives), " ".join(f.name for f in natives)))

    rc_path = BUILD / "stub.rc"
    if a.onedir:
        rt = out.parent / "runtime"
        if rt.exists():
            shutil.rmtree(rt)
        for name, data in entries:
            f = rt / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
        ver = write_rc(rc_path, None)
        compile_stub(rc_path, out, env)
        size = sum(f.stat().st_size for f in rt.rglob("*") if f.is_file())
        log("%s + runtime folder (%.1f MB)  v%s  (%.0f s)" % (out, size / 1e6, ver, time.time() - t0))
        return
    raw = archive(entries)
    pid = hashlib.sha256(raw).hexdigest()[:16]
    log("compressing %.1f MB (LZMS)..." % (len(raw) / 1e6))
    comp = lzms(raw)
    payload = BUILD / "payload.bin"
    payload.write_bytes(b"LLRPAK01" + pid.encode("ascii") + struct.pack("<Q", len(raw)) + comp)
    ver = write_rc(rc_path, payload)
    compile_stub(rc_path, out, env)
    log("%s  v%s  %.1f MB  runtime id %s  (%.0f s)" % (out, ver, out.stat().st_size / 1e6, pid, time.time() - t0))


if __name__ == "__main__":
    main()
