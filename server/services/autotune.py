"""Auto-configure: pick load settings for one model from the PC's hardware. No tkinter imports here.

VRAM numbers are never guessed: llama-fit-params (ships next to llama-server) lays the model out without loading
it and prints MiB per device. It must be the one beside the exe that will run the model - another build can place
the same weights differently. Nothing here depends on the architecture: a new model works as soon as its llama.cpp
build supports it. Layers / MoE tensors that do not fit are left to llama-server's own --fit, which
sees the VRAM that is free at start; so this module chooses what --fit does not: context, KV type, batch, projector.
MoE models larger than the VRAM use the MoE cache instead of --fit's fixed placement (--moe-cache-fit sizes it at
start). Speculative decoding: a DFlash draft model that lies near the model (drafters.py) if both fit in VRAM, else MTP
for models with their own draft layers. All of this only if the build knows it.
"""
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from server.args import build_args, join_base, unquote
from server.constants import FALSE, IS_WIN, NO_WINDOW, TRUE
from server.services import drafters, hardware
from server.services.gguf_meta import NO_INFO, missing_shards, model_info

# what the model is used for: (key, label, explanation)
USES = (("mixed", "A bit of everything", "Up to 64k context: enough for most things, without giving up speed for it."),
        ("chat", "Chat", "Up to 32k context: short questions and answers, as fast as possible."),
        ("code", "Coding & agents", "Up to 128k context, because agents send long prompts, and faster prompt reading if "
                                    "it fits."),
        ("docs", "Long documents", "The largest context that fits, up to the limit of the model. Can be slower."),
        ("images", "Images", "Up to 32k context, and the vision projector stays on the GPU."))
# cap: largest context worth asking for (0 = what the model was trained for); usable: below this, moving part of the
# model to the CPU beats a tiny context; partial: context when the model does not fit in VRAM anyway; enough: with this
# much, a larger micro-batch or the projector on the GPU is worth more than still more context; cached: cap with the MoE
# cache, where every bit of context makes the cache smaller; keep: a larger context set by the user stays if it fits
LIMITS = {"mixed": dict(cap=65536, usable=16384, partial=32768, ubatch=512, enough=32768, cached=65536, keep=True),
          "chat": dict(cap=32768, usable=8192, partial=16384, ubatch=1024, enough=32768, cached=32768, keep=False),
          "code": dict(cap=131072, usable=24576, partial=32768, ubatch=1024, enough=65536, cached=65536, keep=True),
          "docs": dict(cap=0, usable=32768, partial=131072, ubatch=512, enough=0, cached=0, keep=False),
          "images": dict(cap=32768, usable=8192, partial=16384, ubatch=1024, enough=16384, cached=32768, keep=True)}
STEPS = [4096, 8192, 16384, 24576, 32768, 49152, 65536, 98304, 131072, 196608, 262144, 393216, 524288, 1048576]
KV = ("f16", "q8_0")          # best quality first; lower types cost visible quality and are left to the user
PROJ_WORK_MIB = 300           # projector buffers on top of its file size (rough, image size dependent)
RAM_SPARE_MIB = 2048
LAZY_MIB = 4096               # llama-server --lazy-mode auto: tensors above this are read from disk on demand
# settings that change the memory layout and that llama-fit-params understands
PROBE_KEYS = ("model", "shard", "parallel", "kv-unified", "swa-full", "kv-offload", "no-kv-offload", "device",
              "split-mode", "tensor-split", "main-gpu", "override-kv", "rope-scaling", "rope-scale", "rope-freq-base",
              "rope-freq-scale", "yarn-orig-ctx", "lora")
PLACEMENT = ("n-cpu-moe", "cpu-moe", "n-cpu-ffn")  # weights kept in RAM by hand; pointless when all fits in VRAM
CACHE_UBATCH = 1024           # prompt experts are uploaded once per ubatch; larger ones eat the cache
CACHE_MIN_MIB = 2048          # below this the context is made smaller instead
MTP_WORK_MIB = 800            # draft context of the model's own MTP layers (756 measured on a 27B)
MTP = {"spec-type": "draft-mtp", "spec-draft-n-max": "2", "spec-draft-type-k": "q8_0", "spec-draft-type-v": "q8_0"}
TEST_SPARE_MIB = 400          # the speed test may go this far over the budget: it sees what is really left
HOST = ("Host", "CPU")
MEM_RE = re.compile(r"^(\S+) (\d+) (\d+) (\d+)\s*$")


