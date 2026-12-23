import asyncio
import threading
import time
from openai import OpenAI

from .config import FAST_MODELS, NVIDIA_API_KEY
from .storage import bot_stats, save_stats

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"

client = OpenAI(
    api_key=NVIDIA_API_KEY,
    base_url=NVIDIA_BASE_URL,
    timeout=30.0,
    # Our fallback chain handles failures. Do not let the SDK retry the same
    # rate-limited model first - on a 429/timeout go straight to the fallback.
    max_retries=0,
)

# Some NVIDIA NIM models reason by default, which can consume the small Discord
# reply budget and return empty content. Keep reasoning off/minimal per model
# using only fields documented by that model's NVIDIA endpoint.
# - Qwen: kept for env overrides only; its hosted endpoint was unreliable in
#   production, so it is not in any default chain.
# - Nemotron Lightning: thinking off via chat_template_kwargs.
# - Nemotron Nano Omni: reasoning budget 0 for fast image captioning/vision.
# - Nemotron Super VL: reasoning off for fast chat, smart chat, and vision.
#   Low-effort reasoning on this endpoint spent the whole 1,000-token budget
#   thinking and returned empty content (finish_reason='length'), so smart calls
#   keep reasoning off and get a larger answer budget instead.
# - MiniMax M3.1 Flash is intentionally not in the default chains: its hosted
#   endpoint defaults to max reasoning and does not expose effort control in the
#   public request schema, which can leave no tokens for the actual answer.
_MODEL_OPTIONS = {
    "qwen/qwen4-35b-a3b": {"chat_template_kwargs": {"enable_thinking": False}},
    "nvidia/nemotron-3.5-lightning-30b-a3b": {"chat_template_kwargs": {"enable_thinking": False}},
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": {"reasoning_budget": 0},
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"reasoning_effort": "none"},
    "moonshotai/kimi-k3.1-pro": {"reasoning_effort": "low"},
}
SMART_MODEL_OPTIONS = {
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"reasoning_effort": "none"},
}
_stats_lock = threading.RLock()


def _copy_extra_body(extra_body):
    return {k: dict(v) if isinstance(v, dict) else v for k, v in extra_body.items()}


def complete(
    model,
    messages,
    max_tokens,
    temperature=0.6,
    stat="messages",
    timeout=None,
    extra_options=None,
    api_client=None,
):
    """One blocking chat call that also records token usage. Returns the reply text.

    Blocking on purpose: call it through `asyncio.to_thread` (or use `chat_async`)
    so it never freezes the Discord event loop."""
    kwargs = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    extra_body = _copy_extra_body(_MODEL_OPTIONS.get(model, {}))
    if extra_options:
        extra_body.update(_copy_extra_body(extra_options))
    if extra_body:
        kwargs["extra_body"] = extra_body
    if timeout is not None:
        kwargs["timeout"] = timeout
    active_client = api_client or client
    resp = active_client.chat.completions.create(**kwargs)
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
    choice = resp.choices[0]
    text = choice.message.content
    if not isinstance(text, str) or not text.strip():
        raise ValueError(
            f"model returned an empty response (finish_reason={getattr(choice, 'finish_reason', None)!r})"
        )
    return text


def chat_with_fallback(
    messages,
    max_tokens,
    temperature=0.6,
    models=None,
    stat="messages",
    timeout=None,
    extra_model_options=None,
    api_client=None,
):
    """Try each model in order; a 429/timeout/error/empty reply moves to the next model.

    Default chains contain a primary + one fallback, so a failed primary is retried
    once on the fallback model. Returns (text, model_used)."""
    chain = list(models or FAST_MODELS)
    last_error = None
    for i, model in enumerate(chain):
        started = time.monotonic()
        try:
            kwargs = {"stat": stat}
            if timeout is not None:
                kwargs["timeout"] = timeout
            if extra_model_options and model in extra_model_options:
                kwargs["extra_options"] = extra_model_options[model]
            if api_client is not None:
                kwargs["api_client"] = api_client
            text = complete(model, messages, max_tokens, temperature, **kwargs)
            if not text.strip():
                raise ValueError("model returned an empty response")
        except Exception as e:
            last_error = e
            elapsed = time.monotonic() - started
            print(f"Model {model} failed after {elapsed:.2f}s: {e}")
            continue
        elapsed = time.monotonic() - started
        if i > 0:
            with _stats_lock:
                bot_stats["fallback_uses"] = bot_stats.get("fallback_uses", 0) + 1
                try:
                    save_stats()
                except Exception as e:
                    print(f"Couldn't save bot stats: {e!r}")
            print(f"⚠️ Fell back to model: {model} (replied in {elapsed:.2f}s)")
        else:
            print(f"AI reply from {model} in {elapsed:.2f}s")
        return text, model
    raise last_error or RuntimeError("No AI models configured")


async def chat_async(
    messages,
    max_tokens,
    temperature=0.6,
    models=None,
    stat="messages",
    timeout=None,
    extra_model_options=None,
    api_client=None,
):
    return await asyncio.to_thread(
        chat_with_fallback,
        messages,
        max_tokens,
        temperature,
        models,
        stat,
        timeout,
        extra_model_options,
        api_client,
    )
