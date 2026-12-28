"""Decide whether a value looks like a credential. Errs on the side of refusing."""
import re
from urllib.parse import parse_qsl, urlsplit

# Matched against whole name segments, so MAX_TOKENS or TOKENIZER do not trigger.
# camelCase is split first: apiToken is read as api_Token.
_NAME = re.compile(
    r"(^|[_\-.])(token|secret|password|passwd|pwd|pat|apikey|api[_\-]?key|access[_\-]?key|private[_\-]?key|"
    r"client[_\-]?secret|credential|credentials|authorization|cookie|connection[_\-]?string)($|[_\-.])|"
    r"[_\-]key$",
    re.I,
)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_VALUE = re.compile(
    r"(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|\bsk-[A-Za-z0-9_\-]{16,}|"
    r"\b(sk|rk)_(live|test)_[A-Za-z0-9]{16,}|"
    r"\bxox[abprs]-[A-Za-z0-9\-]{10,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[0-9A-Za-z_\-]{30,}|\bglpat-[A-Za-z0-9_\-]{16,}|"
    r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY|"
    r"\b[Bb]earer\s+[A-Za-z0-9._~+/\-]{12,}|\b[a-z][a-z0-9+.\-]{0,30}://[^/\s:@$]{0,200}:[^/\s@$]{1,500}@"
)
# Values that only point somewhere else are not secrets. A ${X:-default} form is not one of them.
_REFERENCE = re.compile(
    r"^(Bearer\s+|Basic\s+|token\s+)?(\$\{(env:|input:)?[A-Za-z_][\w.\-]{0,100}\}|\$[A-Za-z_]\w*|%\w+%|\{env:\w+\})$"
)
_HARMLESS = re.compile(r"^(true|false|yes|no|on|off|none|null|\d{1,6})?$", re.I)
# Paths to key files are not keys. A bare leading slash is not enough: some keys start with one.
_PATH = re.compile(r"^(~|\.{1,2}/|[A-Za-z]:\\|/(home|Users|etc|var|run|opt|tmp|usr|srv|mnt|private)/)")


def is_reference(value: str) -> bool:
    return bool(_REFERENCE.match(value.strip()))


def secret_name(name: str) -> bool:
    return bool(_NAME.search(_CAMEL.sub("_", name.lstrip("-"))))


def secret_value(value: str) -> bool:
    return bool(_VALUE.search(value))


def looks_secret(name: str, value: str) -> bool:
    if is_reference(value):
        return False
    if secret_value(value):
        return True
    if not secret_name(name) or _HARMLESS.match(value.strip()):
        return False
    return not _PATH.match(value)


def url_secret(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return secret_value(url)
    if parts.password or secret_value(url):
        return True
    for segment in parts.path.split("/"):  # capability URLs: a long random path segment is the key
        if len(segment) >= 32 and re.fullmatch(r"[A-Za-z0-9_\-=]+", segment) \
                and re.search(r"[a-z]", segment) and re.search(r"[A-Z]", segment) and re.search(r"\d", segment):
            return True
    return any(
        (secret_name(k) or k.lower() in ("key", "sig", "signature", "auth")) and v and not is_reference(v)
        for k, v in parse_qsl(parts.query)
    )


def secret_args(args) -> list:
    """Indexes of literal arguments that carry a credential."""
    found = []
    for i, arg in enumerate(args):
        if not isinstance(arg, str):
            continue
        flag, sep, value = arg.partition("=")
        if sep and flag.startswith("-") and looks_secret(flag, value):
            found.append(i)
        elif secret_value(arg):
            found.append(i)
        elif i and isinstance(args[i - 1], str) and args[i - 1].startswith("-") and "=" not in args[i - 1] \
                and secret_name(args[i - 1]) and not arg.startswith("-") and looks_secret(args[i - 1], arg):
            found.append(i)
    return found


def mask(value):
    """Mask anything that could be sensitive before it reaches a terminal."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in ("env", "headers", "http_headers") and isinstance(item, dict):
                out[key] = {k: v if isinstance(v, str) and is_reference(v) else "****" for k, v in item.items()}
            elif isinstance(item, str) and looks_secret(key, item):
                out[key] = "****"
            elif key == "args" and isinstance(item, list):
                hidden = set(secret_args(item))
                out[key] = ["****" if i in hidden else a for i, a in enumerate(item)]
            elif key in ("url", "httpUrl", "serverUrl") and isinstance(item, str) and url_secret(item):
                out[key] = "****"
            else:
                out[key] = mask(item)
        return out
    if isinstance(value, list):
        return [mask(v) for v in value]
    if isinstance(value, str) and secret_value(value):
        return "****"
    return value
