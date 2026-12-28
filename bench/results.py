"""llama-bench output -> comparable results: table parsing, grouping, best values."""
import re
from collections import namedtuple
from datetime import datetime

from bench.constants import TEST

# llama-bench table headings -> our parameter keys
COLUMNS = {"threads": "threads", "ngl": "n-gpu-layers", "n_gpu_layers": "n-gpu-layers", "ncmoe": "n-cpu-moe",
           "n_cpu_moe": "n-cpu-moe", "fa": "fa", "flash_attn": "fa", "type_k": "cache-type-k", "type_v": "cache-type-v",
           "n_batch": "batch-size", "n_ubatch": "ubatch-size"}
SHORT = {"threads": "threads", "n-gpu-layers": "GPU layers", "n-cpu-moe": "CPU MoE", "fa": "flash attn", "cache-type-k": "K",
         "cache-type-v": "V", "batch-size": "batch", "ubatch-size": "micro", "n-depth": "depth"}
_FIXED = {"model", "size", "params", "backend", "test", "t/s"}
_FA = {"1": "on", "0": "off", "-1": "auto"}

Value = namedtuple("Value", "ts sd")  # tokens per second, standard deviation (None when not printed)


class TableParser:
    """Feed it stdout line by line; returns (test name, Value, {heading: cell}) for every result row.
    Runs may print different column sets, so the heading is re-read whenever one appears."""
    def __init__(self):
        self.header = None

    def feed(self, line):
        s = line.strip()
        if not s.startswith("|"):
            return None
        cells = [c.strip() for c in s.strip("|").split("|")]
        if "test" in cells and "t/s" in cells:
            self.header = cells
            return None
        if not self.header or len(cells) != len(self.header) or set(s) <= set("|-: "):
            return None
        row = dict(zip(self.header, cells))
        try:
            nums = re.findall(r"\d+(?:\.\d+)?", row["t/s"])
            return row["test"], Value(float(nums[0]), float(nums[1]) if len(nums) > 1 else None), row
        except IndexError:
            return None


class Config:
    """One measured configuration: its settings and one Value per measurement (pp512, tg128, ...)."""
    def __init__(self, run, settings):
        self.run, self.settings, self.values = run, settings, {}


class BenchResult:
    """Everything one press of Run produced for one model."""
    def __init__(self, model, plan):
        self.model, self.plan = model, plan
        self.configs, self.failed = [], {}  # failed: {run index: reason}
        self.state, self.current = "running", 0
        self.started, self.ended = datetime.now(), None
        self.backend = ""

    def seconds(self):
        return int(((self.ended or datetime.now()) - self.started).total_seconds())

    def add(self, i, test, value, row):
        run = self.plan[i]
        # llama-bench leaves out columns that are at its default: take those from the command line
        settings = {k: v for k, v in run.vals.items() if v and "," not in v and k not in ("n-prompt", "n-gen", "repeats")}
        for head, cell in row.items():
            if head not in _FIXED:
                key = COLUMNS.get(head, head)
                settings[key] = _FA.get(cell, cell) if key == "fa" else cell
        m = re.match(r"(.+?) @ d(\d+)$", test)
        if m:
            test, settings["n-depth"] = m.groups()
        elif "n-depth" in run.vals and run.vals["n-depth"]:
            settings["n-depth"] = "0"
        self.backend = row.get("backend") or self.backend
        for c in self.configs:
            if c.run == i and c.settings == settings and test not in c.values:
                break
        else:
            c = Config(i, settings)
            self.configs.append(c)
        c.values[test] = value

    def measures(self):
        """Measurement names, prompt processing first."""
        names = []
        for c in self.configs:
            names += [t for t in c.values if t not in names]
        return sorted(names, key=lambda t: (not t.startswith("pp"), t.startswith("tg"), len(t), t))

    def groups(self):
        """[(test key, [Config], [failed run index])] in plan order."""
        out = []
        for i, run in enumerate(self.plan):
            if not out or out[-1][0] != run.test:
                out.append((run.test, [], []))
            out[-1][1].extend(c for c in self.configs if c.run == i)
            if i in self.failed:
                out[-1][2].append(i)
        return [g for g in out if g[1] or g[2]]

    def label(self, config, group):
        """Only what sets this configuration apart inside its test."""
        run = self.plan[config.run]
        keys = [k for k in run.vals if k in run.keys or "," in run.vals[k]]
        for c in group:
            keys += [k for k in c.settings if k not in keys and c.settings[k] != config.settings.get(k)]
        parts = [f"{SHORT.get(k, k)} {config.settings[k]}" for k in keys if config.settings.get(k)]
        return " \u00B7 ".join(parts) or "base parameters"

    def full_label(self, config):
        """Unambiguous outside its test, too."""
        test = self.plan[config.run].test
        group = next((g for t, g, _f in self.groups() if t == test), [config])
        label = self.label(config, group)
        return label if label == "base parameters" else f"{TEST[test].title}: {label}"

    def best(self, measure):
        found = [c for c in self.configs if measure in c.values]
        # a fuller context is a different workload, not a setting to pick: it only counts when nothing else was measured
        found = [c for c in found if self.plan[c.run].test != "depth"] or found
        return max(found, key=lambda c: c.values[measure].ts) if found else None

    def baseline(self):
        """The configuration the others are compared with, or None when Baseline did not run or measured several."""
        base = [c for c in self.configs if self.plan[c.run].test == "baseline"]
        return base[0] if len(base) == 1 else None

    def same_as_baseline(self, config):
        base = self.baseline()
        return bool(base) and base is not config and base.settings == {
            k: v for k, v in config.settings.items() if k in base.settings or v != "0"}

    def delta(self, config, measure):
        """Difference from the baseline in percent, or None."""
        base = self.baseline()
        if not base or base is config or measure not in base.values or measure not in config.values:
            return None
        return (config.values[measure].ts / base.values[measure].ts - 1) * 100 if base.values[measure].ts else None

    def summary(self):
        lines = [f"  {m:<14} {self.best(m).values[m].ts:>10.2f} t/s   {self.full_label(self.best(m))}" for m in self.measures()]
        return "\n".join(["Best result per measurement:"] + lines) + "\n" if lines else ""


def measure_title(name):
    m = re.match(r"^(pp|tg)(\d+)$", name)
    if not m:
        return name
    return f"{'Prompt processing' if m.group(1) == 'pp' else 'Generation'} \u00B7 {int(m.group(2)):,} tokens"

def fmt_ts(v):
    return f"{v:,.0f}" if v >= 1000 else (f"{v:.1f}" if v >= 100 else f"{v:.2f}")

def fmt_delta(d):
    return "" if d is None else f"{d:+.1f}%".replace("-", "\u2212")

def fmt_time(secs):
    return f"{secs // 3600}:{secs % 3600 // 60:02d}:{secs % 60:02d}" if secs >= 3600 else f"{secs // 60}:{secs % 60:02d}"
