"""A tiny stdio MCP server for tests. It answers only if the expected secret arrived."""
import json
import os
import sys

if os.environ.get("NEED") and os.environ.get("FAKE_TOKEN") != os.environ["NEED"]:
    sys.exit(3)
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        result = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake", "version": "1"}}
    elif message.get("method") == "tools/list":
        result = {"tools": [{"name": "echo", "inputSchema": {"type": "object"}}]}
    elif message.get("method") == "ping":
        result = {}
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
