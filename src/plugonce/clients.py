"""One adapter per client: where its file is and how an entry is spelled."""
import tomllib
from dataclasses import dataclass

from . import PlugError, jsonc, paths, tomlout
from .serverlist import Ref

# Keys plugonce owns inside an entry. Every other key in an entry is preserved.
MANAGED = ("type", "command", "args", "env", "url", "httpUrl", "serverUrl", "headers",
           "http_headers", "env_http_headers", "bearer_token_env_var", "env_vars")


class Unsupported(Exception):
    """This client cannot express this server safely."""


@dataclass(frozen=True)
class Client:
    id: str
    label: str
    verified: bool
    section: str = "mcpServers"
    toml: bool = False

    def path(self):
        return paths.guard(getattr(paths, self.id.replace("-", "_"))())

    def detected(self) -> bool:
        path = self.path()
        if path.exists():
            return True
        if self.id == "claude-code":
            return (paths.home() / ".claude").is_dir()
        if self.id == "antigravity":
            return path.parent.is_dir() or (paths.home() / ".gemini" / "antigravity").is_dir()
        if self.id in ("gemini", "vscode"):
            # gemini shares ~/.gemini with Antigravity; VS Code's user mcp.json is a legacy file.
            return False
        return path.parent.is_dir()

    # -- reading and writing --------------------------------------------------
    def parse(self, text: str) -> dict:
        """The whole document."""
        try:
            if self.toml:
                return tomllib.loads(text)
            return jsonc.loads(text)
        except (tomllib.TOMLDecodeError, PlugError) as exc:
            raise PlugError(f"{self.path()} is not valid, leaving it untouched: {exc}") from None

    def entries(self, document: dict) -> dict:
        entries = document.get(self.section, {})
        if not isinstance(entries, dict) or not all(isinstance(v, dict) for v in entries.values()):
            raise PlugError(f"{self.path()}: '{self.section}' is not a table of servers, leaving it untouched")
        return entries

    def edit(self, text: str, updates: dict) -> str:
        """Apply {name: entry or None} and prove that nothing else changed."""
        if self.toml:
            new = tomlout.edit(text, updates, self.section)
        else:
            new = text
            for name, entry in updates.items():
                new = jsonc.set_member(new, [self.section], name, entry)
        try:
            before, after = self.parse(text), self.parse(new)
        except PlugError:
            raise PlugError(f"{self.path()}: cannot edit this file safely (unusual layout), left untouched") from None

        def rest(document):
            copy = dict(document)
            section = {k: v for k, v in copy.pop(self.section, {}).items() if k not in updates}
            return copy, section

        wanted = after.get(self.section, {})
        if rest(before) != rest(after) or any(wanted.get(n) != e for n, e in updates.items()):
            raise PlugError(f"{self.path()}: cannot edit this file safely (unusual layout), left untouched")
        return new

    # -- spelling an entry ----------------------------------------------------
    def render(self, server, launcher, list_path) -> dict:
        if server.remote:
            return self._remote(server)
        refs = list(server.refs())
        if refs:
            # The client only ever sees the launcher; values are read when the server starts.
            entry = {"command": launcher[0],
                     "args": [*launcher[1:], "run", "--list", str(list_path), server.name]}
            variables = sorted({r.name for r in refs if r.kind == "env"})
            if variables and self.id == "codex":
                entry["env_vars"] = variables  # Codex starts servers with a trimmed environment
            if variables and self.id == "gemini":
                entry["env"] = {v: "${%s}" % v for v in variables}  # Gemini strips inherited secrets
        else:
            entry = {"command": server.command}
            if server.args:
                entry["args"] = list(server.args)
            if server.env:
                entry["env"] = dict(server.env)
        if self.id in ("claude-code", "cursor", "vscode", "copilot"):
            entry = {"type": "stdio", **entry}
        return entry

    def _remote(self, server) -> dict:
        refs = list(server.refs())
        if self.id == "claude-desktop":
            raise Unsupported("Claude Desktop's config file takes local servers only; add it in the app")
        if any(r.kind == "keychain" for r in refs):
            raise Unsupported("no client can read a keychain for a remote header; use { env = .. } "
                              "or run it as a local bridge (see README)")
        if self.id == "codex":
            entry, static, from_env = {"url": server.url}, {}, {}
            for header, val in server.headers.items():
                if not isinstance(val, Ref):
                    static[header] = val
                elif not val.prefix:
                    from_env[header] = val.name
                elif header.lower() == "authorization" and val.prefix == "Bearer ":
                    entry["bearer_token_env_var"] = val.name
                else:
                    raise Unsupported(f"Codex cannot add a prefix to header {header}")
            if static:
                entry["http_headers"] = static
            if from_env:
                entry["env_http_headers"] = from_env
            return entry
        syntax = {"claude-code": "${%s}", "cursor": "${env:%s}", "vscode": "${env:%s}"}.get(self.id)
        if refs and not syntax:
            raise Unsupported(f"{self.label} has no documented environment syntax for headers")
        headers = {h: v.prefix + syntax % v.name if isinstance(v, Ref) else v for h, v in server.headers.items()}
        field = {"gemini": "httpUrl", "antigravity": "serverUrl"}.get(self.id, "url")
        entry = {field: server.url}
        if self.id in ("claude-code", "vscode", "copilot"):
            entry = {"type": "http", **entry}
        if headers:
            entry["headers"] = headers
        return entry


CLIENTS = {c.id: c for c in (
    Client("claude-code", "Claude Code", True),
    Client("claude-desktop", "Claude Desktop", True),
    Client("codex", "Codex CLI", True, section="mcp_servers", toml=True),
    Client("gemini", "Gemini CLI", True),
    Client("antigravity", "Antigravity", True),
    Client("cursor", "Cursor", True),
    Client("copilot", "VS Code (Copilot) / Copilot CLI", True),
    Client("vscode", "VS Code user mcp.json (legacy)", False, section="servers"),
)}
