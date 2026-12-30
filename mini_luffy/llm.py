import asyncio
import threading
import time
from openai import OpenAI

from .config import FAST_MODELS, GEMINI_API_KEY, GEMINI_BASE_URL, NVIDIA_API_KEY
from .storage import bot_stats, save_stats

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"

nvidia_client = (
    OpenAI(
        api_key=NVIDIA_API_KEY,
        base_url=NVIDIA_BASE_URL,
        timeout=30.0,
        # Fallback chain handles failures directly — never retry the same 429'd model.
        max_retries=0,
    )
    if NVIDIA_API_KEY
    else None
)

gemini_client = (
    OpenAI(
        api_key=GEMINI_API_KEY,
        base_url=GEMINI_BASE_URL,
        timeout=30.0,
        max_retries=0,
    )
    if GEMINI_API_KEY
    else None
)

# Backwards-compatible alias for any caller referencing `llm.client`.
client = gemini_client or nvidia_client

# NVIDIA-only extra_body options so reasoning models don't exhaust small Discord budgets.
_NVIDIA_MODEL_OPTIONS = {
    "qwen/qwen4-35b-a3b": {"chat_template_kwargs": {"enable_thinking": False}},
    "nvidia/nemotron-3.5-lightning-30b-a3b": {"chat_template_kwargs": {"enable_thinking": False}},
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": {"reasoning_budget": 0},
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"reasoning_effort": "none"},
    "moonshotai/kimi-k3.1-pro": {"reasoning_effort": "low"},
}
SMART_MODEL_OPTIONS = {
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"reasoning_effort": "none"},
}

# Gemini 3 & 4 reasoning cannot be turned off (passing "none"/"minimal" to
# gemini-4-hydrogen returns HTTP 400). Use top-level reasoning_effort="low" and a
# generous token floor so hidden thinking tokens don't truncate the final reply.
_GEMINI_THINKING_MODELS = (
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
)
_GEMINI_THINKING_MIN_TOKENS = 1200

_stats_lock = threading.RLock()


def _copy_extra_body(extra_body):
    return {k: dict(v) if isinstance(v, dict) else v for k, v in extra_body.items()}


def _is_gemini_model(model_name: str) -> bool:
    name = (model_name or "").strip().lower()
    return name.startswith(("gemini-", "gemma-4-"))


def _resolve_model(model: str, explicit_client=None):
    """Return `(client, bare_model_name, provider_name)` for a model spec.

    Supports optional `gemini:` / `nvidia:` prefixes, and auto-routes bare
    `gemini-*` / `gemma-4-*` IDs to Google AI Studio's OpenAI-compatible client.
    """
    raw = (model or "").strip()
    if explicit_client is not None:
        bare = raw.split(":", 1)[1].strip() if raw.lower().startswith(("gemini:", "nvidia:")) else raw
        return explicit_client, bare, "custom"

    lower = raw.lower()
    if lower.startswith("gemini:"):
        return gemini_client, raw.split(":", 1)[1].strip(), "gemini"
    if lower.startswith("nvidia:"):
        return nvidia_client, raw.split(":", 1)[1].strip(), "nvidia"
    if _is_gemini_model(raw):
        return gemini_client, raw, "gemini"
    return nvidia_client, raw, "nvidia"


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
    active_client, bare_model, provider = _resolve_model(model, explicit_client=api_client)
    if active_client is None:
        raise RuntimeError(f"Provider '{provider}' is not configured for model '{model}'")

    effective_max_tokens = int(max_tokens)
    if provider == "gemini" and bare_model in _GEMINI_THINKING_MODELS:
        effective_max_tokens = max(effective_max_tokens, _GEMINI_THINKING_MIN_TOKENS)

    kwargs = {
        "model": bare_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": effective_max_tokens,
    }

    if provider == "gemini":
        if bare_model in _GEMINI_THINKING_MODELS:
            kwargs["reasoning_effort"] = "low"
    elif provider == "nvidia":
        extra_body = _copy_extra_body(_NVIDIA_MODEL_OPTIONS.get(bare_model, {}))
        if extra_options:
            extra_body.update(_copy_extra_body(extra_options))
        if extra_body:
            kwargs["extra_body"] = extra_body
    elif extra_options:
        kwargs["extra_body"] = _copy_extra_body(extra_options)

    if timeout is not None:
        kwargs["timeout"] = timeout

    resp = active_client.chat.completions.create(**kwargs)
    choices = getattr(resp, "choices", None) or []
    if not choices:
        raise ValueError("model returned no choices")
    choice = choices[0]
    message = getattr(choice, "message", None)
    text = getattr(message, "content", None)
    valid_text = isinstance(text, str) and bool(text.strip())
    usage = getattr(resp, "usage", None)
    with _stats_lock:
        if usage:
            bot_stats["prompt_tokens"] = bot_stats.get("prompt_tokens", 0) + (getattr(usage, "prompt_tokens", 0) or 0)
            bot_stats["completion_tokens"] = bot_stats.get("completion_tokens", 0) + (
                getattr(usage, "completion_tokens", 0) or 0
            )
        if valid_text:
            bot_stats[stat] = bot_stats.get(stat, 0) + 1
        try:
            save_stats()
        except Exception as e:
            print(f"Couldn't save bot stats: {e!r}")
    if not valid_text:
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
    """Try each configured model in order across Gemini & NVIDIA NIM.

    A 429/timeout/error/empty reply moves straight to the next model.
    Returns `(text, model_used)`."""
    chain = list(models or FAST_MODELS)
    last_error = None
    attempts = 0
    for model in chain:
        resolved_client, bare_model, provider = _resolve_model(model, explicit_client=api_client)
        if resolved_client is None:
            continue
        started = time.monotonic()
        try:
            kwargs = {"stat": stat}
            if timeout is not None:
                kwargs["timeout"] = timeout
            if extra_model_options and bare_model in extra_model_options:
                kwargs["extra_options"] = extra_model_options[bare_model]
            if api_client is not None:
                kwargs["api_client"] = api_client
            text = complete(model, messages, max_tokens, temperature, **kwargs)
            if not text.strip():
                raise ValueError("model returned an empty response")
        except Exception as e:
            last_error = e
            attempts += 1
            elapsed = time.monotonic() - started
            print(f"Model {provider}:{bare_model} failed after {elapsed:.2f}s: {e}")
            continue
        elapsed = time.monotonic() - started
        if attempts > 0:
            with _stats_lock:
                bot_stats["fallback_uses"] = bot_stats.get("fallback_uses", 0) + 1
                try:
                    save_stats()
                except Exception as e:
                    print(f"Couldn't save bot stats: {e!r}")
            print(f"⚠️ Fell back to {provider}:{bare_model} (replied in {elapsed:.2f}s)")
        else:
            print(f"AI reply from {provider}:{bare_model} in {elapsed:.2f}s")
        return text, bare_model
    raise last_error or RuntimeError("No AI models configured (set GEMINI_API_KEY and/or NVIDIA_API_KEY)")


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
