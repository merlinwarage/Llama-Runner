"""Ticked tests + parameters -> the llama-bench runs."""
from collections import namedtuple

from bench.constants import FLAGS
from bench.models_ini import effective
from bench.settings_store import norm, split_extra, split_list

# vals = every bench parameter of the run after overrides ({key: comma list}), keys = the parameters the test varies
Run = namedtuple("Run", "test label args vals keys")


def build_args(model_path, vals, extra):
    args = ["-m", model_path]
    for key, flag in FLAGS:
        if vals.get(key):
            args += [flag, vals[key]]
    return args + split_extra(extra)

def build_plan(tests, cfg, model_opts):
    base = effective(cfg, model_opts)
    extra = cfg["bench"].get("extra-args", "")
    sw = cfg["sweeps"]
    plan = []

    def add(test, label, over):
        vals = dict(base, **over)
        plan.append(Run(test, label, build_args(model_opts["model"], vals, extra), vals, tuple(over)))

    for test in tests:
        if test == "baseline":
            add(test, "baseline", {})
        elif test == "batch":
            for b in split_list(sw["batch"]):
                ok = [u for u in split_list(sw["ubatch"]) if int(u) <= int(b)]
                if ok:
                    add(test, f"batch_b{b}", {"batch-size": b, "ubatch-size": ",".join(ok)})
        elif test == "kv":
            for pair in split_list(sw["kv"]):
                k, v = pair.split(":")
                add(test, f"kv_k{k}_v{v}", {"cache-type-k": k, "cache-type-v": v})
        elif test == "custom":
            if norm(sw["custom-values"]):
                add(test, f"custom_{sw['custom-key']}", {sw["custom-key"]: norm(sw["custom-values"])})
        else:
            key = {"threads": "threads", "moe": "n-cpu-moe", "depth": "n-depth"}[test]
            if norm(sw[test]):
                add(test, f"{test}_sweep", {key: norm(sw[test])})
    return plan

def count_measurements(run):
    """How many result rows llama-bench prints for the run (extra args not considered)."""
    n = 1
    for key, v in run.vals.items():
        if key not in ("n-prompt", "n-gen", "repeats"):
            n *= max(1, len(split_list(v)))
    tests = sum(1 for key, default in (("n-prompt", "512"), ("n-gen", "128"))
                for v in split_list(run.vals.get(key) or default) if int(v))
    return n * tests
