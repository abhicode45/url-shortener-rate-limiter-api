"""SQLite-backed URL storage and Base62 short-code generator."""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
from urllib.parse import urlparse

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
BASE = len(ALPHABET)


def encode_base62(num: int) -> str:
    """Encode a non-negative integer into a Base62 string."""
    if num < 0:
        raise ValueError("num must be non-negative")
    if num == 0:
        return ALPHABET[0]
    chars: list[str] = []
    while num > 0:
        num, rem = divmod(num, BASE)
        chars.append(ALPHABET[rem])
    return "".join(reversed(chars))


def validate_http_url(url: str) -> str:
    """Validate and normalize an HTTP/HTTPS URL."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL must start with http:// or https:// and include a valid host")
    return cleaned


class URLRepository:
    """Thread-safe SQLite repository for shortened URLs and click audit logs."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS urls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    short_code TEXT NOT NULL UNIQUE,
                    long_url TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    click_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_urls_short_code ON urls(short_code);

                CREATE TABLE IF NOT EXISTS click_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    short_code TEXT NOT NULL,
                    clicked_at TEXT NOT NULL,
                    client_ip TEXT,
                    user_agent TEXT,
                    FOREIGN KEY (short_code) REFERENCES urls(short_code) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_clicks_short_code ON click_events(short_code);
                """
            )

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def create_short_url(self, long_url: str, custom_alias: str | None = None) -> dict[str, object]:
        """Persist a new shortened URL and return its metadata."""
        normalized = validate_http_url(long_url)
        created_at = self._now_iso()

        with self._lock, self._connect() as conn:
            if custom_alias:
                alias = custom_alias.strip()
                if not alias.isalnum() or not (3 <= len(alias) <= 24):
                    raise ValueError("Custom alias must be 3-24 alphanumeric characters")
                existing = conn.execute(
                    "SELECT short_code FROM urls WHERE short_code = ?", (alias,)
                ).fetchone()
                if existing:
                    raise ValueError(f"Alias '{alias}' is already taken")
                conn.execute(
                    "INSERT INTO urls (short_code, long_url, created_at) VALUES (?, ?, ?)",
                    (alias, normalized, created_at),
                )
                code = alias
            else:
                digest = hashlib.sha256(f"{normalized}|{created_at}".encode()).hexdigest()
                seed_num = int(digest[:10], 16)
                code = encode_base62(seed_num)[:7]
                # Ensure collision-free short code
                suffix = 0
                while conn.execute("SELECT 1 FROM urls WHERE short_code = ?", (code,)).fetchone():
                    suffix += 1
                    code = encode_base62(seed_num + suffix)[:7]
                conn.execute(
                    "INSERT INTO urls (short_code, long_url, created_at) VALUES (?, ?, ?)",
                    (code, normalized, created_at),
                )

            row = conn.execute(
                "SELECT short_code, long_url, created_at, click_count FROM urls WHERE short_code = ?",
                (code,),
            ).fetchone()
            return dict(row)

    def resolve_and_track(self, short_code: str, client_ip: str = "", user_agent: str = "") -> str | None:
        """Resolve a short code to its destination URL and atomically record a click event."""
        clicked_at = self._now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT long_url FROM urls WHERE short_code = ?", (short_code,)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE urls SET click_count = click_count + 1 WHERE short_code = ?",
                (short_code,),
            )
            conn.execute(
                "INSERT INTO click_events (short_code, clicked_at, client_ip, user_agent) VALUES (?, ?, ?, ?)",
                (short_code, clicked_at, client_ip[:64], user_agent[:180]),
            )
            return str(row["long_url"])

    def get_stats(self, short_code: str) -> dict[str, object] | None:
        """Return URL metadata and the 10 most recent click events."""
        with self._lock, self._connect() as conn:
            url_row = conn.execute(
                "SELECT short_code, long_url, created_at, click_count FROM urls WHERE short_code = ?",
                (short_code,),
            ).fetchone()
            if not url_row:
                return None
            events = conn.execute(
                "SELECT clicked_at, client_ip, user_agent FROM click_events WHERE short_code = ? ORDER BY id DESC LIMIT 10",
                (short_code,),
            ).fetchall()
            data = dict(url_row)
            data["recent_clicks"] = [dict(e) for e in events]
            return data

    def list_recent(self, limit: int = 20) -> list[dict[str, object]]:
        """List recently created shortened URLs."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT short_code, long_url, created_at, click_count FROM urls ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
