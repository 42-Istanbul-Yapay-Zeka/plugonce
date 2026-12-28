import json
import os
import stat
import subprocess
import sys
import unittest
from unittest import mock

from tests.support import FAKE_SERVER, TOKEN, Sandbox, paths

from plugonce import detect, secrets, store

HAND = '{\n  "numStartups": 4,\n  "mcpServers": {\n    "hand": {"command": "mine"}\n  }\n}\n'
LIST = '[servers.a]\ncommand = "one"\n'


class OwnershipTest(Sandbox):
    def test_dry_run_writes_nothing(self):
        self.server_list(LIST)
        self.put(self.path("claude-code"), HAND)
        before = self.snapshot()
        code, out = self.run_cli("apply")
        self.assertEqual((code, self.snapshot()), (0, before), out)
        self.assertIn("dry run", out)
        self.assertIn("+ a", out)

    def test_hand_added_servers_are_never_touched(self):
        self.server_list(LIST)
        self.put(self.path("claude-code"), HAND)
        self.run_cli("apply", "--write")
        self.server_list("")
        code, out = self.run_cli("apply", "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.entries("claude-code"), {"hand": {"command": "mine"}})

    def test_same_name_is_a_conflict_until_adopted(self):
        self.server_list('[servers.hand]\ncommand = "theirs"\n')
        self.put(self.path("claude-code"), HAND)
        code, out = self.run_cli("apply", "--write")
        self.assertEqual(code, 1, out)
        self.assertEqual(self.entries("claude-code")["hand"], {"command": "mine"})
        code, out = self.run_cli("apply", "--write", "--adopt", "hand")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.entries("claude-code")["hand"]["command"], "theirs")

    def test_hand_edit_of_managed_entry_is_respected_and_extra_keys_kept(self):
        self.server_list(LIST)
        self.put(self.path("cursor"), "{}")
        self.run_cli("apply", "--write")
        path = self.path("cursor")
        data = json.loads(path.read_text())
        data["mcpServers"]["a"]["timeout"] = 5  # a key plugonce does not manage
        path.write_text(json.dumps(data))
        self.server_list('[servers.a]\ncommand = "two"\n')
        code, out = self.run_cli("apply", "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.entries("cursor")["a"], {"timeout": 5, "type": "stdio", "command": "two"})
        data = json.loads(path.read_text())
        data["mcpServers"]["a"]["command"] = "edited"
        path.write_text(json.dumps(data))
        code, out = self.run_cli("apply", "--write")
        self.assertEqual(code, 1, out)
        self.assertEqual(self.entries("cursor")["a"]["command"], "edited")


class UndoTest(Sandbox):
    def test_undo_restores_bytes_and_removes_new_files(self):
        self.server_list(LIST)
        self.put(self.path("claude-code"), HAND)
        (self.home / ".cursor").mkdir()
        before = self.snapshot()
        self.run_cli("apply", "--write")
        self.assertTrue(self.path("cursor").exists())
        code, out = self.run_cli("undo")
        self.assertEqual((code, self.snapshot()), (0, before), out)
        self.assertEqual(self.run_cli("undo")[0], 2)

    def test_undo_will_not_clobber_later_edits(self):
        self.server_list(LIST)
        self.put(self.path("claude-code"), HAND)
        self.run_cli("apply", "--write")
        self.path("claude-code").write_text('{"later": true}')
        code, out = self.run_cli("undo")
        self.assertEqual(code, 2, out)
        self.assertEqual(self.path("claude-code").read_text(), '{"later": true}')
        self.assertEqual(self.run_cli("undo", "--force")[0], 0)
        self.assertEqual(self.path("claude-code").read_text(), HAND)

    def _fail_on(self, name, error):
        real = os.replace

        def replace(src, dst):
            if os.path.basename(dst) == name:
                raise error
            return real(src, dst)

        return mock.patch("os.replace", replace)

    def test_failure_half_way_rolls_back(self):
        self.server_list(LIST)
        self.put(self.path("claude-code"), HAND)
        self.put(self.path("cursor"), "{}")
        before = self.snapshot()
        with self._fail_on("mcp.json", OSError(28, "disk full")):
            code, out = self.run_cli("apply", "--write")
        self.assertEqual((code, self.snapshot()), (2, before), out)
        leftovers = [p for p in self.home.rglob(".plugonce-*")]
        self.assertEqual(leftovers, [])

    def test_killed_half_way_can_still_be_undone(self):
        self.server_list(LIST)
        first = self.put(self.path("claude-code"), HAND)
        second = self.put(self.path("cursor"), "{}")
        code = (
            "import os, sys\n"
            "real = os.replace\n"
            "def replace(a, b):\n"
            "    if os.path.basename(b) == 'mcp.json': os._exit(9)\n"
            "    real(a, b)\n"
            "os.replace = replace\n"
            "from plugonce.cli import main\n"
            "main(['apply', '--write'])\n"
        )
        run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 9, run.stderr)
        self.assertNotEqual(first.read_text(), HAND)  # half done: first written, second not
        self.assertEqual(second.read_text(), "{}")
        (paths.config_dir() / "lock").unlink()
        code, out = self.run_cli("undo")
        self.assertEqual(code, 0, out)
        self.assertEqual((first.read_text(), second.read_text()), (HAND, "{}"))

    def test_file_changed_between_plan_and_write(self):
        path = self.put(self.path("claude-code"), HAND)
        with self.assertRaises(Exception):
            store.commit([(path, b"stale", b"{}")])
        self.assertEqual(path.read_text(), HAND)


