"""widgets.dialogs (split from server_panel.py)"""
import os
import tkinter as tk


def _place(dlg, top):
    """Centre a modal dialog over its parent, a third down the screen."""
    dlg.update_idletasks()
    x = top.winfo_rootx() + (top.winfo_width() - dlg.winfo_width()) // 2
    y = top.winfo_rooty() + (top.winfo_height() - dlg.winfo_height()) // 3
    dlg.geometry(f"+{max(0, x)}+{max(0, y)}")
    dlg.grab_set()


def ask_text(parent, T, fonts, title, prompt, initial=""):
    top = parent.winfo_toplevel()
    dlg = tk.Toplevel(top)
    dlg.title(title)
    dlg.configure(bg=T["bg"])
    dlg.transient(top)
    dlg.resizable(False, False)
    res = [None]
    tk.Label(dlg, text=prompt, bg=T["bg"], fg=T["text"], font=fonts["ui"], anchor="w").pack(fill="x", padx=18, pady=(16, 6))
    var = tk.StringVar(value=initial)
    ent = tk.Entry(dlg, textvariable=var, width=52, bg=T["panel"], fg=T["text"], insertbackground=T["text"], relief="flat",
                   font=fonts["ui"], highlightthickness=1, highlightbackground=T["border"], highlightcolor=T["accent"])
    ent.pack(fill="x", padx=18, ipady=5)
    bar = tk.Frame(dlg, bg=T["bg"])
    bar.pack(fill="x", padx=18, pady=14)

    def ok(_e=None):
        res[0] = var.get().strip()
        dlg.destroy()

    for text, cmd, bg, fg in (("OK", ok, T["accent_bg"], "white"), ("Cancel", dlg.destroy, T["panel2"], T["text"])):
        tk.Button(bar, text=text, command=cmd, bg=bg, fg=fg, relief="flat", font=fonts["bold"], padx=16, pady=3,
                  activebackground=T["hover"], activeforeground=T["text"], cursor="hand2").pack(side="right", padx=(6, 0))
    dlg.bind("<Return>", ok)
    dlg.bind("<Escape>", lambda e: dlg.destroy())
    _place(dlg, top)
    ent.focus_set()
    ent.select_range(0, "end")
    parent.wait_window(dlg)
    return res[0]


def ask_delete_files(parent, T, fonts, title, path, *, files, folder, others):
    """Confirm a model delete: one unticked box per candidate file, plus 'remove the folder' when deleting them
    would empty it. Nothing ticked removes the models.ini entry only. Returns ([ticked files], folder or None),
    or None when cancelled."""
    top = parent.winfo_toplevel()
    dlg = tk.Toplevel(top)
    dlg.title(title)
    dlg.configure(bg=T["bg"])
    dlg.transient(top)
    dlg.resizable(False, False)
    res = [None]
    tk.Label(dlg, text=f"{os.path.basename(path)}  -  {folder}", bg=T["bg"], fg=T["text"], font=fonts["bold"],
             anchor="w").pack(fill="x", padx=18, pady=(16, 2))
    tk.Label(dlg, text="Tick the files that should go; nothing ticked removes the [section] from models.ini only\n"
                       "(a .bak backup is kept). Ticked files are deleted for good.", bg=T["bg"], fg=T["muted"],
             font=fonts["small"], anchor="w", justify="left").pack(fill="x", padx=18)
    box = tk.Frame(dlg, bg=T["bg"])
    box.pack(fill="x", padx=18, pady=(10, 2))

    def tick(text, var):
        tk.Checkbutton(box, text=text, variable=var, bg=T["bg"], fg=T["text"], selectcolor=T["panel2"],
                       activebackground=T["bg"], activeforeground=T["text"], font=fonts["ui"], bd=0,
                       highlightthickness=0, cursor="hand2", anchor="w").pack(fill="x", pady=1)

    picked = []
    for f in files:
        var = tk.BooleanVar()  # nothing pre-ticked: removing files stays a deliberate choice
        tick(os.path.basename(f), var)
        picked.append((f, var))
    fvar = tk.BooleanVar() if others == 0 else None
    if fvar is None:
        tk.Label(dlg, text=f"Folder kept: {others} other item(s) inside.", bg=T["bg"], fg=T["muted"],
                 font=fonts["small"], anchor="w").pack(fill="x", padx=18, pady=(2, 0))
    else:
        tick(f"also remove the folder  -  {folder}", fvar)

    def ok(_e=None):
        res[0] = ([f for f, v in picked if v.get()], folder if fvar is not None and fvar.get() else None)
        dlg.destroy()

    bar = tk.Frame(dlg, bg=T["bg"])
    bar.pack(fill="x", padx=18, pady=14)
    for text, cmd, bg, fg in (("Delete", ok, T["err"], "white"), ("Cancel", dlg.destroy, T["panel2"], T["text"])):
        tk.Button(bar, text=text, command=cmd, bg=bg, fg=fg, relief="flat", font=fonts["bold"], padx=16, pady=3,
                  activebackground=T["hover"], activeforeground=T["text"], cursor="hand2").pack(side="right", padx=(6, 0))
    dlg.bind("<Return>", ok)
    dlg.bind("<Escape>", lambda e: dlg.destroy())
    _place(dlg, top)
    parent.wait_window(dlg)
    return res[0]
