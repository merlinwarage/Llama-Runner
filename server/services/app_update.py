"""Llama-Runner self-update from the latest GitHub release (no tkinter here: the view runs these in a thread).

Install = swap files in place. Windows lets a running exe and loaded DLLs be renamed (not deleted), so every file that
the release replaces is first renamed to *.llr-old, then the new one is copied in; any failure renames them all back.
The old copies are deleted on the next start (cleanup_old), once the old process is gone.
User state is kept: config/ is never touched, nothing is deleted outside runtime/ (where files the new release no
longer ships are retired, so a Python version bump leaves no stale DLLs).
"""
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.request
import zipfile

REPO = "merlinwarage/Llama-Runner"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"
EXE_IN_ZIP = "LlamaRunner.exe"
OLD = ".llr-old"
SKIP_DIRS = ("config",)          # user state: never written by an update
PRUNE_DIRS = ("runtime",)        # app-owned: files the release no longer ships are retired
SCAN_DIRS = ("runtime", "config", "llama-server")  # where cleanup_old looks (plus the app folder itself)


def frozen():
    return bool(getattr(sys, "frozen", False))


def parse_version(s):
    return tuple(int(x) for x in re.findall(r"\d+", s or "")[:4])


def is_newer(tag, current):
    a, b = parse_version(tag), parse_version(current)
    return bool(a) and a > b


