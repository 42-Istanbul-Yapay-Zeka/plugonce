"""Atomic writes, backups, undo and the ownership record."""
import contextlib
import datetime
import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from . import PlugError, paths


def sha(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def read(path: Path) -> bytes | None:
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None


def private_dir(path: Path) -> Path:
    paths.guard(path).mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def write(path: Path, data: bytes, mode: int | None = None) -> None:
    """Atomic replace. Keeps the file's mode (new files are 0600) and writes through symlinks."""
    target = Path(os.path.realpath(paths.guard(Path(path))))
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = target.stat().st_mode & 0o7777 if target.exists() else 0o600
    fd, temp = tempfile.mkstemp(dir=target.parent, prefix=".plugonce-")
    try:
        with os.fdopen(fd, "wb") as handle:
            os.chmod(temp, mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            try:
                os.replace(temp, target)
                break
            except PermissionError:  # Windows: a reader may hold the file for a moment
                if attempt == 4:
                    raise
                time.sleep(0.2)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def state_path() -> Path:
    return paths.config_dir() / "state.json"


def load_state() -> dict:
    data = read(state_path())
    if data is None:
        return {"clients": {}}
    try:
        state = json.loads(data)
        assert isinstance(state["clients"], dict)
        for record in state["clients"].values():
            assert isinstance(record["servers"], dict)
            assert all(isinstance(r, list) and len(r) == 2 for r in record["servers"].values())
    except (ValueError, KeyError, TypeError, AssertionError):
        raise PlugError(f"{state_path()} is damaged. Restore it from backups/ or delete it "
                        f"(plugonce will then treat existing entries as hand-added).") from None
    return state


@contextlib.contextmanager
def lock():
    path = private_dir(paths.config_dir()) / "lock"
    try:
        if path.exists() and time.time() - path.stat().st_mtime > 600:
            path.unlink()
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        raise PlugError(f"another plugonce is writing (remove {path} if that is not true)") from None
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()


def backups_dir() -> Path:
    return paths.config_dir() / "backups"


def commit(changes: list, notes: dict | None = None) -> Path:
    """Write [(path, expected_old_bytes, new_bytes)] as one undoable step.

    The manifest and every original are on disk before the first write, so an interrupted
    run can still be undone. A failure part-way restores the files already written.
    """
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder = private_dir(private_dir(backups_dir()) / stamp)
    files = []
    for index, (path, old, new) in enumerate(changes):
        if read(path) != old:
            raise PlugError(f"{path} changed while plugonce was working; nothing written, run again")
        real = Path(os.path.realpath(path))
        mode = real.stat().st_mode & 0o7777 if old is not None else None
        if old is not None:
            write(folder / f"{index}.orig", old, 0o600)
        files.append({"path": str(path), "backup": f"{index}.orig" if old is not None else None,
                      "mode": mode, "before": sha(old), "after": sha(new),
                      "own": Path(path) == state_path(), **(notes or {}).get(str(path), {})})
    manifest = {"status": "pending", "files": files}

    def save():
        write(folder / "manifest.json", json.dumps(manifest, indent=2).encode(), 0o600)

    save()
    written = []
    try:
        for (path, old, new) in changes:
            if read(path) != old:
                raise PlugError(f"{path} changed while plugonce was writing")
            write(path, new)
            written.append((path, old))
    except BaseException:
        for path, old in reversed(written):
            if old is None:
                Path(path).unlink(missing_ok=True)
            else:
                write(path, old)
        manifest["status"] = "rolled-back"
        save()
        raise
    manifest["status"] = "done"
    save()
    return folder


def purge_backups() -> int:
    """Delete every backup. After this there is nothing to undo."""
    if not backups_dir().is_dir():
        return 0
    folders = [f for f in backups_dir().iterdir() if f.is_dir()]
    for folder in folders:
        shutil.rmtree(paths.guard(folder))
    return len(folders)


def latest() -> tuple | None:
    """Newest step that has not been undone."""
    if not backups_dir().is_dir():
        return None
    for folder in sorted(backups_dir().iterdir(), reverse=True):
        data = read(folder / "manifest.json")
        if data is None:
            continue
        try:
            manifest = json.loads(data)
            status = manifest["status"]
        except (ValueError, KeyError, TypeError):
            raise PlugError(f"{folder / 'manifest.json'} is damaged; its .orig files are still usable") from None
        if status in ("done", "pending"):
            return folder, manifest
    return None


def undo(force: bool = False, revert=None) -> list:
    found = latest()
    if not found:
        raise PlugError("nothing to undo")
    folder, manifest = found
    plan, edited = [], []
    for item in manifest["files"]:
        path = Path(item["path"])
        current = read(path)
        if sha(current) == item["before"]:
            continue
        original = read(folder / item["backup"]) if item["backup"] else None
        if item["backup"] and sha(original) != item["before"]:
            raise PlugError(f"backup {folder / item['backup']} is missing or damaged")
        if sha(current) != item["after"] and not item.get("own"):
            # The client rewrote its file (Claude Code does so constantly): put back only our entries.
            surgical = None
            if revert and current is not None and "wrote" in item and not force:
                try:
                    surgical = revert(item, current, original)
                except (PlugError, UnicodeDecodeError, KeyError):
                    pass
            if surgical is not None:
                original = surgical
            else:
                edited.append(str(path))
        plan.append((path, original, item["mode"], current))
    if edited and not force:
        raise PlugError("changed since that apply, not overwriting: " + ", ".join(edited)
                        + f"\nOriginals are in {folder}. Use `plugonce undo --force` to restore anyway.")
    for path, original, mode, current in plan:
        if edited and current is not None:  # --force keeps a copy of what it overwrites
            write(folder / f"overwritten-{len(path.parts)}-{path.name}", current, 0o600)
        if original is None:
            path.unlink(missing_ok=True)
        else:
            write(path, original, mode)
    manifest["status"] = "undone"
    write(folder / "manifest.json", json.dumps(manifest, indent=2).encode(), 0o600)
    return [str(p) for p, *_ in plan]
