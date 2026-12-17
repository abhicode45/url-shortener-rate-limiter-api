"""Threaded HTTP REST API server with Token Bucket rate limiting and Web UI."""

from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from rate_limiter import TokenBucketRateLimiter
from storage import URLRepository

ROOT = Path(__file__).resolve().parent.parent
STATIC_INDEX = ROOT / "web" / "index.html"


def make_handler(repo: URLRepository, limiter: TokenBucketRateLimiter):
    """Build a request handler bound to the repository and rate limiter instances."""

    class ShortenerHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(
            self,
            status: int,
            payload: dict[str, Any],
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 16_384:
                raise ValueError("Invalid request body length")
            raw = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def _check_rate_limit(self) -> dict[str, str] | None:
            client_ip = self.client_address[0]
            allowed, meta = limiter.allow_request(client_ip)
            headers = {
                "X-RateLimit-Limit": str(int(meta["capacity"])),
                "X-RateLimit-Remaining": str(int(meta["remaining_tokens"])),
            }
            if not allowed:
                headers["Retry-After"] = str(meta["retry_after_sec"])
                self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {
                        "error": "rate_limit_exceeded",
                        "message": "Too many requests. Please retry after cooldown.",
                        "retry_after_sec": meta["retry_after_sec"],
                    },
                    headers,
                )
                return None
            return headers

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]

            if path == "/":
                html = STATIC_INDEX.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"status": "healthy", "service": "url-shortener-api"})
                return

            if path == "/api/urls":
                headers = self._check_rate_limit()
                if headers is None:
                    return
                self._send_json(HTTPStatus.OK, {"items": repo.list_recent()}, headers)
                return

            if path.startswith("/api/stats/"):
                headers = self._check_rate_limit()
                if headers is None:
                    return
                code = path.removeprefix("/api/stats/").strip("/")
                stats = repo.get_stats(code)
                if not stats:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"}, headers)
                    return
                self._send_json(HTTPStatus.OK, stats, headers)
                return

            code = path.strip("/")
            if code and "/" not in code:
                target = repo.resolve_and_track(
                    code,
                    client_ip=self.client_address[0],
                    user_agent=self.headers.get("User-Agent", ""),
                )
                if target:
                    self.send_response(HTTPStatus.FOUND)
                    self.send_header("Location", target)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "route_or_short_code_not_found"})

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            if path != "/api/shorten":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "endpoint_not_found"})
                return

            headers = self._check_rate_limit()
            if headers is None:
                return

            try:
                body = self._read_json_body()
                long_url = str(body.get("url", ""))
                alias = body.get("custom_alias")
                record = repo.create_short_url(long_url, str(alias) if alias else None)
                host = self.headers.get("Host", "localhost:8080")
                record["short_url"] = f"http://{host}/{record['short_code']}"
                self._send_json(HTTPStatus.CREATED, record, headers)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "validation_error", "message": str(exc)}, headers)

    return ShortenerHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    db_path: str | Path = ROOT / "urls.db",
    capacity: int = 20,
    refill_rate_per_sec: float = 1.0,
) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer ready to serve requests."""
    repo = URLRepository(db_path)
    limiter = TokenBucketRateLimiter(capacity=capacity, refill_rate_per_sec=refill_rate_per_sec)
    handler = make_handler(repo, limiter)
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    server = create_server()
    host, port = server.server_address
    print(f"URL Shortener & Rate Limiter API listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down cleanly...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
