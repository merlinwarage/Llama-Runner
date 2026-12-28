"""Speed test for Auto-configure: start the real llama-server with a few setting variants, time them, keep the best.

llama-server and not llama-bench, because the MoE cache, MTP and the user's other server options must be part of the
measurement. One server at a time; stop() may be called from any thread and always takes the server down with it.
No tkinter imports here.
"""
import collections
import json
import os
import socket
import subprocess
import threading
import time
import urllib.request

from server.args import build_args, unquote
from server.constants import NO_WINDOW
from server.services import drafters, hardware
from server.winqos import disable_throttling

LOAD_LIMIT = 240      # s until a variant must have loaded
ANSWER_LIMIT = 45     # s for one answer; slower than this is out of the race anyway
PREDICT = 128
MEASURE = 12          # s of measuring per variant: fast models answer several times, which evens out the noise
MAX_ROUNDS = 6
WIN = 1.05            # a change must be 5% faster to be kept; smaller differences are noise
MIN_FREE_MIB = 200    # with less VRAM left the driver may start to swap to RAM as soon as another program needs some
# one typical answer; the score is the time for it, so prompt and generation speed count by what they cost
TURN_PROMPT, TURN_ANSWER = 2000, 400
# never used in a test: network and auth options, files the user's real server writes
SKIP = {"host", "port", "api-key", "api-key-file", "ssl-key-file", "ssl-cert-file", "api-prefix", "log-file",
        "log-disable", "slot-save-path", "cache-disk", "log-prompts-dir", "service-sock", "reuse-port", "connect",
        "connect-code", "tools", "agent", "mcp-servers-json", "models-max", "sleep-idle-seconds"}
_NOTES = "".join(f"Note {i}: module {i} reads table {i * 3}, checks {i % 7} rules and writes report {i * 11}.\n"
                 for i in range(45))
PROMPTS = (_NOTES + "\nWrite a Python class for an LRU cache with get, put and delete, with docstrings and an example.\n",
           _NOTES + "\nExplain how a hash table handles collisions, then compare chaining with open addressing.\n")
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Stopped(Exception):
    pass


def seconds(res):
    """Time of one typical answer, None when the variant did not work."""
    return TURN_PROMPT / res["pp"] + TURN_ANSWER / res["tg"] if res and not res.get("error") else None


