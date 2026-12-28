"""Read-only access to models.ini for the benchmark, and what a model hands down to llama-bench."""
import configparser
import os
import re
import shutil

from bench.constants import FA_OK, FLAGS, INHERIT, NUM_LIST
from bench.settings_store import norm


def resolve_path(p, base):
    p = os.path.expandvars((p or "").strip().strip('"'))
    if not p:
        return ""
    if os.path.isabs(p):
        return os.path.normpath(p)
    cand = os.path.normpath(os.path.join(base, p))
    if os.path.exists(cand):
        return cand
    return shutil.which(p) or cand

def load_models(path):
    cp = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",), allow_no_value=True)
    cp.optionxform = str
    with open(path, encoding="utf-8-sig") as f:
        cp.read_string(f.read())
    base = os.path.dirname(os.path.abspath(path))
    glob_opts = dict(cp.items("*")) if cp.has_section("*") else {}
    models = {}
    for sec in cp.sections():
        if sec == "*":
            continue
        opts = {k: (v or "").strip() for k, v in cp.items(sec)}
        mp = opts.get("model", "")
        if not mp:
            continue
        mp = os.path.expandvars(mp.strip('"'))
        opts["model"] = os.path.normpath(mp if os.path.isabs(mp) else os.path.join(base, mp))
        merged = {k: (v or "").strip() for k, v in glob_opts.items()}
        merged.update(opts)
        models[sec] = merged
    return glob_opts, models

# models.ini key aliases (llama-server long/short names) for the bench flags we inherit
ALIASES = {"fa": ("fa", "flash-attn"), "n-gpu-layers": ("n-gpu-layers", "ngl"), "n-cpu-moe": ("n-cpu-moe", "ncmoe"),
           "cache-type-k": ("cache-type-k", "ctk"), "cache-type-v": ("cache-type-v", "ctv")}
_FA_MAP = {"true": "on", "false": "off", "yes": "on", "no": "off", "enabled": "on", "disabled": "off", "1": "on", "0": "off"}
_TYPE_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _inherit_ok(key, v):
    """Server-only values llama-bench rejects (e.g. ngl=auto, threads=-1) are not inherited."""
    if key == "fa":
        return v.lower() in FA_OK
    if key.startswith("cache-type"):
        return bool(_TYPE_RE.match(v))
    return bool(NUM_LIST.match(v))


def inherited(key, model_opts):
    """The model's own value for a bench parameter (models.ini, [*] merged in), or '' when it has none llama-bench accepts."""
    if key not in INHERIT:
        return ""
    v = ""
    for alias in ALIASES.get(key, (key,)):
        v = norm(model_opts.get(alias))
        if v:
            break
    if key == "fa":
        v = _FA_MAP.get(v.lower(), v)
    return v if v and _inherit_ok(key, v) else ""


def effective(cfg, model_opts):
    return {key: norm(cfg["bench"].get(key)) or inherited(key, model_opts) for key, _ in FLAGS}
