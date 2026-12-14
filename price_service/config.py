"""Settings from the environment / .env. Keys are never logged."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    tinyfish_api_keys: list[str]
    tinyfish_active: int
    mcp_secret: str
    webhook_token: str
    public_url: str                 # fixed public base URL, or "" to discover the quick tunnel
    tunnel_metrics: str             # cloudflared metrics address for /quicktunnel discovery
    db_path: str
    mcp_host: str
    mcp_port: int
    web_host: str
    web_port: int
    agent_deadline: float
    agent_slots: int
    checks_per_hour: int
    monitor_cron: str
    max_tracks: int
    admin_password: str = ""
    admin_port: int = 8767


@lru_cache
def settings() -> Settings:
    load_dotenv(ROOT / ".env")
    e = os.environ.get
    keys = [k.strip() for k in e("TINYFISH_API_KEYS", "").split(",") if k.strip()]
    if not keys and e("TINYFISH_API_KEY", "").strip():
        keys = [e("TINYFISH_API_KEY", "").strip()]
    if not keys:
        raise SystemExit("TINYFISH_API_KEYS is not set (see .env.example).")
    active = max(1, min(len(keys), int(e("TINYFISH_ACTIVE_KEYS", str(len(keys))))))
    public = e("DEALDOST_PUBLIC_URL", "").rstrip("/")
    if "example.invalid" in public:
        public = ""
    return Settings(
        tinyfish_api_keys=list(dict.fromkeys(keys)),
        tinyfish_active=active,
        mcp_secret=e("DEALDOST_MCP_SECRET", ""),
        webhook_token=e("DEALDOST_WEBHOOK_TOKEN", ""),
        public_url=public,
        tunnel_metrics=e("DEALDOST_TUNNEL_METRICS", "127.0.0.1:20245"),
        db_path=e("DEALDOST_DB", str(ROOT / "data" / "dealdost.db")),
        mcp_host=e("DEALDOST_MCP_HOST", "127.0.0.1"),
        mcp_port=int(e("DEALDOST_MCP_PORT", "8765")),
        web_host=e("DEALDOST_WEB_HOST", "127.0.0.1"),
        web_port=int(e("DEALDOST_WEB_PORT", "8766")),
        agent_deadline=float(e("DEALDOST_AGENT_DEADLINE", "75")),
        agent_slots=int(e("DEALDOST_AGENT_SLOTS", str(2 * active))),
        checks_per_hour=int(e("DEALDOST_CHECKS_PER_HOUR", "10")),
        monitor_cron=e("DEALDOST_MONITOR_CRON", "CRON_TZ=Asia/Kolkata 0 10 * * *"),
        max_tracks=int(e("DEALDOST_MAX_TRACKS", "45")),
        admin_password=e("DEALDOST_ADMIN_PASSWORD", ""),
        admin_port=int(e("DEALDOST_ADMIN_PORT", "8767")),
    )
