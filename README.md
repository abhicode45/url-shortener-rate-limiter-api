# URL Shortener & Token-Bucket Rate Limiter API

Full-stack Software Engineering project built with **Python (standard library `ThreadingHTTPServer`, `sqlite3`, `threading`, `unittest`)** and a responsive **HTML/CSS/JavaScript** dashboard.

## Engineering Highlights
- **Thread-Safe Token Bucket Rate Limiter (`src/rate_limiter.py`):** Per-IP $O(1)$ lookup with configurable burst capacity, steady refill rate, and HTTP `429 Too Many Requests` + `Retry-After` / `X-RateLimit-*` headers.
- **SQLite Relational Storage (`src/storage.py`):** Normalized `urls` and `click_events` tables with foreign keys, indexed lookups, atomic click counting, URL validation, and Base62 short-code encoding.
- **REST API Endpoints (`src/server.py`):**
  - `POST /api/shorten` — Shorten a URL with optional alphanumeric `custom_alias`
  - `GET /<short_code>` — `302 Found` redirect with click-event audit logging
  - `GET /api/stats/<short_code>` — Click metrics & recent audit events
  - `GET /api/urls` & `GET /api/health`
- **Automated Test Suite (`tests/test_api.py`) & GitHub Actions CI:** Unit tests for Base62 + deterministic clock rate-limiter refill/throttling, plus live HTTP integration tests.

## Quick Start & Tests

```bash
# Run automated tests
python -m unittest discover -s tests -v

# Start local API + Web UI
python src/server.py
```
