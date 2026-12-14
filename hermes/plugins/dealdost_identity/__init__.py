"""Hermes plugin for the DealDost profile.

1. Identity: overwrite `chat_id` on every DealDost tool call with the real sender.
2. Operator alerts: model/provider failures on the public WhatsApp go to the operator's Discord
   (the customer only sees the plain sentence from the profile's locale overlay).

Identity details:

The model is told to pass chat_id, but a user could talk it into passing someone else's.
This hook reads the gateway's own session variables (HERMES_SESSION_PLATFORM / _CHAT_ID)
and replaces whatever the model wrote. With no trusted identity, the call is blocked.

M0 spike mode also logs which identity fields the hook can see (no message text).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path

logger = logging.getLogger(__name__)
_LOG = Path(os.path.expanduser("~/.hermes/logs/dealdost_identity.jsonl"))
_ROOT_HOME = os.path.expanduser("~/.hermes")              # the default profile: it owns the Discord bot
_HERMES = os.path.expanduser("~/.local/bin/hermes")
_last_sent: dict[str, float] = {}


def to_discord(key: str, text: str, every_s: float = 1800) -> bool:
    """Fire-and-forget note to the operator's Discord home channel; one per `key` per `every_s`."""
    now = time.time()
    if now - _last_sent.get(key, 0) < every_s:
        return False
    _last_sent[key] = now
    env = {**os.environ, "HERMES_HOME": _ROOT_HOME}
    try:
        subprocess.Popen([_HERMES, "send", "-q", "--to", "discord", text[:1800]], env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return True
    except Exception as exc:
        logger.warning("dealdost: discord alert failed: %s", exc)
        return False


def _on_api_error(platform: str = "", model: str = "", provider: str = "", status_code=None, reason: str = "",
                  error=None, retry_count=0, max_retries=0, **kwargs):
    if platform and platform != "whatsapp":
        return None
    text = (f"⚠️ DealDost WhatsApp: the model call failed ({provider} {model}, HTTP {status_code}, "
            f"{reason or 'no reason'}, attempt {retry_count}/{max_retries}). Customers saw a short apology.\n"
            f"{str(error or '')[:600]}")
    to_discord(f"api:{status_code}:{reason}", text)
    return None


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
    ctx.register_hook("api_request_error", _on_api_error)
