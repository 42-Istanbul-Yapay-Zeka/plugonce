"""`plugonce run <server>`: fill in the secrets and become the real server."""
import os
import shutil
import subprocess
import sys

from . import PlugError, secrets
from .serverlist import Ref


def command_line(server) -> tuple:
    """(argv, environment) with every reference resolved, in memory only."""
    def plain(item):
        return secrets.resolve(item) if isinstance(item, Ref) else item

    env = dict(os.environ)
    env.update({k: plain(v) for k, v in server.env.items()})
    program = shutil.which(server.command, path=env.get("PATH")) or shutil.which(server.command)
    if not program:
        raise PlugError(f"'{server.command}' was not found on PATH. Apps started from the dock or menu "
                        f"may have a shorter PATH; use an absolute path in the list.")
    return [program, *(plain(a) for a in server.args)], env


def run(server) -> int:
    if server.remote:
        raise PlugError(f"'{server.name}' is remote; clients connect to it directly")
    argv, env = command_line(server)
    if sys.platform != "win32":
        os.execve(argv[0], argv, env)  # never returns; stdin/stdout go straight to the server
    return subprocess.run(argv, env=env).returncode
