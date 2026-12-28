"""The little TOML writing plugonce needs, and surgical editing of [mcp_servers.*] tables."""
import datetime
import json
import re
import tomllib

from . import PlugError

BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def key(name: str) -> str:
    return name if BARE.match(name) else json.dumps(name)


def value(item) -> str:
    if isinstance(item, bool):
        return "true" if item else "false"
    if isinstance(item, str):
        return json.dumps(item, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(item, (int, float)):
        return repr(item)
    if isinstance(item, (datetime.date, datetime.time)):
        return item.isoformat()
    if isinstance(item, list):
        return "[" + ", ".join(value(v) for v in item) + "]"
    if isinstance(item, dict):
        return "{ " + ", ".join(f"{key(k)} = {value(v)}" for k, v in item.items()) + " }" if item else "{}"
    raise PlugError(f"cannot write a {type(item).__name__} to TOML")


def table(path: list, data: dict, newline: str = "\n") -> str:
    """A table with one level of sub-tables, which is how people write these by hand."""
    head = ".".join(key(p) for p in path)
    lines = [f"[{head}]"]
    lines += [f"{key(k)} = {value(v)}" for k, v in data.items() if not isinstance(v, dict)]
    for name, sub in data.items():
        if isinstance(sub, dict):
            lines += ["", f"[{head}.{key(name)}]"]
            lines += [f"{key(k)} = {value(v)}" for k, v in sub.items()]
    return newline.join(lines) + newline


_HEADER = re.compile(r"^\s*\[\[?(.+?)\]\]?\s*(#.*)?$")


def _header_parts(line: str):
    match = _HEADER.match(line.rstrip("\r\n"))
    if not match:
        return None
    try:
        node = tomllib.loads(f"[{match.group(1)}]")
    except tomllib.TOMLDecodeError:
        return None
    parts = []
    while node:
        name, node = next(iter(node.items()))
        parts.append(name)
    return parts


def _sections(text: str):
    """[(header_parts_or_None, [lines])], never splitting inside a multi-line string or array."""
    sections, current, parts = [], [], None
    quote, depth = None, 0
    for line in text.splitlines(True):
        if quote is None and depth == 0:
            found = _header_parts(line)
            if found is not None:
                sections.append((parts, current))
                current, parts = [line], found
                continue
        current.append(line)
        i = 0
        while i < len(line):
            if quote:
                if quote[0] == '"' and line[i] == "\\":
                    i += 2
                    continue
                if line.startswith(quote, i):
                    i += len(quote)
                    quote = None
                    continue
                i += 1
                continue
            char = line[i]
            if char == "#":
                break
            if line.startswith('"""', i) or line.startswith("'''", i):
                quote = line[i:i + 3]
                i += 3
                continue
            if char in "\"'":
                quote = char
            elif char in "[{":
                depth += 1
            elif char in "]}":
                depth -= 1
            i += 1
        if quote in ('"', "'"):
            quote = None
    sections.append((parts, current))
    return sections


def edit(text: str, updates: dict, root: str = "mcp_servers") -> str:
    """Replace or remove (None) [root.<name>] tables. Everything else keeps its bytes."""
    newline = "\r\n" if "\r\n" in text else "\n"
    sections = _sections(text)
    for name, data in updates.items():
        mine = [i for i, (p, _) in enumerate(sections) if p and p[:2] == [root, name]]
        block = [] if data is None else [table([root, name], data, newline)]
        if not mine:
            if data is None:
                continue
            joined = "".join("".join(lines) for _, lines in sections)
            if joined and not joined.endswith(newline):
                sections[-1][1].append(newline)
                joined += newline
            if joined and not joined.endswith(newline * 2):
                sections[-1][1].append(newline)
            sections.append(([root, name], block))
            continue
        # Comments and blank lines at the end of a table usually introduce the next one.
        lines = sections[mine[-1]][1]
        cut = len(lines)
        while cut > 1 and (not lines[cut - 1].strip() or lines[cut - 1].lstrip().startswith("#")):
            cut -= 1
        tail = lines[cut:]
        replacement = block + tail if block else [ln for ln in tail if ln.strip()]
        for i in mine[1:]:
            sections[i] = (None, [])
        sections[mine[-1] if len(mine) > 1 else mine[0]] = (None, [])
        sections[mine[0]] = ([root, name] if block else None, replacement)
    return "".join("".join(lines) for _, lines in sections)