def ladders(cfg, hw, drafts, cached, spill, base=""):
    """[(setting, [[values to try while they keep winning], ...])]; a later list is tried only if the first one
    brought nothing. Only settings whose best value cannot be calculated. drafts: the DFlash draft models."""
    res = []
    if cached:
        cur = unquote(cfg.get("moe-cache-cpu-share", "")) or "0"
        res.append(("moe-cache-cpu-share", [["0.5", "0.8"]] if float(cur or 0) == 0 else [["0"], ["0.9"]]))
    drafter = drafters.kind(cfg)
    if drafter == "mtp":
        cur = unquote(cfg.get("spec-draft-n-max", "")) or "3"
        cur = int(cur) if cur.isdigit() else 3
        down = [str(n) for n in range(cur - 1, 0, -1)][:2]
        res.append(("spec-draft-n-max", [[str(cur + 1), str(cur + 2)]] + ([down] if down else [])))
    draft = drafters.in_use(cfg, base, drafts)
    if drafter == "dflash" and draft:
        res.append(("spec-draft-n-max", [v for v in drafters.lengths(cfg, draft["block"]) if v]))
    ub = unquote(cfg.get("ubatch-size", ""))
    ub = int(ub) if ub.isdigit() else 512
    if hw["gpus"] and ub < 4096:
        res.append(("ubatch-size", [[str(ub * 2), str(ub * 4)] if cached else [str(ub * 2)]]))
    cores = hw["cpu"]["perf"]
    if cores >= 4 and not cached and (spill or not hw["gpus"]):
        res.append(("threads", [[str(cores * 2 // 3)], [str(cores - 1)]]))
    return res


class SpeedTest:
    """run() measures and returns the winner; everything it learns goes to report(kind, data) from its own thread:
    ('start', label), ('result', {...})."""
    def __init__(self, exe, base, extra_args, report, vram=0):
        """vram: total MiB when there is exactly one GPU with its own memory, to watch what is left of it"""
        self.vram = vram
        self.exe, self.base, self.extra, self.report = exe, base, extra_args, report
        self.proc, self.stopped, self.lock = None, False, threading.Lock()

    def stop(self):
        with self.lock:
            self.stopped = True
            if self.proc and self.proc.poll() is None:
                self.proc.kill()

    def _command(self, cfg, port):
        args = build_args({k: v for k, v in cfg.items() if k not in SKIP}, self.base, self.extra)
        out, skip = [], False
        for i, a in enumerate(args):  # the same options may also come from 'extra arguments'
            if a.startswith("-") and not a[1:2].isdigit():
                skip = a.split("=")[0].lstrip("-") in SKIP
            if not skip:
                out.append(a)
        return [self.exe] + out + ["--host", "127.0.0.1", "--port", str(port)]

    def _get(self, url, data=None, timeout=2.0):
        req = urllib.request.Request(url, data and json.dumps(data).encode(), {"Content-Type": "application/json"})
        with _LOCAL.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace") or "{}")

    def measure(self, cfg):
        """{pp, tg, load, free} or {error}; Stopped when the user cancelled."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        tail = collections.deque(maxlen=40)
        with self.lock:
            if self.stopped:
                raise Stopped
            try:
                proc = self.proc = subprocess.Popen(self._command(cfg, port), cwd=os.path.dirname(self.exe) or None,
                                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                                    stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            except OSError as e:
                return {"error": f"cannot start: {e}"}
        disable_throttling(proc.pid)
        reader = threading.Thread(target=lambda: tail.extend(iter(proc.stdout.readline, b"")), daemon=True)
        reader.start()
        url, t0 = f"http://127.0.0.1:{port}", time.time()
        try:
            while True:
                if proc.poll() is not None:
                    reader.join(2)
                    errs = [ln.decode("utf-8", "replace").strip() for ln in tail if b" E " in ln or b"error" in ln]
                    return self._end({"error": "does not start" + (f": {errs[0][:160]}" if errs else "")})
                if time.time() - t0 > LOAD_LIMIT:
                    return self._end({"error": f"not loaded after {LOAD_LIMIT} s"})
                try:
                    self._get(url + "/health")
                    break
                except (OSError, ValueError):
                    time.sleep(0.25)
            load, pp, tg = time.time() - t0, [], []
            t1 = time.time()
            for i in range(MAX_ROUNDS * len(PROMPTS)):
                if i >= len(PROMPTS) and i % len(PROMPTS) == 0 and time.time() - t1 > MEASURE:
                    break
                text = PROMPTS[i % len(PROMPTS)]
                try:
                    t = self._get(url + "/completion", {"prompt": text, "n_predict": PREDICT, "ignore_eos": True,
                                                        "cache_prompt": False, "seed": 1 + i}, ANSWER_LIMIT)["timings"]
                    pp.append(float(t["prompt_per_second"]))
                    tg.append(float(t["predicted_per_second"]))
                except TimeoutError:
                    return self._end({"error": f"too slow: no answer in {ANSWER_LIMIT} s"})
                except (OSError, ValueError, KeyError, TypeError) as e:
                    slow = isinstance(getattr(e, "reason", None), TimeoutError)
                    return self._end({"error": f"too slow: no answer in {ANSWER_LIMIT} s" if slow
                                      else f"no usable answer ({type(e).__name__})"})
            used = hardware.used_vram() if self.vram else None
            free = None if used is None else max(0, self.vram - used)
            if min(pp + tg) <= 0:
                return self._end({"error": "no usable answer"})
            mean = lambda v: len(v) / sum(1 / x for x in v)
            return self._end({"pp": mean(pp), "tg": mean(tg), "load": load, "free": free})
        finally:
            proc.kill()
            proc.wait()
            time.sleep(0.5)  # the driver needs a moment to hand the VRAM back

    def _end(self, res):
        if self.stopped:
            raise Stopped
        return res

    def _try(self, label, cfg):
        self.report("start", label)
        res = dict(self.measure(cfg), label=label)
        res["seconds"] = seconds(res)
        self.report("result", res)
        return res

    @staticmethod
    def _better(new, res):
        tight = new.get("free") is not None and new["free"] < MIN_FREE_MIB
        return bool(new["seconds"]) and not tight and new["seconds"] * WIN <= res["seconds"]

    def run_changes(self, current, groups):
        """Try each group on top of what was kept so far: [(kept, result before, result with it)] in the same order.
        groups: [(label, function(settings) -> settings, must be faster)]; without the last one a group is also kept
        when it is not slower."""
        best, res, out = current, self._try("Your settings", current), []
        for label, change, must_win in groups:
            cfg = change(best)
            new = self._try(label, cfg)
            tight = new.get("free") is not None and new["free"] < MIN_FREE_MIB
            kept = bool(new["seconds"]) and not tight and (
                not res["seconds"] or (new["seconds"] * WIN <= res["seconds"] if must_win
                                       else new["seconds"] <= res["seconds"] * WIN))
            out.append((kept, res, new))
            if kept:
                best, res = cfg, new
        return out

    def run(self, current, suggested, steps, variants=lambda cfg: []):
        """(settings, result) of the fastest variant; settings is None when nothing worked.
        variants(cfg) -> [(label, settings)] to try against the settings that won the first round (other drafters);
        steps(cfg) -> ladders for the settings that won those."""
        best, res = current, self._try("Your settings", current)

        def attempt(label, cfg, good):
            """Keep cfg if it is good. A draft model that works but loses gets a second chance with a short draft."""
            nonlocal best, res
            new = self._try(label, cfg)
            short = drafters.shorter(cfg) if new["seconds"] and not good(new, res) else None
            if short:
                cfg, new = short, self._try(f"{label}, draft length {drafters.SHORT}", short)
            if good(new, res):
                best, res = cfg, new
        if suggested != current:  # on a tie the suggestion wins: it was chosen for quality and free VRAM too
            attempt("Suggested", suggested, lambda new, old: new["seconds"] and (
                not old["seconds"] or new["seconds"] <= old["seconds"] * WIN))
        if not res["seconds"]:
            return None, None
        seen = [current, suggested]
        for label, cfg in variants(best):
            if cfg not in seen:
                seen.append(cfg)
                attempt(label, cfg, self._better)
        for key, lists in steps(best):
            for values in lists:
                won = False
                for v in values:
                    cfg = dict(best)
                    cfg[key] = v
                    if key == "ubatch-size":
                        b = unquote(cfg.get("batch-size", ""))
                        if not b.isdigit() or int(b) < int(v):
                            cfg["batch-size"] = str(max(2048, int(v)))
                    new = self._try(f"{key} = {v}", cfg)
                    if not self._better(new, res):
                        break
                    best, res, won = cfg, new, True
                if won:
                    break
        return best, res
