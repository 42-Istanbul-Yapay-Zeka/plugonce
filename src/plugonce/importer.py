"""Turn entries that already exist in clients into lines of the list."""
import re
import tomllib

from . import PlugError, detect, secrets, serverlist, store, tomlout
from .sync import select

# ${env:name} or ${UPPER_CASE}; other ${...} forms are editor variables, not environment.
REFERENCE = re.compile(r"^(?P<prefix>Bearer |Basic |token )?\$\{(?:env:(?P<a>[A-Za-z_]\w*)|(?P<b>[A-Z_][A-Z0-9_]*))\}$")


def _keychain_name(server, label):
    return re.sub(r"[^A-Za-z0-9_.\-]", "-", f"{server}.{label}")[:100]


def convert(name: str, entry: dict) -> tuple:
    """(list table, {keychain name: value}) for one client entry."""
    values = {}

    def convert_value(label, value):
        if not isinstance(value, str):
            value = str(value).lower() if isinstance(value, bool) else str(value)
        match = REFERENCE.match(value)
        if match:
            return {"env": match["a"] or match["b"], **({"prefix": match["prefix"]} if match["prefix"] else {})}
        placeholder = "${" in value or "{env:" in value
        if "${input:" in value or (placeholder and detect.secret_name(label)):
            raise PlugError(f"'{label}' uses a placeholder plugonce cannot translate")
        if not detect.looks_secret(label, value):
            return value
        prefix = ""
        scheme = re.match(r"^(Bearer |Basic |token )(.+)$", value)
        if scheme:
            prefix, value = scheme[1], scheme[2]
        key = _keychain_name(name, label)
        values[key] = value
        return {"keychain": key, **({"prefix": prefix} if prefix else {})}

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
        flag, sep, value = arg.partition("=")
        label = flag if sep and flag.startswith("-") else (args[i - 1] if i else "arg")
        key = _keychain_name(name, label.lstrip("-") or f"arg{i}")
        values[key] = value if sep and flag.startswith("-") else arg
        converted.append({"keychain": key, **({"prefix": flag + "="} if sep and flag.startswith("-") else {})})
    if converted:
        table["args"] = converted
    env = {k: convert_value(k, v) for k, v in entry.get("env", {}).items()}
    for variable in entry.get("env_vars", []):
        if isinstance(variable, str):
            env.setdefault(variable, {"env": variable})
    if env:
        table["env"] = env
    return table, values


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
                table, found = convert(name, entry)
                serverlist.parse_server(name, table)
            except (PlugError, AttributeError, TypeError) as exc:
                reason = exc if isinstance(exc, PlugError) else "unexpected shape"
                notes.append(f"{client.id}: skipped '{name[:64]}': {reason}")
                continue
            if name in tables:
                if tables[name] != table or any(values.get(k) != v for k, v in found.items()):
                    notes.append(f"'{name}': {client.id} differs from {origin[name]}; keeping {origin[name]}")
                continue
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
