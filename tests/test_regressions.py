"""Defects found by a fresh-eyes review before 0.1.0; each one stays fixed."""
import json
import os
import sys
import unittest

from tests.support import TOKEN, Sandbox, paths

from plugonce import detect, jsonc, secrets, sync

A = "ghp_" + "A" * 30
B = "sk-" + "B" * 30


class ImportRegressions(Sandbox):
    def claude(self, servers):
        return self.put(self.path("claude-code"), json.dumps({"mcpServers": servers}))

    def listed(self):
        return (paths.config_dir() / "servers.toml").read_text()

    def test_two_header_secrets_are_both_kept(self):
        self.claude({"s": {"command": "npx", "args": [
            "mcp-remote", "u", "--header", f"Authorization: Bearer {A}", "--header", f"X-Key: {B}"]}})
        code, out = self.run_cli("import", "--write", "--store-secrets")
        self.assertEqual(sorted(secrets.backend()._load().values()), sorted([A, B]), out)
        self.assertIn('prefix = "Authorization: Bearer "', self.listed())
        self.assertIn('prefix = "X-Key: "', self.listed())

    def test_same_label_twice_gets_two_names(self):
        self.claude({"s": {"command": "x", "args": ["--token", A, "--token", B]}})
        self.run_cli("import", "--write", "--store-secrets")
        self.assertEqual(sorted(secrets.backend()._load()), ["s.token", "s.token-2"])

    def test_a_secret_never_becomes_a_name(self):
        self.claude({"s": {"command": "x", "args": ["x", "postgres://admin:hunter2pw@db/x", B]}})
        code, out = self.run_cli("import", "--write", "--store-secrets")
        self.assertNotIn("hunter2pw", out + self.listed())

    def test_disabled_sse_and_cwd_entries_are_not_spread(self):
        self.claude({"sse": {"type": "sse", "url": "https://e.com/sse"},
                     "dir": {"command": "x", "cwd": "/srv"}})
        self.put(self.path("codex"), '[mcp_servers.off]\ncommand = "x"\nenabled = false\n')
        self.put(self.path("gemini"), '{"mcpServers": {"old": {"url": "https://e.com/sse"}}}')
        code, out = self.run_cli("import")
        self.assertIn("nothing new to import", out)
        self.assertEqual(out.count("skipped"), 4, out)

    def test_launcher_is_not_written_without_its_key(self):
        path = self.claude({"g": {"command": "x", "env": {"API_KEY": TOKEN}}})
        before = path.read_text()
        self.run_cli("import", "--write")
        code, out = self.run_cli("apply", "--write", "--adopt", "g")
        self.assertEqual((code, path.read_text()), (1, before), out)
        self.assertIn("plugonce secret set g.API_KEY", out)


class DetectionRegressions(Sandbox):
    def test_missed_shapes_are_now_secrets(self):
        cases = [("OPENAI_KEY", "abcdef123456"), ("STRIPE", "sk_live_" + "a1" * 12), ("apiToken", "abcdef123456"),
                 ("AWS_SECRET_ACCESS_KEY", "/Kd9+abcDEF/ghiJKL"), ("X", "redis://:hunter2@host:6379"),
                 ("API_TOKEN", "${X:-" + A + "}")]
        for name, value in cases:
            self.assertTrue(detect.looks_secret(name, value), name)
        self.assertEqual(detect.secret_args(["--accessToken", "abcdef123456"]), [1])
        self.assertTrue(detect.url_secret("https://e.com/s/Zm9vYmFyQmF6UXV4MTIzNDU2Nzg5MGFiY2RlZg/mcp"))
        self.assertFalse(detect.looks_secret("SSH_KEY", "/home/me/.ssh/id"))

    def test_references_cannot_smuggle_a_token(self):
        for value in (f'{{ env = "X", prefix = "Bearer {A}" }}', f'{{ env = "{A}" }}', f'{{ keychain = "{A}" }}'):
            self.server_list(f'[servers.a]\ncommand="x"\nenv={{ T = {value} }}\n')
            code, out = self.run_cli("apply", "-c", "cursor", "--write")
            self.assertEqual(code, 2, value)
            self.assertNotIn(A, out)


class RobustnessRegressions(Sandbox):
    def test_wrong_types_are_messages_not_tracebacks(self):
        for text in ('clients=5', 'not_secret=5'):
            self.server_list(f'[servers.a]\ncommand="x"\n{text}\n')
            self.assertIn("must be a list", self.run_cli("apply")[1])
        self.server_list('[servers.a]\nurl="http://[bad"\n')
        self.assertIn("not a valid address", self.run_cli("apply")[1])
        self.server_list('[servers.a]\ncommand="x"\n')
        self.put(paths.config_dir() / "state.json", '{"clients": {"claude-code": []}}')
        self.assertIn("is damaged", self.run_cli("apply", "-c", "cursor")[1])

    def test_another_list_does_not_remove_this_ones_servers(self):
        self.server_list('[servers.a]\ncommand="x"\n')
        self.run_cli("apply", "-c", "cursor", "--write")
        other = self.put(self.home / "other.toml", '[servers.b]\ncommand="y"\n')
        self.run_cli("apply", "-c", "cursor", "--list", str(other), "--write")
        self.assertEqual(sorted(self.entries("cursor")), ["a", "b"])
        self.server_list("")
        self.run_cli("apply", "-c", "cursor", "--write")
        self.assertEqual(sorted(self.entries("cursor")), ["b"])

    def test_undo_survives_the_client_rewriting_its_file(self):
        self.server_list('[servers.a]\ncommand="x"\n')
        path = self.put(self.path("claude-code"), '{"n": 1}')
        self.run_cli("apply", "--write")
        data = json.loads(path.read_text())
        data["n"] = 2  # the client saved its own state
        path.write_text(json.dumps(data))
        code, out = self.run_cli("undo")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(path.read_text()), {"n": 2, "mcpServers": {}})

    def test_read_only_file_is_left_alone(self):
        self.server_list('[servers.a]\ncommand="x"\n')
        path = self.put(self.path("cursor"), "{}", 0o400)
        code, out = self.run_cli("apply", "--write")
        os.chmod(path, 0o600)
        self.assertEqual((code, path.read_text()), (1, "{}"), out)

    def test_temporary_install_is_refused_wherever_the_cache_is(self):
        os.environ["PLUGONCE_BIN"] = ""
        sys_argv, sys.argv = sys.argv, [str(self.home / "mycache" / "archive-v0" / "ab" / "bin" / "plugonce")]
        try:
            with self.assertRaisesRegex(Exception, "temporary cache"):
                sync.launcher_command()
        finally:
            sys.argv = sys_argv

    def test_very_long_string_parses(self):
        self.assertEqual(len(jsonc.loads('{"a": "' + "x\\n" * 2_000_000 + '"}')["a"]), 4_000_000)

    def test_malformed_server_answer(self):
        script = self.put(self.home / "bad.py", 'import json,sys\nsys.stdin.readline()\n'
                          'print(json.dumps({"id":1,"result":None}), flush=True)\n')
        self.server_list(f'[servers.a]\ncommand={self.toml_str(sys.executable)}\nargs=[{self.toml_str(str(script))}]\n')
        code, out = self.run_cli("doctor", "--timeout", "10")
        self.assertIn("malformed answer", out)


if __name__ == "__main__":
    unittest.main()