class BrokenFilesTest(Sandbox):
    def test_broken_client_file_is_left_alone_and_others_proceed(self):
        self.server_list(LIST)
        broken = self.put(self.path("claude-code"), '{"mcpServers": ')
        bad_toml = self.put(self.path("codex"), "model = \n")
        self.put(self.path("cursor"), "{}")
        code, out = self.run_cli("apply", "--write")
        self.assertEqual(code, 1, out)
        self.assertEqual(broken.read_text(), '{"mcpServers": ')
        self.assertEqual(bad_toml.read_text(), "model = \n")
        self.assertIn("a", self.entries("cursor"))

    def test_wrong_shapes_are_refused(self):
        self.server_list(LIST)
        for text in ('{"mcpServers": []}', '{"mcpServers": {"x": "y"}}', "[]"):
            path = self.put(self.path("cursor"), text)
            self.assertEqual(self.run_cli("apply", "--write")[0], 1, text)
            self.assertEqual(path.read_text(), text)

    def test_broken_list_is_a_clear_error(self):
        for text in ("[servers.a\n", '[servers."bad name"]\ncommand="x"\n', "[servers.a]\nnope = 1\n",
                     '[servers.a]\ncommand="x"\nurl="https://e.com"\n'):
            self.server_list(text)
            code, out = self.run_cli("apply")
            self.assertEqual(code, 2, out)


@unittest.skipIf(sys.platform == "win32", "POSIX permissions")
class PermissionTest(Sandbox):
    def mode(self, path):
        return stat.S_IMODE(path.stat().st_mode)

    def test_existing_mode_is_kept_and_new_files_are_private(self):
        self.server_list(LIST)
        self.put(self.path("claude-code"), HAND, 0o600)
        self.put(self.path("cursor"), "{}", 0o640)
        (self.home / ".copilot").mkdir()
        self.run_cli("apply", "--write")
        self.assertEqual(self.mode(self.path("claude-code")), 0o600)
        self.assertEqual(self.mode(self.path("cursor")), 0o640)
        self.assertEqual(self.mode(self.path("copilot")), 0o600)
        for backup in store.backups_dir().rglob("*"):
            self.assertEqual(self.mode(backup), 0o700 if backup.is_dir() else 0o600, backup)

    def test_symlinked_config_stays_a_symlink(self):
        self.server_list(LIST)
        real = self.put(self.home / "dotfiles" / "mcp.json", "{}")
        link = self.path("cursor")
        link.parent.mkdir()
        link.symlink_to(real)
        self.run_cli("apply", "--write")
        self.assertTrue(link.is_symlink())
        self.assertIn('"a"', real.read_text())


