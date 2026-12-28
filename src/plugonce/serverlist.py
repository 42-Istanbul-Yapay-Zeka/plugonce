"""The one list: servers.toml."""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import PlugError, detect, paths

NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
KEYCHAIN_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,100}\Z")
VARIABLE = re.compile(r"^[A-Za-z_]\w*$")
KEYS = {"command", "args", "env", "url", "headers", "clients", "not_secret"}


@dataclass(frozen=True)
class Ref:
    """A value that lives outside the list: in the OS keychain or in an environment variable."""

    kind: str  # "keychain" or "env"
    name: str
    prefix: str = ""


@dataclass
class Server:
    name: str
    command: str = ""
    args: list = field(default_factory=list)
    env: dict = field(default_factory=dict)
    url: str = ""
    headers: dict = field(default_factory=dict)
    clients: list | None = None
    not_secret: list = field(default_factory=list)

    @property
    def remote(self) -> bool:
        return bool(self.url)

    def refs(self):
        for value in [*self.args, *self.env.values(), *self.headers.values()]:
            if isinstance(value, Ref):
                yield value


def default_path() -> Path:
    return paths.config_dir() / "servers.toml"


def check_keychain_name(name: str) -> str:
    if not KEYCHAIN_NAME.match(name):
        raise PlugError("keychain names use letters, digits, . _ - (max 100)")
    return name


def _value(server, where, key, raw, allowed_plain):
    if isinstance(raw, str):
        if key not in allowed_plain and detect.looks_secret(key, raw):
            raise PlugError(
                f"server '{server}': {where} '{key}' looks like a secret written as plain text. "
                f"Store it with `plugonce secret set <name>` and write {{ keychain = \"<name>\" }} instead, "
                f"or use {{ env = \"VARIABLE\" }}. If it is not a secret, add \"{key}\" to not_secret."
            )
        return raw
    if isinstance(raw, dict) and set(raw) - {"prefix"} in ({"keychain"}, {"env"}):
        kind = next(k for k in raw if k != "prefix")
        name, prefix = raw[kind], raw.get("prefix", "")
        if not (isinstance(name, str) and name and isinstance(prefix, str)):
            raise PlugError(f"server '{server}': {where} '{key}' has an empty or non-text reference")
        if detect.secret_value(name) or detect.secret_value(prefix):
            raise PlugError(f"server '{server}': {where} '{key}': the reference itself contains a secret")
        if kind == "env" and not VARIABLE.match(name):
            raise PlugError(f"server '{server}': {where} '{key}': env needs a variable name")
        if kind == "keychain":
            check_keychain_name(name)
        return Ref(kind, name, prefix)
    raise PlugError(f"server '{server}': {where} '{key}' must be text, {{ keychain = \"..\" }} or {{ env = \"..\" }}")


def parse_server(name: str, raw: dict) -> Server:
    if not NAME.match(name):
        raise PlugError(f"server name '{name[:40]}' is invalid: use letters, digits, - and _ (max 64)")
    if not isinstance(raw, dict):
        raise PlugError(f"server '{name}' must be a table")
    unknown = set(raw) - KEYS
    if unknown:
        raise PlugError(f"server '{name}': unknown key(s) {', '.join(sorted(unknown))}")
    for listed in ("clients", "not_secret"):
        value = raw.get(listed, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise PlugError(f"server '{name}': {listed} must be a list of names")
    command, url = raw.get("command", ""), raw.get("url", "")
    if bool(command) == bool(url) or not isinstance(command or url, str):
        raise PlugError(f"server '{name}': set exactly one of command (local) or url (remote)")
    plain = set(raw.get("not_secret", []))
    for section in ("env", "headers"):
        if not isinstance(raw.get(section, {}), dict):
            raise PlugError(f"server '{name}': {section} must be a table")
    if not isinstance(raw.get("args", []), list):
        raise PlugError(f"server '{name}': args must be a list")
    if (url and (raw.get("args") or raw.get("env"))) or (command and raw.get("headers")):
        raise PlugError(f"server '{name}': args and env belong to command, headers belong to url")
    if url:
        if not url.startswith(("https://", "http://")):
            raise PlugError(f"server '{name}': url must start with https:// or http://")
        try:
            urlsplit(url).port
        except ValueError:
            raise PlugError(f"server '{name}': url is not a valid address") from None
        if "url" not in plain and detect.url_secret(url):
            raise PlugError(f"server '{name}': the url carries a credential; move it into a header reference")
    args = raw.get("args", [])
    literal = [a if isinstance(a, str) else "" for a in args]
    if "args" not in plain and (detect.secret_args(literal) or detect.secret_value(command)):
        raise PlugError(
            f"server '{name}': an argument looks like a plain-text secret. Replace that element with "
            f"{{ keychain = \"<name>\", prefix = \"--flag=\" }}, or add \"args\" to not_secret."
        )
    clients = raw.get("clients")
    if clients is not None:
        from .clients import CLIENTS

        bad = [c for c in clients if c not in CLIENTS]
        if bad:
            raise PlugError(f"server '{name}': unknown client(s) {', '.join(map(str, bad))}")
    return Server(
        name=name,
        command=command,
        args=[a if isinstance(a, str) else _value(name, "args", "args", a, plain) for a in args],
        env={k: _value(name, "env", k, v, plain) for k, v in raw.get("env", {}).items()},
        url=url,
        headers={k: _value(name, "header", k, v, plain) for k, v in raw.get("headers", {}).items()},
        clients=clients,
        not_secret=sorted(plain),
    )


def load(path: Path | None = None) -> dict:
    path = paths.guard(path or default_path())
    if not path.exists():
        raise PlugError(f"no server list at {path}. Run `plugonce init` or `plugonce import --write`.")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise PlugError(f"cannot read {path}: {exc}") from None
    extra = set(data) - {"servers"}
    if extra or not isinstance(data.get("servers", {}), dict):
        raise PlugError(f"{path}: only [servers.<name>] tables are allowed")
    return {name: parse_server(name, raw) for name, raw in data.get("servers", {}).items()}


TEMPLATE = """# plugonce server list. One place for every AI client.
# Secrets never go here as text: use { keychain = "name" } or { env = "VARIABLE" }.
#
# [servers.memory]
# command = "npx"
# args = ["-y", "@modelcontextprotocol/server-memory"]
#
# [servers.github]
# command = "docker"
# args = ["run", "-i", "--rm", "-e", "GITHUB_PERSONAL_ACCESS_TOKEN", "ghcr.io/github/github-mcp-server"]
# env = { GITHUB_PERSONAL_ACCESS_TOKEN = { keychain = "github-token" } }
#
# Limit a server to some clients:  clients = ["claude-code", "cursor"]
"""
