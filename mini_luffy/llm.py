import asyncio
import threading
from openai import OpenAI

from .config import CHAT_MODELS, OPENROUTER_API_KEY
from .storage import bot_stats, save_stats


client = OpenAI(
    api_key=OPENROUTER_API_KEY,
    base_url="https://openrouter.ai/api/v1",
    timeout=30.0,
    max_retries=1,
)
_stats_lock = threading.RLock()


def complete(model, messages, max_tokens, temperature=0.6, stat="messages"):
    """One blocking chat call that also records token usage. Returns the reply text.

    Blocking on purpose: call it through `asyncio.to_thread` (or use `chat_async`)
    so it never freezes the Discord event loop."""
    resp = client.chat.completions.create(
        model=model, messages=messages, temperature=temperature, max_tokens=max_tokens
    )
    usage = getattr(resp, "usage", None)
    with _stats_lock:
        if usage:
            bot_stats["prompt_tokens"] = bot_stats.get("prompt_tokens", 0) + (getattr(usage, "prompt_tokens", 0) or 0)
            bot_stats["completion_tokens"] = bot_stats.get("completion_tokens", 0) + (
                getattr(usage, "completion_tokens", 0) or 0
            )
        bot_stats[stat] = bot_stats.get(stat, 0) + 1
        try:
            save_stats()
        except Exception as e:
            print(f"Couldn't save bot stats: {e!r}")
    text = resp.choices[0].message.content
    return text if isinstance(text, str) else ""


def chat_with_fallback(messages, max_tokens, temperature=0.6, models=None, stat="messages"):
    """Try each model in order until one gives a real reply. Returns (text, model_used)."""
    chain = list(models or CHAT_MODELS)
    last_error = None
    for i, model in enumerate(chain):
        try:
            text = complete(model, messages, max_tokens, temperature, stat=stat)
            if not text.strip():
                raise ValueError("model returned an empty response")
        except Exception as e:
            last_error = e
            print(f"Model {model} failed: {e}")
            continue
        if i > 0:
            with _stats_lock:
                bot_stats["fallback_uses"] = bot_stats.get("fallback_uses", 0) + 1
                try:
                    save_stats()
                except Exception as e:
                    print(f"Couldn't save bot stats: {e!r}")
            print(f"⚠️ Fell back to model: {model}")
        return text, model
    raise last_error or RuntimeError("No AI models configured")


async def chat_async(messages, max_tokens, temperature=0.6, models=None, stat="messages"):
    return await asyncio.to_thread(
        chat_with_fallback, messages, max_tokens, temperature, models, stat
    )
