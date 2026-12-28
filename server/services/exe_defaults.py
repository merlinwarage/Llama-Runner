"""llama.cpp's built-in defaults, read from the --help of the exe that runs the model (they differ between builds)."""
import re

from server.constants import FALSE, INVERSE_FLAGS, TRUE
from server.services.autotune import help_text

_FLAGS = re.compile(r"-{1,2}[A-Za-z][\w-]*(?:,\s+-{1,2}[A-Za-z][\w-]*)*")  # "-c,    --ctx-size N"
_CLAUSE = re.compile(r"[,;] (-?\d+(?:\.\d+)?) *(?:=|-) *([^,;]+)")         # ", 0 = disabled"
_NOTHING = {"", '""', "unused"}


def _number(v):
    """0.80 -> 0.8, 1.00 -> 1; anything else unchanged."""
    return v.rstrip("0").rstrip(".") if re.fullmatch(r"-?\d+\.\d+", v) else v


def _default(entry):
    """The default an option's help states, as short text; '' when it states none."""
    text = " ".join(entry.split())
    i = text.find("default: ")
    if i < 0:
        return ""
    text = text[i + 9:]
    if text[0] == "'":
        return text[1:].split("'")[0]
    depth, end = 0, len(text)
    for n, ch in enumerate(text):
        depth += (ch == "(") - (ch == ")")
        if depth < 0 or text.startswith(" (env:", n):
            end = n
            break
    text = text[:end].strip()
    value = re.split(r"[,;] ", text)[0]
    # "40, 0 = disabled" explains another value: drop it. "0, 0 = loaded from model" explains the default: keep it
    meaning = next((m[1].strip() for m in _CLAUSE.findall(text) if _number(m[0]) == _number(value)
                    or m[0].strip("-0.") == value.strip("-0.") == ""), "")
    text = _CLAUSE.sub("", text)
    if text == value:
        text = _number(value)
    return "" if text in _NOTHING else f"{text} ({meaning})" if meaning else text


def exe_defaults(exe):
    """{option without dashes: default}. On/off options say 'on' / 'off', also for the 'no-...' spelling."""
    res = {}
    for entry in re.split(r"\n(?=-)", help_text(exe).replace("\r", "")):
        m = _FLAGS.match(entry)
        v = _default(entry) if m else ""
        if not v:
            continue
        word = re.split(r"[,;] ", v)[0].lower()
        switch = "on" if word in TRUE - {"1"} else "off" if word in FALSE - {"0"} else ""
        for flag in re.split(r",\s+", m.group()):
            key = flag.lstrip("-")
            res.setdefault(key, {"on": "off", "off": "on"}[switch] if switch and key in INVERSE_FLAGS else switch or v)
    return res