class TuneError(Exception):
    """Message for the user: why no suggestion is possible."""


def _mib(path):
    try:
        return os.path.getsize(path) / (1 << 20)
    except OSError:
        return 0


def _is(merged, key, words):
    return key in merged and (unquote(merged[key]).lower() in words or (words is TRUE and not merged[key].strip()))


def fit_tool(exe):
    return os.path.join(os.path.dirname(exe), "llama-fit-params" + (".exe" if IS_WIN else ""))


class Prober:
    """Memory layout of one model for (ctx, KV type, ubatch), cached; every call is one short llama-fit-params run."""
    def __init__(self, exe, merged, base, budgets):
        """budgets: {device id: usable MiB}"""
        self.tool, self.budgets = fit_tool(exe), budgets
        self.args = build_args({k: merged[k] for k in PROBE_KEYS if k in merged}, base)
        self.cache, self.lock = {}, threading.Lock()

    def __call__(self, ctx, kv, ubatch, experts_in_ram=False):
        """(GPU MiB, host MiB) with every layer on the GPU, except the MoE experts if experts_in_ram.
        kv: one type, or 'K type/V type'."""
        key = (ctx, kv, ubatch, experts_in_ram)
        with self.lock:
            if key in self.cache:
                return self.cache[key]
        cmd = [self.tool] + self.args + ["-c", str(ctx), "-ctk", kv.split("/")[0], "-ctv", kv.split("/")[-1], "-fa", "auto", "-ub", str(ubatch),
                                         "-b", str(max(2048, ubatch)), "-ngl", "999", "-fitp", "on"] + (["-cmoe"] if experts_in_ram else [])
        p = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                           cwd=os.path.dirname(self.tool), creationflags=NO_WINDOW)
        rows = [m.groups() for m in map(MEM_RE.match, p.stdout.decode("utf-8", "replace").splitlines()) if m]
        if p.returncode or not rows:
            errs = [ln for ln in p.stderr.decode("utf-8", "replace").splitlines() if re.search(r" E |error", ln)]
            why = re.sub(r"^[\d.]+ E ", "", errs[0]) if errs else f"no memory report (exit code {p.returncode})"
            raise TuneError(f"llama.cpp could not read this model:\n{why}")
        per = {d: int(a) + int(b) + int(c) for d, a, b, c in rows if d not in HOST}
        gpu, room = sum(per.values()), self.budgets
        if len(per) > 1 and all(d in room for d in per):  # one GPU can be full while another has room
            over = sum(max(0, n - room[d]) for d, n in per.items())
            gpu = max(gpu, sum(room.values()) + over) if over else gpu
        host = sum(int(a) + int(b) + int(c) for d, a, b, c in rows if d in HOST)
        with self.lock:
            self.cache[key] = (gpu, host)
        return gpu, host


def help_text(exe):
    p = subprocess.run([exe, "--help"], capture_output=True, stdin=subprocess.DEVNULL, timeout=30,
                       cwd=os.path.dirname(exe) or None, creationflags=NO_WINDOW)
    return (p.stdout + p.stderr).decode("utf-8", "replace")


def features(exe):
    """Options this llama-server build knows, from its --help (builds differ, a model can have its own exe)."""
    text = help_text(exe)
    spec = re.search(r"--spec-type\s+(\S+)", text)
    return {"moe_cache": "--moe-cache-fit" in text and "--moe-cache-cpu-share" in text, "mtp": "draft-mtp" in text,
            "spec": set(spec.group(1).split(",")) if spec else set()}


def _cap(use, train_ctx, own_ctx, limit="cap"):
    """Largest context to try."""
    cap = LIMITS[use][limit] or train_ctx or 131072
    if LIMITS[use]["keep"]:
        cap = max(cap, own_ctx)
    return min(cap, train_ctx or cap)


