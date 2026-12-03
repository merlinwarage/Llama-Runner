"""Workflow graphs (agent nodes + connections a -> b with a mode), persisted as config/workflows.json."""
import copy
import json
import os
import re
import shutil
import threading

WORKFLOWS_FILE = "config/workflows.json"
EXAMPLES_FILE = "workflows.example.json"  # next to workflows.json; shipped with releases


def slug(text):
    return re.sub(r"[^a-z0-9_]+", "_", (text or "").lower()).strip("_")


def runner_key(node):
    """Nodes on the same model share one llama-server unless the node asks for a dedicated instance."""
    return f"{node['model']}#{node['id']}" if node.get("dedicated") else node["model"]


MODES = ("tool", "pipe", "review")  # how a connection a -> b is used, see link_opts()
DEFAULT_APPROVE, DEFAULT_ROUNDS, MAX_ROUNDS = "APPROVED", 3, 10


def _empty():
    return {"main": None, "nodes": {}, "edges": [], "links": {}}


def link_key(a, b):
    return f"{a}>{b}"


def link_opts(wf, a, b):
    """Options of connection a -> b:
    mode 'tool'   - a gets an ask_<b> tool and decides itself when to call it (default)
         'pipe'   - a's final result is always passed to b; b's output replaces it
         'review' - b always checks a's result; unless b answers with the approve word, a revises (max rounds)
    """
    links = wf.get("links")
    o = links.get(link_key(a, b)) if isinstance(links, dict) else None
    o = dict(o) if isinstance(o, dict) else {}
    mode = o.get("mode") if o.get("mode") in MODES else "tool"
    try:
        rounds = max(1, min(MAX_ROUNDS, int(o.get("rounds", DEFAULT_ROUNDS))))
    except (TypeError, ValueError):
        rounds = DEFAULT_ROUNDS
    return {"mode": mode, "approve": str(o.get("approve") or DEFAULT_APPROVE).strip() or DEFAULT_APPROVE, "rounds": rounds}


