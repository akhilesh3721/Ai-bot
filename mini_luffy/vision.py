"""Image-understanding helpers for the vision reply pipeline."""

import asyncio
import base64
import time

import aiohttp
from openai import OpenAI

from .config import (
    VISION_FALLBACK_API_KEY,
    VISION_FALLBACK_BASE_URL,
    VISION_FALLBACK_MODELS,
    VISION_FALLBACK_TIMEOUT_SECONDS,
    VISION_MAX_TOKENS,
    VISION_MODELS,
    VISION_TIMEOUT_SECONDS,
)
from .llm import chat_async
from .config import EMOJI

# Keep the inlined payload comfortably below NVIDIA's request-size limits.
MAX_INLINE_IMAGE_BYTES = 6 * 1024 * 1024
IMAGE_FETCH_TIMEOUT_SECONDS = 10

# Retry configuration for transient NVIDIA safety-screening 503s.
# NVIDIA has also had multi-day global outages on image screening; when a
# fallback provider is configured we try it immediately instead of waiting.
SAFETY_MAX_RETRIES = 2               # two quick retries before giving up
SAFETY_BACKOFF_SECONDS = [2.0, 5.0]  # backoff per attempt
SAFETY_RESET_SECONDS = 300           # considered "stale" after 5 min; retry again

# Per-guild tracking of the last successful and failed vision replies.
_last_success_time: dict = {}  # guild_id -> timestamp
_last_failure_time: dict = {}  # guild_id -> timestamp


def _guild_key(message) -> str:
    """Return a guild‑specific key for tracking success/failure state."""
    if message and message.guild:
        return f"guild_{message.guild.id}"
    return "dm"


def _last_success_timestamp(guild_key: str) -> float | None:
    return _last_success_time.get(guild_key)


def _record_success(guild_key: str) -> None:
    """Remember that a vision request succeeded recently."""
    _last_success_time[guild_key] = time.monotonic()
    _last_failure_time.pop(guild_key, None)


def _record_failure(guild_key: str) -> None:
    """Remember that a vision request failed recently."""
    _last_failure_time[guild_key] = time.monotonic()


def _is_within_reset_window(guild_key: str) -> bool:
    """True if the last success was within the reset window."""
    last = _last_success_timestamp(guild_key)
    if last is None:
        return False
    return time.monotonic() - last < SAFETY_RESET_SECONDS


def is_transient_vision_error(error):
    """True for NVIDIA's image safety-screening/503 failures."""
    text = str(error).lower()
    return any(marker in text for marker in _SAFETY_ERROR_MARKERS)


def vision_error_reply(error):
    """User‑facing message for a failed image analysis."""
    text = str(error).lower()
    if is_transient_vision_error(error):
        return (
            f"{EMOJI['adminpanel']} Image analysis is temporarily unavailable right now "
            "(provider safety/service outage, not your image). Please try again later."
        )
    if "429" in text or "rate limit" in text or "quota" in text or "resource_exhausted" in text:
        return f"{EMOJI['loading']} Image analysis rate limit reached. Please try again in a bit."
    if "timeout" in text or "timed out" in text:
        return f"{EMOJI['loading']} Image analysis took too long. Please try again."
    return f"{EMOJI['cross']} Couldn't analyze that image right now."


_SAFETY_ERROR_MARKERS = (
    "content safety",
    "safety screening",
    "temporarily unavailable",
    "503",
)


async def image_data_url(attachment):
    """Inline a Discord image as a data URI so NVIDIA doesn't fetch the CDN link."""
    try:
        size = getattr(attachment, "size", None)
        if size and size > MAX_INLINE_IMAGE_BYTES:
            return attachment.url
        timeout = aiohttp.ClientTimeout(total=IMAGE_FETCH_TIMEOUT_SECONDS)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(attachment.url) as response:
                if response.status != 200:
                    return attachment.url
                cl = getattr(response, "content_length", None)
                if cl and cl > MAX_INLINE_IMAGE_BYTES:
                    return attachment.url
                data = await response.content.read(MAX_INLINE_IMAGE_BYTES + 1)
        if not data or len(data) > MAX_INLINE_IMAGE_BYTES:
            return attachment.url
        mime = (getattr(attachment, "content_type", None) or "image/jpeg").split(
            ";"
        )[0].strip().lower()
        if not mime.startswith("image/"):
            mime = "image/jpeg"
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    except Exception as exc:
        print(f"Couldn't inline image, using its URL: {exc!r}")
        return attachment.url


