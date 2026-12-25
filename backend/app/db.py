"""SQLite persistence. One file, WAL mode, parameterized queries only.
Good for a single server; move to Postgres when you run more than one."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshot (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS spend (
    day TEXT NOT NULL,
    creature_id INTEGER NOT NULL,
    usd REAL NOT NULL DEFAULT 0,
    calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, creature_id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tick INTEGER NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    name TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_kind ON events(kind);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    gift_id TEXT NOT NULL,
    display_name TEXT,
    amount_cents INTEGER NOT NULL,
    currency TEXT NOT NULL,
    status TEXT NOT NULL,           -- pending | paid | fulfilled | failed
    provider_ref TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS thoughts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tick INTEGER NOT NULL,
    creature_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    reason TEXT NOT NULL,
    source TEXT NOT NULL,
    thought TEXT NOT NULL,
    plan TEXT NOT NULL,           -- JSON list of accepted steps
    rejected_steps INTEGER NOT NULL,
    tokens_in INTEGER NOT NULL,
    tokens_out INTEGER NOT NULL,
    latency_ms INTEGER NOT NULL,
    heart_rate INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS thoughts_creature ON thoughts(creature_id, id);
-- Research log: append-only, never read by the game itself.
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    config TEXT NOT NULL,         -- JSON, no secrets
    started_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memory_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    tick INTEGER NOT NULL,
    creature_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    importance INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    tick INTEGER NOT NULL,
    day INTEGER NOT NULL,
    clock TEXT NOT NULL,
    creature_id INTEGER NOT NULL,
    x INTEGER NOT NULL,
    y INTEGER NOT NULL,
    action TEXT,
    asleep INTEGER NOT NULL,
    viewers INTEGER NOT NULL,
    body TEXT NOT NULL,           -- JSON: needs, fear, health, heart rate
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS diary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    creature_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    generation INTEGER NOT NULL,
    day INTEGER NOT NULL,
    tick INTEGER NOT NULL,
    text TEXT NOT NULL,
    beliefs TEXT NOT NULL,        -- JSON list
    model TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS diary_creature ON diary(creature_id, id);
CREATE TABLE IF NOT EXISTS snapshot_archive (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL,
    reason TEXT NOT NULL,
    archived_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS webhook_events (
    id TEXT PRIMARY KEY,
    received_at REAL NOT NULL
);
"""

