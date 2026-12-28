"""Flag tables, defaults and the test catalogue. Plain data: the views build their forms from these tables."""
import re
from collections import namedtuple


NO_WINDOW = 0x08000000

SETTINGS_FILE = "config/settings.ini"

CACHE_TYPES = ["f16", "q8_0", "q4_0"]

# choices: None = free text, list = suggestions in a combobox
Param = namedtuple("Param", "key flag default label choices inherit help")
PARAMS = [
    Param("n-prompt", "-p", "512", "Prompt tokens", None, False,
          "Length of the prompt that is processed. Measures prompt processing (pp) speed. 0 = skip this measurement."),
    Param("n-gen", "-n", "128", "Generated tokens", None, False,
          "Number of tokens to generate. Measures generation (tg) speed. 0 = skip this measurement."),
    Param("n-depth", "-d", "", "Context depth", None, False,
          "Tokens already in the context before measuring. Speed drops as the context fills up. Blank = empty context."),
    Param("repeats", "-r", "3", "Repeats", None, False,
          "How often each measurement is repeated. The result is the average; more repeats = steadier numbers, longer run."),
    Param("n-gpu-layers", "-ngl", "99", "GPU layers", None, True, "Layers kept in video memory. 99 = all."),
    Param("n-cpu-moe", "-ncmoe", "", "CPU MoE layers", None, True,
          "Mixture-of-experts models only: number of layers whose experts stay in system memory."),
    Param("threads", "-t", "8", "CPU threads", None, True, "Only matters when part of the model runs on the CPU."),
    Param("fa", "-fa", "on", "Flash attention", ["on", "off", "auto"], True, "on, off or auto."),
    Param("batch-size", "-b", "512", "Batch", None, True, "Logical batch size: tokens submitted per step."),
    Param("ubatch-size", "-ub", "128", "Micro-batch", None, True,
          "Physical batch size: tokens computed at once. Larger = faster prompts, more video memory."),
    Param("cache-type-k", "-ctk", "q8_0", "K cache type", CACHE_TYPES, True, "Precision of the K half of the KV cache."),
    Param("cache-type-v", "-ctv", "q8_0", "V cache type", CACHE_TYPES, True, "Precision of the V half of the KV cache."),
]
PARAM = {p.key: p for p in PARAMS}
FLAGS = [(p.key, p.flag) for p in PARAMS]
INHERIT = {p.key for p in PARAMS if p.inherit}

# lists: (settings key in [sweeps], label, default, suggested values)
Test = namedtuple("Test", "key title desc lists")
TESTS = [
    Test("baseline", "Baseline", "One run with the parameters below. The other tests are compared with it.", ()),
    Test("batch", "Batch size", "Every batch and micro-batch combination.", (
        ("batch", "Batch", "512,1024,2048", ["256", "512", "1024", "2048", "4096"]),
        ("ubatch", "Micro-batch", "128,256,512", ["64", "128", "256", "512", "1024", "2048"]))),
    Test("kv", "KV cache type", "Smaller types save video memory. Pairs are K:V.", (
        ("kv", "K:V", "q8_0:q8_0,q8_0:q4_0,q4_0:q8_0,q4_0:q4_0",
         ["f16:f16", "q8_0:q8_0", "q8_0:q4_0", "q4_0:q8_0", "q4_0:q4_0"]),)),
    Test("threads", "CPU threads", "For models that run partly on the CPU.", (
        ("threads", "Threads", "4,6,8,12,16", ["4", "6", "8", "12", "16"]),)),
    Test("moe", "CPU MoE layers", "How many expert layers to keep in system memory.", (
        ("moe", "Layers", "20,28,30", ["10", "20", "30", "40"]),)),
    Test("depth", "Context depth", "How speed drops as the context fills up.", (
        ("depth", "Tokens", "0,4096,16384", ["0", "2048", "4096", "8192", "16384", "32768"]),)),
    Test("custom", "Custom sweep", "Try several values of any one parameter.", (
        ("custom-values", "Values", "", []),)),
]
TEST = {t.key: t for t in TESTS}
CUSTOM_KEYS = [p.key for p in PARAMS if p.key != "repeats"]

NUM_LIST = re.compile(r"^\d+(,\d+)*$")
TYPE_LIST = re.compile(r"^[A-Za-z0-9_]+(,[A-Za-z0-9_]+)*$")
FA_OK = {"on", "off", "0", "1", "auto"}
