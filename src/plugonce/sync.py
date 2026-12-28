"""Plan what to change in each client, then write it."""
import hashlib
import json
import os
import re
import shutil
import sys
import sysconfig
from dataclasses import dataclass, field
from pathlib import Path

from . import PlugError, detect, secrets, store
from .clients import CLIENTS, MANAGED, Unsupported


def launcher_command() -> list:
    """An absolute, long-lived way to call plugonce again from a client's config."""
    if os.environ.get("PLUGONCE_BIN"):
        return [os.environ["PLUGONCE_BIN"]]
    called = Path(sys.argv[0])
    if called.stem.lower() == "plugonce":
        found = shutil.which(str(called)) or str(called)
        command = [os.path.abspath(found)]
    else:
        site = sysconfig.get_paths()["purelib"]
        if not Path(__file__).resolve().is_relative_to(Path(site).resolve()):
            raise PlugError("plugonce is running from a source folder. Install it first "
                            "(`uv tool install ...` or `pipx install ...`) so clients can start it.")
        command = [sys.executable, "-m", "plugonce"]
    unix = command[0].replace("\\", "/").lower()
    real = os.path.realpath(command[0]).replace("\\", "/").lower()
    temporary = re.compile(r"/(archive|builds|environments)-v\d+/|/\.cache/uv/|/uv/cache/|/pipx/\.cache/")
    if temporary.search(unix) or temporary.search(real):
        raise PlugError("plugonce is running from a temporary cache (uvx / pipx run). Clients need a "
                        "permanent install: `uv tool install ...` or `pipx install ...`.")
    return command


