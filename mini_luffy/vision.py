"""Image-understanding helpers for the vision reply pipeline."""

import asyncio
import base64

import aiohttp

from .config import VISION_MAX_TOKENS, VISION_MODELS, VISION_TIMEOUT_SECONDS
from .llm import chat_async

# Keep the inlined payload comfortably below NVIDIA's request-size limits.
MAX_INLINE_IMAGE_BYTES = 6 * 1024 * 1024
IMAGE_FETCH_TIMEOUT_SECONDS = 10
SAFETY_RETRY_DELAY_SECONDS = 2.0
SAFETY_MAX_RETRIES = 1  # one retry only; NVIDIA's screener is often globally down


def is_transient_vision_error(error):
    """True for NVIDIA's short-lived image safety-screening/503 failures."""
    text = str(error).lower()
    return any(marker in text for marker in _SAFETY_ERROR_MARKERS)


def vision_error_reply(error):
    """User-facing message for a failed image analysis."""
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
    """Inline a Discord image as a data URI so NVIDIA doesn't fetch the CDN link.

    Discord CDN links are signed and can expire; NVIDIA's hosted endpoints
    sometimes fail to fetch them, surfacing as a 503 from the image safety
    screener. Sending the bytes directly avoids that extra hop; if the download
    fails we still fall back to the original URL.
    """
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


async def describe_image(messages):
    """Run the vision chain, retrying once when NVIDIA's screener is briefly down.

    If the safety screening service remains unavailable after one retry,
    raises the last error so the caller can show a clear user message.
    """
    last_error = None
    for attempt in range(SAFETY_MAX_RETRIES + 1):
        try:
            text, _ = await chat_async(
                messages,
                VISION_MAX_TOKENS,
                temperature=0.5,
                models=VISION_MODELS,
                stat="vision_uses",
                timeout=VISION_TIMEOUT_SECONDS,
            )
            return text
        except Exception as exc:
            last_error = exc
            if attempt < SAFETY_MAX_RETRIES and is_transient_vision_error(exc):
                print(
                    f"Vision safety screening unavailable (attempt {attempt + 1}); "
                    f"retrying in {SAFETY_RETRY_DELAY_SECONDS}s"
                )
                await asyncio.sleep(SAFETY_RETRY_DELAY_SECONDS)
                continue
            # Either not a transient error or max retries exhausted — stop trying
            raise
    raise last_error or RuntimeError("Vision analysis failed")
