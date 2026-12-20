import os
import threading

try:
    from tavily import TavilyClient
except ImportError:  # pragma: no cover - dependency setup reports this separately
    TavilyClient = None


_client = None
_client_key = None
_client_lock = threading.Lock()


def _get_client():
    """Build the Tavily client lazily from the current environment."""
    global _client, _client_key
    api_key = os.getenv("TAVILY_API_KEY")
    if not (TavilyClient and api_key):
        return None
    if _client is not None and _client_key == api_key:
        return _client
    with _client_lock:
        if _client is not None and _client_key == api_key:
            return _client
        try:
            _client = TavilyClient(api_key=api_key)
            _client_key = api_key
        except Exception as exc:  # pragma: no cover - depends on optional library
            print(f"Web search unavailable: {exc}")
            return None
        return _client


def web_search(query: str) -> str:
    """Return concise search context, or an empty string when search is not configured."""
    client = _get_client()
    if client is None:
        return ""

    try:
        result = client.search(query=query, max_results=3)
        return "".join(
            f"Title: {item.get('title', '')}\n"
            f"Content: {item.get('content', '')}\n"
            f"Source: {item.get('url', '')}\n\n"
            for item in result.get("results", [])
        )
    except Exception as exc:
        print(f"Web search unavailable: {exc}")
        return ""
