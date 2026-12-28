"""Command line. Nothing is written unless the user passes --write (or runs undo/secret)."""
import argparse
import getpass
import os
import sys
from pathlib import Path

from . import PlugError, __version__, detect, doctor, importer, launch, paths, secrets, serverlist, store, sync
from .clients import CLIENTS


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="plugonce", description="One MCP server list for every AI client. "
                                "Dry run by default; keys stay out of client config files.")
    p.add_argument("--version", action="version", version=f"plugonce {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, help_text, clients=False):
        s = sub.add_parser(name, help=help_text, description=help_text)
        s.add_argument("--list", type=Path, help="server list file (default: the plugonce config folder)")
        if clients:
            s.add_argument("-c", "--client", action="append", choices=list(CLIENTS),
                           help="limit to this client, repeatable (default: every client found)")
        return s

    command("init", "create an empty server list")
    s = command("import", "read servers from your clients into the list", clients=True)
    s.add_argument("--write", action="store_true", help="save to the list (default: only show)")
    s.add_argument("--store-secrets", action="store_true",
                   help="with --write: move plain-text secrets into the OS keychain")
    s = command("apply", "show what would change in each client, then --write it", clients=True)
    s.add_argument("--write", action="store_true", help="really write (backed up, undo with `plugonce undo`)")
    s.add_argument("--adopt", action="append", default=[], metavar="NAME",
                   help="replace a hand-added or hand-edited server of this name")
    s = command("undo", "restore the files as they were before the last write")
    s.add_argument("--force", action="store_true", help="restore even if files changed afterwards")
    s = command("doctor", "check that servers answer and clients match the list", clients=True)
    s.add_argument("--no-start", action="store_true", help="do not start or contact any server")
    s.add_argument("--timeout", type=float, default=30.0, help="seconds per server (default 30)")
    s = command("backups", "list or delete the copies taken before each write")
    s.add_argument("--purge", action="store_true", help="delete them all (old plain-text secrets included)")
    command("clients", "show supported clients and their config files")
    s = command("secret", "keep a value in the OS keychain")
    s.add_argument("action", choices=["set", "rm", "check"])
    s.add_argument("name")
    s = command("run", "start one server with its secrets filled in (clients call this)")
    s.add_argument("server")
    return p


def cmd_init(args, list_path):
    if list_path.exists():
        print(f"{list_path} already exists")
        return 0
    store.write(list_path, serverlist.TEMPLATE.encode())
    print(f"created {list_path}")
    return 0


def cmd_import(args, list_path):
    existing = serverlist.load(list_path) if list_path.exists() else {}
    tables, values, notes = importer.collect(args.client, existing)
    for note in notes:
        print(f"note: {note}")
    if not tables:
        print("nothing new to import")
        return 0
    print(importer.render(tables))
    if values:
        names = ", ".join(sorted(values))
        print(f"{len(values)} plain-text secret(s) found in client files (values not shown): {names}")
    if not args.write:
        print("dry run: nothing written. Add --write to save"
              + (" (and --store-secrets to move the secrets into the keychain)." if values else "."))
        return 0
    with store.lock():
        importer.save(list_path, tables, values, args.store_secrets)
    print(f"wrote {len(tables)} server(s) to {short(list_path)}")
    if values and not args.store_secrets:
        print("secrets were NOT stored. For each name above run: plugonce secret set <name>")
    print("client files are unchanged. Next: plugonce apply")
    return 0


def short(text) -> str:
    home = str(paths.home())
    return str(text).replace(home, "~") if len(home) > 1 else str(text)


def show(plans):
    for plan in plans:
        label = plan.client.label + ("" if plan.client.verified else " [experimental]")
        print(f"{label}  {short(plan.path)}")
        if plan.error:
            print(f"  ! {short(plan.error)}")
        elif not plan.changes:
            print("  up to date")
        else:
            for change in plan.changes:
                print(short("\n".join(sync.describe(change))))


def cmd_apply(args, list_path):
    servers = serverlist.load(list_path)
    with store.lock():
        plans, state = sync.plan_all(servers, list_path.resolve(), args.client, args.adopt)
        if not plans:
            raise PlugError("no supported client found. Name one with --client.")
        show(plans)
        pending = sum(p.writes for p in plans)
        held = sorted({c.name for p in plans for c in p.changes if c.action == "conflict"})
        if held:
            print("\nleft as they are: " + ", ".join(held) + ". To replace them: "
                  + " ".join(f"--adopt {n}" for n in held))
        problems = any(p.error or any(c.action in ("conflict", "missing") for c in p.changes) for p in plans)
        if not args.write:
            print(f"\ndry run: nothing written. {pending} file(s) would change."
                  + (" Run again with --write." if pending else ""))
        else:
            folder = sync.apply(plans, state)
            if pending:
                print(f"\nwrote {pending} file(s). Backup: {short(folder)}\nUndo with: plugonce undo. "
                      "Restart the clients to load the change.")
                if any(c.before and detect.mask(c.before) != c.before for p in plans for c in p.changes
                       if c.action in ("update", "remove")):
                    print("The backup still holds the old plain-text value. Run `plugonce backups --purge` "
                          "when you no longer need to undo, and consider rotating that key.")
            else:
                print("\nno client file needed a change")
    return 1 if problems else 0


def cmd_undo(args, list_path):
    with store.lock():
        restored = store.undo(args.force, sync.revert_entries)
    print("restored:\n" + "\n".join(f"  {p}" for p in restored) if restored else "already as before")
    return 0


def cmd_backups(args, list_path):
    folder = store.backups_dir()
    if args.purge:
        with store.lock():
            print(f"deleted {store.purge_backups()} backup(s); there is nothing to undo now")
        return 0
    found = sorted(f.name for f in folder.iterdir() if f.is_dir()) if folder.is_dir() else []
    print(f"{short(folder)}: {len(found)} backup(s)")
    for name in found:
        print(f"  {name}")
    return 0


def cmd_doctor(args, list_path):
    servers = serverlist.load(list_path)
    failed = 0
    print(f"list: {short(list_path)} ({len(servers)} servers)")
    for server in servers.values():
        ok, message = doctor.check(server, not args.no_start, args.timeout)
        failed += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} {server.name}: {message}")
    plans, _ = sync.plan_all(servers, list_path.resolve(), args.client)
    for plan in plans:
        drift = [f"{c.action} {c.name}" for c in plan.changes
                 if c.action in ("add", "update", "remove", "conflict", "missing")]
        failed += bool(plan.error or drift)
        print(f"  {'FAIL' if plan.error or drift else 'ok  '} {plan.client.id}: "
              + (plan.error or (", ".join(drift) if drift else "matches the list")))
    return 1 if failed else 0


