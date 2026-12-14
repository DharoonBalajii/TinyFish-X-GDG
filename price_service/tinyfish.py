"""Typed async client for the TinyFish APIs we use (shapes verified in M0, see docs/M0-findings.md).

search  GET  https://api.search.tinyfish.ai              free up to 12,000/day
fetch   POST https://api.fetch.tinyfish.ai               free up to 1,000 URLs/day, max 10 URLs per call
agent   POST https://agent.tinyfish.ai/v1/automation/run-sse   $0.016/step; we cancel at our own deadline
monitor      https://agent.tinyfish.ai/v1/monitors       $0.005/run + one Fetch

Key pool: several API keys (accounts). The first `active` healthy keys serve traffic; each gives
`slots_per_key` browsers (TinyFish runs 2 agent browsers at once per account). The rest wait as
fallbacks. A key that answers 401/402/403 or a daily-allowance 429 rests for a while and the next
healthy key takes over, so one empty wallet never stops a price check.
"""

from __future__ import annotations

import asyncio
import hashlib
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
    def __init__(self, message: str, *, transient: bool = False, status: int | None = None, key_problem: bool = False,
                 rest_s: float = 0):
        super().__init__(message)
        self.transient = transient
        self.status = status
        self.key_problem = key_problem   # this key cannot serve now; another key may
        self.rest_s = rest_s


@dataclass
class AgentOutcome:
    status: str                      # COMPLETED | FAILED | CANCELLED | TIMEOUT | HTTP_ERROR | SKIPPED
    run_id: str | None = None
    result: Any = None
    error: str | None = None
    streaming_url: str | None = None
    steps: int = 0
    seconds: float = 0.0
    progress: list[str] = field(default_factory=list)
    key_id: str | None = None


def _error_for(r: httpx.Response, what: str) -> TinyFishError | None:
    if r.status_code < 400:
        return None
    reason = ""
    try:
        err = r.json().get("error", {})
        msg = err.get("message") or r.text[:300]
        reason = str((err.get("details") or {}).get("reason") or "")
    except Exception:
        msg = r.text[:300]
    s = r.status_code
    if s in (401, 403):
        return TinyFishError(f"{what}: HTTP {s}: {msg}", status=s, key_problem=True, rest_s=3600)
    if s == 402:
        return TinyFishError(f"{what}: HTTP 402: {msg}", status=s, key_problem=True, rest_s=1800)
    if s == 429:
        if reason == "free_allowance_exhausted":
            return TinyFishError(f"{what}: daily allowance used", status=s, key_problem=True, rest_s=3600)
        retry = float(r.headers.get("Retry-After") or 20)
        return TinyFishError(f"{what}: HTTP 429: {msg}", status=s, key_problem=True, transient=True, rest_s=min(retry, 120))
    return TinyFishError(f"{what}: HTTP {s}: {msg}", status=s, transient=s >= 500)


