"""Is each server able to answer, and do the clients match the list?"""
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from . import PlugError, __version__, launch, secrets

INITIALIZE = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "plugonce", "version": __version__}}}


def _stdio(server, timeout):
    argv, env = launch.command_line(server)
    process = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, start_new_session=sys.platform != "win32")
    lines: queue.Queue = queue.Queue()

    def reader():
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    deadline = time.monotonic() + timeout

    def send(message):
        try:
            process.stdin.write((json.dumps(message) + "\n").encode())
            process.stdin.flush()
        except OSError:
            pass

    def answer(number):
        while True:
            line = lines.get(timeout=max(0.01, deadline - time.monotonic()))
            if line is None:
                raise PlugError("the server exited before answering")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == number:
                if "error" in message:
                    raise PlugError("the server returned an error to the handshake")
                result = message.get("result")
                if not isinstance(result, dict):
                    raise PlugError("the server sent an empty or malformed answer")
                return result

    try:
        send(INITIALIZE)
        answer(1)
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        return f"responds, tools: {len(answer(2).get('tools', []))}"
    except queue.Empty:
        raise PlugError(f"no answer within {timeout:g} s") from None
    finally:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        process.wait()
        for pipe in (process.stdin, process.stdout):
            try:
                pipe.close()
            except OSError:
                pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # never forward credentials to another address


def _http(server, timeout):
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "User-Agent": f"plugonce/{__version__}"}
    for name, value in server.headers.items():
        headers[name] = value if isinstance(value, str) else secrets.resolve(value)
    request = urllib.request.Request(server.url, json.dumps(INITIALIZE).encode(), headers, method="POST")
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            return f"answers (HTTP {response.status})"
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return "reachable, the client will need to sign in"
        raise PlugError(f"HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise PlugError(f"cannot connect ({type(exc).__name__})") from None


def check(server, start: bool, timeout: float) -> tuple:
    """(ok, one-line message)."""
    try:
        if start:
            return True, (_http if server.remote else _stdio)(server, timeout)
        for ref in server.refs():
            secrets.resolve(ref)
        if not server.remote and not shutil.which(server.command):
            raise PlugError(f"'{server.command}' was not found on PATH")
        return True, "configured (not started)"
    except PlugError as exc:
        return False, str(exc)
    except OSError as exc:
        return False, f"could not start ({type(exc).__name__})"
