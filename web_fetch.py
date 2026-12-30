"""Safely fetch and extract readable text from public web pages.

Used when a user includes http(s) links in an AI chat message, and kept
separate from `search.py` so direct links work even without a Tavily key.
Security notes:
- only http/https URLs, no embedded credentials
- every hostname resolution must be globally routable (blocks localhost,
  private networks, link-local/metadata addresses) including redirect hops
- response size, timeout, redirects and extracted text are capped
"""

import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse


MAX_URL_CHARS = 2048
MAX_URLS_PER_MESSAGE = 3
MAX_BYTES = 512 * 1024
MAX_TEXT_CHARS = 6000
MAX_WORKERS = 3
FETCH_TIMEOUT = 8
CACHE_TTL_SECONDS = 300
MAX_CACHE_ENTRIES = 64
USER_AGENT = (
    "Mozilla/5.0 (compatible; MiniLuffy/1.0; "
    "+https://github.com/akhilesh3721/Ai-bot)"
)
ALLOWED_CONTENT_TYPES = (
    "text/",
    "application/xhtml",
    "application/json",
    "application/xml",
    "application/rss",
    "application/atom",
)

_URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_cache_lock = threading.Lock()
_cache = {}  # (url, max_chars) -> (stored_at, result_dict)


def extract_urls(text, limit=MAX_URLS_PER_MESSAGE):
    """Pull unique http(s) URLs out of a message, trimming trailing punctuation."""
    urls = []
    for match in _URL_RE.finditer(text or ""):
        url = match.group(0)
        while url and url[-1] in ".,!?;:'\"":
            url = url[:-1]
        while url.endswith(")") and url.count("(") < url.count(")"):
            url = url[:-1]
        if not url or len(url) > MAX_URL_CHARS:
            continue
        if url not in urls:
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def _validate_url(url):
    """Reject non-http(s), credential-bearing, local/private targets. Returns `(parsed, pinned_ip_str)`."""
    if not isinstance(url, str) or len(url) > MAX_URL_CHARS:
        raise ValueError("URL is missing or too long")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("only http and https links are supported")
    if parsed.username or parsed.password:
        raise ValueError("links with embedded credentials are not allowed")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("URL has no hostname")
    if host == "localhost" or host.endswith((".local", ".localhost", ".internal")):
        raise ValueError("local/private hosts are not allowed")
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except Exception as exc:
        raise ValueError(f"could not resolve host: {exc}") from exc
    if not infos:
        raise ValueError("host did not resolve")
    first_ip = None
    for info in infos:
        address = (info[4] or ("",))[0]
        try:
            ip = ipaddress.ip_address(str(address).split("%")[0])
        except ValueError:
            raise ValueError("host resolved to an invalid address")
        if not ip.is_global:
            raise ValueError("local/private network addresses are not allowed")
        if first_ip is None:
            first_ip = str(ip)
    return parsed, first_ip


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port=None, *, pinned_ip, **kwargs):
        super().__init__(host, port=port, **kwargs)
        self._pinned_ip = pinned_ip

    def connect(self):
        sock = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self.sock = sock
            self._tunnel()
        self.sock = sock


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port=None, *, pinned_ip, sni_host, **kwargs):
        super().__init__(host, port=port, **kwargs)
        self._pinned_ip = pinned_ip
        self._sni_host = sni_host

    def connect(self):
        raw_sock = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self.sock = raw_sock
            self._tunnel()
        ctx = self._context if self._context is not None else ssl.create_default_context()
        self.sock = ctx.wrap_socket(raw_sock, server_hostname=self._sni_host)


