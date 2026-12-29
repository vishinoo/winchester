"""Guarded web fetching: public http(s) only, with the connection pinned to the address that was checked."""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

MAX_BYTES = 1_500_000
UA = "Mozilla/5.0 (compatible; WinchesterLocalAgent/0.1)"


class FetchError(Exception):
    pass


async def resolve_public(host: str, port: int) -> str:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise FetchError(f"Could not find {host}.") from e
    addresses = [i[4][0] for i in infos]
    if not addresses or any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses):
        raise FetchError("That address is not on the public internet, so it was not opened.")
    return addresses[0]


async def fetch(url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> tuple[str, str, bytes]:
    """Return (final_url, content_type, body). Each redirect hop is checked again."""
    for _ in range(5):
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname or p.username:
            raise FetchError("Only plain http and https links can be opened.")
        port = p.port or (443 if p.scheme == "https" else 80)
        ip = await resolve_public(p.hostname, port)
        pinned = httpx.URL(url).copy_with(host=ip)
        host_header = p.hostname if p.port is None else f"{p.hostname}:{p.port}"
        async with httpx.AsyncClient(timeout=20, trust_env=False, transport=transport) as c:
            req = c.build_request("GET", pinned, headers={"Host": host_header, "User-Agent": UA,
                                                          "Accept": "text/html,text/plain,application/json"},
                                  extensions={"sni_hostname": p.hostname})
            try:
                r = await c.send(req, stream=True)
                try:
                    if r.is_redirect:
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code >= 400:
                        raise FetchError(f"The page returned an error ({r.status_code}).")
                    ctype = r.headers.get("content-type", "").split(";")[0].strip()
                    if ctype and not re.match(r"(text/|application/(json|xhtml|xml|rss))", ctype):
                        raise FetchError(f"Cannot read {ctype} files yet.")
                    body = b""
                    async for chunk in r.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            break
                    return url, ctype, body[:MAX_BYTES]
                finally:
                    await r.aclose()
            except httpx.HTTPError as e:
                raise FetchError(f"Could not open the page ({type(e).__name__}).") from e
    raise FetchError("Too many redirects.")


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "aside", "template", "iframe"}
    BLOCK = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr", "section", "article", "td", "th"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.title = ""
        self._skip = 0
        self._title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._title = True
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._title = False

    def handle_data(self, data):
        if self._title:
            self.title += data
        elif not self._skip:
            self.out.append(data)


def to_text(body: bytes, ctype: str) -> tuple[str, str]:
    raw = body.decode("utf-8", errors="replace")
    if "html" not in ctype and "<html" not in raw[:500].lower():
        return "", raw
    p = _Text()
    p.feed(raw)
    text = re.sub(r"[ \t\xa0]+", " ", "".join(p.out))
    return p.title.strip(), re.sub(r"\s*\n\s*", "\n", text).strip()
