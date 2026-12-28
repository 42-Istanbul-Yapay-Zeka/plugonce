# Contributing

Issues and pull requests are welcome, in English or Turkish.

```sh
git clone https://github.com/42-Istanbul-Yapay-Zeka/plugonce && cd plugonce
python -m unittest -v          # no dependencies; about a second
```

Rules that keep users' machines safe:

1. Tests run in a temporary home (`tests/support.py`). Never point a test or a manual trial at your real
   home. To try the tool by hand:
   `HOME=$(mktemp -d) PLUGONCE_TEST=1 PYTHONPATH=src python -m plugonce clients`
   (on Windows set `USERPROFILE`, `APPDATA` and `LOCALAPPDATA` too).
   In test mode, secrets go to a file inside that home instead of your keychain.
2. No new runtime dependencies.
3. Nothing writes without `--write`, and every write goes through `store.commit`.
4. A new client needs a link to its official documentation in the pull request. Until someone has seen the
   real client read the file, it is marked experimental.
5. Never put a real token in a test, an issue or a log.