def _choose_cached(use, probe, hw, train_ctx, proj, own_ctx):
    """Like _choose for a MoE model larger than the VRAM: experts in RAM, the VRAM left over caches the busy ones."""
    cap = _cap(use, train_ctx, own_ctx, "cached")
    on_gpu = use == "images" and proj > 0
    room = hw["budget"] - CACHE_MIN_MIB - (proj + PROJ_WORK_MIB if on_gpu else 0)
    ctx = _best_ctx(lambda c, kv, ub: probe(c, kv, ub, True), True, "q8_0", CACHE_UBATCH, room, cap)
    if ctx < min(8192, cap):
        return None
    need, host = probe(ctx, "q8_0", CACHE_UBATCH, True)
    if on_gpu:
        need += proj + PROJ_WORK_MIB
    elif proj:
        host += proj + PROJ_WORK_MIB
    return dict(ctx=ctx, kv="q8_0", ubatch=CACHE_UBATCH, proj_gpu=on_gpu, need=need, spill=0, host=host,
                train=train_ctx, cache=hw["budget"] - need)


def _best_ctx(probe, on_gpu, kv, ubatch, budget, cap):
    """Largest context step <= cap whose memory stays within budget (0 = none). Memory is close to linear in the
    context, so two probes predict it and the pick is then checked by a real one."""
    side = 0 if on_gpu else 1
    lo, hi = min(8192, cap), min(131072, cap)
    a = probe(lo, kv, ubatch)[side]
    slope = (probe(hi, kv, ubatch)[side] - a) / (hi - lo) if hi > lo else 0
    steps = {s for s in STEPS if s < cap} | {cap}
    while cap > 2 * STEPS[-1] and max(steps - {cap}) * 2 < cap:
        steps.add(max(steps - {cap}) * 2)
    for ctx in sorted(steps, reverse=True):
        if a + slope * (ctx - lo) <= budget * 1.02 and probe(ctx, kv, ubatch)[side] <= budget:
            return ctx
    return 0


def _choose(use, probe, hw, train_ctx, proj, kvs, own_ctx):
    """{ctx, kv, ubatch, proj_gpu, need, spill, host} for one use."""
    lim, on_gpu = LIMITS[use], bool(hw["gpus"])
    cap = _cap(use, train_ctx, own_ctx)
    usable, ub, budget = min(lim["usable"], cap), lim["ubatch"], hw["budget"]
    if not on_gpu:
        ub = 512
    side = 0 if on_gpu else 1
    proj_need = proj + PROJ_WORK_MIB if proj else 0
    enough = min(cap, lim["enough"] or cap)
    # llama-server reserves room for the projector by itself, but a big one would push too much of the model out
    stay = use == "images" and proj > 0 and on_gpu and proj_need < budget / 3
    picks = []
    # a smaller batch is given up before the projector leaves the GPU: images would get much slower
    for proj_gpu, batch in [(g, b) for g in ((True,) if stay else (True, False) if proj and on_gpu else (False,))
                            for b in dict.fromkeys((ub, 512))]:
        room = budget - (proj_need if (proj_gpu or not on_gpu) else 0)
        found = [(_best_ctx(probe, on_gpu, kv, batch, room, cap), kv, proj_gpu, batch) for kv in kvs]
        picks.append(max(found, key=lambda f: f[0]))  # ties: the better KV type, it comes first
        if picks[-1][0] >= enough:
            break
    ctx, kv, proj_gpu, ub = max(picks, key=lambda f: f[0])
    if ctx < usable:  # does not fit: --fit puts the rest on the CPU, so keep VRAM for layers
        ctx, kv, proj_gpu, ub = min(lim["partial"], cap), kvs[-1], stay, 512
    gpu, host = probe(ctx, kv, ub)
    need = probe(ctx, kv, ub)[side] + (proj_need if (proj_gpu or not on_gpu) else 0)
    spill = max(0, need - budget) if on_gpu else 0
    host += spill + (proj_need if proj and not proj_gpu else 0)
    return dict(ctx=ctx, kv=kv, ubatch=ub, proj_gpu=proj_gpu, need=need, spill=spill, host=host, train=train_ctx)


def _gb(mib):
    return f"{mib / 1024:.1f} GB" if mib >= 1000 else f"{mib:.0f} MB"


def _now(key, merged, own):
    if key not in merged:
        return "not set"
    return (unquote(merged[key]) or "on") + ("" if key in own else "  (global)")


def _no_text(merged):
    """The model does not write text (embeddings, reranking)."""
    return any(_is(merged, k, TRUE) for k in ("embeddings", "embedding", "reranking"))


