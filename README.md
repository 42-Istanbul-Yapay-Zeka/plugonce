# plugonce

**Add an MCP server once. Use it in every AI client. Keep your API keys out of their config files.**

[Türkçe](README.tr.md)

If you use Claude Code, Codex, Gemini CLI and Cursor side by side, each one keeps its own list of
[MCP](https://modelcontextprotocol.io) servers, in its own format, often with a token pasted in as plain text.
plugonce keeps one list and writes it into each client. A server that needs a key is started through
`plugonce run`, which reads the key from your operating system's keychain at that moment.

```console
$ plugonce import --write --store-secrets
1 plain-text secret(s) found in client files (values not shown): github.GITHUB_PERSONAL_ACCESS_TOKEN
wrote 2 server(s) to ~/.config/plugonce/servers.toml
client files are unchanged. Next: plugonce apply

$ plugonce apply
Claude Code  ~/.claude.json
  ! github  (conflict: added by hand; use --adopt github to replace it)
  = memory  (adopt: already identical, now managed)
Codex CLI  ~/.codex/config.toml
  + github  (add)
      + command: "~/.local/bin/plugonce"
      + args: ["run", "--list", "~/.config/plugonce/servers.toml", "github"]
  + memory  (add)
      ...
left as they are: github. To replace them: --adopt github

dry run: nothing written. 2 file(s) would change. Run again with --write.

$ plugonce apply --write --adopt github
Claude Code  ~/.claude.json
  ~ github  (update)
      - command: "docker"
      + command: "~/.local/bin/plugonce"
      - env: {"GITHUB_PERSONAL_ACCESS_TOKEN": "****"}
      ...
wrote 3 file(s). Backup: ~/.config/plugonce/backups/20261228-215109-746877
Undo with: plugonce undo. Restart the clients to load the change.
The backup still holds the old plain-text value. Run `plugonce backups --purge` when you no longer need to undo, and consider rotating that key.
```

<sub>Real output, shortened where you see `...`, captured in a throw-away home directory with a made-up token.</sub>

## Install

Needs Python 3.11 or newer. No third-party packages. Not published to PyPI; install from GitHub:

```sh
uv tool install git+https://github.com/42-Istanbul-Yapay-Zeka/plugonce
# or
pipx install git+https://github.com/42-Istanbul-Yapay-Zeka/plugonce
```

Use a permanent install, not `uvx` or `pipx run`: clients have to be able to start plugonce later.

## Start in three commands

```sh
plugonce import --write --store-secrets   # collect what your clients already have
plugonce apply                            # see exactly what would change
plugonce apply --write                    # do it
```

Entries you already had that differ from the list (for example the ones still holding a plain-text key) are
reported and left alone. Replace them with `plugonce apply --write --adopt NAME`.

Starting from nothing? `plugonce init`, edit the file it prints, then `plugonce apply`.

## The list

`~/.config/plugonce/servers.toml` (`%APPDATA%\plugonce\servers.toml` on Windows):

```toml
[servers.memory]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-memory"]

[servers.github]
command = "docker"
args = ["run", "-i", "--rm", "-e", "GITHUB_PERSONAL_ACCESS_TOKEN", "ghcr.io/github/github-mcp-server"]
env = { GITHUB_PERSONAL_ACCESS_TOKEN = { keychain = "github-token" } }

[servers.github-remote]
url = "https://api.githubcopilot.com/mcp/"
headers = { Authorization = { env = "GITHUB_PAT", prefix = "Bearer " } }
clients = ["claude-code", "cursor", "codex"]   # default: every client
```

Store a key with `plugonce secret set github-token` (hidden prompt).

## How it works

- `apply` is a dry run. It prints a per-server diff and masks sensitive values.
- plugonce remembers which entries it wrote. Servers you added by hand, and managed entries you edited
  by hand, are reported and left alone until you say `--adopt NAME`.
- A hand-added entry that already matches the list is adopted as it is. From then on, removing it from the
  list removes it from the client.
- Removing a server from the list removes the entries plugonce wrote.
- JSON files keep their comments, order and formatting; only the changed entries are rewritten.
  In `config.toml` only the affected `[mcp_servers.*]` tables are rewritten. After editing, plugonce parses
  the result and refuses to save if anything else would differ.
- Every write is backed up first. `plugonce undo` restores the last one. If a client rewrote its file since
  (Claude Code does often), only the entries plugonce touched are put back; if you changed those, it stops.
- Disabled, SSE and `cwd` entries are not imported, and a server whose keychain entry is missing is not written.
- A server with a `{ keychain }` or `{ env }` value appears in the client as `plugonce run ...`.
  A server without one is written natively and keeps working if you uninstall plugonce.
- `plugonce doctor` starts each server, performs the MCP handshake and reports drift between the list and
  the clients. `--no-start` skips starting anything.

## Supported clients

| Id | Client | File | How it was checked |
|---|---|---|---|
| `claude-code` | Claude Code (user scope) | `~/.claude.json` | the client connected to the written servers |
| `gemini` | Gemini CLI 0.31 | `~/.gemini/settings.json` | the client connected to the written servers |
| `codex` | Codex CLI | `~/.codex/config.toml` | the client listed the written servers |
| `antigravity` | Antigravity (`agy` CLI) | `~/.gemini/config/mcp_config.json` | the client listed the written servers |
| `claude-desktop` | Claude Desktop | `claude_desktop_config.json` | official docs only |
| `cursor` | Cursor | `~/.cursor/mcp.json` | official docs only |
| `copilot` | VS Code (Copilot agent) and Copilot CLI | `~/.copilot/mcp-config.json` | official docs only |
| `vscode` | VS Code user `mcp.json` | `Code/User/mcp.json` | **experimental**: VS Code calls this format deprecated |

`plugonce clients` prints the exact paths on your machine. plugonce only writes to clients it finds;
`-c NAME` forces one. Client checks were run on macOS in December 2026. **Linux and Windows are written for
and covered by the CI workflow, but have not yet been tried on a real machine.**

## Remote servers and keys

A client connects to a remote server itself, so plugonce cannot slip a keychain value into the request.
`{ env = "VAR" }` headers work where the client documents a syntax for it (Claude Code, Cursor, Codex, VS Code
legacy); other clients are skipped with a message. To use a keychain value everywhere, run the remote server
as a local bridge with the third-party [`mcp-remote`](https://www.npmjs.com/package/mcp-remote) package:

```toml
[servers.example]
command = "npx"
args = ["-y", "mcp-remote", "https://example.com/mcp", "--header", "Authorization:${AUTH_HEADER}"]
env = { AUTH_HEADER = { keychain = "example-token", prefix = "Bearer " } }
```

## Security

- A value that looks like a credential is rejected if written as plain text in the list.
  Detection is by name and shape and can miss things; false alarms go in `not_secret = ["NAME"]`.
- Keys are stored with macOS Keychain, Windows Credential Manager or Linux Secret Service (`secret-tool`).
- **Backups are exact copies.** If a client file held a plain-text key before, the backup holds it too
  (owner-only permissions). `plugonce backups --purge` deletes them. Rotate keys that sat in plain text.
- The keychain protects keys at rest. Any program running as you can still ask the keychain or read the
  environment of a running server. See [SECURITY.md](SECURITY.md).

## Known limits

- Apps started from the dock or menu may have a shorter `PATH` than your terminal. Use an absolute
  `command` if `doctor` passes but the app cannot start a server.
- On Windows some clients need `command = "cmd"`, `args = ["/c", "npx", ...]`.
- Project-level config files are not managed, only user-level ones.
- Comments inside a `[mcp_servers.*]` table that plugonce rewrites are lost.
- Secret detection is a heuristic. Read the dry run before you write.

## Other tools, honestly

Syncing MCP config is a crowded space. If you want skills, rules and many more clients, use one of these
instead (as of December 2026, from their documentation):

| Tool | Strong at | Where plugonce differs |
|---|---|---|
| [skillshare](https://github.com/runkids/skillshare) | skills, agents, MCP, hooks; many clients; dry run, backups, dashboard | where a client cannot read variable references, a credential cannot be configured; plugonce starts the server through a keychain launcher |
| [agentsync](https://github.com/spxrogers/agentsync) | 30+ agents, encrypted vault, drift handling, revert | resolves secrets into the client's file when applying |
| [mcp-sync](https://github.com/zeyadsobh/mcp-sync) | keychain storage, two-way merge, background watcher | writes literal values for clients that need them |
| [add-mcp](https://github.com/neon-solutions/add-mcp) | add one server to many agents in one command | installs; does not keep a list in step |
| [rulesync](https://github.com/dyoshikawa/rulesync), [ruler](https://github.com/intellectronica/ruler) | rules and MCP files for many tools, per project | project rules first |
| [cc-switch](https://github.com/farion1231/cc-switch) | desktop app for providers, MCP and skills | graphical app, much broader |
| [ToolHive](https://github.com/stacklok/toolhive) | runs servers in containers with secret management | a runtime; plugonce needs no container or background process |

What plugonce tries to do well is narrow: one list, no key in any client file, nothing written without
showing you first, and no dependencies.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [good first issues](docs/good-first-issues.md).

---

MIT license. Made by members of 42 İstanbul Yapay Zekâ Kulübü, a student AI club. This is not an official
product of 42, of the Model Context Protocol, or of any client vendor named here.
