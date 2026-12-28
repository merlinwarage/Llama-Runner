"""[paths] / [bench] / [sweeps] in settings.ini (file shared with the server panel) and their validation."""
import configparser
import os
import re
import shlex

from bench.constants import CUSTOM_KEYS, FA_OK, NUM_LIST, PARAMS, TEST, TESTS, TYPE_LIST


def default_cfg():
    # models_ini is not here: the server panel owns it
    cfg = {"paths": {"bench_exe": "llama-bench.exe", "output_dir": "bench-results"},
           "bench": {p.key: p.default for p in PARAMS},
           "sweeps": {key: default for t in TESTS for key, _label, default, _sugg in t.lists}}
    cfg["bench"].update({"extra-args": "", "show-diagnostics": "0", "tests": "baseline"})
    cfg["sweeps"]["custom-key"] = "n-gpu-layers"
    return cfg

def load_settings(path):
    cfg = default_cfg()
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    if os.path.isfile(path):
        try:
            cp.read(path, encoding="utf-8-sig")
        except (configparser.Error, UnicodeDecodeError):
            pass
        for sec in cfg:
            if cp.has_section(sec):
                for key in cfg[sec]:
                    if cp.has_option(sec, key):
                        cfg[sec][key] = cp.get(sec, key).strip()
    if cfg["sweeps"]["custom-key"] not in CUSTOM_KEYS:
        cfg["sweeps"]["custom-key"] = "n-gpu-layers"
    return cfg

def save_settings(path, cfg):
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    if os.path.isfile(path):
        try:  # a broken file must not be rewritten with its other sections dropped
            cp.read(path, encoding="utf-8-sig")
        except (configparser.Error, UnicodeDecodeError) as e:
            raise OSError(f"{path} is malformed, not overwriting it: {e}") from None
    for sec, kv in cfg.items():
        if not cp.has_section(sec):
            cp.add_section(sec)
        for k, v in kv.items():
            cp.set(sec, k, str(v))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        cp.write(f)
    os.replace(tmp, path)

def split_extra(extra):
    """Split extra-args Windows-style: backslashes in paths survive, surrounding quotes are stripped."""
    out = []
    for tok in shlex.split(extra or "", posix=False):
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'":
            tok = tok[1:-1]
        out.append(tok)
    return out

def norm(v):
    return re.sub(r"\s+", "", v or "")

def split_list(v):
    return [x for x in norm(v).split(",") if x]

def enabled_tests(cfg):
    """Ticked tests, in catalogue order."""
    on = set(split_list(cfg["bench"].get("tests")))
    return [t.key for t in TESTS if t.key in on]

def check_value(key, v):
    """Error text for a value list of the bench parameter `key`, or '' when it is fine (blank is fine)."""
    v = norm(v)
    if not v:
        return ""
    if key == "repeats":
        return "" if re.match(r"^[1-9]\d*$", v) else "one whole number, 1 or more"
    if key == "fa":
        return "" if all(t.lower() in FA_OK for t in v.split(",")) else "use on, off or auto"
    if key.startswith("cache-type"):
        return "" if TYPE_LIST.match(v) else "use types like q8_0,f16"
    return "" if NUM_LIST.match(v) else "whole numbers, comma separated"

def check_sweep(key, v, custom_key=""):
    """Same for a sweep list in [sweeps]."""
    v = norm(v)
    if not v:
        return ""
    if key == "kv":
        ok = all(re.match(r"^[A-Za-z0-9_]+:[A-Za-z0-9_]+$", p) for p in v.split(","))
        return "" if ok else "use pairs like q8_0:q4_0"
    if key == "custom-values":
        return check_value(custom_key, v)
    return "" if NUM_LIST.match(v) else "whole numbers only"

def validate(cfg):
    """{(section, key): error text}; empty = valid. Lists of unticked tests are not used, so they are not checked."""
    errs = {}
    for p in PARAMS:
        e = check_value(p.key, cfg["bench"].get(p.key))
        if e:
            errs[("bench", p.key)] = e
    for name in enabled_tests(cfg):
        for key, *_ in TEST[name].lists:
            e = check_sweep(key, cfg["sweeps"].get(key), cfg["sweeps"].get("custom-key", ""))
            if e:
                errs[("sweeps", key)] = e
    try:
        split_extra(cfg["bench"].get("extra-args", ""))
    except ValueError as e:
        errs[("bench", "extra-args")] = str(e).lower()
    return errs
