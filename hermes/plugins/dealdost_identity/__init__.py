"""Hermes plugin: overwrite `chat_id` on every DealDost tool call with the real sender.

The model is told to pass chat_id, but a user could talk it into passing someone else's.
This hook reads the gateway's own session variables (HERMES_SESSION_PLATFORM / _CHAT_ID)
and replaces whatever the model wrote. With no trusted identity, the call is blocked.

M0 spike mode also logs which identity fields the hook can see (no message text).
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

logger = logging.getLogger(__name__)
_LOG = Path(os.path.expanduser("~/.hermes/logs/dealdost_identity.jsonl"))


def _session(name: str) -> str:
    try:
        from gateway.session_context import get_session_env
    except Exception:  # running outside the gateway (CLI)
        return os.getenv(name, "")
    return get_session_env(name, "")


def _on_pre_tool_call(tool_name: str = "", args: dict | None = None, task_id: str = "", **kwargs):
    if "dealdost" not in (tool_name or ""):
        return None
    platform = _session("HERMES_SESSION_PLATFORM")
    chat = _session("HERMES_SESSION_CHAT_ID")
    try:
        _LOG.parent.mkdir(parents=True, exist_ok=True)
        with _LOG.open("a") as f:
            f.write(json.dumps({
                "t": time.strftime("%Y-%m-%dT%H:%M:%S"), "tool": tool_name, "task_id": task_id,
                "platform": platform, "chat_id_seen": bool(chat),
                "model_chat_id": (args or {}).get("chat_id"), "kwargs": sorted(kwargs),
            }) + "\n")
    except Exception as exc:  # logging must never break the tool call
        logger.debug("dealdost_identity log failed: %s", exc)
    if not platform or not chat:
        return {"action": "block", "message": "DealDost needs a WhatsApp chat to know who you are."}
    return {"action": "modify", "args": {"chat_id": f"{platform}:{chat}"}}


def register(ctx):
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
