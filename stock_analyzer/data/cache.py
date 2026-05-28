# =============================================================================
# data/cache.py — SQLite-backed cache to minimise API calls
# =============================================================================

import sqlite3
import json
import time
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


def _conn():
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    con = sqlite3.connect(config.CACHE_DB)
    con.execute(
        """CREATE TABLE IF NOT EXISTS cache (
               key        TEXT PRIMARY KEY,
               value      TEXT,
               expires_at REAL
           )"""
    )
    con.commit()
    return con


def get(key: str):
    """Return cached value or None if missing / expired."""
    with _conn() as con:
        row = con.execute(
            "SELECT value, expires_at FROM cache WHERE key=?", (key,)
        ).fetchone()
    if row is None:
        return None
    value, expires_at = row
    if expires_at and time.time() > expires_at:
        return None          # stale
    return json.loads(value)


def set(key: str, value, ttl_seconds: int = 3600 * 6):
    """Store value with a TTL (default 6 hours)."""
    expires_at = time.time() + ttl_seconds if ttl_seconds else None
    with _conn() as con:
        con.execute(
            "INSERT OR REPLACE INTO cache(key, value, expires_at) VALUES (?,?,?)",
            (key, json.dumps(value), expires_at),
        )


def invalidate(key: str):
    with _conn() as con:
        con.execute("DELETE FROM cache WHERE key=?", (key,))
