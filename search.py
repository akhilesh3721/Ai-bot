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
    query = (query or "").strip() if isinstance(query, str) else ""
    if not query:
        return ""
    client = _get_client()
    if client is None:
        return ""

    try:
        result = client.search(
            query=query[:400],
            max_results=5,
            search_depth="basic",
            include_answer=True,
        )
        if not isinstance(result, dict):
            return ""
        parts = []
        answer = result.get("answer")
        if isinstance(answer, str) and answer.strip():
            parts.append(f"Quick answer: {answer.strip()[:1000]}\n\n")
        raw_results = result.get("results")
        if isinstance(raw_results, list):
            for item in raw_results:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()[:200]
                content = str(item.get("content") or "").strip()[:500]
                url = str(item.get("url") or "").strip()[:500]
                parts.append(f"Title: {title}\nContent: {content}\nSource: {url}\n\n")
        return "".join(parts)[:3800]
    except Exception as exc:
        print(f"Web search unavailable: {exc}")
        return ""
