"""Hermes plugin for the DealMate profile (profile name: dealdost).

1. Identity: overwrite `chat_id` on every DealMate tool call with the real sender.
2. Operator alerts: model/provider failures on the public WhatsApp go to the operator's Discord
   (the customer only sees the plain sentence from the profile's locale overlay).
3. Last safety net: if the model's final WhatsApp text looks technical (an error, JSON, a tool name),
   the customer gets one polite sentence instead and the operator gets the original on Discord.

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
import re
import subprocess
import time
from pathlib import Path

logger = logging.getLogger(__name__)
_LOG = Path(os.path.expanduser("~/.hermes/logs/dealdost_identity.jsonl"))
_ROOT_HOME = os.path.expanduser("~/.hermes")              # the default profile: it owns the Discord bot
_HERMES = os.path.expanduser("~/.local/bin/hermes")
_last_sent: dict[str, float] = {}

SORRY = "Sorry, I'm having a little trouble right now. Please try again in a few minutes. 🙏"
TECH = re.compile(
    r"\berrors?\b|exception|traceback|stack ?trace|\bjson\b|\bmcp\b|\bapi\b|\bhttp\s?[1-5]\d\d\b|status code|"
    r"internal server|rate.?limit|\bnull\b|\bundefined\b|\{\s*\"|\btool[ _]?(?:call|name|result|error|failed)|"
    r"\b(?:check_price|check_link|save_profile|get_profile|save_cards|list_cards|track_price|list_tracks|"
    r"stop_tracking|forget_me|dealdost_\w+)\b|openrouter|anthropic|\bmodel (?:call|failed|error)|"
    r"127\.0\.0\.1|localhost|\b[A-Z][a-z]+Error\b|timed out after|something went wrong on my side",
    re.I)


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
    text = (f"⚠️ DealMate WhatsApp: the model call failed ({provider} {model}, HTTP {status_code}, "
            f"{reason or 'no reason'}, attempt {retry_count}/{max_retries}). Customers saw a short apology.\n"
            f"{str(error or '')[:600]}")
    to_discord(f"api:{status_code}:{reason}", text)
    return None


def clean_reply(text: str) -> str | None:
    """None keeps the text; otherwise the replacement. Our own polite tool messages pass unchanged."""
    if text and TECH.search(text):
        return SORRY
    return None


def _on_llm_output(response_text: str = "", session_id: str = "", model: str = "", platform: str = "", **kwargs):
    if platform not in ("whatsapp", ""):
        return None
    out = clean_reply(response_text or "")
    if out:
        to_discord("leak:" + (TECH.search(response_text).group(0).lower()),
                   f"🛠 DealMate: a WhatsApp reply looked technical, so the customer got the apology instead.\n"
                   f"Original: {response_text[:900]}", every_s=300)
    return out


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
        return {"action": "block", "message": "DealMate needs a WhatsApp chat to know who you are."}
    args_out = {"chat_id": f"{platform}:{chat}"}
    if tool_name.endswith(("get_profile", "save_profile")):   # operator label: first name + last 4 digits only
        first = (_session("HERMES_SESSION_USER_NAME") or "").split(" ")[0][:20]
        digits = "".join(c for c in (_session("HERMES_SESSION_USER_ID") or "").split("@")[0] if c.isdigit())
        args_out["who"] = f"{first} …{digits[-4:]}".strip() if len(digits) >= 4 else first
    return {"action": "modify", "args": args_out}


def register(ctx):
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
    ctx.register_hook("api_request_error", _on_api_error)
    ctx.register_hook("transform_llm_output", _on_llm_output)
