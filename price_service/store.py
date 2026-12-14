"""SQLite (WAL) storage. Only what the user gave us: chat id, pincode, card bank+type, tracks."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(chat_id TEXT PRIMARY KEY, created_at INTEGER NOT NULL, pincode TEXT);
CREATE TABLE IF NOT EXISTS cards(chat_id TEXT NOT NULL REFERENCES users(chat_id) ON DELETE CASCADE,
    bank TEXT NOT NULL, type TEXT NOT NULL CHECK(type IN ('credit','debit')), PRIMARY KEY(chat_id, bank, type));
CREATE TABLE IF NOT EXISTS tracks(id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL REFERENCES users(chat_id) ON DELETE CASCADE,
    spec_json TEXT NOT NULL, retailer TEXT NOT NULL, product_url TEXT NOT NULL, target_price INTEGER NOT NULL,
    monitor_id TEXT, last_price INTEGER, last_checked_at TEXT, last_alerted_price INTEGER,
    active INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS tracks_monitor ON tracks(monitor_id);
CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, state TEXT NOT NULL,
    json TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS runs_chat ON runs(chat_id, created_at);
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, value_json TEXT NOT NULL, expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, message TEXT NOT NULL,
    created_at INTEGER NOT NULL, leased_until INTEGER, delivered_at INTEGER);
CREATE TABLE IF NOT EXISTS checks(chat_id TEXT NOT NULL, ts INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS checks_chat ON checks(chat_id, ts);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._db.executescript(SCHEMA)
        cols = {r["name"] for r in self._db.execute("PRAGMA table_info(users)")}
        if "label" not in cols:   # "Name …1234": first name + last 4 phone digits, so the operator can find someone
            self._db.execute("ALTER TABLE users ADD COLUMN label TEXT")
        if "cards_answered" not in cols:   # 1 once the person answered the cards question (even "none")
            self._db.execute("ALTER TABLE users ADD COLUMN cards_answered INTEGER NOT NULL DEFAULT 0")

    def _x(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def _all(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # ---- users / profile ----------------------------------------------------------------------------
    def ensure_user(self, chat_id: str) -> None:
        self._x("INSERT OR IGNORE INTO users(chat_id, created_at) VALUES(?, ?)", (chat_id, int(time.time())))

    def set_label(self, chat_id: str, label: str) -> None:
        self.ensure_user(chat_id)
        self._x("UPDATE users SET label=? WHERE chat_id=?", (label[:40], chat_id))

    def set_pincode(self, chat_id: str, pincode: str | None) -> None:
        self.ensure_user(chat_id)
        self._x("UPDATE users SET pincode=? WHERE chat_id=?", (pincode, chat_id))

    def get_pincode(self, chat_id: str) -> str | None:
        rows = self._all("SELECT pincode FROM users WHERE chat_id=?", (chat_id,))
        return rows[0]["pincode"] if rows else None

    def cards_answered(self, chat_id: str) -> bool:
        rows = self._all("SELECT cards_answered FROM users WHERE chat_id=?", (chat_id,))
        return bool(rows and rows[0]["cards_answered"])

    def set_cards(self, chat_id: str, cards: list[dict]) -> None:
        self.ensure_user(chat_id)
        self._x("UPDATE users SET cards_answered=1 WHERE chat_id=?", (chat_id,))
        with self._lock:
            self._db.execute("BEGIN")
            self._db.execute("DELETE FROM cards WHERE chat_id=?", (chat_id,))
            for c in cards:
                self._db.execute("INSERT OR IGNORE INTO cards(chat_id, bank, type) VALUES(?,?,?)",
                                 (chat_id, c["bank"], c["type"]))
            self._db.execute("COMMIT")

    def get_cards(self, chat_id: str) -> list[dict]:
        return [dict(r) for r in self._all("SELECT bank, type FROM cards WHERE chat_id=? ORDER BY bank", (chat_id,))]

    def forget(self, chat_id: str) -> dict:
        tracks = self._all("SELECT monitor_id FROM tracks WHERE chat_id=? AND monitor_id IS NOT NULL", (chat_id,))
        with self._lock:
            self._db.execute("BEGIN")
            n_runs = self._db.execute("DELETE FROM runs WHERE chat_id=?", (chat_id,)).rowcount
            self._db.execute("DELETE FROM alerts WHERE chat_id=?", (chat_id,))
            self._db.execute("DELETE FROM checks WHERE chat_id=?", (chat_id,))
            self._db.execute("DELETE FROM tracks WHERE chat_id=?", (chat_id,))
            self._db.execute("DELETE FROM cards WHERE chat_id=?", (chat_id,))
            n_user = self._db.execute("DELETE FROM users WHERE chat_id=?", (chat_id,)).rowcount
            self._db.execute("COMMIT")
        return {"monitor_ids": [r["monitor_id"] for r in tracks], "runs": n_runs, "user": n_user}

    # ---- rate limit ---------------------------------------------------------------------------------
    def checks_last_hour(self, chat_id: str) -> int:
        cutoff = int(time.time()) - 3600
        self._x("DELETE FROM checks WHERE ts < ?", (cutoff - 86400,))
        return self._all("SELECT COUNT(*) n FROM checks WHERE chat_id=? AND ts>=?", (chat_id, cutoff))[0]["n"]

    def record_check(self, chat_id: str) -> None:
        self._x("INSERT INTO checks(chat_id, ts) VALUES(?,?)", (chat_id, int(time.time())))

    # ---- runs ---------------------------------------------------------------------------------------
    def save_run(self, run) -> None:
        self._x("INSERT INTO runs(run_id, chat_id, state, json, created_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(run_id) DO UPDATE SET state=excluded.state, json=excluded.json",
                (run.run_id, run.chat_id, run.state, run.model_dump_json(), int(time.time())))

    def get_run_json(self, run_id: str) -> str | None:
        rows = self._all("SELECT json FROM runs WHERE run_id=?", (run_id,))
        return rows[0]["json"] if rows else None

    def latest_run_id(self, chat_id: str) -> str | None:
        rows = self._all("SELECT run_id FROM runs WHERE chat_id=? ORDER BY created_at DESC LIMIT 1", (chat_id,))
        return rows[0]["run_id"] if rows else None

    def prune_runs(self, days: int = 30) -> None:
        self._x("DELETE FROM runs WHERE created_at < ?", (int(time.time()) - days * 86400,))

    # ---- cache --------------------------------------------------------------------------------------
    def cache_get(self, key: str):
        rows = self._all("SELECT value_json, expires_at FROM cache WHERE key=?", (key,))
        if not rows or rows[0]["expires_at"] < time.time():
            return None
        return json.loads(rows[0]["value_json"])

    def cache_put(self, key: str, value, ttl_s: int) -> None:
        self._x("INSERT INTO cache(key, value_json, expires_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
                "value_json=excluded.value_json, expires_at=excluded.expires_at",
                (key, json.dumps(value), int(time.time()) + ttl_s))
        self._x("DELETE FROM cache WHERE expires_at < ?", (int(time.time()),))

    # ---- tracks -------------------------------------------------------------------------------------
    def add_track(self, chat_id: str, spec_json: str, retailer: str, url: str, target: int, last_price: int | None,
                  checked_at: str | None) -> int:
        self.ensure_user(chat_id)
        cur = self._x("INSERT INTO tracks(chat_id, spec_json, retailer, product_url, target_price, last_price, "
                      "last_checked_at, created_at) VALUES(?,?,?,?,?,?,?,?)",
                      (chat_id, spec_json, retailer, url, target, last_price, checked_at, int(time.time())))
        return int(cur.lastrowid)

    def set_track_monitor(self, track_id: int, monitor_id: str | None) -> None:
        self._x("UPDATE tracks SET monitor_id=? WHERE id=?", (monitor_id, track_id))

    def list_tracks(self, chat_id: str) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM tracks WHERE chat_id=? AND active=1 ORDER BY id", (chat_id,))]

    def active_tracks(self) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM tracks WHERE active=1")]

    def track_by_monitor(self, monitor_id: str) -> dict | None:
        rows = self._all("SELECT * FROM tracks WHERE monitor_id=? AND active=1", (monitor_id,))
        return dict(rows[0]) if rows else None

    def stop_track(self, chat_id: str, track_id: int) -> dict | None:
        rows = self._all("SELECT * FROM tracks WHERE id=? AND chat_id=? AND active=1", (track_id, chat_id))
        if not rows:
            return None
        self._x("UPDATE tracks SET active=0 WHERE id=?", (track_id,))
        return dict(rows[0])

    def update_track_price(self, track_id: int, price: int | None, checked_at: str, alerted: int | None = None,
                           reset_alert: bool = False) -> None:
        if reset_alert:      # back above the target: the next drop below it is news again
            self._x("UPDATE tracks SET last_price=?, last_checked_at=?, last_alerted_price=NULL WHERE id=?",
                    (price, checked_at, track_id))
        elif alerted is None:
            self._x("UPDATE tracks SET last_price=?, last_checked_at=? WHERE id=?", (price, checked_at, track_id))
        else:
            self._x("UPDATE tracks SET last_price=?, last_checked_at=?, last_alerted_price=? WHERE id=?",
                    (price, checked_at, alerted, track_id))

    def count_active_tracks(self) -> int:
        return self._all("SELECT COUNT(*) n FROM tracks WHERE active=1")[0]["n"]

    # ---- alerts (lease → ack, so a failed WhatsApp send is retried) ---------------------------------
    def queue_alert(self, chat_id: str, message: str) -> None:
        self._x("INSERT INTO alerts(chat_id, message, created_at) VALUES(?,?,?)", (chat_id, message, int(time.time())))

    def lease_alerts(self, lease_s: int = 120, limit: int = 20) -> list[dict]:
        now = int(time.time())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            rows = self._db.execute(
                "SELECT id, chat_id, message FROM alerts WHERE delivered_at IS NULL AND "
                "(leased_until IS NULL OR leased_until < ?) ORDER BY id LIMIT ?", (now, limit)).fetchall()
            for r in rows:
                self._db.execute("UPDATE alerts SET leased_until=? WHERE id=?", (now + lease_s, r["id"]))
            self._db.execute("COMMIT")
        return [dict(r) for r in rows]

    def ack_alerts(self, ids: list[int]) -> None:
        now = int(time.time())
        for i in ids:
            self._x("UPDATE alerts SET delivered_at=? WHERE id=?", (now, int(i)))
