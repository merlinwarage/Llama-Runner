"""settings_store (split from server_panel.py)"""
import configparser
import os

from server.constants import DEFAULT_SRV


def _read(path):
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    if os.path.isfile(path):
        try:
            cp.read(path, encoding="utf-8-sig")
        except (configparser.Error, UnicodeDecodeError):
            pass  # broken hand edit: fall back to defaults instead of failing at startup
    return cp


def write_atomic(path, cp):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        cp.write(f)
    os.replace(tmp, path)


def load_srv_settings(path):
    cp = _read(path)
    s = dict(DEFAULT_SRV)
    for k in DEFAULT_SRV:
        if cp.has_option("server", k):
            s[k] = cp.get("server", k).strip()
    s["models_ini"] = cp.get("paths", "models_ini", fallback="models.ini").strip() or "models.ini"
    s["models_path"] = cp.get("paths", "models_path", fallback="").strip()
    s["last_model"] = cp.get("state", "server_last_model", fallback="").strip()
    s["gguf_dir"] = cp.get("state", "gguf_dir", fallback="").strip()
    return s

def write_setting(path, section, kv):
    cp = _read(path)
    if not cp.has_section(section):
        cp.add_section(section)
    for k, v in kv.items():
        cp.set(section, k, str(v))
    write_atomic(path, cp)