_fallback_client = None


def vision_fallback_configured() -> bool:
    """True when a separate secondary vision provider is fully configured."""
    if not (
        VISION_FALLBACK_API_KEY
        and VISION_FALLBACK_BASE_URL
        and VISION_FALLBACK_MODELS
    ):
        return False
    # When GEMINI_API_KEY is set, Gemini models are already in the primary VISION_MODELS chain.
    if any(m.startswith(("gemini-", "gemma-4-")) for m in VISION_MODELS):
        if VISION_FALLBACK_BASE_URL.startswith("https://generativelanguage.googleapis.com"):
            return False
    return True


def _get_fallback_client():
    global _fallback_client
    if not vision_fallback_configured():
        return None
    if _fallback_client is None:
        _fallback_client = OpenAI(
            api_key=VISION_FALLBACK_API_KEY,
            base_url=VISION_FALLBACK_BASE_URL,
            timeout=VISION_FALLBACK_TIMEOUT_SECONDS,
            max_retries=0,
        )
    return _fallback_client


async def _try_vision_fallback(messages):
    """Try the optional secondary provider; return text or None."""
    client = _get_fallback_client()
    if client is None:
        return None
    try:
        text, model = await chat_async(
            messages,
            VISION_MAX_TOKENS,
            temperature=0.5,
            models=VISION_FALLBACK_MODELS,
            stat="vision_uses",
            timeout=VISION_FALLBACK_TIMEOUT_SECONDS,
            api_client=client,
        )
        print(f"Vision fallback provider succeeded with {model}")
        return text
    except Exception as exc:
        print(f"Vision fallback provider failed: {exc!r}")
        return None


async def describe_image(messages, message=None):
    """Run the vision chain, retrying transient 503s and using a fallback provider.

    Parameters
    ----------
    messages : list
        The message payload to send to the model.
    message : discord.Message, optional
        The originating Discord message, used for guild‑scoped tracking.
    """
    guild_key = _guild_key(message) if message else "global"
    fallback_tried = False
    has_fallback = vision_fallback_configured()
    max_attempts = 1 if has_fallback else SAFETY_MAX_RETRIES + 1

    for attempt in range(1, max_attempts + 1):
        try:
            text, _ = await chat_async(
                messages,
                VISION_MAX_TOKENS,
                temperature=0.5,
                models=VISION_MODELS,
                stat="vision_uses",
                timeout=VISION_TIMEOUT_SECONDS,
            )
            _record_success(guild_key)
            return text
        except Exception as exc:
            _record_failure(guild_key)
            transient = is_transient_vision_error(exc)
            if has_fallback and not fallback_tried:
                fallback_tried = True
                fallback_text = await _try_vision_fallback(messages)
                if fallback_text:
                    _record_success(guild_key)
                    return fallback_text
            elif transient and not fallback_tried:
                fallback_tried = True
                print(
                    "NVIDIA vision safety screening is unavailable; configure "
                    "GEMINI_API_KEY (or VISION_FALLBACK_*) to use another vision provider."
                )
            if attempt < max_attempts and transient:
                idx = min(attempt - 1, len(SAFETY_BACKOFF_SECONDS) - 1)
                delay = SAFETY_BACKOFF_SECONDS[idx]
                print(
                    f"Vision safety screening unavailable (attempt {attempt}); "
                    f"retrying in {delay}s"
                )
                await asyncio.sleep(delay)
                continue
            raise

    raise RuntimeError("Vision analysis failed")
