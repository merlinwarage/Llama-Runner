"""MCP enablement and --mcp-servers-config resolution (split from server_panel.py)"""
import json
import os
import re

from server.args import unquote
from server.constants import FALSE, TRUE

RUNTIME_DIR = "config/runtime"  # generated MCP configs (user servers + agent bridge); safe to delete


class McpMixin:
    """MCP enablement and --mcp-servers-config resolution."""
    def mcp_enabled(self, merged):
        # per-model 'mcp = on/off' (or inherited from [*]) wins over the global Settings checkbox
        v = unquote(merged.get("mcp", "")).lower()
        if v and v in TRUE:
            return True
        if v and v in FALSE:
            return False
        return self.s.get("use_mcp") == "1"

    def _user_mcp_path(self, exe):
        """(path, error); the path is tried against the app folder, then the llama-server folder."""
        raw = unquote(self.s.get("mcp_config", ""))
        if not raw:
            return None, "MCP is enabled but no config path is set (Settings tab)."
        cands = [raw] if os.path.isabs(raw) else [os.path.normpath(os.path.join(self.app_dir, raw)),
                                                  os.path.normpath(os.path.join(os.path.dirname(exe), raw))]
        for c in cands:
            if os.path.isfile(c):
                return c, None
        return cands[0], "MCP config not found: " + " | ".join(cands)

    def mcp_args(self, exe, merged, key=None):
        """(args, error). The workflow's main node also gets the 'agents' bridge merged into its MCP config."""
        user = None
        if self.mcp_enabled(merged):
            user, err = self._user_mcp_path(exe)
            if err:
                return ["--mcp-servers-config", user or ""], err
        try:
            bridge = self.agent_bridge_entry(key) if key else None
        except OSError as e:
            return [], f"Agent hub could not start on the [*] host: {e}"
        if not bridge:
            return (["--mcp-servers-config", user] if user else []), None
        servers = {}
        if user:
            try:
                with open(user, encoding="utf-8-sig") as f:
                    servers = dict(json.load(f).get("mcpServers") or {})
            except Exception as e:
                return [], f"Cannot read MCP config {user}: {e}"
        servers["agents"] = bridge
        out_dir = os.path.normpath(os.path.join(self.app_dir, RUNTIME_DIR))
        path = os.path.join(out_dir, "mcp-" + re.sub(r"[^\w.-]+", "_", key) + ".json")
        try:
            os.makedirs(out_dir, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"mcpServers": servers}, f, indent=2)
        except OSError as e:
            return [], f"Cannot write {path}: {e}"
        return ["--mcp-servers-config", path], None