# Columns added after the first release; older databases get them on open.
ADDED_COLUMNS = {
    "thoughts": {
        "run_id": "INTEGER", "model": "TEXT", "prompt_version": "TEXT",
        "perception": "TEXT", "proposed": "TEXT", "body": "TEXT", "remember": "TEXT", "mood": "TEXT",
    },
}
RESEARCH_TABLES = ("runs", "thoughts", "memory_log", "samples", "diary", "events", "spend")


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(SCHEMA)
        for table, columns in ADDED_COLUMNS.items():
            have = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            for name, sql_type in columns.items():
                if name not in have:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
        self.run_id: int | None = None

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    # ---------------------------------------------------------- snapshot
    def save_snapshot(self, data: dict) -> None:
        payload = json.dumps(data, separators=(",", ":"))
        self._exec(
            "INSERT INTO snapshot (id, data, updated_at) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
            (payload, time.time()),
        )

    def load_snapshot(self) -> dict | None:
        row = self._exec("SELECT data FROM snapshot WHERE id = 1").fetchone()
        return json.loads(row["data"]) if row else None

    def archive_snapshot(self, reason: str) -> None:
        """Keep a copy of the stored world before a new one replaces it."""
        self._exec(
            "INSERT INTO snapshot_archive (data, reason, archived_at) SELECT data, ?, ? FROM snapshot WHERE id = 1",
            (reason[:200], time.time()),
        )

    # ------------------------------------------------------ research log
    def begin_run(self, label: str, prompt_version: str, config: dict) -> int:
        """A new run row whenever the label, prompt or settings change, so
        every logged row says which conditions it was made under."""
        cfg = json.dumps(config, sort_keys=True)
        row = self._exec("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        if row and (row["label"], row["prompt_version"], row["config"]) == (label, prompt_version, cfg):
            self.run_id = row["id"]
        else:
            self.run_id = self._exec(
                "INSERT INTO runs (label, prompt_version, config, started_at) VALUES (?, ?, ?, ?)",
                (label, prompt_version, cfg, time.time()),
            ).lastrowid
        return self.run_id

    def add_memories(self, rows: list[tuple[int, int, str, str, int]]) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute("BEGIN")
            self._conn.executemany(
                "INSERT INTO memory_log (run_id, tick, creature_id, kind, text, importance, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(self.run_id, *r, now) for r in rows],
            )
            self._conn.execute("COMMIT")

    def add_sample(self, s: dict) -> None:
        self._exec(
            "INSERT INTO samples (run_id, tick, day, clock, creature_id, x, y, action, asleep, viewers, body, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self.run_id, s["tick"], s["day"], s["clock"], s["creature_id"], s["x"], s["y"], s["action"],
             int(s["asleep"]), s["viewers"], json.dumps(s["body"]), time.time()),
        )

    def add_diary(self, creature_id: int, name: str, generation: int, day: int, tick: int, text: str,
                  beliefs: list[str], model: str) -> None:
        self._exec(
            "INSERT INTO diary (run_id, creature_id, name, generation, day, tick, text, beliefs, model, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self.run_id, creature_id, name, generation, day, tick, text, json.dumps(beliefs), model, time.time()),
        )

    def diaries(self, limit: int = 30, creature_id: int | None = None) -> list[dict]:
        """Newest first."""
        where, params = ("WHERE creature_id = ? ", (creature_id,)) if creature_id is not None else ("", ())
        rows = self._exec(
            f"SELECT creature_id, name, generation, day, text, beliefs FROM diary {where}ORDER BY id DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [dict(r) | {"beliefs": json.loads(r["beliefs"])} for r in rows]

    def iter_table(self, table: str):
        """Every row of a research table, oldest first, for export."""
        if table not in RESEARCH_TABLES:
            raise ValueError(f"not a research table: {table}")
        last = 0
        while True:
            rows = self._exec(f"SELECT rowid AS _rowid, * FROM {table} WHERE rowid > ? ORDER BY rowid LIMIT 1000", (last,)).fetchall()
            if not rows:
                return
            for r in rows:
                yield {k: r[k] for k in r.keys() if k != "_rowid"}
            last = rows[-1]["_rowid"]

    def clear_snapshot(self) -> None:
        self._exec("DELETE FROM snapshot")

    # ------------------------------------------------------------- spend
    def add_spend(self, day: str, creature_id: int, usd: float) -> None:
        self._exec(
            "INSERT INTO spend (day, creature_id, usd, calls) VALUES (?, ?, ?, 1) "
            "ON CONFLICT(day, creature_id) DO UPDATE SET usd = usd + excluded.usd, calls = calls + 1",
            (day, creature_id, usd),
        )

    def spend_for_day(self, day: str) -> float:
        row = self._exec("SELECT COALESCE(SUM(usd), 0) AS s FROM spend WHERE day = ?", (day,)).fetchone()
        return float(row["s"])

    def spend_history(self, days: int = 14) -> list[dict]:
        rows = self._exec(
            "SELECT day, ROUND(SUM(usd), 4) AS usd, SUM(calls) AS calls FROM spend GROUP BY day ORDER BY day DESC LIMIT ?",
            (days,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ events
    def add_events(self, events: list[tuple[int, str, str, str | None]]) -> None:
        if not events:
            return
        now = time.time()
        with self._lock:
            self._conn.executemany(
                "INSERT INTO events (tick, kind, text, name, created_at) VALUES (?, ?, ?, ?, ?)",
                [(t, k, txt, n, now) for t, k, txt, n in events],
            )

    def history(self, kinds: tuple[str, ...], limit: int = 100) -> list[dict]:
        marks = ",".join("?" for _ in kinds)
        rows = self._exec(
            f"SELECT tick, kind, text, name, created_at FROM events WHERE kind IN ({marks}) ORDER BY id DESC LIMIT ?",
            (*kinds, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    # ----------------------------------------------------------- thoughts
    def add_thought(self, t: dict) -> None:
        self._exec(
            "INSERT INTO thoughts (tick, creature_id, name, reason, source, thought, plan, rejected_steps, tokens_in, "
            "tokens_out, latency_ms, heart_rate, created_at, run_id, model, prompt_version, perception, proposed, body, remember, mood) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (t["tick"], t["creature_id"], t["name"], t["reason"], t["source"], t["thought"], json.dumps(t["accepted"]),
             t["rejected_steps"], t["tokens_in"], t["tokens_out"], t["latency_ms"], t["body"]["heart_rate"], time.time(), self.run_id, t["model"], t["prompt_version"], t["perception"],
             json.dumps(t["proposed"]), json.dumps(t["body"]), t["remember"], t["mood"]),
        )

    def thoughts(self, limit: int = 200, creature_id: int | None = None) -> list[dict]:
        sql = "SELECT * FROM thoughts"
        params: tuple = ()
        if creature_id is not None:
            sql += " WHERE creature_id = ?"
            params = (creature_id,)
        rows = self._exec(sql + " ORDER BY id DESC LIMIT ?", (*params, limit)).fetchall()
        return [dict(r) | {"plan": json.loads(r["plan"])} for r in rows]

    # ------------------------------------------------------------ orders
    def create_order(self, order_id: str, gift_id: str, display_name: str | None, amount_cents: int, currency: str) -> None:
        now = time.time()
        self._exec(
            "INSERT INTO orders (id, gift_id, display_name, amount_cents, currency, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)",
            (order_id, gift_id, display_name, amount_cents, currency, now, now),
        )

    def get_order(self, order_id: str) -> dict | None:
        row = self._exec("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return dict(row) if row else None

    def set_order_status(self, order_id: str, status: str, provider_ref: str | None = None, only_from: str | None = None) -> bool:
        """Atomic status transition. With only_from, it succeeds only if the
        order is currently in that status (prevents double fulfilment)."""
        sql = "UPDATE orders SET status = ?, provider_ref = COALESCE(?, provider_ref), updated_at = ? WHERE id = ?"
        params: tuple = (status, provider_ref, time.time(), order_id)
        if only_from:
            sql += " AND status = ?"
            params += (only_from,)
        return self._exec(sql, params).rowcount == 1

    def recent_gifts(self, limit: int = 20) -> list[dict]:
        rows = self._exec(
            "SELECT gift_id, display_name, updated_at FROM orders WHERE status = 'fulfilled' ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_webhook_seen(self, event_id: str) -> bool:
        """Returns False if this webhook event was already processed."""
        try:
            self._exec("INSERT INTO webhook_events (id, received_at) VALUES (?, ?)", (event_id, time.time()))
            return True
        except sqlite3.IntegrityError:
            return False
