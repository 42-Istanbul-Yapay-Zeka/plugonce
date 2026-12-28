"""JSON with comments: parse it, and change single entries without reformatting the rest."""
import json
import re

from . import PlugError

_SKIP = re.compile(r"(?:\s+|//[^\n]*|/\*.*?\*/)*", re.S)
# Unrolled so that a very long string does not cost memory per character.
_STRING = re.compile(r'"[^"\\\x00-\x1f]*(?:\\.[^"\\\x00-\x1f]*)*"')
_SCALAR = re.compile(r"true|false|null|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


class Node:
    def __init__(self, start, end, value, members=None):
        self.start, self.end, self.value = start, end, value
        self.members = members  # key -> (key_start, Node) for objects


def _skip(text, i):
    return _SKIP.match(text, i).end()


def _bad(text, i, what):
    raise PlugError(f"invalid JSON at line {text.count(chr(10), 0, i) + 1}: {what}")


def _node(text, i, depth=0):
    if depth > 100:
        _bad(text, i, "nested too deeply")
    i = _skip(text, i)
    if i >= len(text):
        _bad(text, i, "unexpected end of file")
    if text[i] in "{[":
        is_object = text[i] == "{"
        close = "}" if is_object else "]"
        start, i = i, i + 1
        items, members = [], {}
        while True:
            i = _skip(text, i)
            if i < len(text) and text[i] == close:
                break
            if is_object:
                match = _STRING.match(text, i)
                if not match:
                    _bad(text, i, "expected a key")
                key_start, name = i, json.loads(match.group())
                i = _skip(text, match.end())
                if not text.startswith(":", i):
                    _bad(text, i, "expected ':'")
                child = _node(text, i + 1, depth + 1)
                if name in members:
                    _bad(text, key_start, f"duplicate key \"{name}\"")
                members[name] = (key_start, child)
            else:
                child = _node(text, i, depth + 1)
                items.append(child.value)
            i = _skip(text, child.end)
            if i < len(text) and text[i] == ",":
                i += 1
            elif not (i < len(text) and text[i] == close):
                _bad(text, i, f"expected ',' or '{close}'")
        value = {k: n.value for k, (_, n) in members.items()} if is_object else items
        return Node(start, i + 1, value, members if is_object else None)
    match = _STRING.match(text, i) or _SCALAR.match(text, i)
    if not match:
        _bad(text, i, "unexpected character")
    return Node(i, match.end(), json.loads(match.group()))


def _root(text):
    node = _node(text, 0)
    if _skip(text, node.end) != len(text):
        _bad(text, node.end, "extra content after the document")
    if node.members is None:
        raise PlugError("the file must contain a JSON object")
    return node


def loads(text: str) -> dict:
    return _root(text).value if text.strip() else {}


def _indent_of(text, i):
    line = text[text.rfind("\n", 0, i) + 1:i]
    return line[: len(line) - len(line.lstrip(" \t"))]


def _unit(text):
    match = re.search(r"\n([ \t]+)\"", text)
    return match.group(1) if match else "  "


def _dump(value, indent, unit, newline):
    body = json.dumps(value, indent=unit, ensure_ascii=False)
    return body.replace("\n", newline + indent)


def set_member(text: str, path: list, name: str, value) -> str:
    """Set (or with value=None remove) object[path...][name], touching nothing else."""
    if not text.strip():
        text = "{}\n"
    newline = "\r\n" if "\r\n" in text else "\n"
    unit = _unit(text)
    node = _root(text)
    for depth, part in enumerate(path):
        if part not in node.members:
            if value is None:
                return text
            nested = {name: value}
            for missing in reversed(path[depth + 1:]):
                nested = {missing: nested}
            return set_member(text, path[:depth], part, nested)
        node = node.members[part][1]
        if node.members is None:
            raise PlugError(f'"{part}" is not an object')

    if name in node.members:
        key_start, child = node.members[name]
        if value is not None:
            return text[: child.start] + _dump(value, _indent_of(text, key_start), unit, newline) + text[child.end:]
        names = list(node.members)
        position = names.index(name)
        start, end = key_start, child.end
        after = _skip(text, end)
        if text[after] == ",":
            end = after + 1
        elif position:  # last member: drop the comma that preceded it
            previous = node.members[names[position - 1]][1].end
            comma = _skip(text, previous)
            if text[comma] == ",":
                text = text[:comma] + text[comma + 1:]
                start, end = start - 1, end - 1
        line_start = text.rfind("\n", 0, start) + 1
        if not text[line_start:start].strip():
            rest = re.match(r"[ \t]*\r?\n", text[end:])
            if rest:
                start, end = line_start, end + rest.end()
        return text[:start] + text[end:]

    if value is None:
        return text
    outer = _indent_of(text, node.start)
    inner = outer + unit
    entry = f"{json.dumps(name, ensure_ascii=False)}: {_dump(value, inner, unit, newline)}"
    if not node.members:
        body = text[node.start + 1: node.end - 1].rstrip()
        return text[: node.start + 1] + body + newline + inner + entry + newline + outer + text[node.end - 1:]
    key_start, last = list(node.members.values())[-1]
    inner = _indent_of(text, key_start) or inner
    entry = f"{json.dumps(name, ensure_ascii=False)}: {_dump(value, inner, unit, newline)}"
    after = _skip(text, last.end)
    if text[after] == ",":  # keep the file's trailing-comma style
        return text[: after + 1] + newline + inner + entry + "," + text[after + 1:]
    eol = text.find("\n", last.end)
    same_line = text[last.end: eol if eol != -1 else len(text)]
    if same_line.lstrip().startswith("//"):  # keep the comment next to the entry it describes
        cut = last.end + len(same_line.rstrip("\r"))
        return text[: last.end] + "," + text[last.end: cut] + newline + inner + entry + text[cut:]
    return text[: last.end] + "," + newline + inner + entry + text[last.end:]
