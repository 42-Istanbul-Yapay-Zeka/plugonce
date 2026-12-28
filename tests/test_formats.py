import os
import sys
import tomllib
import unittest

from tests.support import CLIENTS, Sandbox, paths

from plugonce import PlugError, jsonc, tomlout

LIST = """
[servers.memory]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-memory"]
env = { LOG_LEVEL = "info" }

[servers.docs]
url = "https://example.com/mcp"
"""


class PathsTest(Sandbox):
    def test_every_client_path_stays_in_the_sandbox(self):
        for client in CLIENTS.values():
            self.assertTrue(client.path().is_relative_to(self.home), client.id)

    def test_known_locations(self):
        rel = {c: self.path(c).relative_to(self.home).as_posix() for c in CLIENTS}
        self.assertEqual(rel["claude-code"], ".claude.json")
        self.assertEqual(rel["codex"], ".codex/config.toml")
        self.assertEqual(rel["gemini"], ".gemini/settings.json")
        self.assertEqual(rel["antigravity"], ".gemini/config/mcp_config.json")
        self.assertEqual(rel["cursor"], ".cursor/mcp.json")
        self.assertEqual(rel["copilot"], ".copilot/mcp-config.json")
        base = {"darwin": "Library/Application Support", "win32": "AppData/Roaming"}.get(sys.platform, ".config")
        self.assertEqual(rel["claude-desktop"], f"{base}/Claude/claude_desktop_config.json")
        self.assertEqual(rel["vscode"], f"{base}/Code/User/mcp.json")

    def test_environment_overrides(self):
        os.environ["CODEX_HOME"] = str(self.home / "cx")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.home / "cc")
        self.assertEqual(self.path("codex"), self.home / "cx" / "config.toml")
        self.assertEqual(self.path("claude-code"), self.home / "cc" / ".claude.json")

    def test_guard_refuses_real_home(self):
        real = os.environ["PLUGONCE_FORBIDDEN_HOME"]
        os.environ["CODEX_HOME"] = os.path.join(real, ".codex")
        with self.assertRaises(PlugError):
            self.path("codex")
        os.environ["HOME"] = os.environ["USERPROFILE"] = real
        with self.assertRaises(PlugError):
            paths.config_dir()


class SpellingTest(Sandbox):
    def test_each_client_gets_its_own_dialect(self):
        self.server_list(LIST)
        args = ["apply", "--write"]
        for client in CLIENTS:
            args += ["--client", client]
        code, out = self.run_cli(*args)
        self.assertEqual(code, 0, out)
        for client in CLIENTS:
            local = self.entries(client)["memory"]
            self.assertEqual(local["command"], "npx", client)
            self.assertEqual(local["env"], {"LOG_LEVEL": "info"}, client)
        self.assertEqual(self.entries("claude-code")["docs"], {"type": "http", "url": "https://example.com/mcp"})
        self.assertEqual(self.entries("cursor")["docs"], {"url": "https://example.com/mcp"})
        self.assertEqual(self.entries("gemini")["docs"], {"httpUrl": "https://example.com/mcp"})
        self.assertEqual(self.entries("antigravity")["docs"], {"serverUrl": "https://example.com/mcp"})
        self.assertEqual(self.entries("codex")["docs"], {"url": "https://example.com/mcp"})
        self.assertEqual(self.entries("copilot")["memory"]["tools"], ["*"])
        self.assertNotIn("docs", self.entries("claude-desktop"))
        self.assertIn("local servers only", out)

    def test_round_trip_is_stable(self):
        self.server_list(LIST)
        self.run_cli("apply", "--write", "-c", "codex", "-c", "claude-code")
        first = self.snapshot()
        code, out = self.run_cli("apply", "--write", "-c", "codex", "-c", "claude-code")
        self.assertEqual((code, self.snapshot()), (0, first), out)
        self.assertIn("up to date", out)


class JsoncTest(unittest.TestCase):
    SOURCE = """{
  // my editor settings
  "theme": "dark", /* keep */
  "mcpServers": {
    "mine": { "command": "a" }, // added by hand
    "old": {"command": "b"},
  },
}
"""

    def test_comments_and_trailing_commas_survive(self):
        text = jsonc.set_member(self.SOURCE, ["mcpServers"], "new", {"command": "c"})
        text = jsonc.set_member(text, ["mcpServers"], "old", None)
        for piece in ("// my editor settings", "/* keep */", "// added by hand", '"mine": { "command": "a" }'):
            self.assertIn(piece, text)
        self.assertEqual(sorted(jsonc.loads(text)["mcpServers"]), ["mine", "new"])

    def test_remove_and_add_at_edges(self):
        for source in ('{"mcpServers":{"a":{},"b":{}}}', '{\n  "mcpServers": {\n    "a": {}, // x\n    "b": {}\n  }\n}\n'):
            for name in ("a", "b"):
                got = jsonc.loads(jsonc.set_member(source, ["mcpServers"], name, None))["mcpServers"]
                self.assertEqual(list(got), [n for n in "ab" if n != name])
            added = jsonc.set_member(source, ["mcpServers"], "c", {"command": "x"})
            self.assertEqual(list(jsonc.loads(added)["mcpServers"]), ["a", "b", "c"])
        for source in ("", "{}", '{"mcpServers": {}}', '{"x": 1}'):
            added = jsonc.set_member(source, ["mcpServers"], "c", {"command": "x"})
            self.assertEqual(jsonc.loads(added)["mcpServers"], {"c": {"command": "x"}})

    def test_crlf_is_kept(self):
        source = '{\r\n  "mcpServers": {\r\n    "a": {}\r\n  }\r\n}\r\n'
        added = jsonc.set_member(source, ["mcpServers"], "c", {"command": "x", "args": ["1"]})
        self.assertNotIn("\n", added.replace("\r\n", ""))

    def test_broken_documents_are_refused(self):
        for source in ("{", '{"a": 1} trailing', '{"a" 1}', "[1]", '{"a":1,"a":2}', "{'a': 1}"):
            with self.assertRaises(PlugError, msg=source):
                jsonc.loads(source)


class TomlTest(unittest.TestCase):
    SOURCE = '''# top comment
model = "gpt"
banner = """
[mcp_servers.fake]
"""

[mcp_servers.mine]
command = "a"   # by hand

[mcp_servers.old]
command = "b"
[mcp_servers.old.env]
A = "1"

# about projects
[projects."/srv/app"]
trust_level = "trusted"
'''

    def test_only_the_named_tables_change(self):
        out = tomlout.edit(self.SOURCE, {"old": {"command": "c", "env": {"B": "2"}}, "new": {"command": "d"}})
        data = tomllib.loads(out)
        self.assertEqual(data["mcp_servers"]["old"], {"command": "c", "env": {"B": "2"}})
        self.assertEqual(data["mcp_servers"]["new"], {"command": "d"})
        self.assertEqual(data["banner"], "[mcp_servers.fake]\n")
        for piece in ("# top comment", 'command = "a"   # by hand', "# about projects\n[projects."):
            self.assertIn(piece, out)

    def test_remove(self):
        data = tomllib.loads(tomlout.edit(self.SOURCE, {"old": None}))
        self.assertEqual(list(data["mcp_servers"]), ["mine"])
        self.assertIn("projects", data)

    def test_unusual_layout_is_refused_not_mangled(self):
        codex = CLIENTS["codex"]
        for source in ('mcp_servers = { a = { command = "x" } }\n', '[mcp_servers]\nb.command = "x"\n'):
            with self.assertRaises(PlugError, msg=source):
                codex.edit(source, {"b": {"command": "y"}})


if __name__ == "__main__":
    unittest.main()
