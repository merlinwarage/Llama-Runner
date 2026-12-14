"""models.ini load / reload / write / change detection (split from server_panel.py)"""
import glob
import os
import re
import shutil
import subprocess
from bench_panel import resolve_path
from tkinter import messagebox

from server.args import join_base
from server.constants import GLOBAL
from server.ini_doc import IniDoc
from server.settings_store import load_srv_settings

MODEL_EXTS = {".gguf", ".safetensors", ".safetensor"}
IGNORE_TOKEN_RE = re.compile(r"(?:^|[^a-z0-9])(?:mtp\d*|dflash\d*|mmproj)(?:[^a-z0-9]|$)", re.I)
PART_RE = re.compile(r"[-_](\d+)[-_]of[-_](\d+)$", re.I)
GENERIC_STEMS = {"model", "weights", "pytorch_model", "diffusion_pytorch_model", "consolidated"}
BAD_SEC_RE = re.compile(r"[\[\]#\r\n]+")


def _ignored_model_file(stem):
    """Return True for sidecars (mmproj, mtp, dflash) and non-first multi-part shards."""
    if "mmproj" in stem.lower() or IGNORE_TOKEN_RE.search(stem):
        return True
    m = PART_RE.search(stem)
    return bool(m and int(m.group(1)) != 1)


def discover_models(root):
    """Recursively find .gguf and .safetensors/.safetensor model files under root."""
    out, seen_dirs = [], set()
    root_norm = os.path.normcase(os.path.normpath(os.path.abspath(root)))
    for dirpath, dirs, files in os.walk(root, followlinks=True):
        real = os.path.normcase(os.path.realpath(dirpath))
        if real in seen_dirs:
            dirs[:] = []
            continue
        seen_dirs.add(real)
        dirs.sort(key=str.lower)
        for fn in sorted(files, key=str.lower):
            stem, ext = os.path.splitext(fn)
            if ext.lower() not in MODEL_EXTS or _ignored_model_file(stem):
                continue
            clean = PART_RE.sub("", stem).strip() or stem
            if clean.lower() in GENERIC_STEMS and os.path.normcase(os.path.abspath(dirpath)) != root_norm:
                clean = os.path.basename(dirpath) or clean
            name = BAD_SEC_RE.sub("_", clean).strip()
            if not name or name == GLOBAL:
                name = "model"
            out.append((name, os.path.normpath(os.path.join(dirpath, fn))))
    return out


class IniStoreMixin:
    """models.ini load / reload / write / change detection."""
    def ini_file(self):
        p = resolve_path(self.s["models_ini"], self.app_dir)
        if not os.path.isfile(p):
            found = sorted(glob.glob(os.path.join(self.app_dir, "models*.ini")))
            if found:
                p = found[0]
        return p

    def reload_ini(self):
        path = self.ini_file()
        self.ini_path, self.ini_err = path, None
        try:
            if os.path.isfile(path):
                with open(path, encoding="utf-8-sig", newline="") as f:
                    text = f.read()
                self.ini_mtime = os.path.getmtime(path)
            else:
                text = "; llama-server presets: one [section] per model, keys = llama-server flags without dashes\n[*]\n"
                self.ini_mtime = None
            self.doc = IniDoc(text)
        except Exception as e:
            self.doc, self.ini_err = IniDoc(), str(e)
        self.dirty = False
        names = self.model_names()
        keep = self.selected if (self.selected in names or self.selected == GLOBAL) else None
        if not keep:
            last = self.s.get("last_model")
            keep = last if last in names else (names[0] if names else GLOBAL)
        self.selected = keep
        self.render_list()
        self._load_form()
        self._refresh_header()
        self._render_console()
        if self.tab == "console" and self.selected == GLOBAL:
            self.show_tab("config")

    def check_external(self):
        if self.dirty or not self.ini_path or self.ini_mtime is None:
            return
        try:
            m = os.path.getmtime(self.ini_path)
        except OSError:
            return
        if m != self.ini_mtime:
            self.reload_ini()
            self.flash("models.ini changed on disk - reloaded")

    def sync_ini_from_settings(self):
        s = load_srv_settings(self.settings_path)
        if s["models_ini"] != self.s["models_ini"] and not self.dirty:
            self.s["models_ini"] = s["models_ini"]
            self.svars["models_ini"].set(s["models_ini"])
            self.reload_ini()
            self.scan_models_path()

    def scan_models_path(self):
        """Scan configured models_path recursively and add missing models into models.ini."""
        if self.ini_err:
            return 0, None
        raw = os.path.expandvars((self.s.get("models_path") or "").strip().strip("\"'"))
        if not raw:
            return 0, None
        root = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(self.app_dir, raw))
        if not os.path.isdir(root):
            return 0, "models folder not found"
        base = self.base_dir()
        existing = set()
        for sec in self.model_names():
            mp = self.doc.dict(sec).get("model", "")
            if mp:
                existing.add(os.path.normcase(os.path.normpath(os.path.abspath(join_base(mp, base)))))
        had_models = bool(self.model_names())
        added = 0
        for base_name, path in discover_models(root):
            norm_p = os.path.normcase(os.path.normpath(os.path.abspath(path)))
            if norm_p in existing:
                continue
            self.doc.add(self._unique(base_name), [f"model = {path}"])
            existing.add(norm_p)
            added += 1
        if not added:
            return 0, None
        if not self._write_ini():
            if not self.dirty:
                self.reload_ini()
            return 0, None
        if not had_models and not self.dirty and (self.selected is None or self.selected == GLOBAL):
            names = self.model_names()
            last = self.s.get("last_model")
            self.selected = last if last in names else (names[0] if names else GLOBAL)
            self.render_list()
            self._load_form()
            self._refresh_header()
            self._render_console()
            if self.tab == "console" and self.selected == GLOBAL:
                self.show_tab("config")
        else:
            self.render_list()
        if self.on_ini_changed:
            self.on_ini_changed(self.ini_path)
        return added, None

    def _write_ini(self):
        path = self.ini_path or os.path.join(self.app_dir, "models.ini")
        if self.ini_err and os.path.isfile(path):
            messagebox.showerror("Save refused", f"{path} could not be read, so saving would overwrite it with an empty "
                                                 f"document:\n\n{self.ini_err}\n\nFix the file (UTF-8) and reload (Ctrl+R).")
            return False
        try:
            m = os.path.getmtime(path) if os.path.isfile(path) else None
        except OSError:
            m = None
        if m is not None and self.ini_mtime is not None and m != self.ini_mtime and not messagebox.askyesno(
                "models.ini changed on disk", f"{path} was changed outside LlamaRunner since it was loaded.\n\n"
                                              "Overwrite those changes with the app's version?"):
            return False
        try:
            if os.path.isfile(path):
                shutil.copy2(path, path + ".bak")
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(self.doc.dump())
            os.replace(tmp, path)
            self.ini_path, self.ini_mtime = path, os.path.getmtime(path)
            return True
        except OSError as e:
            messagebox.showerror("Save failed", f"{path}\n\n{e}")
            return False

    def open_ini(self):
        try:
            if not os.path.isfile(self.ini_path):
                self._write_ini()
            os.startfile(self.ini_path)
        except Exception as e:
            messagebox.showerror("Open failed", str(e))

    def show_folder(self):
        m = self.merged(self.selected).get("model", "")
        p = join_base(m, self.base_dir()) if m else ""
        try:
            if p and os.path.isfile(p):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
            elif p and os.path.isdir(os.path.dirname(p)):
                os.startfile(os.path.dirname(p))
        except Exception as e:
            messagebox.showerror("Open failed", str(e))
