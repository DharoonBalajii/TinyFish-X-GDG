"""Typed async client for the TinyFish APIs we use (shapes verified in M0, see docs/M0-findings.md).

search  GET  https://api.search.tinyfish.ai              free up to 12,000/day
fetch   POST https://api.fetch.tinyfish.ai               free up to 1,000 URLs/day, max 10 URLs per call
agent   POST https://agent.tinyfish.ai/v1/automation/run-sse   $0.016/step; we cancel at our own deadline
monitor      https://agent.tinyfish.ai/v1/monitors       $0.005/run + one Fetch
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import httpx

log = logging.getLogger("dealdost.tinyfish")

SEARCH_URL = "https://api.search.tinyfish.ai"
FETCH_URL = "https://api.fetch.tinyfish.ai"
AGENT_BASE = "https://agent.tinyfish.ai"


class TinyFishError(Exception):
    def __init__(self, message: str, *, transient: bool = False, status: int | None = None):
        super().__init__(message)
        self.transient = transient
        self.status = status


@dataclass
class AgentOutcome:
    status: str                      # COMPLETED | FAILED | CANCELLED | TIMEOUT | HTTP_ERROR
    run_id: str | None = None
    result: Any = None
    error: str | None = None
    streaming_url: str | None = None
    steps: int = 0
    seconds: float = 0.0
    progress: list[str] = field(default_factory=list)


def _raise_for(r: httpx.Response, what: str) -> None:
    if r.status_code < 400:
        return
    try:
        body = r.json().get("error", {})
        msg = body.get("message") or r.text[:300]
    except Exception:
        msg = r.text[:300]
    transient = r.status_code >= 500 or r.status_code == 429
    raise TinyFishError(f"{what}: HTTP {r.status_code}: {msg}", transient=transient, status=r.status_code)


class TinyFish:
    def __init__(self, api_key: str, *, client: httpx.AsyncClient | None = None):
        self._client = client or httpx.AsyncClient(
            headers={"X-API-Key": api_key, "User-Agent": "dealdost/1.0"},
            timeout=httpx.Timeout(30, read=160),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _retry(self, fn: Callable[[], Awaitable[httpx.Response]], what: str) -> httpx.Response:
        """One retry on network errors and 5xx/429 only."""
        for attempt in (1, 2):
            try:
                r = await fn()
                _raise_for(r, what)
                return r
            except TinyFishError as e:
                if not e.transient or attempt == 2:
                    raise
            except (httpx.TransportError, httpx.TimeoutException) as e:
                if attempt == 2:
                    raise TinyFishError(f"{what}: network error: {e!r}", transient=True) from e
            await asyncio.sleep(1.5)
        raise AssertionError("unreachable")

    # ---- TinySearch -------------------------------------------------------------------------------
    async def search(self, query: str, *, include_domains: str | None = None, location: str = "IN",
                     language: str = "en") -> list[dict]:
        params = {"query": query, "location": location, "language": language}
        if include_domains:
            params["include_domains"] = include_domains
        r = await self._retry(lambda: self._client.get(SEARCH_URL, params=params, timeout=30), "search")
        return r.json().get("results", [])

    # ---- TinyFetch --------------------------------------------------------------------------------
    async def fetch(self, urls: list[str], *, ttl: int = 0, timeout_ms: int = 60000) -> dict:
        """Returns {"results": [...], "errors": [...]}; per-URL failures are in errors[]."""
        if not urls:
            return {"results": [], "errors": []}
        body = {"urls": urls[:10], "format": "markdown", "ttl": ttl, "per_url_timeout_ms": timeout_ms}
        r = await self._retry(lambda: self._client.post(FETCH_URL, json=body, timeout=150), "fetch")
        return r.json()

    # ---- TinyAgent (SSE) --------------------------------------------------------------------------
    async def agent(self, url: str, goal: str, *, output_schema: dict | None = None, stealth: bool = True,
                    deadline_s: float = 100.0,
                    on_event: Callable[[dict], Awaitable[None] | None] | None = None) -> AgentOutcome:
        body: dict[str, Any] = {"url": url, "goal": goal, "browser_profile": "stealth" if stealth else "lite",
                                "api_integration": "dealdost"}
        if output_schema:
            body["output_schema"] = output_schema
        out = AgentOutcome(status="TIMEOUT")
        t0 = time.monotonic()

        async def consume() -> None:
            async with self._client.stream("POST", f"{AGENT_BASE}/v1/automation/run-sse", json=body,
                                           timeout=httpx.Timeout(15, read=deadline_s + 30)) as r:
                if r.status_code >= 400:
                    await r.aread()
                    _raise_for(r, "agent")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        ev = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    kind = ev.get("type")
                    if kind == "STARTED":
                        out.run_id = ev.get("run_id")
                    elif kind == "STREAMING_URL":
                        out.streaming_url = ev.get("streaming_url") or out.streaming_url
                    elif kind == "PROGRESS":
                        out.steps += 1
                        out.progress.append(str(ev.get("purpose") or "")[:120])
                    elif kind == "COMPLETE":
                        out.status = str(ev.get("status") or "COMPLETED").upper()
                        out.result = ev.get("result") if ev.get("result") is not None else ev.get("result_json")
                        err = ev.get("error")
                        out.error = (err.get("message") if isinstance(err, dict) else err) or None
                    if on_event and kind != "HEARTBEAT":
                        res = on_event(ev)
                        if asyncio.iscoroutine(res):
                            await res
                    if kind == "COMPLETE":
                        return

        try:
            await asyncio.wait_for(consume(), timeout=deadline_s)
        except asyncio.TimeoutError:
            out.status = "TIMEOUT"
            await self.cancel_run(out.run_id)
        except TinyFishError as e:
            out.status = "HTTP_ERROR"
            out.error = str(e)
        except (httpx.TransportError, httpx.TimeoutException) as e:
            out.status = "HTTP_ERROR"
            out.error = f"network error: {e!r}"
            await self.cancel_run(out.run_id)
        except asyncio.CancelledError:
            await asyncio.shield(self.cancel_run(out.run_id))
            raise
        out.seconds = round(time.monotonic() - t0, 1)
        if isinstance(out.result, str):
            try:
                out.result = json.loads(out.result)
            except json.JSONDecodeError:
                pass
        return out

    async def cancel_run(self, run_id: str | None) -> None:
        if not run_id:
            return
        try:
            await self._client.post(f"{AGENT_BASE}/v1/runs/{run_id}/cancel", timeout=15)
        except Exception as e:  # cancelling is best effort
            log.warning("cancel %s failed: %r", run_id, e)

    # ---- TinyMonitor ------------------------------------------------------------------------------
    async def create_monitor(self, url: str, *, name: str, schedule_cron: str, webhook_url: str,
                             purpose: str | None = None) -> dict:
        body = {"type": "fetch", "name": name[:100], "config": {"url": url, "format": "markdown"},
                "schedule_cron": schedule_cron, "webhook_url": webhook_url}
        if purpose:
            body["purpose"] = purpose[:2000]
        r = await self._retry(lambda: self._client.post(f"{AGENT_BASE}/v1/monitors", json=body, timeout=150),
                              "create monitor")
        return r.json()

    async def update_monitor_webhook(self, monitor_id: str, webhook_url: str) -> None:
        await self._retry(lambda: self._client.patch(f"{AGENT_BASE}/v1/monitors/{monitor_id}",
                                                     json={"webhook_url": webhook_url}), "update monitor")

    async def delete_monitor(self, monitor_id: str) -> None:
        r = await self._client.delete(f"{AGENT_BASE}/v1/monitors/{monitor_id}", timeout=30)
        if r.status_code not in (200, 204, 404):
            _raise_for(r, "delete monitor")
