"""Automated unit and HTTP integration tests for URL Shortener & Rate Limiter API."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from rate_limiter import TokenBucketRateLimiter
from server import create_server
from storage import URLRepository, encode_base62


class TestBase62AndLimiter(unittest.TestCase):
    def test_base62_encoding(self) -> None:
        self.assertEqual(encode_base62(0), "0")
        self.assertEqual(encode_base62(61), "z")
        self.assertEqual(encode_base62(62), "10")

    def test_token_bucket_refill_and_throttling(self) -> None:
        fake_now = [0.0]
        limiter = TokenBucketRateLimiter(capacity=2, refill_rate_per_sec=1.0, clock=lambda: fake_now[0])

        ok1, _ = limiter.allow_request("ip-1")
        ok2, _ = limiter.allow_request("ip-1")
        ok3, meta3 = limiter.allow_request("ip-1")
        self.assertTrue(ok1)
        self.assertTrue(ok2)
        self.assertFalse(ok3)
        self.assertGreater(meta3["retry_after_sec"], 0.0)

        fake_now[0] += 1.2
        ok4, _ = limiter.allow_request("ip-1")
        self.assertTrue(ok4)


class TestURLRepositoryAndHTTPAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"
        self.server = create_server(host="127.0.0.1", port=0, db_path=self.db_path, capacity=5, refill_rate_per_sec=0.1)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _request(self, path: str, method: str = "GET", payload: dict | None = None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method)
        return urllib.request.urlopen(req)

    def test_health_shorten_stats_and_rate_limit(self) -> None:
        with self._request("/api/health") as resp:
            self.assertEqual(resp.status, 200)

        with self._request("/api/shorten", method="POST", payload={"url": "https://github.com/abhicode45", "custom_alias": "gh45"}) as resp:
            self.assertEqual(resp.status, 201)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(body["short_code"], "gh45")

        # Verify redirect tracking via repository directly & HTTP stats endpoint
        repo = URLRepository(self.db_path)
        dest = repo.resolve_and_track("gh45", "127.0.0.1", "unittest")
        self.assertEqual(dest, "https://github.com/abhicode45")

        with self._request("/api/stats/gh45") as resp:
            stats = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(stats["click_count"], 1)

        # Exhaust remaining capacity (3 more requests -> 5 total, 6th returns 429)
        for _ in range(3):
            with self._request("/api/urls") as resp:
                self.assertEqual(resp.status, 200)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._request("/api/urls")
        self.assertEqual(ctx.exception.code, 429)
        ctx.exception.close()

    def test_invalid_url_rejected(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._request("/api/shorten", method="POST", payload={"url": "not-a-valid-url"})
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
