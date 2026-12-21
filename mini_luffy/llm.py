import asyncio
import threading
from openai import OpenAI

from .config import CHAT_MODELS, NVIDIA_API_KEY
from .storage import bot_stats, save_stats

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"

client = OpenAI(
    api_key=NVIDIA_API_KEY,
    base_url=NVIDIA_BASE_URL,
    timeout=30.0,
    max_retries=1,
)

# These NVIDIA NIM models reason by default, which can consume the small Discord
# reply budget and return empty content. Keep reasoning off/minimal per model
# using only fields documented by that model's NVIDIA endpoint.
_MODEL_OPTIONS = {
    "qwen/qwen4-35b-a3b": {"chat_template_kwargs": {"enable_thinking": False}},
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"reasoning_effort": "none"},
    "moonshotai/kimi-k3.1-pro": {"reasoning_effort": "low"},
}
_stats_lock = threading.RLock()


def complete(model, messages, max_tokens, temperature=0.6, stat="messages"):
    """One blocking chat call that also records token usage. Returns the reply text.

    Blocking on purpose: call it through `asyncio.to_thread` (or use `chat_async`)
    so it never freezes the Discord event loop."""
    kwargs = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    extra_body = _MODEL_OPTIONS.get(model)
    if extra_body:
        kwargs["extra_body"] = {k: dict(v) if isinstance(v, dict) else v for k, v in extra_body.items()}
    resp = client.chat.completions.create(**kwargs)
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