def sampling_rows(rec, merged, own):
    """(rows, keys to leave unticked, notes) for the author's sampling values. Values that are not set need no row:
    llama-server then takes them from the model file itself."""
    rows, off = [], set()
    if _no_text(merged):
        return rows, off, []
    if not rec:
        return rows, off, ["The model file has no recommended sampling values, so temperature and the like are left as "
                           "they are. The web page of the model may list them."]
    for key, val in rec.items():
        try:
            if key not in merged or float(unquote(merged[key])) == float(val):
                continue
        except ValueError:
            pass
        why = "recommended in the model file"
        if key in own:
            off.add(key)
            why += "; not ticked, because you set your own value for this model"
        else:
            why += "; the global [*] value overrides it now"
        rows.append((key, _now(key, merged, own), val, why))
    return rows, off, []


def _rows(c, merged, own, hw, proj, moe, table, mtp):
    """([(key, now, new, reason)], [notes]); new = '' clears the model's own key."""
    rows, notes, on_gpu = [], [], bool(hw["gpus"])

    def now(key):
        return _now(key, merged, own)

    def want(key, new, reason):
        if unquote(merged.get(key, "")).lower() != new:
            rows.append((key, now(key), new, reason))

    where = "VRAM" if on_gpu else "RAM"
    if c.get("cache"):
        why = f"leaves about {_gb(c['cache'])} VRAM to cache the busiest experts"
    elif c["spill"]:
        why = f"model is larger than free VRAM: about {_gb(c['spill'])} goes to the CPU"
    elif c["ctx"] == c["train"]:
        why = "the most this model was trained for, and it fits"
    else:
        why = f"fits completely in {where}: {_gb(c['need'])} of {_gb(hw['budget'])} usable"
    want("ctx-size", str(c["ctx"]), why)
    kv_why = ("full KV cache quality, there is room for it" if c["kv"] == "f16" else
              "half the memory of f16, very small quality cost")
    for key in ("cache-type-k", "cache-type-v"):
        cur = unquote(merged.get(key, "f16")).lower()
        want(key, c["kv"], kv_why if cur in KV + ("f32", "bf16") else f"better quality than {cur}, there is room for it")
    if unquote(merged.get("flash-attn", "")).lower() in FALSE:
        want("flash-attn", "on", "faster, and needed for a quantized V cache")
    if not _no_text(merged):  # there it limits the input
        want("ubatch-size", str(c["ubatch"]), "faster prompt processing, VRAM allows it" if c["ubatch"] > 512
             else "llama.cpp default; larger would take memory from the model")
    batch = unquote(merged.get("batch-size", ""))
    if batch.isdigit() and int(batch) < c["ubatch"]:
        want("batch-size", str(c["ubatch"]), "must not be smaller than ubatch-size")
    if hw["cpu"]["perf"]:
        want("threads", str(hw["cpu"]["perf"]), "one per physical core" if hw["cpu"]["perf"] == hw["cpu"]["cores"]
             else "one per performance core")
        if unquote(merged.get("threads-batch", "")) not in ("", str(hw["cpu"]["perf"])):
            want("threads-batch", str(hw["cpu"]["perf"]), "same as threads")
    if proj and on_gpu and "mmproj-offload" not in merged:
        off = _is(merged, "no-mmproj-offload", TRUE)
        if c["proj_gpu"] and off:
            want("no-mmproj-offload", "false", "the vision projector fits in VRAM too: faster images")
        elif not c["proj_gpu"] and not off:
            want("no-mmproj-offload", "true", f"frees {_gb(proj)} VRAM for the model; images are processed slower")
    manual = [k for k in PLACEMENT + ("override-tensor",) if k in merged and not _is(merged, k, FALSE)]
    ngl = unquote(merged.get("n-gpu-layers", "auto")).lower()
    every = ngl in ("auto", "all", "-1") or (ngl.isdigit() and int(ngl) > (c["layers"] or 98))
    if c.get("cache"):
        want("moe-cache-fit", "true", "caches the busiest experts in VRAM and sizes the cache by itself")
        if "moe-cache-mib" in own and not _is(merged, "moe-cache-mib", FALSE):
            rows.append(("moe-cache-mib", now("moe-cache-mib"), "", "sized automatically, also after a context change"))
        if not every:
            want("n-gpu-layers", "auto", "everything but the experts fits in VRAM")
    elif on_gpu and not c["spill"]:
        if not every:
            want("n-gpu-layers", "auto", "all layers fit in VRAM")
        for key in manual:
            if key in own and key in PLACEMENT:
                rows.append((key, now(key), "", "not needed, everything fits in VRAM"))
    elif on_gpu and not manual:
        if unquote(merged.get("fit", "")).lower() in FALSE:
            want("fit", "on", "llama.cpp places the layers by the VRAM free at start")
        if ngl != "auto":
            want("n-gpu-layers", "auto", "more layers than fit; a fixed number switches 'fit' off")
    elif on_gpu:
        notes.append(f"Manual placement ({', '.join(manual)}) is left as it is.")
    draft = c["draft"]
    if draft:
        why = {"spec-type": f"a {drafters.LABEL[draft['type']]} draft model for this model is on this PC and both fit in VRAM: "
                            "usually faster generation, same quality",
               "spec-draft-model": "the draft model",
               "spec-draft-n-ubatch": "saves VRAM",
               "spec-draft-n-max": "draft length from llama.cpp's examples; Test speed tries others"}
        for key, val in drafters.settings(draft).items():
            if (val or key in own) and not (key == "spec-draft-model" and drafters.named(merged)):
                want(key, val, why.get(key, "belongs to another drafter"))
    elif mtp and "spec-type" not in merged:
        for key, val in MTP.items():
            if key not in merged:
                want(key, val, "this model has its own draft layers (MTP): faster generation, same quality"
                     if key == "spec-type" else "draft length; 1-3 is worth trying" if key == "spec-draft-n-max"
                     else "saves VRAM")
    if proj and unquote(merged.get("cache-reuse", "0")) not in ("", "0"):
        notes.append("'cache-reuse' has no effect while a vision projector is loaded (llama-server switches it off).")
    avail, mapped = hw["ram"][1], unquote(merged.get("load-mode", "")).lower() in ("", "auto", "mmap")
    # llama.cpp picks this itself, but only with 4 GiB to spare; just below that its fallback was far slower
    cuda = on_gpu and all(g["id"].startswith("CUDA") for g in hw["gpus"])
    pinned = c.get("cache") and cuda and c["host"] - table + RAM_SPARE_MIB <= avail
    if pinned and unquote(merged.get("load-mode", "")).lower() not in ("none", "mlock", "dio"):
        want("load-mode", "none", "experts in pinned RAM reach the GPU much faster; loading takes longer")
        mapped = False
    lazy = table > LAZY_MIB and unquote(merged.get("lazy-mode", "")).lower() not in FALSE
    host = c["host"] - (table if lazy else 0)
    if avail and host > avail - RAM_SPARE_MIB:
        notes.append(f"Needs about {_gb(host)} of RAM and {_gb(avail)} is free now: parts may be read from the "
                     f"drive ({hw['drive']}) while it runs, which is slow.")
        if not mapped:
            want("load-mode", "mmap", "the model does not fit in free RAM")
    if lazy:
        notes.append(f"The extra table ('shard', {_gb(table)}) is read on demand from its drive ({hw['table_drive']}), "
                     "so it is not counted as RAM.")
    if c["spill"] > c["need"] * 0.1:
        notes.append("A smaller quant of this model would be " + ("faster." if moe else "much faster."))
    if hw["drive"] in ("HDD", "network drive"):
        notes.append(f"The model is on a {hw['drive']}: loading is slow, an SSD helps. Speed after loading is the same.")
    return rows, notes