def _get(url, timeout, ua, accept=None):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": accept or "*/*"})
    return urllib.request.urlopen(req, timeout=timeout)  # system proxy honoured (corporate networks)


def fetch_latest(current, timeout=10, repo=REPO):
    """Latest published (non-draft, non-prerelease) release: dict(tag, name, notes, page, asset, size, digest)."""
    with _get(f"https://api.github.com/repos/{repo}/releases/latest", timeout, f"LlamaRunner/{current}", "application/vnd.github+json") as r:
        rel = json.loads(r.read().decode("utf-8"))
    zips = [a for a in rel.get("assets") or [] if a.get("name", "").lower().endswith(".zip")]
    zips.sort(key=lambda a: "x64" not in a["name"].lower())  # prefer the x64 build
    a = zips[0] if zips else {}
    return dict(tag=rel.get("tag_name") or "", name=rel.get("name") or "", notes=(rel.get("body") or "").strip(),
                page=rel.get("html_url") or f"https://github.com/{repo}/releases/latest", asset=a.get("browser_download_url") or "",
                size=int(a.get("size") or 0), digest=a.get("digest") or "")


def download(info, dest, current, progress=None, timeout=30):
    """Stream the release zip to dest; checks the size and, when GitHub publishes it, the sha256 digest."""
    h = hashlib.sha256()
    got, last = 0, 0.0
    with _get(info["asset"], timeout, f"LlamaRunner/{current}") as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or info.get("size") or 0)
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            now = time.monotonic()
            if progress and (now - last > 0.15 or got == total):
                last = now
                progress(got, total)
    if info.get("size") and got != info["size"]:
        raise IOError(f"download incomplete ({got} of {info['size']} bytes)")
    algo, _, want = info.get("digest", "").partition(":")
    if algo.lower() == "sha256" and want and h.hexdigest().lower() != want.lower():
        raise IOError("download checksum mismatch (sha256)")


def _release_root(staging, exe):
    """The folder holding exe: the zip root or its single top-level folder."""
    if os.path.isfile(os.path.join(staging, exe)):
        return staging
    subs = [os.path.join(staging, d) for d in os.listdir(staging) if os.path.isdir(os.path.join(staging, d))]
    for d in subs:
        if os.path.isfile(os.path.join(d, exe)):
            return d
    raise IOError(f"{exe} not found in the release archive")


def unzip(zip_path, staging, exe):
    """Check and unpack a release zip; returns the folder in it that holds exe."""
    base = os.path.abspath(staging)
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()
        if bad:
            raise IOError(f"corrupt archive member: {bad}")
        for n in z.namelist():  # zip-slip guard (extractall sanitizes too; refuse such archives outright)
            p = os.path.abspath(os.path.join(base, n))
            if p != base and not p.startswith(base + os.sep):
                raise IOError(f"unsafe path in archive: {n}")
        z.extractall(base)
    return _release_root(base, exe)


def extract(zip_path, staging):
    root = unzip(zip_path, staging, EXE_IN_ZIP)
    if not os.path.isfile(os.path.join(root, "runtime", "lib.zip")):
        raise IOError("runtime\\lib.zip missing from the release archive")
    return root


def plan(root, app_dir, exe_name):
    """(copies, retire): copies = [(src, dst)], retire = files in PRUNE_DIRS the new release no longer has."""
    copies, shipped = [], set()
    for dp, _dirs, files in os.walk(root):
        rel_dir = os.path.relpath(dp, root)
        for f in files:
            rel = os.path.normpath(os.path.join(rel_dir, f))
            if rel.split(os.sep)[0].lower() in SKIP_DIRS:
                continue
            dst = os.path.join(app_dir, exe_name if rel.lower() == EXE_IN_ZIP.lower() else rel)
            shipped.add(os.path.normcase(dst))
            copies.append((os.path.join(dp, f), dst))
    retire = []
    for d in PRUNE_DIRS:
        for dp, _dirs, files in os.walk(os.path.join(app_dir, d)):
            for f in files:
                p = os.path.join(dp, f)
                if not f.endswith(OLD) and os.path.normcase(p) not in shipped:
                    retire.append(p)
    return copies, retire


def _old_name(path):
    """A free *.llr-old name; an earlier one may still be locked by a process that has not exited yet."""
    for i in range(50):
        cand = path + (OLD if i == 0 else f".{i}{OLD}")
        if not os.path.exists(cand):
            return cand
        try:
            os.remove(cand)
            return cand
        except OSError:
            continue
    raise IOError(f"cannot free a backup name for {path}")


def apply(copies, retire, progress=None):
    """Swap the files in; all-or-nothing (rolls back on any error, then re-raises)."""
    done = []  # (path, backup or None, new file written?)
    n = len(copies) + len(retire)
    try:
        for i, (src, dst) in enumerate(copies):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            bak = None
            if os.path.exists(dst):
                bak = _old_name(dst)
                os.replace(dst, bak)
            done.append((dst, bak, True))
            shutil.copy2(src, dst)
            if progress:
                progress(i + 1, n)
        for p in retire:
            bak = _old_name(p)
            os.replace(p, bak)
            done.append((p, bak, False))
    except BaseException:
        for path, bak, wrote in reversed(done):
            try:
                if wrote and os.path.exists(path):
                    os.remove(path)
                if bak:
                    os.replace(bak, path)
            except OSError:
                pass
        raise


def install(info, app_dir, current, progress=None):
    """Download, verify, extract and swap in the release. progress(stage, done, total)."""
    if not info.get("asset"):
        raise IOError("this release has no .zip download")
    exe_name = os.path.basename(sys.executable)
    tmp = tempfile.mkdtemp(prefix="llr-update-")
    try:
        zp = os.path.join(tmp, "release.zip")
        download(info, zp, current, (lambda d, t: progress("download", d, t)) if progress else None)
        if progress:
            progress("extract", 0, 0)
        root = extract(zp, os.path.join(tmp, "x"))
        copies, retire = plan(root, app_dir, exe_name)
        apply(copies, retire, (lambda d, t: progress("install", d, t)) if progress else None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cleanup_old(app_dir):
    """Delete *.llr-old leftovers of an earlier update; still-locked ones are retried on the next start."""
    tops = [app_dir] + [os.path.join(app_dir, d) for d in SCAN_DIRS]
    for i, top in enumerate(tops):
        if not os.path.isdir(top):
            continue
        walk = [(top, None, os.listdir(top))] if i == 0 else os.walk(top)
        for dp, _dirs, files in walk:
            for f in files:
                if f.endswith(OLD):
                    try:
                        os.remove(os.path.join(dp, f))
                    except OSError:
                        pass


def wait_pid(pid, timeout_s=20):
    """Block until process pid exits (used by the restarted app, so the old one has released its files/ports)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
        if h:
            k.WaitForSingleObject(h, int(timeout_s * 1000))
            k.CloseHandle(h)
    except Exception:
        pass
