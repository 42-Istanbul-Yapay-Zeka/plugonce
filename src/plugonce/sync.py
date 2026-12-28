"""Plan what to change in each client, then write it."""
import hashlib
import json
import os
import shutil
import sys
import sysconfig
from dataclasses import dataclass, field
from pathlib import Path

from . import PlugError, detect, store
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
    if any(part in unix for part in ("/uv/archive-v", "/uv/builds-v", "/uv/cache/", "/.cache/uv/", "/pipx/.cache/")):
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
    owned = dict(record.get("servers", {})) if record.get("path") == str(plan.path) else {}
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
                owned[name] = fingerprint(wanted)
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
            owned[name] = fingerprint(wanted)
        for name in list(owned):
            server = servers.get(name)
            if server and (server.clients is None or client.id in server.clients):
                continue
            have = current.get(name)
            if have is not None and fingerprint(have) == owned[name]:
                plan.changes.append(Change("remove", name, have))
                updates[name] = None
            elif have is not None:
                plan.changes.append(Change("forget", name, note="edited by hand, kept and no longer managed"))
            del owned[name]
        plan.owned = owned
        if updates:
            plan.new = (bom + client.edit(text, updates)).encode("utf-8")
    except PlugError as exc:
        plan.error = str(exc)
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
    return store.commit(changes)


def describe(change: Change) -> list:
    """Diff lines for one entry. Only this entry is shown, with sensitive values masked."""
    mark = {"add": "+", "update": "~", "remove": "-", "adopt": "=", "conflict": "!", "skip": "?", "forget": "="}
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
