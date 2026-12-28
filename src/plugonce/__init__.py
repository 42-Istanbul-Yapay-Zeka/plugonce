"""plugonce: keep one MCP server list, plug it into every AI client, keep keys out of their config files."""

__version__ = "0.1.0"


class PlugError(Exception):
    """A problem the user can act on. The message must never contain a secret value."""
