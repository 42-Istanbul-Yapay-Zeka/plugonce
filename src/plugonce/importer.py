"""Turn entries that already exist in clients into lines of the list."""
import re
import tomllib

from . import PlugError, detect, secrets, serverlist, store, tomlout
from .sync import select

# ${env:name} or ${UPPER_CASE}; other ${...} forms are editor variables, not environment.
REFERENCE = re.compile(r"^(?P<prefix>Bearer |Basic |token )?\$\{(?:env:(?P<a>[A-Za-z_]\w*)|(?P<b>[A-Z_][A-Z0-9_]*))\}$")


def _keychain_name(server, label, values, value):
    """A readable name that never collides with another value in this import."""
    base = re.sub(r"[^A-Za-z0-9_.\-]", "-", f"{server}.{label}")[:90]
    name, number = base, 1
    while values.get(name, value) != value:
        number += 1
        name = f"{base}-{number}"
    return name


_FLAG = re.compile(r"^-{1,2}[A-Za-z][A-Za-z0-9_\-]{0,40}$")
_HEADER = re.compile(r"^(?P<prefix>(?P<header>[A-Za-z][A-Za-z0-9\-]{0,40}):\s*(?:Bearer |Basic |token )?)(?P<value>.+)$")


def _split_argument(args, i):
    """(label, prefix, secret) for a sensitive argument. The label never comes from a value."""
    arg = args[i]
    flag, sep, value = arg.partition("=")
    if sep and _FLAG.match(flag):
        return flag.lstrip("-"), flag + "=", value
    header = _HEADER.match(arg)
    if header and "://" not in arg:
        return header["header"], header["prefix"], header["value"]
    if i and _FLAG.match(args[i - 1]) and not detect.secret_value(args[i - 1]):
        return args[i - 1].lstrip("-"), "", arg
    return f"arg{i}", "", arg


def convert(name: str, entry: dict, client: str = "", values: dict | None = None) -> tuple:
    """(list table, {keychain name: value}) for one client entry."""
    taken, values = dict(values or {}), {}

    def keep(label, value):
        key = _keychain_name(name, label, {**taken, **values}, value)
        values[key] = value
        return key

    def convert_value(label, value):
        if not isinstance(value, str):
            value = str(value).lower() if isinstance(value, bool) else str(value)
        match = REFERENCE.match(value)
        if match:
            return {"env": match["a"] or match["b"], **({"prefix": match["prefix"]} if match["prefix"] else {})}
        placeholder = "${" in value or "{env:" in value
        if "${input:" in value or (placeholder and (detect.secret_name(label) or detect.secret_value(value))):
            raise PlugError(f"'{label}' uses a placeholder plugonce cannot translate")
        if not detect.looks_secret(label, value):
            return value
        prefix = ""
        scheme = re.match(r"^(Bearer |Basic |token )(.+)$", value)
        if scheme:
            prefix, value = scheme[1], scheme[2]
        return {"keychain": keep(label, value), **({"prefix": prefix} if prefix else {})}

    if entry.get("enabled") is False or entry.get("disabled") is True:
        raise PlugError("it is switched off there; importing would switch it on elsewhere")
    if entry.get("cwd"):
        raise PlugError("it sets a working directory (cwd), which the list cannot express yet")
    kind = entry.get("type")
    if kind not in (None, "stdio", "local", "http", "streamable-http") \
            or (client == "gemini" and "url" in entry and kind not in ("http", "streamable-http")):
        raise PlugError("it uses the SSE or another transport plugonce does not write")
    url = entry.get("url") or entry.get("httpUrl") or entry.get("serverUrl")
    if url:
        if detect.url_secret(url):
            raise PlugError("its url carries a credential")
        table = {"url": url}
        headers = {**entry.get("headers", {}), **entry.get("http_headers", {})}
        headers = {k: convert_value(k, v) for k, v in headers.items()}
        headers.update({k: {"env": v} for k, v in entry.get("env_http_headers", {}).items()})
        if entry.get("bearer_token_env_var"):
            headers["Authorization"] = {"env": entry["bearer_token_env_var"], "prefix": "Bearer "}
        if headers:
            table["headers"] = headers
        return table, values
    if not isinstance(entry.get("command"), str):
        raise PlugError("it has neither a command nor a url")
    args = [str(a) for a in entry.get("args", [])]
    if "run" in args and "--list" in args:
        raise PlugError("it is already a plugonce launcher")
    table = {"command": entry["command"]}
    hidden = set(detect.secret_args(args))
    converted = []
    for i, arg in enumerate(args):
        if i not in hidden:
            converted.append(arg)
            continue
        label, prefix, value = _split_argument(args, i)
        if "${" in value:
            raise PlugError("an argument uses a placeholder plugonce cannot translate")
        converted.append({"keychain": keep(label, value), **({"prefix": prefix} if prefix else {})})
    if converted:
        table["args"] = converted
    env = {k: convert_value(k, v) for k, v in entry.get("env", {}).items()}
    for variable in entry.get("env_vars", []):
        if isinstance(variable, str):
            env.setdefault(variable, {"env": variable})
    if env:
        table["env"] = env
    return table, values