class WorkflowStore:
    """All graph edits happen on the Tk thread; the hub thread reads deep-copied snapshots."""

    def __init__(self, app_dir):
        self.path = os.path.join(app_dir, WORKFLOWS_FILE)
        self.lock = threading.Lock()
        self.data = {"active": "default", "workflows": {"default": _empty()}}
        self.error = None
        self.load()

    # ---- persistence ----
    def load(self):
        """workflows.json, or on first run the bundled examples (their models are fixed up by the graph view)."""
        self.unfixed = set()  # workflow names whose node models still have to be matched to models.ini
        path = self.path if os.path.isfile(self.path) else self.example_path
        try:
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    d = json.load(f)
                wfs = {k: self._clean(v) for k, v in (d.get("workflows") or {}).items() if isinstance(v, dict)}
                if wfs:
                    act = d.get("active") if d.get("active") in wfs else next(iter(wfs))
                    self.data = {"active": act, "workflows": wfs}
                    if path == self.example_path:
                        self.unfixed = set(wfs)
        except Exception as e:  # keep defaults, show the error in the graph view
            self.error = f"{path}: {e}"
            if path == self.path:  # the next save replaces the file: keep the broken one for manual recovery
                try:
                    shutil.copy2(path, path + ".bad")
                    self.error += f" (copy kept as {os.path.basename(path)}.bad)"
                except OSError:
                    pass

    @property
    def example_path(self):
        return os.path.join(os.path.dirname(self.path), EXAMPLES_FILE)

    def examples(self):
        """{name: workflow} from the bundled example file ({} if missing or broken)."""
        try:
            with open(self.example_path, encoding="utf-8") as f:
                d = json.load(f)
            return {k: self._clean(v) for k, v in (d.get("workflows") or {}).items() if isinstance(v, dict)}
        except (OSError, ValueError):
            return {}

    def import_workflow(self, name, wf):
        """Add a copy of `wf` under a free name, make it active; returns the name used."""
        base, i = name, 2
        while name in self.data["workflows"]:
            name, i = f"{base} ({i})", i + 1
        with self.lock:
            self.data["workflows"][name] = copy.deepcopy(wf)
            self.data["active"] = name
        self.unfixed.add(name)
        return name

    def fix_models(self, available, fallback):
        """Point nodes whose model is not in models.ini at `fallback`; returns how many were changed."""
        n = 0
        with self.lock:
            for name in list(self.unfixed):
                for node in (self.data["workflows"].get(name) or {}).get("nodes", {}).values():
                    if node["model"] not in available:
                        node["model"] = fallback
                        n += 1
            self.unfixed.clear()
        return n

    @staticmethod
    def _clean(wf):
        out = _empty()
        def coord(v):
            try:
                return int(float(v))
            except (TypeError, ValueError, OverflowError):
                return 60
        nodes = wf.get("nodes")
        for nid, n in (nodes.items() if isinstance(nodes, dict) else ()):
            if isinstance(n, dict) and n.get("model"):
                out["nodes"][nid] = {"id": nid, "name": str(n.get("name") or nid), "model": str(n["model"]),
                                     "description": str(n.get("description") or ""),
                                     "system_prompt": str(n.get("system_prompt") or ""),
                                     "dedicated": bool(n.get("dedicated")),
                                     "x": coord(n.get("x", 60)), "y": coord(n.get("y", 60))}
        edges = wf.get("edges")
        out["edges"] = [[e[0], e[1]] for e in (edges if isinstance(edges, list) else [])
                        if isinstance(e, (list, tuple)) and len(e) == 2 and e[0] in out["nodes"] and e[1] in out["nodes"]
                        and e[0] != e[1]]
        if not isinstance(wf.get("links"), dict):
            wf = dict(wf, links={})
        for a, b in out["edges"]:
            o = link_opts(wf, a, b)
            if o["mode"] != "tool":
                out["links"][link_key(a, b)] = o
        main = wf.get("main")
        out["main"] = main if isinstance(main, str) and main in out["nodes"] else None
        return out

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with self.lock:
            text = json.dumps(self.data, indent=2, ensure_ascii=False)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, self.path)

    # ---- workflows ----
    def names(self):
        return list(self.data["workflows"])

    @property
    def active(self):
        return self.data["active"]

    def wf(self, name=None):
        return self.data["workflows"][name or self.active]

    def snapshot(self, name=None):
        with self.lock:
            return copy.deepcopy(self.data["workflows"].get(name or self.active) or _empty())

    def set_active(self, name):
        if name in self.data["workflows"]:
            self.data["active"] = name

    def add_workflow(self, name):
        with self.lock:
            self.data["workflows"][name] = _empty()
            self.data["active"] = name

    def rename_workflow(self, old, new):
        with self.lock:
            wfs = self.data["workflows"]
            self.data["workflows"] = {(new if k == old else k): v for k, v in wfs.items()}
            if self.data["active"] == old:
                self.data["active"] = new

    def delete_workflow(self, name):
        with self.lock:
            self.data["workflows"].pop(name, None)
            if not self.data["workflows"]:
                self.data["workflows"]["default"] = _empty()
            if self.data["active"] not in self.data["workflows"]:
                self.data["active"] = next(iter(self.data["workflows"]))

    # ---- nodes / edges (active workflow) ----
    def unique_name(self, base):
        taken = {slug(n["name"]) for n in self.wf()["nodes"].values()}
        name, i = base, 2
        while slug(name) in taken:
            name, i = f"{base}-{i}", i + 1
        return name

    def add_node(self, model, x, y):
        wf = self.wf()
        i = 1
        while f"n{i}" in wf["nodes"]:
            i += 1
        nid = f"n{i}"
        with self.lock:
            wf["nodes"][nid] = {"id": nid, "name": self.unique_name(model), "model": model, "description": "",
                                "system_prompt": "", "dedicated": False, "x": int(x), "y": int(y)}
            if not wf["main"]:
                wf["main"] = nid
        return nid

    def update_node(self, nid, **kw):
        with self.lock:
            self.wf()["nodes"][nid].update(kw)

    def rename_model(self, old, new):
        """models.ini section renamed: re-point every node (all workflows). Returns how many changed."""
        n = 0
        with self.lock:
            for wf in self.data["workflows"].values():
                for node in wf["nodes"].values():
                    if node["model"] == old:
                        node["model"] = new
                        n += 1
        return n

    def delete_node(self, nid):
        wf = self.wf()
        with self.lock:
            wf["nodes"].pop(nid, None)
            wf["edges"] = [e for e in wf["edges"] if nid not in e]
            wf["links"] = {k: v for k, v in wf.get("links", {}).items() if nid not in k.split(">")}
            if wf["main"] == nid:
                wf["main"] = next(iter(wf["nodes"]), None)

    def set_main(self, nid):
        with self.lock:
            self.wf()["main"] = nid

    def add_edge(self, a, b):
        wf = self.wf()
        if a == b or [a, b] in wf["edges"]:
            return False
        with self.lock:
            wf["edges"].append([a, b])
        return True

    def delete_edge(self, a, b):
        with self.lock:
            self.wf()["edges"] = [e for e in self.wf()["edges"] if e != [a, b]]
            self.wf().setdefault("links", {}).pop(link_key(a, b), None)

    def set_link(self, a, b, **kw):
        wf = self.wf()
        k = link_key(a, b)
        with self.lock:
            links = wf.setdefault("links", {})
            links[k] = dict(link_opts(wf, a, b), **kw)
            links[k] = link_opts(wf, a, b)  # normalise values
            if links[k]["mode"] == "tool":
                links.pop(k)  # tool is the default: no entry needed
