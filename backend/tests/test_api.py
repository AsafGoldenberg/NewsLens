import asyncio
import os
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The app must import without a real key; no test talks to OpenAI.
os.environ.setdefault("OPENAI_API_KEY", "test-key-not-used")

import httpx
from fastapi.testclient import TestClient

from app import main
from app.llm import AnalysisError
from app.rate_limit import RateLimiter
from app.scraper import ScrapeError, _ensure_public_url, scrape_article

LONG_TEXT = " ".join(["word"] * 100)

ANALYSIS = {
    "title": None,
    "political_lean": "Center",
    "political_lean_score": 0,
    "emotional_language_score": 2,
    "confidence": 0.85,
    "flagged_terms": [],
    "framing_analysis": {
        "quoted_sources": [],
        "centered_perspective": "x",
        "missing_perspectives": [],
    },
    "missing_context": [],
    "headline_body_consistency": {"score": 8, "explanation": "x"},
    "summary": "s",
    "caveat": "c",
}


def fake_getaddrinfo(ip: str):
    async def _resolve(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    return _resolve


def run(coro):
    return asyncio.run(coro)


class UrlSafetyTests(unittest.TestCase):
    def check(self, url: str, resolves_to: str = "93.184.216.34"):
        async def go():
            loop = asyncio.get_running_loop()
            with patch.object(loop, "getaddrinfo", fake_getaddrinfo(resolves_to)):
                await _ensure_public_url(url)

        run(go())

    def test_public_http_and_https_are_allowed(self):
        self.check("http://example.com/news")
        self.check("https://example.com/news")

    def test_other_schemes_are_rejected(self):
        for url in ("file:///etc/passwd", "ftp://example.com/x", "gopher://x", "example.com"):
            with self.subTest(url=url), self.assertRaises(ScrapeError) as ctx:
                self.check(url)
            self.assertEqual(ctx.exception.status_code, 400)

    def test_private_and_local_addresses_are_rejected(self):
        for ip in (
            "127.0.0.1",
            "10.0.0.5",
            "172.16.0.1",
            "192.168.1.1",
            "169.254.169.254",  # cloud metadata endpoint
            "0.0.0.0",
            "100.64.0.1",  # carrier-grade NAT
            "::1",
            "fd00::1",
            "::ffff:127.0.0.1",
        ):
            with self.subTest(ip=ip), self.assertRaises(ScrapeError):
                self.check("http://innocent-looking.example/", resolves_to=ip)

    def test_credentials_in_url_are_rejected(self):
        with self.assertRaises(ScrapeError):
            self.check("http://user:pass@example.com/")


class ScraperFetchTests(unittest.TestCase):
    def scrape(self, handler, resolves_to="93.184.216.34"):
        transport = httpx.MockTransport(handler)
        real_client = httpx.AsyncClient

        def client_factory(**kwargs):
            return real_client(transport=transport, **kwargs)

        async def go():
            loop = asyncio.get_running_loop()
            with patch.object(loop, "getaddrinfo", fake_getaddrinfo(resolves_to)), patch(
                "app.scraper.httpx.AsyncClient", side_effect=client_factory
            ):
                return await scrape_article("https://news.example/story")

        return run(go())

    def test_extracts_title_and_paragraphs(self):
        html = (
            "<html><head><title>T</title></head><body><h1>Headline</h1>"
            f"<p>{LONG_TEXT}</p><p>too short</p></body></html>"
        )
        result = self.scrape(
            lambda req: httpx.Response(200, html=html)
        )
        self.assertEqual(result["title"], "Headline")
        self.assertEqual(result["text"], LONG_TEXT)

    def test_redirect_to_internal_host_is_blocked(self):
        def handler(request):
            if request.url.host == "news.example":
                return httpx.Response(302, headers={"location": "http://internal.example/"})
            return httpx.Response(200, html="<p>secret</p>")

        async def resolve(host, port, **kwargs):
            ip = "10.0.0.1" if host == "internal.example" else "93.184.216.34"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

        transport = httpx.MockTransport(handler)
        real_client = httpx.AsyncClient

        async def go():
            loop = asyncio.get_running_loop()
            with patch.object(loop, "getaddrinfo", resolve), patch(
                "app.scraper.httpx.AsyncClient",
                side_effect=lambda **kw: real_client(transport=transport, **kw),
            ):
                return await scrape_article("https://news.example/story")

        with self.assertRaises(ScrapeError) as ctx:
            run(go())
        self.assertEqual(ctx.exception.status_code, 400)

    def test_upstream_error_status_becomes_502(self):
        with self.assertRaises(ScrapeError) as ctx:
            self.scrape(lambda req: httpx.Response(404))
        self.assertEqual(ctx.exception.status_code, 502)

    def test_non_html_is_rejected(self):
        with self.assertRaises(ScrapeError):
            self.scrape(lambda req: httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}))

    def test_oversized_page_is_rejected(self):
        with patch("app.scraper.MAX_RESPONSE_BYTES", 100):
            with self.assertRaises(ScrapeError):
                self.scrape(lambda req: httpx.Response(200, html="<p>" + "x" * 1000 + "</p>"))