def _dflash(path, info, can, merged, set_draft, notes):
    """The DFlash drafts to suggest or to test; why one cannot be used goes to notes."""
    if unquote(merged.get("spec-type", "")).lower() == "none" or _no_text(merged):
        return []
    if set_draft and not drafters.belongs(set_draft, info):
        notes.append(f"The draft model {os.path.basename(set_draft['file'])} was made for another model: its size does not "
                     "match, so it cannot work with this one.")
        return []
    found = [] if drafters.named(merged) and not set_draft else drafters.find(path, info)
    if set_draft:
        found = [set_draft] + [d for d in found if not os.path.samefile(d["file"], set_draft["file"])]
    good = [d for d in found if d["type"] in can["spec"]]
    if found and not good:
        notes.append(f"A {drafters.LABEL[found[0]['type']]} draft model ({os.path.basename(found[0]['file'])}) is on this "
                     "PC, but this llama-server build does not support that type.")
    return good


def analyse(exe, merged, own, base):
    """{'hw': ..., 'info': ..., 'mtp': has usable MTP layers, 'drafts': usable DFlash drafts,
    'plans': {use: (choice, rows, notes, keys to leave unticked)}}; TuneError with the reason when impossible.
    'images' is only planned for a model with a vision projector.
    Slow (a few seconds, starts helper processes): call it from a worker thread."""
    if not os.path.isfile(exe):
        raise TuneError(f"llama-server not found:\n{exe}")
    if not os.path.isfile(fit_tool(exe)):
        raise TuneError(f"{os.path.basename(fit_tool(exe))} is missing next to\n{exe}\n\n"
                        "Auto-configure needs it to measure memory use. Newer llama.cpp builds include it.")
    path = join_base(merged.get("model", ""), base)
    if not path:
        raise TuneError("This section has no local 'model' file.")
    if not os.path.isfile(path):
        raise TuneError(f"Model file not found:\n{path}")
    gone = [] if merged.get("shard", "").strip() else missing_shards(path)
    if gone:
        raise TuneError("The model is incomplete, llama-server cannot load it either. Missing next to the first "
                        "part:\n" + "\n".join(gone))
    try:
        info = model_info(path)
    except OSError as e:
        raise TuneError(f"Cannot read the model file: {e}") from e
    except ValueError:  # a newer header than we know: go on without it, llama.cpp decides whether the file is good
        info = dict(NO_INFO)
    proj_file = join_base(merged.get("mmproj", ""), base)
    proj = _mib(proj_file) if proj_file else 0
    draft = join_base(merged.get("spec-draft-model", "") or merged.get("model-draft", ""), base)
    extra = _mib(draft) if draft else 0
    set_draft = drafters.configured(merged, base)
    if set_draft:
        extra = 0  # counted below, with its context
    shards = [join_base(s.strip(), base) for s in unquote(merged.get("shard", "")).split(",") if s.strip()]
    for s in shards:
        if not os.path.isfile(s):
            raise TuneError(f"Extra model file ('shard') not found:\n{s}")
    try:
        gpus, can = hardware.gpus(exe), features(exe)
    except (OSError, subprocess.SubprocessError, RuntimeError) as e:
        raise TuneError(f"Cannot list the GPUs: {e}") from e
    if unquote(merged.get("device", "")):
        names = [d.strip() for d in unquote(merged["device"]).split(",")]
        gpus = [g for g in gpus if g["id"] in names]
    hw = {"gpus": gpus, "ram": hardware.ram(), "cpu": hardware.cpu(), "drive": hardware.drive(path),
          "table_drive": hardware.drive(shards[0]) if shards else ""}
    margins = [int(x) for x in re.findall(r"\d+", unquote(merged.get("fit-target", "")))] or [1024]
    if gpus:
        budgets = {g["id"]: max(0, g["free"] - (margins[i] if i < len(margins) else margins[-1]))
                   for i, g in enumerate(gpus)}
        hw["budget"] = sum(budgets.values()) - extra
        if any(g["shared"] for g in gpus) and hw["ram"][1]:  # its memory is RAM that Windows needs too
            hw["budget"] = min(hw["budget"], max(0, hw["ram"][1] - RAM_SPARE_MIB) - extra)
    else:
        budgets = {}
        hw["budget"] = max(0, hw["ram"][1] - RAM_SPARE_MIB) - extra
    mtp = can["mtp"] and info["mtp"]
    unset, spec_notes = "spec-type" not in merged, []
    spare = hw["budget"]  # without room for MTP
    if mtp and not set_draft and (unset or drafters.kind(merged) == "mtp"):
        hw["budget"] -= MTP_WORK_MIB
    dflash = _dflash(path, info, can, merged, set_draft, spec_notes) if gpus else []
    small = dict(merged, **{"spec-draft-n-ubatch": str(drafters.UBATCH)})  # as a suggested draft runs
    probe = Prober(exe, merged, base, budgets)
    train, own_ctx = info["train_ctx"], unquote(own.get("ctx-size", ""))
    own_ctx = int(own_ctx) if own_ctx.isdigit() else 0
    lo_hi = {min(8192, train or 8192), min(131072, train or 131072)}

    def works(kv):  # some architectures refuse a quantized KV cache
        try:
            return all([probe(c, kv, 512) for c in lo_hi])
        except TuneError:
            if kv == KV[0]:
                raise
            return False
    try:
        probe(max(lo_hi), "f16", 512)  # alone first: a model that cannot load fails once, not eight times
        with ThreadPoolExecutor(max_workers=4) as pool:
            kvs = [kv for kv, ok in zip(KV, pool.map(works, KV)) if ok]

            counted = set_draft if drafters.kind(merged) != "none" else None

            def plan(use, d, cfg, budget):
                def both(ctx, kv, ubatch, experts_in_ram=False):
                    gpu, host = probe(ctx, kv, ubatch, experts_in_ram)
                    more = drafters.need_mib(d, ctx, cfg, ubatch) if d else 0
                    return (gpu + more, host) if gpus else (gpu, host + more)
                room = dict(hw, budget=budget)
                c = _choose(use, both, room, train, proj, kvs, own_ctx)
                if c["spill"] and info["moe"] and can["moe_cache"] and "q8_0" in kvs \
                        and not any(g["shared"] for g in gpus):  # nothing to gain when VRAM is RAM
                    c = _choose_cached(use, both, room, train, proj, own_ctx) or c
                return dict(c, layers=info["layers"], budget=budget, draft=None)

            def pick(use):
                c = plan(use, counted, merged, hw["budget"])
                # worth it only if nothing has to leave the GPU and enough context is left; chat gives up some for speed
                least = LIMITS[use]["partial"] if use == "chat" else LIMITS[use]["enough"] or c["ctx"]
                for d in (dflash[:1] if set_draft else dflash) if unset else []:  # the largest one that fits
                    new = plan(use, d, small, spare)
                    if not new["spill"] and not new.get("cache") and new["ctx"] >= min(c["ctx"], least):
                        c = dict(new, draft=d)
                        break
                d, cfg = (c["draft"], small) if c["draft"] else (counted, merged)
                bare = c["need"] - (drafters.need_mib(d, c["ctx"], cfg, c["ubatch"]) if d else 0)
                # drafts to measure: those that fit, else the smallest; the MoE cache makes room for any of them
                fit = [x for x in dflash if c.get("cache")
                       or bare + drafters.need_mib(x, c["ctx"], small, c["ubatch"]) <= spare]
                room = c if fit else None
                if dflash and not fit:  # maybe with less context or a smaller KV type
                    new = plan(use, dflash[-1], small, spare + TEST_SPARE_MIB)
                    room = new if not new["spill"] and not new.get("cache") and new["ctx"] >= min(c["ctx"], least) else None
                return dict(c, tests=fit or dflash[-1:], tests_room=room and (room["ctx"], room["kv"]))
            uses = [u for u, *_ in USES if u != "images" or proj]
            done = dict(zip(uses, pool.map(pick, uses)))
    except (OSError, subprocess.SubprocessError) as e:
        raise TuneError(f"llama-fit-params failed: {e}") from e
    plans, (extra_rows, off, extra_notes) = {}, sampling_rows(info["sampling"], merged, own)
    for use, c in done.items():
        rows, notes = _rows(c, merged, own, dict(hw, budget=c["budget"]), proj, info["moe"], sum(map(_mib, shards)),
                            mtp and not set_draft)
        notes += spec_notes
        if c["draft"]:
            size = drafters.need_mib(c["draft"], c["ctx"], small, c["ubatch"])
            notes.append(f"The draft model is counted with about {_gb(size)} of VRAM. This is an estimate, "
                         "llama-fit-params cannot measure it.")
        elif dflash and unset:
            notes.append(f"No {drafters.LABEL[dflash[-1]['type']]} draft model is suggested: model, draft and enough context do not "
                         f"fit in VRAM together. Found on this PC: {', '.join(os.path.basename(d['file']) for d in dflash)}. "
                         "'Test speed' measures whether one helps anyway.")
        if extra:
            notes.append(f"The draft model is counted by its file size only ({_gb(extra)}).")
        if sum(g["hidden"] for g in gpus) > 300:
            notes.insert(0, f"Other programs hold about {_gb(sum(g['hidden'] for g in gpus))} of VRAM that llama.cpp "
                            "counts as free. Close them before starting the model, or it may become very slow.")
        if len(gpus) > 1:
            notes.append("Several GPUs: planned with llama.cpp's default split between them.")
        if any(g["shared"] for g in gpus):
            notes.append("Integrated graphics use system RAM, so programs that need RAM leave less for the model.")
        plans[use] = (c, rows + extra_rows, notes + extra_notes, off)
    return {"hw": hw, "info": info, "plans": plans, "mtp": mtp, "drafts": dflash}
