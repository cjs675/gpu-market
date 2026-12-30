"""Lightweight SQLite WAL store for GPU floor price history."""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from gpu_market.models import GpuOffer

RETENTION_SECONDS = 7 * 24 * 3600  # Keep 7 days of raw floor snapshots
INDEX_RETENTION_DAYS = 365  # Keep 1 year of daily benchmark fixings


def _canonical_key(model: str) -> str:
    return model.upper().strip()


class MarketStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS price_floors (
                    ts INTEGER NOT NULL,
                    gpu_key TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    min_price REAL NOT NULL,
                    vram_gb REAL NOT NULL,
                    available_offers INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_floors_key_ts ON price_floors (gpu_key, ts)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS index_daily (
                    day TEXT NOT NULL,
                    index_id TEXT NOT NULL,
                    last REAL NOT NULL,
                    low REAL NOT NULL,
                    high REAL NOT NULL,
                    n_samples INTEGER NOT NULL,
                    PRIMARY KEY (day, index_id)
                )
                """
            )

    def record_snapshot(self, offers: list[GpuOffer]) -> None:
        if not offers:
            return
        ts = int(time.time())
        floors: dict[tuple[str, str], tuple[float, float, int]] = {}
        for o in offers:
            if o.availability == "out_of_stock" or o.price_usd_hr <= 0:
                continue
            key = (_canonical_key(o.gpu_model), o.provider)
            cur = floors.get(key)
            if cur is None:
                floors[key] = (o.price_usd_hr, o.vram_gb, 1)
            else:
                floors[key] = (min(cur[0], o.price_usd_hr), max(cur[1], o.vram_gb), cur[2] + 1)

        rows = [
            (ts, gpu_key, provider, min_price, vram_gb, cnt)
            for (gpu_key, provider), (min_price, vram_gb, cnt) in floors.items()
        ]
        cutoff = ts - RETENTION_SECONDS
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO price_floors (
                    ts, gpu_key, provider, min_price, vram_gb, available_offers
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.execute("DELETE FROM price_floors WHERE ts < ?", (cutoff,))

    def get_history(self, gpu_model: str, hours: int = 24) -> list[dict]:
        since = int(time.time()) - max(1, hours) * 3600
        key = _canonical_key(gpu_model)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT ts, provider, min_price, vram_gb, available_offers
                FROM price_floors
                WHERE gpu_key = ? AND ts >= ?
                ORDER BY ts ASC
                """,
                (key, since),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_24h_lows(self) -> dict[str, float]:
        since = int(time.time()) - 24 * 3600
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT gpu_key, MIN(min_price) AS low
                FROM price_floors
                WHERE ts >= ?
                GROUP BY gpu_key
                """,
                (since,),
            ).fetchall()
        return {r["gpu_key"]: float(r["low"]) for r in rows}

    def record_index_daily(
        self,
        index_id: str,
        value: float,
        n_samples: int = 1,
        day: str | None = None,
    ) -> None:
        if value <= 0:
            return
        day_str = day or datetime.now(UTC).date().isoformat()
        cutoff = (datetime.now(UTC).date() - timedelta(days=INDEX_RETENTION_DAYS)).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO index_daily (day, index_id, last, low, high, n_samples)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(day, index_id) DO UPDATE SET
                    last = excluded.last,
                    low = MIN(index_daily.low, excluded.last),
                    high = MAX(index_daily.high, excluded.last),
                    n_samples = excluded.n_samples
                """,
                (day_str, index_id, value, value, value, n_samples),
            )
            conn.execute("DELETE FROM index_daily WHERE day < ?", (cutoff,))

    def get_index_history(self, index_id: str, days: int = 30) -> list[dict]:
        since = (datetime.now(UTC).date() - timedelta(days=max(1, days))).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT day, last, low, high, n_samples
                FROM index_daily
                WHERE index_id = ? AND day >= ?
                ORDER BY day ASC
                """,
                (index_id, since),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_index_summary(self, index_id: str, days: int = 30) -> dict:
        series = self.get_index_history(index_id, days=max(days, 30))
        if not series:
            return {
                "last": None,
                "as_of": None,
                "low_30d": None,
                "high_30d": None,
                "change_1w_pct": None,
                "change_4w_pct": None,
                "n_samples": 0,
                "series": [],
            }
        latest = series[-1]
        last_val = float(latest["last"])
        latest_date = datetime.fromisoformat(latest["day"]).date()

        def _delta_pct(days_back: int) -> float | None:
            target = (latest_date - timedelta(days=days_back)).isoformat()
            prev_row = next((r for r in reversed(series) if r["day"] <= target), None)
            if prev_row is None or float(prev_row["last"]) <= 0:
                return None
            prev = float(prev_row["last"])
            return round(((last_val - prev) / prev) * 100.0, 2)

        window = series[-days:]
        return {
            "last": last_val,
            "as_of": latest["day"],
            "low_30d": min(float(r["low"]) for r in window),
            "high_30d": max(float(r["high"]) for r in window),
            "change_1w_pct": _delta_pct(7),
            "change_4w_pct": _delta_pct(28),
            "n_samples": int(latest["n_samples"]),
            "series": [{"day": r["day"], "last": float(r["last"])} for r in window],
        }
