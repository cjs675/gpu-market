"""Lightweight SQLite WAL store for GPU floor price history."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from gpu_market.models import GpuOffer

RETENTION_SECONDS = 7 * 24 * 3600  # Keep 7 days on Pi 4 SD card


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