def fingerprint(entry: dict) -> str:
    """What an entry means, so that two spellings of the same server compare equal."""
    managed = {k: entry[k] for k in MANAGED if k in entry and entry[k] not in ([], {})}
    implied = ("stdio", "local") if "command" in managed else ("http", "streamable-http")
    if managed.get("type") in implied:
        del managed["type"]
    return hashlib.sha256(json.dumps(managed, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class Change:
    action: str  # add, update, remove, adopt, conflict, skip, forget
    name: str
    before: dict | None = None
    after: dict | None = None
    note: str = ""


@dataclass
class Plan:
    client: object
    path: Path
    old: bytes | None = None
    new: bytes | None = None
    changes: list = field(default_factory=list)
    owned: dict = field(default_factory=dict)
    error: str = ""

    @property
    def writes(self) -> bool:
        return self.new is not None and self.new != self.old


def select(only: list | None) -> list:
    if only:
        unknown = [c for c in only if c not in CLIENTS]
        if unknown:
            raise PlugError(f"unknown client(s): {', '.join(unknown)}. Known: {', '.join(CLIENTS)}")
        return [CLIENTS[c] for c in only]
    return [c for c in CLIENTS.values() if c.detected()]


def plan_client(client, servers, state, list_path, adopt) -> Plan:
    plan = Plan(client, client.path())
    plan.old = store.read(plan.path)
    record = state["clients"].get(client.id, {})
    records = dict(record.get("servers", {})) if record.get("path") == str(plan.path) else {}
    owned = {n: r[0] for n, r in records.items()}
    origin = {n: r[1] for n, r in records.items()}  # which list each entry came from
    if plan.old is not None and not os.stat(plan.path).st_mode & 0o200:
        plan.owned = records
        plan.error = f"{plan.path} is read-only, left untouched"
        return plan
    try:
        text = (plan.old or b"").decode("utf-8")
    except UnicodeDecodeError:
        plan.error = f"{plan.path} is not UTF-8, left untouched"
        return plan
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    text = text.removeprefix("\ufeff")
    updates = {}
    try:
        current = client.entries(client.parse(text))
        for name, server in servers.items():
            if server.clients is not None and client.id not in server.clients:
                continue
            have = current.get(name)
            missing = [r.name for r in server.refs() if r.kind == "keychain" and not server.remote
                       and secrets.get(r.name) is None]
            if missing:
                plan.changes.append(Change("missing", name, note="keychain entry not set, client left as is; "
                                           f"run `plugonce secret set {missing[0]}`"))
                continue
            try:
                wanted = client.render(server, launcher_command() if any(server.refs()) and not server.remote
                                       else [], list_path)
            except Unsupported as exc:
                plan.changes.append(Change("skip", name, note=str(exc)))
                continue
            merged = {**{k: v for k, v in (have or {}).items() if k not in MANAGED}, **wanted}
            if have is None:
                if client.id == "copilot":
                    merged.setdefault("tools", ["*"])
                plan.changes.append(Change("add", name, after=merged))
            elif fingerprint(have) == fingerprint(wanted):
                if name not in owned:
                    plan.changes.append(Change("adopt", name, note="already identical, now managed"))
                owned[name], origin[name] = fingerprint(wanted), str(list_path)
                continue
            elif name not in owned and name not in adopt:
                plan.changes.append(Change("conflict", name, have, merged,
                                           f"added by hand; use --adopt {name} to replace it"))
                continue
            elif name in owned and owned[name] != fingerprint(have) and name not in adopt:
                plan.changes.append(Change("conflict", name, have, merged,
                                           f"edited since plugonce wrote it; use --adopt {name} to replace it"))
                continue
            else:
                plan.changes.append(Change("update", name, have, merged))
            updates[name] = merged
            owned[name], origin[name] = fingerprint(wanted), str(list_path)
        for name in list(owned):
            server = servers.get(name)
            if server and (server.clients is None or client.id in server.clients):
                continue
            if origin[name] != str(list_path):
                continue  # written from another list; that list decides
            have = current.get(name)
            if have is not None and fingerprint(have) == owned[name]:
                plan.changes.append(Change("remove", name, have))
                updates[name] = None
            elif have is not None:
                plan.changes.append(Change("forget", name, note="edited by hand, kept and no longer managed"))
            del owned[name]
        plan.owned = {n: [mark, origin[n]] for n, mark in owned.items()}
        if updates:
            plan.new = (bom + client.edit(text, updates)).encode("utf-8")
    except PlugError as exc:
        plan.error = str(exc)
        plan.owned = records
    return plan


def plan_all(servers, list_path, only=None, adopt=()) -> tuple:
    state = store.load_state()
    plans = [plan_client(c, servers, state, list_path, set(adopt)) for c in select(only)]
    seen = {}
    for plan in plans:
        other = seen.setdefault(os.path.realpath(plan.path), plan.client.id)
        if other != plan.client.id:
            plan.error, plan.new = f"same file as {other}, skipped", None
    return plans, state


def apply(plans, state) -> Path | None:
    """Write every planned client file plus the ownership record as one undoable step."""
    new_state = json.loads(json.dumps(state))
    for plan in plans:
        if not plan.error:
            new_state["clients"][plan.client.id] = {"path": str(plan.path), "servers": plan.owned}
    changes = [(p.path, p.old, p.new) for p in plans if p.writes and not p.error]
    body = (json.dumps(new_state, indent=2, sort_keys=True) + "\n").encode()
    old_state = store.read(store.state_path())
    if not changes:  # ownership only (adopting identical entries): not an undo step
        if new_state != state:
            store.write(store.state_path(), body, 0o600)
        return None
    if body != old_state:
        changes.append((store.state_path(), old_state, body))
    notes = {}
    for plan in plans:
        if plan.writes and not plan.error:
            wrote = {c.name: None if c.after is None else fingerprint(c.after)
                     for c in plan.changes if c.action in ("add", "update", "remove")}
            notes[str(plan.path)] = {"client": plan.client.id, "wrote": wrote}
    return store.commit(changes, notes)


def revert_entries(note: dict, current: bytes, original: bytes | None) -> bytes:
    """Undo only the entries one apply touched, keeping whatever else changed in the file since."""
    client = CLIENTS[note["client"]]
    text = current.decode("utf-8")
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    text = text.removeprefix("\ufeff")
    now = client.entries(client.parse(text))
    before = client.entries(client.parse(original.decode("utf-8-sig"))) if original else {}
    updates = {}
    for name, mark in note["wrote"].items():
        have = now.get(name)
        if (mark is None) != (have is None) or (have is not None and fingerprint(have) != mark):
            raise PlugError(f"'{name}' was changed after that apply")
        updates[name] = before.get(name)
    return (bom + client.edit(text, updates)).encode("utf-8")


def describe(change: Change) -> list:
    """Diff lines for one entry. Only this entry is shown, with sensitive values masked."""
    mark = {"missing": "!", "add": "+", "update": "~", "remove": "-", "adopt": "=", "conflict": "!", "skip": "?", "forget": "="}
    lines = [f"  {mark[change.action]} {change.name}  ({change.action}{': ' + change.note if change.note else ''})"]
    if change.action in ("add", "update", "remove"):
        before = detect.mask(change.before) if change.before else {}
        after = detect.mask(change.after) if change.after else {}
        for key in dict.fromkeys([*before, *after]):
            old, new = before.get(key), after.get(key)
            hidden_change = change.before and change.after and change.before.get(key) != change.after.get(key)
            if old == new and not hidden_change:
                continue
            if key in before:
                lines.append(f"      - {key}: {json.dumps(old, default=str)}")
            if key in after:
                lines.append(f"      + {key}: {json.dumps(new, default=str)}")
    return lines
