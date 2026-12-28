"""Minimal GGUF header reader: the few architecture keys Auto-configure needs. No tkinter imports here."""
import math
import os
import struct

from server.services.ini_store import PART_RE

_FMT = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
_STR, _ARR = 8, 9
# general.sampling.*: values recommended by the model's author; llama-server uses them itself when nothing else is set
SAMPLING = {"temp": "temp", "top_k": "top-k", "top_p": "top-p", "min_p": "min-p", "penalty_repeat": "repeat-penalty",
            "penalty_last_n": "repeat-last-n", "xtc_probability": "xtc-probability", "xtc_threshold": "xtc-threshold"}
MAX_STR = 1 << 26  # a longer string means a damaged header
PER_LAYER = 1024    # number arrays up to this length are read: one value per layer


def read_meta(path):
    """{key: value} of the whole header; long arrays and arrays of text are None. ValueError when not a GGUF file."""
    with open(path, "rb") as f:
        def num(fmt):
            raw = f.read(struct.calcsize(fmt))
            if len(raw) != struct.calcsize(fmt):
                raise ValueError("truncated GGUF header")
            return struct.unpack(fmt, raw)[0]

        def text(skip=False):
            n = num("<Q")
            if n > MAX_STR:
                raise ValueError("damaged GGUF header")
            if skip:
                f.seek(n, 1)
                return None
            return f.read(n).decode("utf-8", "replace")

        def value(t):
            if t == _STR:
                return text()
            if t != _ARR:
                if t not in _FMT:
                    raise ValueError(f"unknown GGUF value type {t}")
                return num(_FMT[t])
            sub, n = num("<I"), num("<Q")
            if sub in _FMT and n <= PER_LAYER:
                return [num(_FMT[sub]) for _ in range(n)]
            if sub in _FMT:
                f.seek(n * struct.calcsize(_FMT[sub]), 1)
            else:
                for _ in range(n):
                    text(skip=True) if sub == _STR else value(sub)
            return None

        if f.read(4) != b"GGUF":
            raise ValueError("not a GGUF file")
        num("<I")
        num("<Q")
        meta = {}
        for _ in range(num("<Q")):
            key = text()
            meta[key] = value(num("<I"))
        return meta


NO_INFO = {"arch": "", "train_ctx": 0, "moe": False, "mtp": False, "layers": 0, "width": 0, "sampling": {}}


def _sampling(meta):
    """{models.ini key: value as text}"""
    res = {}
    for name, key in SAMPLING.items():
        v = meta.get("general.sampling." + name)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            res[key] = str(v) if isinstance(v, int) else f"{v:.3g}"
    return res


def model_info(path):
    """NO_INFO filled in with what the file says. mtp = it carries its own draft layers (multi-token prediction)."""
    meta = read_meta(path)
    arch = meta.get("general.architecture") or ""
    return {"arch": arch, "train_ctx": meta.get(f"{arch}.context_length") or 0,
            "moe": bool(meta.get(f"{arch}.expert_count")), "mtp": bool(meta.get(f"{arch}.nextn_predict_layers")),
            "layers": meta.get(f"{arch}.block_count") or 0,
            "width": meta.get(f"{arch}.embedding_length") or 0, "sampling": _sampling(meta)}


def missing_shards(path):
    """File names of the '-0000N-of-0000M' parts that are not next to the first one."""
    stem, ext = os.path.splitext(path)
    m = PART_RE.search(stem)
    if not m:
        return []
    width, total = len(m.group(1)), int(m.group(2))
    names = [f"{stem[:m.start(1)]}{i:0{width}d}{stem[m.end(1):]}{ext}" for i in range(1, total + 1)]
    return [os.path.basename(n) for n in names if not os.path.isfile(n)]
