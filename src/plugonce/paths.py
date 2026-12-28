"""Where things live on macOS, Linux and Windows."""
import os
import sys
from pathlib import Path

from . import PlugError


def home() -> Path:
    env = os.environ.get("USERPROFILE" if sys.platform == "win32" else "HOME")
    return Path(env) if env else Path.home()


def _account_home():
    """The home directory the OS has on record, which $HOME cannot override."""
    if sys.platform == "win32":
        return None
    import pwd

    try:
        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError:
        return None


def guard(path: Path) -> Path:
    """Under test, refuse every path outside the sandbox home.

    The test suite sets PLUGONCE_TEST=1 and points HOME at a temporary directory.
    If either the sandbox is missing or a path escapes it, fail instead of touching real files.
    """
    if not os.environ.get("PLUGONCE_TEST"):
        return path
    sandbox = home().resolve()
    forbidden = [p.resolve() for p in (_account_home(),) if p]
    if os.environ.get("PLUGONCE_FORBIDDEN_HOME"):
        forbidden.append(Path(os.environ["PLUGONCE_FORBIDDEN_HOME"]).resolve())
    if sandbox in forbidden:
        raise PlugError("test mode: HOME is the real home directory, refusing to continue")
    if not Path(path).resolve().is_relative_to(sandbox):
        raise PlugError(f"test mode: {path} is outside the sandbox home")
    return path


def _env_dir(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value) if value else default


def appdata() -> Path:
    """Per-user application config root used by desktop apps."""
    h = home()
    if sys.platform == "darwin":
        return h / "Library" / "Application Support"
    if sys.platform == "win32":
        return _env_dir("APPDATA", h / "AppData" / "Roaming")
    return _env_dir("XDG_CONFIG_HOME", h / ".config")


def config_dir() -> Path:
    """plugonce's own directory: server list, ownership state, backups."""
    if os.environ.get("PLUGONCE_HOME"):
        return guard(Path(os.environ["PLUGONCE_HOME"]))
    if sys.platform == "win32":
        return guard(appdata() / "plugonce")
    return guard(_env_dir("XDG_CONFIG_HOME", home() / ".config") / "plugonce")


def claude_code() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(base) / ".claude.json" if base else home() / ".claude.json"


def claude_desktop() -> Path:
    if sys.platform == "win32":
        # The Store/MSIX build sees a redirected AppData; prefer it when it exists.
        local = _env_dir("LOCALAPPDATA", home() / "AppData" / "Local")
        for package in sorted(local.glob("Packages/Claude_*")):
            candidate = package / "LocalCache" / "Roaming" / "Claude"
            if candidate.is_dir():
                return candidate / "claude_desktop_config.json"
    return appdata() / "Claude" / "claude_desktop_config.json"


def codex() -> Path:
    return _env_dir("CODEX_HOME", home() / ".codex") / "config.toml"


def gemini() -> Path:
    return home() / ".gemini" / "settings.json"


def antigravity() -> Path:
    return home() / ".gemini" / "config" / "mcp_config.json"


def cursor() -> Path:
    return home() / ".cursor" / "mcp.json"


def copilot() -> Path:
    return _env_dir("COPILOT_HOME", home() / ".copilot") / "mcp-config.json"


def vscode() -> Path:
    return appdata() / "Code" / "User" / "mcp.json"