class SecretTest(Sandbox):
    def test_plain_text_secrets_are_refused(self):
        cases = [
            f'[servers.a]\ncommand="x"\nenv = {{ GITHUB_PERSONAL_ACCESS_TOKEN = "{TOKEN}" }}\n',
            '[servers.a]\ncommand="x"\nenv = { API_KEY = "abc123def456" }\n',
            f'[servers.a]\ncommand="x"\nargs = ["--token={TOKEN}"]\n',
            '[servers.a]\ncommand="x"\nargs = ["--api-key", "abc123def456"]\n',
            f'[servers.a]\nurl="https://e.com/mcp?access_token={TOKEN}"\n',
            '[servers.a]\nurl="https://user:hunter2@e.com/mcp"\n',
            f'[servers.a]\nurl="https://e.com/mcp"\nheaders = {{ Authorization = "Bearer {TOKEN}" }}\n',
        ]
        for text in cases:
            self.server_list(text)
            self.put(self.path("cursor"), "{}")
            code, out = self.run_cli("apply", "--write")
            self.assertEqual(code, 2, text)
            self.assertNotIn(TOKEN, out)
            self.assertEqual(self.path("cursor").read_text(), "{}")

    def test_ordinary_values_are_not_refused(self):
        self.server_list('[servers.a]\ncommand="x"\nargs=["--max-tokens", "100"]\n'
                         'env = { MAX_TOKENS = "4000", TOKENIZER = "cl100k", SSH_KEY_PATH = "~/.ssh/id" }\n')
        self.put(self.path("cursor"), "{}")
        self.assertEqual(self.run_cli("apply", "--write")[0], 0)

    def test_value_never_reaches_a_client_file_or_the_terminal(self):
        secrets.put("gh", TOKEN)
        os.environ["MY_TOKEN"] = TOKEN
        self.server_list('[servers.a]\ncommand="x"\nenv = { T = { keychain = "gh" }, U = { env = "MY_TOKEN" } }\n')
        for client in ("claude-code", "codex", "gemini", "antigravity", "cursor"):
            self.put(self.path(client), "" if client == "codex" else "{}")
        code, out = self.run_cli("apply", "--write")
        self.assertEqual(code, 0, out)
        self.assertNotIn(TOKEN, out)
        for client in ("claude-code", "codex", "gemini", "antigravity", "cursor"):
            self.assertNotIn(TOKEN, self.path(client).read_text(), client)
            self.assertEqual(self.entries(client)["a"]["args"][-1], "a")
        self.assertEqual(self.entries("codex")["a"]["env_vars"], ["MY_TOKEN"])
        self.assertEqual(self.entries("gemini")["a"]["env"], {"MY_TOKEN": "${MY_TOKEN}"})

    def test_secrets_in_existing_entries_are_masked_in_the_diff(self):
        self.put(self.path("cursor"), json.dumps({"mcpServers": {"a": {
            "command": "old", "env": {"X": TOKEN}, "args": [f"--token={TOKEN}"]}}}))
        self.server_list(LIST)
        code, out = self.run_cli("apply", "--adopt", "a")
        self.assertIn("~ a", out)
        self.assertNotIn(TOKEN, out)

    def test_remote_headers(self):
        self.server_list('[servers.r]\nurl="https://e.com/mcp"\n'
                         'headers = { Authorization = { env = "R_TOKEN", prefix = "Bearer " } }\n')
        for client in ("claude-code", "codex", "cursor", "antigravity"):
            self.put(self.path(client), "" if client == "codex" else "{}")
        code, out = self.run_cli("apply", "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.entries("claude-code")["r"]["headers"]["Authorization"], "Bearer ${R_TOKEN}")
        self.assertEqual(self.entries("cursor")["r"]["headers"]["Authorization"], "Bearer ${env:R_TOKEN}")
        self.assertEqual(self.entries("codex")["r"]["bearer_token_env_var"], "R_TOKEN")
        self.assertEqual(json.loads(self.path("antigravity").read_text()), {})

    def test_test_keychain_is_unreachable_outside_tests(self):
        del os.environ["PLUGONCE_TEST"]
        self.assertNotIsInstance(secrets.backend(), secrets.TestStore)

    def test_detector(self):
        self.assertTrue(detect.looks_secret("Authorization", "Bearer abcdefghijklmnop"))
        self.assertFalse(detect.looks_secret("Authorization", "Bearer ${TOKEN}"))
        self.assertFalse(detect.url_secret("https://e.com/mcp?project=1"))


class AdoptTest(Sandbox):
    def test_identical_hand_entry_is_adopted_without_rewriting(self):
        self.server_list(LIST)
        text = '{"mcpServers": {"a": {"command": "one", "args": []}}}'
        path = self.put(self.path("claude-code"), text)
        code, out = self.run_cli("apply", "--write")
        self.assertEqual((code, path.read_text()), (0, text), out)
        self.assertIn("now managed", out)
        self.assertEqual(self.run_cli("undo")[0], 2)  # nothing was written to a client

    def test_undo_after_a_later_adoption_still_works(self):
        self.server_list(LIST)
        self.put(self.path("claude-code"), HAND)
        self.run_cli("apply", "--write")
        self.put(self.path("cursor"), '{"mcpServers": {"a": {"command": "one"}}}')
        self.run_cli("apply", "--write")
        code, out = self.run_cli("undo")
        self.assertEqual((code, self.path("claude-code").read_text()), (0, HAND), out)

    def test_editor_placeholders_are_not_imported_as_secrets(self):
        self.put(self.path("cursor"), '{"mcpServers": {"v": {"command": "x", "env": {"API_KEY": "${input:key}"}}}}')
        code, out = self.run_cli("import", "--write", "--store-secrets")
        self.assertIn("cannot translate", out)
        self.assertEqual(secrets.backend()._load(), {})


class ImportAndRunTest(Sandbox):
    def seed(self):
        self.put(self.path("claude-code"), json.dumps({"mcpServers": {
            "github": {"type": "stdio", "command": "gh-server", "env": {"GITHUB_TOKEN": TOKEN}},
            "docs": {"type": "http", "url": "https://example.com/mcp"}}}))
        self.put(self.path("codex"), '[mcp_servers.fs]\ncommand = "npx"\nargs = ["-y", "x"]\n'
                                     'env_vars = ["HOME_DIR"]\n')

    def test_import_is_dry_by_default_and_moves_secrets_on_request(self):
        self.seed()
        before = self.snapshot()
        code, out = self.run_cli("import")
        self.assertEqual((code, self.snapshot()), (0, before), out)
        self.assertNotIn(TOKEN, out)
        code, out = self.run_cli("import", "--write", "--store-secrets")
        self.assertEqual(code, 0, out)
        text = (paths.config_dir() / "servers.toml").read_text()
        self.assertNotIn(TOKEN, text)
        self.assertEqual(secrets.get("github.GITHUB_TOKEN"), TOKEN)
        for name in ("github", "docs", "fs"):
            self.assertIn(f"[servers.{name}]", text)
        # Applying after import replaces the plain token with the launcher, once adopted.
        code, out = self.run_cli("apply", "--write", "--adopt", "github", "--adopt", "fs")
        self.assertEqual(code, 0, out)
        self.assertNotIn(TOKEN, self.path("claude-code").read_text())
        self.assertNotIn(TOKEN, out)

    def test_backups_can_be_purged(self):
        self.seed()
        self.run_cli("import", "--write", "--store-secrets")
        code, out = self.run_cli("apply", "--write", "--adopt", "github", "--adopt", "fs")
        self.assertIn("backups --purge", out)
        self.assertIn(TOKEN.encode(), b"".join(p.read_bytes() for p in store.backups_dir().rglob("*.orig")))
        self.assertEqual(self.run_cli("backups", "--purge")[0], 0)
        leftovers = [p for p in self.home.rglob("*") if p.is_file() and TOKEN.encode() in p.read_bytes()
                     and p.name != ".test-keychain.json"]
        self.assertEqual(leftovers, [])

    def test_doctor_runs_the_launcher_with_the_secret(self):
        secrets.put("fake", "s3cret-value")
        python, script = self.toml_str(sys.executable), self.toml_str(FAKE_SERVER)
        self.server_list(f'[servers.a]\ncommand = {python}\nargs = [{script}]\n'
                         'env = { FAKE_TOKEN = { keychain = "fake" }, NEED = "s3cret-value", '
                         'not_used = "" }\nnot_secret = ["NEED"]\n')
        code, out = self.run_cli("doctor", "--timeout", "15")
        self.assertIn("tools: 1", out)
        self.assertNotIn("s3cret-value", out)
        run = subprocess.run([sys.executable, "-m", "plugonce", "run", "--list",
                              str(paths.config_dir() / "servers.toml"), "a"],
                             input='{"jsonrpc":"2.0","id":1,"method":"initialize"}\n',
                             capture_output=True, text=True, timeout=30)
        self.assertIn('"serverInfo"', run.stdout, run.stderr)

    def test_doctor_reports_missing_secret_and_program(self):
        self.server_list('[servers.a]\ncommand="definitely-not-here"\n'
                         '[servers.b]\ncommand="x"\nenv={ T = { keychain = "nope" } }\n')
        code, out = self.run_cli("doctor")
        self.assertEqual(code, 1, out)
        self.assertIn("secret set nope", out)
        self.assertIn("not found on PATH", out)


if __name__ == "__main__":
    unittest.main()
