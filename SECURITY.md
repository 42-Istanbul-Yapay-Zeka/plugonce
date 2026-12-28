# Security

## Reporting

Please report vulnerabilities privately through GitHub's "Report a vulnerability" button on the Security tab.
Do not include real keys.

## What plugonce protects

- Keys are not written into client config files or into the server list.
- Diffs and messages mask values that look sensitive.
- Files are replaced atomically, keep their permissions, and new ones are owner-only (POSIX).

## What it does not protect

- Any process running under your account can ask the keychain for the entries plugonce created, or read the
  environment of a running server. This is not a sandbox.
- A key passed to a server as a command-line argument (an `args` reference) is visible in the process list.
  Prefer `env`.
- Backups under the plugonce config folder are verbatim copies and may contain keys that were already in
  plain text. Delete them with `plugonce backups --purge`.
- Secret detection is heuristic.
- `plugonce run` and `plugonce doctor` execute the commands in your list. Treat that file like a shell script.
- On Windows, file permissions follow the parent folder.