class AnalyzeEndpointTests(unittest.TestCase):
    def setUp(self):
        main.analyze_rate_limit.reset()
        self.client = TestClient(main.app)

    def post(self, **body):
        return self.client.post("/analyze", json=body)

    def test_text_analysis_succeeds(self):
        with patch("app.main.analyze_with_llm", AsyncMock(return_value=ANALYSIS)):
            response = self.post(input_type="text", content=LONG_TEXT)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["political_lean"], "Center")
        self.assertEqual(response.json()["confidence"], 0.85)

    def test_oversized_content_is_rejected_before_any_work(self):
        llm = AsyncMock(return_value=ANALYSIS)
        with patch("app.main.analyze_with_llm", llm):
            response = self.post(input_type="text", content="a " * 30_000)
        self.assertEqual(response.status_code, 422)
        llm.assert_not_called()

    def test_scrape_errors_keep_their_status(self):
        with patch(
            "app.main.scrape_article",
            AsyncMock(side_effect=ScrapeError("This URL points to a private or local address.", 400)),
        ):
            response = self.post(input_type="url", content="http://127.0.0.1/")
        self.assertEqual(response.status_code, 400)
        self.assertIn("private", response.json()["detail"])

    def test_llm_errors_are_reported_without_internals(self):
        with patch(
            "app.main.analyze_with_llm",
            AsyncMock(side_effect=AnalysisError("The analysis service is unavailable. Please try again later.")),
        ):
            response = self.post(input_type="text", content=LONG_TEXT)
        self.assertEqual(response.status_code, 502)

    def test_unexpected_errors_are_not_echoed(self):
        with patch(
            "app.main.analyze_with_llm",
            AsyncMock(side_effect=RuntimeError("sk-secret leaked in message")),
        ), self.assertLogs("app.main", level="ERROR"):
            response = self.post(input_type="text", content=LONG_TEXT)
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("sk-secret", response.text)

    def test_cors_allows_only_configured_origins(self):
        allowed = self.client.options(
            "/analyze",
            headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"},
        )
        self.assertEqual(allowed.headers.get("access-control-allow-origin"), "http://localhost:5173")

        blocked = self.client.options(
            "/analyze",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
        )
        self.assertNotIn("access-control-allow-origin", blocked.headers)


class RateLimiterTests(unittest.TestCase):
    def test_blocks_after_limit_and_recovers_after_window(self):
        now = [0.0]
        limiter = RateLimiter(max_requests=2, window_seconds=60, clock=lambda: now[0])
        request = type("Req", (), {"client": type("C", (), {"host": "1.2.3.4"})()})()

        limiter(request)
        limiter(request)
        with self.assertRaises(Exception) as ctx:
            limiter(request)
        self.assertEqual(ctx.exception.status_code, 429)

        now[0] = 61.0
        limiter(request)  # window passed: allowed again

    def test_endpoint_returns_429(self):
        main.analyze_rate_limit.reset()
        client = TestClient(main.app)
        with patch.object(main.analyze_rate_limit, "max_requests", 1), patch(
            "app.main.analyze_with_llm", AsyncMock(return_value=ANALYSIS)
        ):
            first = client.post("/analyze", json={"input_type": "text", "content": LONG_TEXT})
            second = client.post("/analyze", json={"input_type": "text", "content": LONG_TEXT})
        main.analyze_rate_limit.reset()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertIn("retry-after", second.headers)


if __name__ == "__main__":
    unittest.main()
