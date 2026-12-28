"""Every test runs inside a throw-away HOME. Nothing here can reach a real config file."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from plugonce import paths  # noqa: E402
from plugonce.cli import main  # noqa: E402
from plugonce.clients import CLIENTS  # noqa: E402

REAL_HOME = str(Path.home())
FAKE_SERVER = str(Path(__file__).with_name("fake_server.py"))
# A value shaped like a token but obviously fake; assembled so scanners do not flag the file.
TOKEN = "ghp_" + "EXAMPLEonlyNOTaREALtoken0123456789"
SCRUB = ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "COPILOT_HOME", "XDG_CONFIG_HOME", "PLUGONCE_HOME",
         "APPDATA", "LOCALAPPDATA", "PLUGONCE_TEST_KEYCHAIN")


class Sandbox(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name).resolve()
        env = {k: v for k, v in os.environ.items() if k not in SCRUB}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), PLUGONCE_TEST="1",
                   PLUGONCE_FORBIDDEN_HOME=REAL_HOME, PLUGONCE_BIN=str(self.home / "bin" / "plugonce"),
                   PYTHONPATH=str(SRC))
        if sys.platform == "win32":
            env.update(APPDATA=str(self.home / "AppData" / "Roaming"),
                       LOCALAPPDATA=str(self.home / "AppData" / "Local"))
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual(paths.home().resolve(), self.home)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(list(argv))
        return code, out.getvalue()

    def path(self, client) -> Path:
        return CLIENTS[client].path()

    def put(self, path: Path, text: str, mode=None) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        if mode is not None:
            os.chmod(path, mode)
        return path

    def server_list(self, text: str) -> Path:
        return self.put(paths.config_dir() / "servers.toml", text)

    def entries(self, client) -> dict:
        adapter = CLIENTS[client]
        return adapter.entries(adapter.parse(self.path(client).read_text(encoding="utf-8")))

    def snapshot(self) -> dict:
        skip = paths.config_dir() / "backups"
        return {str(p.relative_to(self.home)): p.read_bytes()
                for p in self.home.rglob("*") if p.is_file() and skip not in p.parents}

    def toml_str(self, value: str) -> str:
        return json.dumps(value)