def _open_url(request, timeout):
    """Open URL with pinned IP validation across redirect hops to prevent DNS rebinding SSRF."""
    current_url = request.full_url
    headers = dict(request.header_items())
    deadline = time.monotonic() + float(timeout)
    for _hop in range(5):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("request timed out")
        parsed, pinned_ip = _validate_url(current_url)
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        port = parsed.port or (443 if scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        req_headers = dict(headers)
        host_header = hostname if ":" not in hostname else f"[{hostname}]"
        if (scheme == "http" and port != 80) or (scheme == "https" and port != 443):
            host_header = f"{host_header}:{port}"
        req_headers["Host"] = host_header
        if scheme == "https":
            conn = _PinnedHTTPSConnection(
                hostname, port=port, pinned_ip=pinned_ip, sni_host=hostname, timeout=remaining,
                context=ssl.create_default_context(),
            )
        else:
            conn = _PinnedHTTPConnection(hostname, port=port, pinned_ip=pinned_ip, timeout=remaining)
        conn.request("GET", path, headers=req_headers)
        resp = conn.getresponse()
        if resp.status in (301, 302, 303, 307, 308):
            location = resp.getheader("Location")
            try:
                resp.close()
                conn.close()
            except Exception:
                pass
            if not location:
                raise ValueError(f"redirect HTTP {resp.status} missing Location")
            current_url = urljoin(current_url, location)
            continue
        resp._luffy_conn = conn
        resp._luffy_final_url = current_url
        resp._luffy_deadline = deadline
        return resp
    raise ValueError("too many redirects")


class _TextExtractor(HTMLParser):
    SKIP_TAGS = {
        "script", "style", "noscript", "svg", "template", "iframe",
        "canvas", "form", "button", "select",
    }
    BLOCK_TAGS = {
        "p", "div", "br", "li", "tr", "td", "th", "table", "ul", "ol",
        "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
        "header", "footer", "nav", "main", "aside", "blockquote", "pre",
        "hr", "title", "dd", "dt", "dl",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.title_parts = []
        self.description = ""
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attrs = {str(k).lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            content = (attrs.get("content") or "").strip()
            if content and name in ("description", "og:description", "twitter:description"):
                if not self.description or name == "description":
                    self.description = content[:500]
            return
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
            return
        if tag == "title" and not self._skip_depth:
            self._in_title = True
        if tag in self.BLOCK_TAGS and not self._skip_depth:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if tag == "title":
            self._in_title = False
        if tag in self.BLOCK_TAGS and not self._skip_depth:
            self.parts.append("\n")

    def handle_data(self, data):
        if not data:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth:
            return
        if data.strip():
            self.parts.append(data)

    def result(self):
        raw = "".join(self.parts).replace("\r\n", "\n").replace("\r", "\n")
        raw = re.sub(r"[ \t\f\v]+", " ", raw)
        lines = [line.strip() for line in raw.splitlines()]
        text = "\n".join(line for line in lines if line)
        title = re.sub(r"\s+", " ", "".join(self.title_parts)).strip()
        return title[:300], self.description, text


def _extract_html(text):
    parser = _TextExtractor()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        # Malformed markup should still return whatever was parsed.
        pass
    return parser.result()


def _charset_from_content_type(content_type):
    match = re.search(r"charset=([^\s;]+)", content_type or "", re.IGNORECASE)
    if match:
        return match.group(1).strip().strip("\"'")
    return "utf-8"


def _decode_bytes(raw, content_type):
    charset = _charset_from_content_type(content_type)
    try:
        return raw.decode(charset, errors="replace")
    except (LookupError, TypeError):
        return raw.decode("utf-8", errors="replace")


def _decompress_body(raw: bytes, encoding: str) -> tuple[bytes, bool]:
    enc = (encoding or "").strip().lower()
    if not enc or enc == "identity":
        return raw, False
    if enc == "gzip":
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif enc == "deflate":
        dec = zlib.decompressobj()
    else:
        return raw, False
    out = dec.decompress(raw, MAX_BYTES + 1)
    truncated = len(out) > MAX_BYTES
    return out[:MAX_BYTES], truncated


def _cache_get(url, max_chars):
    key = (url, int(max_chars))
    now = time.time()
    with _cache_lock:
        item = _cache.get(key)
        if not item:
            return None
        stored_at, result = item
        if now - stored_at > CACHE_TTL_SECONDS:
            _cache.pop(key, None)
            return None
        return result


def _cache_put(url, max_chars, result):
    key = (url, int(max_chars))
    with _cache_lock:
        if len(_cache) >= MAX_CACHE_ENTRIES and key not in _cache:
            oldest = min(_cache, key=lambda k: _cache[k][0])
            _cache.pop(oldest, None)
        _cache[key] = (time.time(), result)


def clear_cache():
    with _cache_lock:
        _cache.clear()


def fetch_url(url, max_chars=MAX_TEXT_CHARS):
    """Fetch one public URL and return a structured result (never raises)."""
    cached = _cache_get(url, max_chars)
    if cached is not None:
        return cached

    result = {"ok": False, "url": url}
    response = None
    try:
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/json,text/plain;q=0.9,*/*;q=0.5",
                "Accept-Language": "en-US,en;q=0.8",
                "Accept-Encoding": "identity",
            },
        )
        response = _open_url(request, FETCH_TIMEOUT)
        status = getattr(response, "status", None)
        if status is None:
            try:
                status = response.getcode()
            except Exception:
                status = 200
        if status and not (200 <= int(status) < 300):
            raise ValueError(f"site returned HTTP {status}")

        headers = getattr(response, "headers", None)
        content_type = ""
        content_encoding = ""
        if headers is not None:
            try:
                content_type = headers.get("Content-Type", "") or ""
                content_encoding = headers.get("Content-Encoding", "") or ""
            except Exception:
                content_type = ""
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime and not any(mime.startswith(allowed) for allowed in ALLOWED_CONTENT_TYPES):
            raise ValueError(f"unsupported content type: {mime}")

        deadline = getattr(response, "_luffy_deadline", time.monotonic() + FETCH_TIMEOUT)
        chunks = []
        total = 0
        truncated = False
        while total <= MAX_BYTES:
            if time.monotonic() >= deadline:
                truncated = True
                break
            chunk = response.read(min(16384, MAX_BYTES + 1 - total))
            if not chunk:
                break
            if not isinstance(chunk, (bytes, bytearray)):
                chunk = str(chunk).encode("utf-8", errors="replace")
            chunks.append(bytes(chunk))
            total += len(chunk)
        raw = b"".join(chunks)
        if len(raw) > MAX_BYTES:
            raw = raw[:MAX_BYTES]
            truncated = True
        if content_encoding:
            raw, decomp_trunc = _decompress_body(raw, content_encoding)
            truncated = truncated or decomp_trunc
        body = _decode_bytes(raw, content_type)

        final_url = getattr(response, "_luffy_final_url", None) or url
        if final_url == url:
            try:
                final_url = response.geturl() or url
            except Exception:
                pass

        title = ""
        description = ""
        if mime in ("text/html", "application/xhtml+xml") or (not mime and "<html" in body.lower()):
            title, description, text = _extract_html(body)
        else:
            title = ""
            description = ""
            text = re.sub(r"\s+", " ", body).strip() if mime.startswith(("application/json", "text/plain")) else body.strip()
            text = text[:max_chars * 2]

        if not text.strip():
            if description:
                text = description
            elif title:
                text = title
        if not text.strip():
            raise ValueError("page had no readable text")
        if len(text) > max_chars:
            text = text[:max_chars].rstrip() + "…"
            truncated = True

        result = {
            "ok": True,
            "url": final_url,
            "requested_url": url,
            "title": title,
            "description": description,
            "text": text,
            "truncated": truncated,
        }
    except Exception as exc:
        result = {"ok": False, "url": url, "error": str(exc)[:200]}
    finally:
        if response is not None:
            conn = getattr(response, "_luffy_conn", None)
            try:
                response.close()
            except Exception:
                pass
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    if result.get("ok"):
        _cache_put(url, max_chars, result)
    return result


def fetch_urls(urls, max_chars=MAX_TEXT_CHARS):
    """Fetch up to MAX_WORKERS URLs concurrently, preserving input order."""
    urls = list(urls or [])[:MAX_URLS_PER_MESSAGE]
    if not urls:
        return []
    if len(urls) == 1:
        return [fetch_url(urls[0], max_chars=max_chars)]
    with ThreadPoolExecutor(max_workers=min(len(urls), MAX_WORKERS)) as executor:
        futures = [executor.submit(fetch_url, url, max_chars) for url in urls]
        return [future.result() for future in futures]


def format_fetched_pages(results, max_chars=4000):
    """Format fetched pages for the system prompt; caps total characters."""
    blocks = []
    for result in results or []:
        if result.get("ok"):
            lines = [
                f"Source URL: {result.get('url', '')}",
                f"Title: {result.get('title') or '(untitled)'}",
            ]
            if result.get("description"):
                lines.append(f"Description: {result['description']}")
            lines.append("Page text:")
            lines.append(result.get("text", ""))
            blocks.append("\n".join(lines))
        else:
            blocks.append(
                f"Source URL: {result.get('url', '')}\n"
                f"Could not fetch: {result.get('error', 'unknown error')}"
            )
    combined = "\n\n---\n\n".join(blocks)
    if len(combined) > max_chars:
        combined = combined[:max_chars].rstrip() + "…"
    return combined
