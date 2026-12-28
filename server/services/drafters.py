"""DFlash / DFlash2 draft models for speculative decoding: find those that belong to a model and describe them.
No tkinter imports here.

Everything comes from the GGUF header of the draft. Its VRAM is an estimate: llama-fit-params cannot lay out a DFlash
draft, which only works together with its target. The speed test measures the real thing.
"""
import glob
import os
import re

from server.args import join_base, unquote
from server.services.gguf_meta import read_meta

NAME_RE = re.compile(r"(?:^|[^a-z0-9])dflash\d*(?:[^a-z0-9]|$)", re.I)
# parts of a file name that say nothing about which model it is: the draft's kind, block size and quantization
NOISE_RE = re.compile(r"dflash\d*|draft(er)?|gguf|model|i?q\d\w*|[ksmlp01]|x+[sl]|b?f(16|32)|fp\d+|int\d+|b\d+|bs\d+|"
                      r"[\d.]+(bpw|[mg]i?b)|imat|imatrix|ud")
SIZE_RE = re.compile(r"[\d.]+[bm]")
MAX_DRAFTS = 3        # more would make the speed test very long
WORK_MIB = 150        # compute buffers of the draft with UBATCH (measured on a 30B)
MORE_MIB = 350        # the same with llama.cpp's own micro-batch of 512, on top
UBATCH = 128          # micro-batch of the draft: as fast as 512 in tests, with less VRAM
SHORT = 2             # second try for a draft that loses with a normal length: small drafts guess only a few tokens well
DRAFTS = {"draft-dflash": 15, "draft-dflash2": 7}   # draft length to start with, from llama.cpp's docs/speculative.md
LABEL = {"draft-dflash": "DFlash", "draft-dflash2": "DFlash2"}
KEYS = ("spec-type", "spec-draft-model", "spec-draft-n-max", "spec-draft-n-ubatch", "spec-draft-type-k", "spec-draft-type-v")


def _int(v):
    """Header values can be one number or one per layer."""
    return max(v) if isinstance(v, list) and v else v if isinstance(v, int) else 0


def describe(path):
    """{file, type, block, width, layers, mib, window, kv_token} of a DFlash draft; None for any other file."""
    try:
        m = read_meta(path)
        size = os.path.getsize(path) / (1 << 20)
    except (OSError, ValueError):
        return None
    get = lambda key: m.get("dflash." + key)
    # DSpark and LiliCorr drafts share the architecture but have a different head
    if m.get("general.architecture") != "dflash" or get("has_markov_context") is not None \
            or any("lilicorr." in k for k in m):
        return None
    heads = _int(get("attention.head_count")) or 1
    head = _int(get("embedding_length")) // heads
    cell = 2 * _int(get("attention.head_count_kv") or heads) * (
        (_int(get("attention.key_length")) or head) + (_int(get("attention.value_length")) or head))  # f16
    blocks, pattern = _int(get("block_count")), get("attention.sliding_window_pattern")
    window = _int(get("attention.sliding_window"))
    short = 0 if not window else sum(map(bool, pattern[:blocks])) if isinstance(pattern, list) else blocks
    return {"file": path, "type": "draft-dflash2" if get("selector_rank") else "draft-dflash",
            "block": _int(get("block_size")) or 16, "width": _int(get("embedding_length")),
            "layers": max(get("target_layers") or [0]), "reads": len(get("target_layers") or [0] * 5), "mib": size, "window": window,
            "cells": (cell * short, cell * (blocks - short))}


def need_mib(d, ctx, cfg, ubatch=0):
    """Estimated memory of the draft next to its target. cfg: the settings, for the batch sizes."""
    (short, full), size = d["cells"], lambda key, std: int(v) if (v := unquote(cfg.get(key, ""))).isdigit() and int(v) else std
    batch, own = max(size("batch-size", 2048), ubatch), size("spec-draft-n-ubatch", 512)
    features = d["reads"] * d["width"] * 4 * batch  # hidden states handed over from the target
    return d["mib"] + WORK_MIB + (MORE_MIB if own > UBATCH else 0) + (
        features + short * min(ctx, d["window"] + own) + full * ctx) / (1 << 20)


def belongs(d, info):
    """The draft reads the target's hidden states, so the width must match and the layers it reads must exist."""
    return bool(info["width"]) and d["width"] == info["width"] and d["layers"] <= (info["layers"] or d["layers"])


def _words(path):
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    return {w for w in re.split(r"[^a-z0-9.]+", stem) if w and not NOISE_RE.fullmatch(w)}


def _match(draft, names):
    """Share of the words in a draft's name that a model's name has too; 0 when they name different sizes (8b, 14b)."""
    if any(SIZE_RE.fullmatch(w) for w in draft - names):
        return 0
    return len(draft & names) / len(draft) if draft else 1