def cmd_clients(args, list_path):
    for client in CLIENTS.values():
        status = "found" if client.detected() else "-"
        level = "verified format" if client.verified else "experimental"
        print(f"{client.id:15} {status:6} {level:16} {client.path()}")
    return 0


def cmd_secret(args, list_path):
    if args.action == "set":
        value = getpass.getpass(f"value for {args.name} (hidden): ") if sys.stdin.isatty() \
            else sys.stdin.readline().rstrip("\r\n")
        serverlist.check_keychain_name(args.name)
        secrets.put(args.name, value)
        print(f"stored '{args.name}' in the OS keychain")
    elif args.action == "rm":
        print("removed" if secrets.delete(args.name) else "no such entry")
    else:
        found = secrets.get(args.name) is not None
        print(f"{args.name}: {'set' if found else 'missing'}")
        return 0 if found else 1
    return 0


def cmd_run(args, list_path):
    servers = serverlist.load(list_path)
    if args.server not in servers:
        raise PlugError(f"'{args.server}' is not in {list_path}")
    return launch.run(servers[args.server])


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # old Windows code pages
    args = parser().parse_args(argv)
    try:
        list_path = paths.guard(args.list or serverlist.default_path())
        return globals()[f"cmd_{args.command}"](args, list_path)
    except PlugError as exc:
        print(f"plugonce: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"plugonce: {exc.strerror or type(exc).__name__}: {exc.filename or ''}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # never print a traceback that might quote file contents
        if os.environ.get("PLUGONCE_DEBUG"):
            raise
        print(f"plugonce: unexpected {type(exc).__name__}; please report it (PLUGONCE_DEBUG=1 shows details)",
              file=sys.stderr)
        return 2
