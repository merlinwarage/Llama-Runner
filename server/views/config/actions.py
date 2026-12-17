"""Create / duplicate / rename / delete model sections (split from server_panel.py)"""
import os
import re
from tkinter import filedialog
from tkinter import messagebox

from server.constants import GLOBAL
from server.services.model_files import deletion_plan, model_file
from server.settings_store import write_setting
from server.widgets.dialogs import ask_delete_files, ask_text


class ModelActionsMixin:
    """Create / duplicate / rename / delete model sections."""
    def _unique(self, base):
        n, name = 2, base
        while self.doc.has(name):
            name = f"{base}-{n}"
            n += 1
        return name

    def _valid_name(self, name, old=None):
        if not name or any(c in name for c in "[]#\r\n") or name == GLOBAL:
            # '#' separates model and node in dedicated-instance runner keys ('model#node')
            messagebox.showerror("Invalid name", "Use a non-empty name without [ ] or # characters.")
            return False
        if name != old and self.doc.has(name):
            messagebox.showerror("Name taken", f"[{name}] already exists.")
            return False
        return True

    def _after_structure(self, select):
        self.dirty = False
        self.selected = select
        if self.flt.get():
            self.flt.set("")
        self.render_list()
        self._load_form()
        self._refresh_header()
        self._render_console()
        self._see(select)
        if self.on_ini_changed:
            self.on_ini_changed(self.ini_path)

    def new_from_gguf(self):
        if self.dirty and not self._confirm_leave():
            return
        init = self.s.get("gguf_dir") or self.base_dir()
        p = filedialog.askopenfilename(title="Select a GGUF model", initialdir=init if os.path.isdir(init) else self.base_dir(),
                                       filetypes=[("GGUF", "*.gguf"), ("All files", "*.*")])
        if not p:
            return
        self._remember_dir(p)
        stem = re.sub(r"-0*1-of-\d+$", "", re.sub(r"\.gguf$", "", os.path.basename(p), flags=re.I), flags=re.I)
        name = ask_text(self, self.T, self.F, "New model", "Name of the new [section]:", self._unique(stem))
        if name is None or not self._valid_name(name):
            return
        self.doc.add(name, [f"model = {p}"])
        if self._write_ini():
            self._after_structure(name)
            self.show_tab("config")
            self.flash(f"Created [{name}]")

    def duplicate(self):
        name = self.selected
        if not name or name == GLOBAL:
            return
        if self.dirty and not self.save():
            return
        new = self._unique(name + "-copy")
        self.doc.add(new, [ln for ln in self.doc.body(name)], self.doc.comment(name))
        if self._write_ini():
            self._after_structure(new)
            self.flash(f"Duplicated to [{new}]")

    def rename(self):
        name = self.selected
        if not name or name == GLOBAL:
            return
        if any(r.model == name and (r.alive() or r.state == "waiting") for r in self.runners.values()):
            messagebox.showwarning("Running", "Stop the server(s) of this model first (including dedicated agent instances).")
            return
        if self.dirty and not self.save():
            return
        new = ask_text(self, self.T, self.F, "Rename model", f"New name for [{name}]:", name)
        if new is None or new == name or not self._valid_name(new, name):
            return
        self.doc.rename(name, new)
        for k in [k for k, r in self.runners.items() if r.model == name]:
            self.runners.pop(k, None)
        if self._write_ini():
            n = self.wstore.rename_model(name, new)  # keep agent nodes pointing at the model
            if n:
                self._g_save()
                self._g_draw()
            if self.s.get("last_model") == name:
                self.s["last_model"] = new
                try:
                    write_setting(self.settings_path, "state", {"server_last_model": new})
                except OSError:
                    pass
            self._after_structure(new)
            self.flash(f"Renamed to [{new}]" + (f" ({n} agent node(s) updated)" if n else ""))

    def delete(self, files=False):
        """Drop the [section]; with files=True also offer its model file and the shards/sidecars beside it
        (ticking nothing keeps it at the models.ini entry)."""
        name = self.selected
        if not name or name == GLOBAL:
            return
        drop, folder, no_file = [], None, False
        if files:
            path = model_file(self.doc.dict(name).get("model", ""), self.base_dir())  # own key only: merged() would inherit a shared [*] model and offer it for deletion
            plan = deletion_plan(path) if path and os.path.isfile(path) else None
            if plan:
                folder, files, others = plan
                res = ask_delete_files(self, self.T, self.F, f"Delete [{name}]", path,
                                       files=files, folder=folder, others=others)
                if res is None:
                    return
                drop, folder = res
            else:
                no_file = True  # -hf model, no 'model' key or the file is already gone: nothing to remove on disk
        if not files or no_file:
            if not messagebox.askyesno("Delete model", f"Remove [{name}] from models.ini?\n(a models.ini.bak backup is kept)"):
                return
        for k, r in list(self.runners.items()):
            if r.model != name:
                continue
            if r.alive() or r.state == "waiting":
                self.stop(k)  # stays in runners until it exits, so shutdown / models-max still see it
            if not r.alive():
                self.runners.pop(k, None)
        self.doc.remove(name)
        if not self._write_ini():
            return
        names = self.model_names()
        self._after_structure(names[0] if names else GLOBAL)
        left = self._drop_files(drop, folder)
        self.flash(f"Deleted [{name}]" + (" (no model file on disk)" if no_file else ""), self.T["warn"])
        if left:
            messagebox.showwarning("Delete model", "Could not remove:\n" + "\n".join(left) +
                                   "\n\nA running server or an open file manager is usually the reason.")

    def _drop_files(self, files, folder):
        """Remove the ticked files, and the folder when it is asked for; returns what could not be removed."""
        left = []
        for f in files:
            try:
                os.remove(f)
            except OSError as e:
                left.append(f"{os.path.basename(f)}: {e.strerror or e}")
        if folder and files:
            try:
                if not os.listdir(folder):  # listdir instead of an errno check: the 'not empty' errno differs per platform
                    os.rmdir(folder)  # rmdir, never rmtree: it fails instead of taking things the user did not tick
            except OSError as e:
                left.append(f"{os.path.basename(folder)}: {e.strerror or e}")
        return left
