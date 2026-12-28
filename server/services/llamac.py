"""LlamaC (companion chat client) beside the app: fetched from its latest GitHub release on first use.

No tkinter here: the view runs install() in a thread. Download, checksum and archive checks are shared with app_update.
"""
import filecmp
import os
import shutil
import tempfile

from server.services import app_update as au

REPO = "merlinwarage/LlamaC"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"
EXE = "llamac.exe"
TMP = ".llr-new"
SUFFIX = "_LLAMAC"               # README.md -> README_LLAMAC.md when this app has a file of that name
OWN_DIRS = ("data", "project-root")  # only LlamaC uses these: what is there is the user's, from an earlier LlamaC


def exe_path(app_dir):
    return os.path.join(app_dir, EXE)


def _target(src, rel, app_dir):
    """Where a release file goes, None = leave what is there. Nothing of this app or of the user is overwritten."""
    dst = os.path.join(app_dir, rel)
    if not os.path.exists(dst):
        return dst
    stem, ext = os.path.splitext(dst)
    if rel.split(os.sep)[0].lower() in OWN_DIRS or ext.lower() == ".exe" or filecmp.cmp(src, dst, shallow=False):
        return None
    return stem + SUFFIX + ext


def _copy_new(root, app_dir):
    """Copy the unpacked release into app_dir. llamac.exe goes last, so it is only there when the rest is; each file
    appears under its final name only when complete."""
    files = []
    for dp, dirs, names in os.walk(root):
        rel = os.path.relpath(dp, root)
        for d in dirs:  # the release ships empty folders too (data/knowledge, project-root, ...)
            os.makedirs(os.path.normpath(os.path.join(app_dir, rel, d)), exist_ok=True)
        files += [os.path.normpath(os.path.join(rel, n)) for n in names]
    files.sort(key=lambda f: f.lower() == EXE)
    for rel in files:
        src = os.path.join(root, rel)
        dst = _target(src, rel, app_dir)
        if not dst:
            continue
        tmp = dst + TMP
        try:
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise


def install(app_dir, app_version, progress=None):
    """Download the latest release and unpack it into app_dir; progress(done, total) in bytes. Returns the exe path."""
    info = au.fetch_latest(app_version, repo=REPO)
    if not info["asset"]:
        raise IOError("the latest LlamaC release has no .zip download")
    tmp = tempfile.mkdtemp(prefix="llr-llamac-")
    try:
        zp = os.path.join(tmp, "release.zip")
        au.download(info, zp, app_version, progress)
        _copy_new(au.unzip(zp, os.path.join(tmp, "x"), EXE), app_dir)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return exe_path(app_dir)
