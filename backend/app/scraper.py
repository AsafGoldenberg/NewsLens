import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MiB of HTML is far more than any article needs
MAX_TEXT_CHARS = 12000
REQUEST_TIMEOUT = 10.0


class ScrapeError(Exception):
    """A URL could not be fetched or turned into article text.

    `status_code` is the HTTP status the API should answer with, and the
    message is safe to show to the user.
    """

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def _ensure_public_url(url: str) -> None:
    """Reject URLs that would make the server talk to itself or a private network."""

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ScrapeError("Only http and https URLs are supported.", 400)
    if not parsed.hostname:
        raise ScrapeError("The URL has no host name.", 400)
    if parsed.username or parsed.password:
        raise ScrapeError("URLs with embedded credentials are not supported.", 400)

    host = parsed.hostname
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        raise ScrapeError("The URL has an invalid port.", 400)

    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM
        )
    except socket.gaierror:
        raise ScrapeError("Could not resolve the URL's host name.", 422)

    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not _is_public_ip(ip):
            raise ScrapeError("This URL points to a private or local address.", 400)


async def _fetch_html(url: str) -> str:
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            # Every hop is checked, so a public URL can't redirect to an internal one.
            await _ensure_public_url(url)

            async with client.stream(
                "GET", url, headers={"User-Agent": "Mozilla/5.0 (NewsLens)"}
            ) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise ScrapeError("The site sent a redirect with no target.", 502)
                    url = urljoin(str(response.url), location)
                    continue

                if response.status_code >= 400:
                    raise ScrapeError(
                        f"The site answered with HTTP {response.status_code}.", 502
                    )

                content_type = response.headers.get("content-type", "")
                if content_type and "html" not in content_type.lower():
                    raise ScrapeError("The URL does not point to an HTML page.", 422)

                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES:
                        raise ScrapeError("The page is too large to analyze.", 422)
                    chunks.append(chunk)

                encoding = response.charset_encoding or "utf-8"
                return b"".join(chunks).decode(encoding, errors="replace")

    raise ScrapeError("The URL redirected too many times.", 502)


async def scrape_article(url: str) -> dict:
    try:
        html = await _fetch_html(url.strip())
    except httpx.TimeoutException:
        raise ScrapeError("The site took too long to respond.", 504)
    except httpx.HTTPError:
        raise ScrapeError("Could not download the article from that URL.", 502)

    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
        tag.decompose()

    title_tag = soup.find("h1") or soup.find("title")
    title = title_tag.get_text(" ", strip=True) if title_tag else None

    paragraphs = [p.get_text(" ", strip=True) for p in soup.find_all("p")]

    article_text = "\n\n".join(p for p in paragraphs if len(p.split()) > 8)

    return {"title": title, "text": article_text[:MAX_TEXT_CHARS]}
