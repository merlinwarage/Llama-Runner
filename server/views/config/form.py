"""Config tab: form <-> models.ini binding, save/revert (split from server_panel.py)"""
import os
import re
import subprocess
import threading
from bench_panel import resolve_path
from datetime import datetime
from tkinter import filedialog
from tkinter import messagebox

from server.args import join_base, server_addr, server_args, unquote
from server.constants import DEFAULT_PORT, EXE_KEY, FALSE, GLOBAL, LEGACY_LOAD, TRUE
from server.ini_doc import parse_kv
from server.services.exe_defaults import exe_defaults
from server.services.gguf_meta import SAMPLING, model_info
from server.settings_store import write_setting
from server.views.config.spec import INT_KEYS, TRISTATE_FIELDS


HINT_LEN = 34  # characters; longer defaults are cut


class ConfigFormMixin:
    """Config tab: form <-> models.ini binding, save/revert."""
    def _load_form(self):
        self._loading = True
        name = self.selected
        has = bool(name) and self.doc.has(name)
        d = self.doc.dict(name) if has else {}
        for key, var in self.fvars.items():
            var.set(d.get(key, ""))
        for key, _lbl in TRISTATE_FIELDS:         # legacy bare flag "metrics" == true
            if key in d and d[key] == "":
                self.fvars[key].set("true")
        if not d.get("load-mode"):  # migrate legacy mlock / no-mmap checkboxes
            ml = "mlock" in d and (d["mlock"] == "" or d["mlock"].lower() in TRUE)
            nm = "no-mmap" in d and (d["no-mmap"] == "" or d["no-mmap"].lower() in TRUE)
            if ml or nm:
                self.fvars["load-mode"].set("mlock" if (ml and nm) else ("mmap+mlock" if ml else "none"))
        for key, var in self.flagvars.items():
            var.set(1 if key in d and (d[key].lower() in TRUE or d[key] == "") else 0)
        self._adv_false = set()
        for key, (kind, var) in self.advvars.items():
            v = d.get(key)
            if v is None:
                var.set("")
                continue
            if kind in ("b", "f"):
                on = v == "" or v.lower() in TRUE
                off = v.lower() in FALSE
                var.set(("on" if on else ("off" if off else "")) if kind == "b" else ("true" if on else ""))
                if kind == "f" and off:
                    self._adv_false.add(key)
            else:
                var.set(v)
        mv = unquote(d.get("mcp", "")).lower()
        self.mcp_var.set("on" if mv and mv in TRUE else ("off" if mv and mv in FALSE else "default"))
        keep = []
        for ln in (self.doc.body(name) if has else []):
            kv = parse_kv(ln)
            if kv and (kv[0] in self.fvars or kv[0] == "mcp" or kv[0] in LEGACY_LOAD):
                continue
            if kv and kv[0] in self.advvars:
                continue
            if kv and kv[0] in self.flagvars and (kv[1].lower() in TRUE or kv[1] == ""):
                continue
            keep.append(ln)
        while keep and not keep[0].strip():
            keep.pop(0)
        while keep and not keep[-1].strip():
            keep.pop()
        self.extra.delete("1.0", "end")
        self.extra.insert("1.0", "\n".join(keep))
        self.extra.edit_reset()
        self._extra_orig = self.extra.get("1.0", "end-1c")
        self.comment.delete("1.0", "end")
        self.comment.insert("1.0", "\n".join(self.doc.comment(name)) if has else "")
        self.comment.edit_reset()
        self._comment_orig = "\n".join(self._comment_lines())
        self._loading = False
        self.dirty = False
        self._after_change()

    def _comment_lines(self):
        out = []
        for ln in self.comment.get("1.0", "end").splitlines():
            s = ln.strip()
            if s:
                out.append(s if s.startswith("#") else "# " + s)
        return out

    def _on_extra(self):
        """Other parameters: only a real text change marks the form dirty (not Ctrl+S, arrows, Ctrl+C...)."""
        if not self._loading and self.extra.get("1.0", "end-1c") != getattr(self, "_extra_orig", None):
            self._on_change()

    def _on_comment(self):
        if not self._loading and "\n".join(self._comment_lines()) != self._comment_orig:
            self._on_change()

    def _form_lines(self):
        lines = []
        for key in self.fvars:
            v = self.fvars[key].get().strip()
            if v:
                lines.append(f"{key} = {v}")
        if self.mcp_var.get() in ("on", "off"):
            lines.append(f"mcp = {self.mcp_var.get()}")
        for key, (kind, var) in self.advvars.items():
            v = var.get().strip()
            if kind == "b":
                v = {"on": "true", "off": "false"}.get(v, "")
            elif kind == "f":
                v = "true" if v else ("false" if key in getattr(self, "_adv_false", ()) else "")
            if v:
                lines.append(f"{key} = {v}")
        for key, var in self.flagvars.items():
            if var.get():
                lines.append(f"{key} = true")
        extra = [ln.rstrip() for ln in self.extra.get("1.0", "end").rstrip("\n").splitlines()]
        return lines, extra

    def _form_dict(self):
        lines, extra = self._form_lines()
        d = {}
        for ln in lines + extra:
            kv = parse_kv(ln)
            if kv:
                d[kv[0]] = kv[1]
        return d

    def _on_change(self, *_):
        if self._loading:
            return
        self.dirty = True
        self._after_change()

    def _defaults_of(self, path, read):
        """read(path) = {setting: default}, run in the background once per file version. None until it is there (the hints
        are refreshed then), {} when there is no such file or it cannot be read."""
        try:
            key = (path, os.stat(path).st_mtime_ns)
        except OSError:
            return {}
        if key in self.file_facts:
            return self.file_facts[key]
        self.file_facts[key], box = None, {}

        def work():
            try:
                box.update(read(path))
            except (OSError, ValueError, subprocess.SubprocessError):
                pass

        def done():
            if t.is_alive():
                self.after(50, done)
                return
            self.file_facts[key] = box
            self._after_change()
        t = threading.Thread(target=work, daemon=True)
        t.start()
        self.after(50, done)
        return None

    def _hint_sources(self, g):
        """(model file values, llama.cpp defaults) for the selected section; None = still being read."""
        exe = self.server_exe({EXE_KEY: self.fvars[EXE_KEY].get().strip() or g.get(EXE_KEY, "")})[1]
        model = "" if self.selected in (None, GLOBAL) else join_base(self.fvars["model"].get(), self.base_dir())
        return self._defaults_of(model, lambda p: model_info(p)["sampling"]), self._defaults_of(exe, exe_defaults)

    def _inherited_hint(self, key, g, sources):
        """(text, colour): what applies while the field is empty. Yellow = [*], blue = model file, grey = llama.cpp."""
        T, (from_file, built_in) = self.T, sources
        if key in g and self.selected != GLOBAL:
            return f"\u21B3 global: {g[key]}", T["warn"]
        if key in SAMPLING.values():
            if from_file is None:
                return "", T["muted"]  # don't show llama.cpp's value for a moment when the file may have its own
            if key in from_file:
                return f"\u21B3 model file: {from_file[key]}", T["accent"]
        if key == "port" and not self.multi_mode():
            return f"\u21B3 default: {DEFAULT_PORT}", T["muted"]  # the app always passes a port
        v = (built_in or {}).get(key, "")
        if not v or key == "models-max" or (key == "port" and self.multi_mode()):
            return "", T["muted"]  # the app handles these two itself
        if key in dict(TRISTATE_FIELDS):
            return "\u21B3 " + {"on": "true", "off": "false"}.get(v, v), T["muted"]  # narrow cells: the colour says whose
        v = v if len(v) <= HINT_LEN else v[:HINT_LEN - 1] + "\u2026"
        if key in SAMPLING.values() and self.selected == GLOBAL:
            return f"\u21B3 model file or llama.cpp: {v.split(' (')[0]}", T["muted"]
        return f"\u21B3 llama.cpp: {v}", T["muted"]

    def _after_change(self):
        g = self.doc.dict(GLOBAL) if self.doc.has(GLOBAL) else {}
        sources = self._hint_sources(g)
        for key, lbl in self.hints.items():
            if key == "mcp":
                base = {} if self.selected == GLOBAL else g
                lbl.config(text=f"\u21B3 default: {'on' if self.mcp_enabled(base) else 'off'}" if self.mcp_var.get() == "default" else "")
                continue
            v = self.fvars[key].get().strip() if key in self.fvars else ""
            txt, col = ("", self.T["warn"]) if v else self._inherited_hint(key, g, sources)
            if key == EXE_KEY and not v and not txt:
                dflt = self.s["server_exe"] or "llama-server"
                col = self.T["warn"]
                txt = "\u21B3 settings: " + (dflt if len(dflt) <= 48 else "\u2026" + dflt[-47:])
            lbl.config(text=txt, fg=col)
        for key, lbl in self.adv_hints.items():
            cur = self.advvars[key][1].get().strip()
            txt, col = ("", self.T["warn"]) if cur else self._inherited_hint(key, g, sources)
            lbl.config(text=txt, fg=col)
        self.dirty_lbl.config(text="\u25CF unsaved changes" if self.dirty else "")
        self.btn_save._bg = self.T["accent_bg"] if self.dirty else self.T["panel2"]
        self.btn_save.config(bg=self.btn_save._bg)
        self.preview.config(state="normal")
        self.preview.delete("1.0", "end")
        if self.selected in (None, GLOBAL):
            self.preview.insert("end", "Global defaults: every model inherits these unless its own section overrides the key.")
        else:
            merged = dict(g)
            merged.update(self._form_dict())
            exe, real, _own = self.server_exe(merged)
            host, port = server_addr(merged, self.s["extra_args"])
            if self.multi_mode():
                port = self._free_port(self.runners.get(self.selected), host, probe=False) or port
            self.preview.insert("end", subprocess.list2cmdline([exe] + server_args(merged, self.base_dir(), self.s["extra_args"], port) + self.mcp_args(real, merged)[0]))
        self.preview.config(state="disabled")
        self._adv_refresh_headers()

    def _browse(self, key):
        cur = unquote(self.fvars[key].get())
        if key == EXE_KEY:
            cur = cur or resolve_path(self.s["server_exe"], self.app_dir)
            init = os.path.dirname(join_base(cur, self.base_dir())) if cur else self.app_dir
            p = filedialog.askopenfilename(title="Select llama-server executable for this model",
                                           initialdir=init if os.path.isdir(init) else self.app_dir,
                                           filetypes=[("Executable", "*.exe"), ("All files", "*.*")])
            if p:
                self.fvars[key].set(os.path.normpath(p))
            return
        init = os.path.dirname(join_base(cur, self.base_dir())) if cur else (self.s.get("gguf_dir") or self.base_dir())
        ft = ([("Jinja template", "*.jinja *.jinja2 *.txt"), ("All files", "*.*")] if key == "chat-template-file"
              else [("GGUF", "*.gguf"), ("All files", "*.*")])
        p = filedialog.askopenfilename(title=f"Select {key}", initialdir=init if os.path.isdir(init) else self.base_dir(),
                                       filetypes=ft)
        if p:
            self.fvars[key].set(p)
            self._remember_dir(p)

    def _remember_dir(self, p):
        self.s["gguf_dir"] = os.path.dirname(p)
        try:
            write_setting(self.settings_path, "state", {"gguf_dir": self.s["gguf_dir"]})
        except OSError:
            pass

    def _collect(self):
        lines, extra = self._form_lines()
        managed = set(self.fvars) | set(self.flagvars) | set(self.advvars) | {"mcp"}
        for ln in extra:
            kv = parse_kv(ln)
            if kv and kv[0] in managed:
                return None, f"'{kv[0]}' is set in the form above - remove it from Other parameters (or clear the form field)."
        for key, rx in INT_KEYS.items():
            v = self.fvars[key].get().strip()
            if v and not re.match(rx, v, re.I):
                return None, f"{key}: unexpected value '{v}'"
        return lines + ([""] if extra else []) + extra, None

    def save(self):
        name = self.selected
        if not name:
            return False
        lines, err = self._collect()
        if err:
            messagebox.showerror("Cannot save", err)
            return False
        self.doc.set_body(name, lines)
        self.doc.set_comment(name, self._comment_lines())
        if not self._write_ini():
            return False
        self._comment_orig = "\n".join(self._comment_lines())
        self._extra_orig = self.extra.get("1.0", "end-1c")
        self.dirty = False
        self._after_change()
        self._refresh_header()
        for n in self.items:
            self._refresh_item(n)
        self.flash(f"Saved {datetime.now():%H:%M:%S}")
        if self.on_ini_changed:
            self.on_ini_changed(self.ini_path)
        return True

    def revert(self):
        self._load_form()
        self.flash("Reverted", self.T["warn"])