def find(model, info):
    """The DFlash drafts that belong to a model file, largest first: those next to it, else those in neighbouring
    folders (drafts often have a download page of their own)."""
    model = os.path.abspath(model)
    folder = os.path.dirname(model)
    up, two_up = os.path.dirname(folder), os.path.dirname(os.path.dirname(folder))
    same = lambda a, b: os.path.normcase(a) == os.path.normcase(b)
    beside = [f for f in glob.glob(os.path.join(glob.escape(folder), "*.gguf")) if not same(f, model)]
    is_draft = lambda f: NAME_RE.search(os.path.basename(f))
    others = [_words(f) for f in beside if not is_draft(f) and "mmproj" not in f.lower()]
    mine, near = _words(model), _words(model) | _words(folder)

    def fits(files, wanted):
        found = [d for d in map(describe, filter(wanted, files)) if d and belongs(d, info)]
        return sorted(found, key=lambda d: -d["mib"])[-MAX_DRAFTS:]

    def next_to_it(f):  # any spelling will do, unless another model in this folder suits it better
        w = _words(f)
        return is_draft(f) and _match(w, near) > 0.5 and _match(w, mine) >= max([_match(w, o) for o in others] or [0])

    def elsewhere(f):  # only the full name counts
        return is_draft(f) and _words(f) and _match(_words(f), near) == 1
    return fits(beside, next_to_it) or fits(
        {os.path.normcase(f): f for place in (os.path.join(glob.escape(up), "*"), os.path.join(glob.escape(two_up), "*", "*"))
         for f in glob.glob(os.path.join(place, "*.gguf"))}.values(), elsewhere)


def named(merged):
    """The draft model that the settings already name, '' without one."""
    return merged.get("spec-draft-model", "").strip() or merged.get("model-draft", "").strip()


def configured(merged, base):
    """The same as a description, None when it is not a DFlash draft."""
    path = join_base(named(merged), base)
    return describe(path) if path else None


def settings(d):
    """{key: value} that switch this draft on; '' clears what belongs to another drafter."""
    return {"spec-type": d["type"], "spec-draft-model": d["file"],
            "spec-draft-n-max": str(max(1, min(DRAFTS[d["type"]], d["block"] - 1))),
            "spec-draft-n-ubatch": str(UBATCH), "spec-draft-type-k": "", "spec-draft-type-v": ""}


def variants(cfg, glob, mtp, drafts, base="", room=None):
    """[(label, {key: value})] of the other drafters worth measuring against cfg. mtp: the settings for the model's own
    draft layers or None; drafts: DFlash descriptions; room: (context, KV type) that
    leave VRAM for a draft, None if nothing does."""
    now, out = kind(cfg), []
    if not (mtp or drafts) or cfg.get("model-draft", "").strip():  # that alias is not in the form, so leave it alone
        return out
    if now != "none":  # an empty value lets [*] count again, so switch it off explicitly there
        off = dict.fromkeys(KEYS, "")
        off["spec-type"] = "none" if "spec-type" in glob or named(glob) else ""
        out.append(("No drafter", off))
    if mtp and now != "mtp":
        out.append(("MTP drafter", dict(mtp, **{"spec-draft-model": "", "spec-draft-n-ubatch": ""})))
    # a fixed placement would push the draft out of the VRAM, which is too slow to tell anything
    place = {k: v for k, v in (("fit", "on"), ("n-gpu-layers", "auto"), ("fit-target", "1024")) if k in cfg}
    if room:
        ctx = unquote(cfg.get("ctx-size", ""))
        ctx = min(room[0], int(ctx)) if ctx.isdigit() and int(ctx) else room[0]
        place = {"ctx-size": str(ctx), "cache-type-k": room[1], "cache-type-v": room[1]}
    for d in drafts:
        if now != "dflash" or in_use(cfg, base, [d]) is None:
            out.append((f"{LABEL[d['type']]} drafter, {d['mib']:.0f} MB", dict(settings(d), **place)))
    return out


def in_use(cfg, base, drafts):
    """The one of these drafts that cfg names, None without one."""
    path = os.path.normcase(os.path.abspath(join_base(named(cfg), base) or "."))
    return next((d for d in drafts if os.path.normcase(os.path.abspath(d["file"])) == path), None)


def shorter(cfg):
    """The same settings with a short draft, None when that changes nothing."""
    n = unquote(cfg.get("spec-draft-n-max", ""))
    return dict(cfg, **{"spec-draft-n-max": str(SHORT)}) if kind(cfg) == "dflash" and n.isdigit() and int(n) > SHORT else None


def lengths(cfg, block):
    """Draft lengths to try for a DFlash draft: ([longer, ...], [shorter, ...]); it was trained for block - 1."""
    cur = unquote(cfg.get("spec-draft-n-max", ""))
    cur = int(cur) if cur.isdigit() else 3
    up = sorted({min(block - 1, n) for n in (cur + (cur + 1) // 2, 2 * cur + 1)})
    return [str(n) for n in up if n > cur], [str(n) for n in dict.fromkeys((cur * 2 // 3, cur // 3)) if 0 < n < cur]


def kind(cfg):
    """'none', 'mtp', 'dflash' or 'other': the drafter that some settings use."""
    types = [t.strip() for t in unquote(cfg.get("spec-type", "")).lower().split(",") if t.strip()]
    if types == ["none"]:
        return "none"
    if not types:  # newer builds then read the type from the draft model
        return "other" if named(cfg) else "none"
    return "dflash" if "draft-dflash" in types or "draft-dflash2" in types else "mtp" if "draft-mtp" in types else "other"
