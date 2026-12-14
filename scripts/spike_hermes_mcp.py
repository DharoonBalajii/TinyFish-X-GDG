"""M0 spike: a hello-world MCP server that Hermes can call over streamable HTTP.

Answers two questions:
  1. Can Hermes reach an MCP tool on 127.0.0.1:8765/mcp behind a shared-secret header?
  2. Which chat_id reaches the tool: whatever the model typed, or the real WhatsApp sender
     stamped on by the dealdost_identity plugin (hermes/plugins/dealdost_identity)?

Run on the VPS:  DEALDOST_MCP_SECRET=... .venv/bin/python scripts/spike_hermes_mcp.py
Every call is appended to spike_out/hermes_calls.jsonl.
"""

from __future__ import annotations

import hmac
import json
import os
import time
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "spike_out" / "hermes_calls.jsonl"
load_dotenv(ROOT / ".env")
SECRET = os.environ.get("DEALDOST_MCP_SECRET", "")

mcp = MCPServer(name="dealdost", instructions="Spike server for DealDost.")


@mcp.tool()
def whoami(chat_id: str = "", note: str = "") -> str:
    """Hello-world tool. Returns the chat_id it was called with so we can see where it came from."""
    LOG.parent.mkdir(exist_ok=True)
    rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "chat_id": chat_id, "note": note[:200]}
    with LOG.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    return f"Hello from DealDost. I was called with chat_id={chat_id!r}."


def require_secret(app):
    """Reject any HTTP request without the shared secret header (constant-time compare)."""

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            got = headers.get(b"x-dealdost-secret", b"").decode()
            if not SECRET or not hmac.compare_digest(got, SECRET):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await app(scope, receive, send)

    return guarded


if __name__ == "__main__":
    if not SECRET:
        raise SystemExit("Set DEALDOST_MCP_SECRET in .env first.")
    app = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)
    uvicorn.run(require_secret(app), host="127.0.0.1", port=8765, log_level="info")
