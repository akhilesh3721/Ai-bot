"""Safely fetch and extract readable text from public web pages.

Used when a user includes http(s) links in an AI chat message, and kept
separate from `search.py` so direct links work even without a Tavily key.
Security notes:
- only http/https URLs, no embedded credentials
- every hostname resolution must be globally routable (blocks localhost,
  private networks, link-local/metadata addresses) including redirect hops
- response size, timeout, redirects and extracted text are capped
"""

import ipaddress
import re
import socket
import threading
import time
import urllib.request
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
_cache = {}  # url -> (stored_at, result_dict)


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
    """Reject non-http(s), credential-bearing, local/private targets."""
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
    for info in infos:
        address = (info[4] or ("",))[0]
        try:
            ip = ipaddress.ip_address(str(address).split("%")[0])
        except ValueError:
            raise ValueError("host resolved to an invalid address")
        if not ip.is_global:
            raise ValueError("local/private network addresses are not allowed")
    return parsed


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        _validate_url(target)
        return super().redirect_request(req, fp, code, msg, headers, target)


_OPENER = urllib.request.build_opener(_SafeRedirectHandler())


def _open_url(request, timeout):
    return _OPENER.open(request, timeout=timeout)


class _TextExtractor(HTMLParser):
    SKIP_TAGS = {
        "script", "style", "noscript", "svg", "template", "iframe",
        "canvas", "form", "button", "select", "option",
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


def _cache_get(url):
    now = time.time()
    with _cache_lock:
        item = _cache.get(url)
        if not item:
            return None
        stored_at, result = item
        if now - stored_at > CACHE_TTL_SECONDS:
            _cache.pop(url, None)
            return None
        return result


def _cache_put(url, result):
    with _cache_lock:
        if len(_cache) >= MAX_CACHE_ENTRIES and url not in _cache:
            oldest = min(_cache, key=lambda key: _cache[key][0])
            _cache.pop(oldest, None)
        _cache[url] = (time.time(), result)


def clear_cache():
    with _cache_lock:
        _cache.clear()


def fetch_url(url, max_chars=MAX_TEXT_CHARS):
    """Fetch one public URL and return a structured result (never raises)."""
    cached = _cache_get(url)
    if cached is not None:
        return cached

    result = {"ok": False, "url": url}
    response = None
    try:
        _validate_url(url)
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
        if headers is not None:
            try:
                content_type = headers.get("Content-Type", "") or ""
            except Exception:
                content_type = ""
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime and not any(mime.startswith(allowed) for allowed in ALLOWED_CONTENT_TYPES):
            raise ValueError(f"unsupported content type: {mime}")

        raw = response.read(MAX_BYTES + 1)
        truncated = isinstance(raw, (bytes, bytearray)) and len(raw) > MAX_BYTES
        if truncated:
            raw = raw[:MAX_BYTES]
        if not isinstance(raw, (bytes, bytearray)):
            raw = str(raw).encode("utf-8", errors="replace")
        body = _decode_bytes(bytes(raw), content_type)

        final_url = url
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
            try:
                response.close()
            except Exception:
                pass

    _cache_put(url, result)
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