# Per-client settings that have no line in the list, so other clients will not get them.
RESTRICTIONS = ("enabled_tools", "disabled_tools", "excludeTools", "includeTools", "tools")


def collect(only, existing: dict) -> tuple:
    """Read every selected client. Returns (tables, secret values, notes)."""
    tables, values, notes, origin = {}, {}, [], {}
    for client in select(only):
        data = store.read(client.path())
        if data is None:
            continue
        try:
            entries = client.entries(client.parse(data.decode("utf-8-sig")))
        except (PlugError, UnicodeDecodeError) as exc:
            notes.append(f"{client.id}: {exc}")
            continue
        for name, entry in entries.items():
            if name in existing:
                continue
            try:
                # Only values of *other* servers can collide; the same server in a second client may repeat.
                others = {k: v for k, v in values.items() if not k.startswith(f"{name}.")}
                table, found = convert(name, entry, client.id, others)
                serverlist.parse_server(name, table)
            except (PlugError, AttributeError, TypeError, ValueError) as exc:
                reason = exc if isinstance(exc, PlugError) else "unexpected shape"
                notes.append(f"{client.id}: skipped '{name[:64]}': {reason}")
                continue
            if name in tables:
                if tables[name] != table or any(values.get(k) != v for k, v in found.items()):
                    notes.append(f"'{name}': {client.id} differs from {origin[name]}; keeping {origin[name]}")
                continue
            limits = [k for k in RESTRICTIONS if entry.get(k) not in (None, [], ["*"])]
            if limits:
                notes.append(f"'{name}': {client.id} limits its tools ({', '.join(limits)}); "
                             "other clients will get all of them")
            tables[name], origin[name] = table, client.id
            values.update(found)
    return tables, values, notes


def render(tables: dict) -> str:
    """List text. Nested tables stay inline so a reference reads on one line."""
    out = []
    for name, table in tables.items():
        out.append(f"[servers.{tomlout.key(name)}]")
        out += [f"{k} = {tomlout.value(v)}" for k, v in table.items()]
        out.append("")
    return "\n".join(out)


def save(path, tables, values, store_secrets: bool):
    old = store.read(path)
    text = old.decode("utf-8-sig") if old is not None else serverlist.TEMPLATE
    new = text.rstrip("\n") + "\n\n" + render(tables)
    try:
        tomllib.loads(new)
    except tomllib.TOMLDecodeError:
        raise PlugError(f"cannot append to {path}; add the entries by hand") from None
    if store_secrets:
        for name, value in values.items():
            existing = secrets.get(name)
            if existing is not None and existing != value:
                raise PlugError(f"keychain entry '{name}' already holds a different value; "
                                f"remove it with `plugonce secret rm {name}` first")
        for name, value in values.items():
            secrets.put(name, value)
    return store.commit([(path, old, new.encode("utf-8"))])
