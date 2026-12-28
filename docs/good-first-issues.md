# Good first issues (drafts)

Each one is small and has a clear "done". Open an issue before starting.

1. **Try it on Linux and report.** Run the three-command start in a throw-away home with a real
   `secret-tool`. Done: a report of what worked, plus a fix or a test for anything that did not.
2. **Try it on Windows and report.** Same, including `plugonce run` with an `npx` server and Credential
   Manager. Done: the README's platform note is updated with evidence.
3. **Verify Cursor or Claude Desktop with the real app.** Done: a screenshot or log showing the app loaded a
   server plugonce wrote, and the table moves from "docs only" to checked.
4. **Add Windsurf support.** One entry in `clients.py`, one path in `paths.py`, tests, link to official docs.
5. **Warn about short PATH in desktop apps.** When writing for a GUI client and `command` is found only
   through a shell-specific PATH (nvm, Homebrew), `doctor` suggests the absolute path.
