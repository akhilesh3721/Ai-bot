"""Image-understanding helpers for the vision reply pipeline."""

import asyncio
import base64
import time

import aiohttp

from .config import VISION_MAX_TOKENS, VISION_MODELS, VISION_TIMEOUT_SECONDS
from .llm import chat_async

# Keep the inlined payload comfortably below NVIDIA's request-size limits.
MAX_INLINE_IMAGE_BYTES = 6 * 1024 * 1024
IMAGE_FETCH_TIMEOUT_SECONDS = 10

# Retry configuration — be generous since NVIDIA's safety screener can have
# intermittent outages that last several minutes.
SAFETY_MAX_RETRIES = 3               # try up to 3 times per "window"
SAFETY_BACKOFF_SECONDS = [2.0, 5.0, 15.0]  # exponential backoff per attempt
SAFETY_RESET_SECONDS = 300           # considered "stale" after 5 min; retry again

# Per‑guild tracking of the last successful vision reply.
# If the last success was < SAFETY_RESET_SECONDS ago we still retry,
# otherwise we start a fresh window.
_last_success_time: dict = {}  # guild_id -> timestamp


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


def _record_failure(guild_key: str) -> None:
    """Remember that a vision request failed recently (resets the window)."""
    _last_success_time[guild_key] = time.monotonic()


def _is_within_reset_window(guild_key: str) -> bool:
    """True if the last success (or failure) was within the reset window."""
    last = _last_success_timestamp(guild_key)
    if last is None:
        return False  # never succeeded — still try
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
            "🛡️ NVIDIA's image safety check is temporarily unavailable. "
            "This usually resolves within a minute — please try again."
        )
    if "timeout" in text or "timed out" in text:
        return "⌛ Image analysis took too long. Please try again."
    return "❌ Couldn't analyze that image right now."


_SAFETY_ERROR_MARKERS = (
    "content safety",
    "safety screening",
    "temporarily unavailable",
    "503",
)


async def image_data_url(attachment):
    """Inline a Discord image as a data URI so NVIDIA doesn't fetch the CDN link."""
    try:
        timeout = aiohttp.ClientTimeout(total=IMAGE_FETCH_TIMEOUT_SECONDS)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(attachment.url) as response:
                if response.status != 200:
                    return attachment.url
                data = await response.read()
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


async def describe_image(messages, message=None):
    """Run the vision chain with retries and per‑guild failure tracking.

    Parameters
    ----------
    messages : list
        The message payload to send to the model.
    message : discord.Message, optional
        The originating Discord message, used for guild‑scoped tracking.
    """
    guild_key = _guild_key(message) if message else "global"

    for attempt in range(1, SAFETY_MAX_RETRIES + 2):  # 1 … 4 (but we break early)
        # If we have a recent success, we still try; if the last attempt was
        # a failure within the reset window we just proceed normally.
        try:
            text, _ = await chat_async(
                messages,
                VISION_MAX_TOKENS,
                temperature=0.5,
                models=VISION_MODELS,
                stat="vision_uses",
                timeout=VISION_TIMEOUT_SECONDS,
            )
            # Success — reset the failure window and return.
            _record_success(guild_key)
            return text
        except Exception as exc:
            _record_failure(guild_key)
            if attempt < SAFETY_MAX_RETRIES + 1 and is_transient_vision_error(exc):
                # Exponential backoff: index 0 = attempt 1 → 2s, index 1 = attempt 2 → 5s, etc.
                idx = min(attempt - 1, len(SAFETY_BACKOFF_SECONDS) - 1)
                delay = SAFETY_BACKOFF_SECONDS[idx]
                print(
                    f"Vision safety screening unavailable (attempt {attempt}); "
                    f"retrying in {delay}s"
                )
                await asyncio.sleep(delay)
                continue
            # Not a transient error or we've exhausted retries.
            raise

    # Should never reach here, but just in case.
    raise RuntimeError("Vision analysis failed")