class _Key:
    def __init__(self, key: str, slots: int):
        self.id = hashlib.sha256(key.encode()).hexdigest()[:8]   # safe to log, never the key itself
        self.client = httpx.AsyncClient(
            headers={"X-API-Key": key, "User-Agent": "dealdost/1.0"},
            timeout=httpx.Timeout(30, read=160),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        self.slots = slots
        self.busy = 0
        self.rest_until = 0.0
        self.last_error = ""

    @property
    def healthy(self) -> bool:
        return time.monotonic() >= self.rest_until

    def rest(self, seconds: float, why: str) -> None:
        self.rest_until = time.monotonic() + seconds
        self.last_error = why[:200]
        log.warning("TinyFish key %s resting %.0fs: %s", self.id, seconds, why[:160])


class TinyFish:
    def __init__(self, api_keys: str | list[str], *, active: int = 2, slots_per_key: int = 2,
                 client: httpx.AsyncClient | None = None):
        keys = [api_keys] if isinstance(api_keys, str) else [k for k in api_keys if k]
        if not keys:
            raise ValueError("no TinyFish API key")
        self.keys = [_Key(k, slots_per_key) for k in dict.fromkeys(keys)]
        if client is not None:          # tests
            self.keys[0].client = client
        self.active = max(1, active)
        self.on_key_problem = None          # set by the service: tells the operator (Discord)
        self._cond = asyncio.Condition()

    async def aclose(self) -> None:
        for k in self.keys:
            await k.client.aclose()

    # ---- key selection --------------------------------------------------------------------------
    def serving(self) -> list[_Key]:
        """The first `active` healthy keys; fallbacks join only when an active key is resting."""
        return [k for k in self.keys if k.healthy][: self.active]

    @property
    def capacity(self) -> int:
        return sum(k.slots for k in self.serving()) or self.keys[0].slots

    def status(self) -> list[dict]:
        serving = {k.id for k in self.serving()}
        return [{"key": k.id, "role": "active" if k.id in serving else ("resting" if not k.healthy else "fallback"),
                 "busy": k.busy, "last_error": k.last_error} for k in self.keys]

    async def _call(self, what: str, fn: Callable[[httpx.AsyncClient], Awaitable[httpx.Response]]) -> httpx.Response:
        """Try serving keys in order (then fallbacks); one retry on network/5xx per key."""
        tried: set[str] = set()
        last: Exception | None = None
        for _round in range(len(self.keys) + 1):
            cands = [k for k in self.serving() + [k for k in self.keys if k.healthy] if k.id not in tried]
            if not cands:
                break
            k = cands[0]
            tried.add(k.id)
            for attempt in (1, 2):
                try:
                    r = await fn(k.client)
                    err = _error_for(r, what)
                    if err is None:
                        return r
                    raise err
                except TinyFishError as e:
                    last = e
                    if e.key_problem:
                        k.rest(e.rest_s, str(e))
                        self._report(k, str(e))
                        break            # next key
                    if not e.transient or attempt == 2:
                        raise
                except (httpx.TransportError, httpx.TimeoutException) as e:
                    last = TinyFishError(f"{what}: network error: {e!r}", transient=True)
                    if attempt == 2:
                        raise last from e
                await asyncio.sleep(1.5)
        raise last or TinyFishError(f"{what}: every TinyFish key is resting", key_problem=True)

    def _report(self, k: _Key, why: str) -> None:
        if self.on_key_problem:
            try:
                self.on_key_problem(k.id, why)
            except Exception:
                log.warning("key problem callback failed", exc_info=True)

    # ---- TinySearch -------------------------------------------------------------------------------
    async def search(self, query: str, *, include_domains: str | None = None, location: str = "IN",
                     language: str = "en") -> list[dict]:
        params = {"query": query, "location": location, "language": language}
        if include_domains:
            params["include_domains"] = include_domains
        r = await self._call("search", lambda c: c.get(SEARCH_URL, params=params, timeout=30))
        return r.json().get("results", [])

    # ---- TinyFetch --------------------------------------------------------------------------------
    async def fetch(self, urls: list[str], *, ttl: int = 0, timeout_ms: int = 60000) -> dict:
        """Returns {"results": [...], "errors": [...]}; per-URL failures are in errors[]."""
        if not urls:
            return {"results": [], "errors": []}
        body = {"urls": urls[:10], "format": "markdown", "ttl": ttl, "per_url_timeout_ms": timeout_ms}
        r = await self._call("fetch", lambda c: c.post(FETCH_URL, json=body, timeout=150))
        return r.json()

    # ---- TinyAgent (SSE) --------------------------------------------------------------------------
    async def _take_slot(self, until: float) -> _Key | None:
        """A free browser on a serving key, or None if every key is resting or time runs out."""
        async with self._cond:
            while True:
                serving = self.serving()
                if not serving:
                    return None
                free = [k for k in serving if k.busy < k.slots]
                if free:
                    k = min(free, key=lambda x: x.busy)
                    k.busy += 1
                    return k
                left = until - time.monotonic()
                if left <= 0:
                    return None
                try:   # wake on a released slot, or re-check now and then (a resting key may recover)
                    await asyncio.wait_for(self._cond.wait(), timeout=min(left, 5))
                except asyncio.TimeoutError:
                    pass

    async def _give_slot(self, k: _Key) -> None:
        async with self._cond:
            k.busy -= 1
            self._cond.notify_all()

    async def agent(self, url: str, goal: str, *, output_schema: dict | None = None, stealth: bool = True,
                    deadline_s: float = 100.0,
                    on_event: Callable[[dict], Awaitable[None] | None] | None = None) -> AgentOutcome:
        """One run on whichever serving key has a free browser; moves to another key if this one is refused."""
        t_end = time.monotonic() + deadline_s
        out = AgentOutcome(status="HTTP_ERROR", error="no key could start the run")
        for _ in range(len(self.keys)):
            k = await self._take_slot(t_end - 20)
            if k is None:
                if not any(x.healthy for x in self.keys):
                    out.error = "every TinyFish key is resting (refused or out of credit)"
                else:
                    out.status, out.error = "SKIPPED", "no TinyFish browser came free in time"
                return out
            try:
                out = await self._agent_on(k, url, goal, output_schema, stealth, max(5.0, t_end - time.monotonic()), on_event)
            finally:
                await self._give_slot(k)
            if out.status == "KEY_REFUSED":
                out.status = "HTTP_ERROR"
                if t_end - time.monotonic() > 20 and any(x.healthy for x in self.keys):
                    continue
            return out
        return out

    async def _agent_on(self, k: _Key, url, goal, output_schema, stealth, deadline_s, on_event) -> AgentOutcome:
        body: dict[str, Any] = {"url": url, "goal": goal, "browser_profile": "stealth" if stealth else "lite",
                                "api_integration": "dealdost"}
        if output_schema:
            body["output_schema"] = output_schema
        out = AgentOutcome(status="TIMEOUT", key_id=k.id)
        t0 = time.monotonic()

        async def consume() -> None:
            async with k.client.stream("POST", f"{AGENT_BASE}/v1/automation/run-sse", json=body,
                                       timeout=httpx.Timeout(15, read=deadline_s + 30)) as r:
                if r.status_code >= 400:
                    await r.aread()
                    raise _error_for(r, "agent")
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
            await self._cancel(k, out.run_id)
        except TinyFishError as e:
            out.error = str(e)
            if e.key_problem:
                k.rest(e.rest_s, str(e))
                self._report(k, str(e))
                out.status = "KEY_REFUSED"
            else:
                out.status = "HTTP_ERROR"
        except (httpx.TransportError, httpx.TimeoutException) as e:
            out.status = "HTTP_ERROR"
            out.error = f"network error: {e!r}"
            await self._cancel(k, out.run_id)
        except asyncio.CancelledError:
            await asyncio.shield(self._cancel(k, out.run_id))
            raise
        out.seconds = round(time.monotonic() - t0, 1)
        if isinstance(out.result, str):
            try:
                out.result = json.loads(out.result)
            except json.JSONDecodeError:
                pass
        return out

    async def _cancel(self, k: _Key, run_id: str | None) -> None:
        if not run_id:
            return
        try:
            await k.client.post(f"{AGENT_BASE}/v1/runs/{run_id}/cancel", timeout=15)
        except Exception as e:  # cancelling is best effort
            log.warning("cancel %s failed: %r", run_id, e)

    # ---- TinyMonitor (a monitor belongs to the key that made it) ------------------------------------
    async def create_monitor(self, url: str, *, name: str, schedule_cron: str, webhook_url: str,
                             purpose: str | None = None) -> dict:
        body = {"type": "fetch", "name": name[:100], "config": {"url": url, "format": "markdown"},
                "schedule_cron": schedule_cron, "webhook_url": webhook_url}
        if purpose:
            body["purpose"] = purpose[:2000]
        r = await self._call("create monitor", lambda c: c.post(f"{AGENT_BASE}/v1/monitors", json=body, timeout=150))
        return r.json()

    async def _on_owner(self, what: str, fn) -> None:
        """Monitors live on one account: try each key until one does not answer 404."""
        for k in self.keys:
            try:
                r = await fn(k.client)
            except httpx.HTTPError as e:
                log.warning("%s on key %s: %r", what, k.id, e)
                continue
            if r.status_code in (200, 201, 204):
                return
            if r.status_code not in (401, 402, 403, 404):
                err = _error_for(r, what)
                if err:
                    raise err
        log.info("%s: no key owns that monitor (already gone)", what)

    async def update_monitor_webhook(self, monitor_id: str, webhook_url: str) -> None:
        await self._on_owner("update monitor", lambda c: c.patch(f"{AGENT_BASE}/v1/monitors/{monitor_id}",
                                                                  json={"webhook_url": webhook_url}, timeout=30))

    async def delete_monitor(self, monitor_id: str) -> None:
        await self._on_owner("delete monitor", lambda c: c.delete(f"{AGENT_BASE}/v1/monitors/{monitor_id}", timeout=30))
