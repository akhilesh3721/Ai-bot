import asyncio
import types

import discord

from .ai import PROMPT_CHAR_CAP, build_messages, filter_cursed_words, is_rate_limited, strip_custom_emojis
from .aigate import ai_allowed_ctx, locked_text
from .config import (
    DEEP_MAX_TOKENS,
    DEEP_MODELS,
    DEEP_RATE_LIMIT_SECONDS,
    DEEP_TIMEOUT_SECONDS,
    SUMMARY_MAX_TOKENS,
    TIME_PATTERN,
    TIME_UNITS,
)
from .core import bot
from .llm import chat_async
from .plain import plain_messages
from .storage import get_guild_prefix
from .config import EMOJI


# --- REMINDERS ---
REMINDER_TASKS = set()


def _spawn_reminder(coro):
    task = asyncio.create_task(coro)
    REMINDER_TASKS.add(task)
    task.add_done_callback(REMINDER_TASKS.discard)
    return task


@bot.command()
async def remindme(ctx, time_str: str, *, text):
    match = TIME_PATTERN.match(time_str.lower())
    if not match:
        await ctx.send(f"{EMOJI['timeout']} Use a format like `10m`, `2h`, `30s`, or `1d`.")
        return

    amount, unit = match.groups()
    seconds = int(amount) * TIME_UNITS[unit]
    if seconds <= 0:
        await ctx.send(f"{EMOJI['timeout']} Reminder duration must be greater than zero.")
        return
    if seconds > 7 * 86400:
        await ctx.send(f"{EMOJI['timeout']} Max reminder time is 7 days.")
        return

    await ctx.send(f"{EMOJI['timeout']} Got it, I'll remind you in {time_str}.")
    author = ctx.author
    channel = ctx.channel

    async def fire_reminder():
        await asyncio.sleep(seconds)
        text_trimmed = str(text)[:1800]
        try:
            await channel.send(
                f"{EMOJI['bell']} {author.mention} reminder: {text_trimmed}",
                allowed_mentions=discord.AllowedMentions(users=[author], everyone=False, roles=False, replied_user=False),
            )
        except Exception as e:
            print(f"Reminder failed: {e}")

    _spawn_reminder(fire_reminder())

DEEP_RESEARCH_PROMPT = (
    "DEEP RESEARCH MODE: Research the user's question using the supplied web results and fetched pages. "
    "Give a clear, accurate answer with the key facts, brief reasoning, and source links when available. "
    "Say what is uncertain or missing instead of guessing. Keep it Discord-friendly "
    "(under ~250 words, short paragraphs or bullets)."
)


@bot.command(name="ask-deep")
async def ask_deep(ctx, *, question: str):
    """Deep web research with Kimi K3.1 Pro; only used by this opt-in command."""
    if not ai_allowed_ctx(ctx):
        await ctx.send(locked_text(get_guild_prefix(ctx)))
        return
    question = (question or "").strip()[:PROMPT_CHAR_CAP]
    if not question:
        await ctx.send(f"{EMOJI['cross']} Ask me a question to research: `/ask-deep <question>`")
        return
    if is_rate_limited(ctx.author.id, DEEP_RATE_LIMIT_SECONDS):
        msg = f"{EMOJI['loading']} Slow down a bit - try again in about {DEEP_RATE_LIMIT_SECONDS}s."
        if getattr(ctx, "interaction", None) is not None:
            await ctx.send(msg, ephemeral=True)
        else:
            await ctx.send(msg)
        return

    # Acknowledge the slash interaction immediately, before slow search/fetch/LLM work.
    await ctx.defer()
    try:
        is_interaction = getattr(ctx, "interaction", None) is not None
        raw_content = question if is_interaction else (getattr(ctx.message, "content", "") or question)
        ai_message = types.SimpleNamespace(
            author=ctx.author,
            channel=ctx.channel,
            guild=ctx.guild,
            content=raw_content,
            mentions=getattr(getattr(ctx, "message", None), "mentions", None) or [],
            attachments=[],
            reference=None,
            id=getattr(getattr(ctx, "message", None), "id", 0) or 0,
        )
        messages = await asyncio.to_thread(build_messages, ai_message, question, force_web_search=True)
        if messages and messages[-1].get("role") == "user":
            messages.insert(-1, {"role": "system", "content": DEEP_RESEARCH_PROMPT})
        reply, _ = await chat_async(
            messages,
            DEEP_MAX_TOKENS,
            temperature=0.4,
            models=DEEP_MODELS,
            stat="deep_uses",
            timeout=DEEP_TIMEOUT_SECONDS,
        )
        reply = (strip_custom_emojis(filter_cursed_words(reply)) or "I couldn't find a good answer for that.")[:2000]
        with plain_messages():
            await ctx.send(reply, allowed_mentions=discord.AllowedMentions.none())
        try:
            from .events import remember_bot_reply
            remember_bot_reply(ctx.channel.id, reply)
        except Exception:
            pass
    except Exception as e:
        print(f"Ask-deep error: {e!r}")
        try:
            with plain_messages():
                await ctx.send(f"{EMOJI['cross']} Deep research failed right now. Try again in a bit.")
        except Exception:
            pass


# --- SUMMARIZE ---
@bot.command()
async def summarize(ctx, count: int = 20):
    if not ai_allowed_ctx(ctx):
        await ctx.send(locked_text(get_guild_prefix(ctx)))
        return
    # Defer slash interactions before history/LLM work so slow replies don't time out.
    await ctx.defer()
    count = max(1, min(count, 100))
    try:
        messages = [m async for m in ctx.channel.history(limit=count) if not m.author.bot]
    except Exception as e:
        print(f"Summarize history error: {e}")
        await ctx.send(f"{EMOJI['cross']} Couldn't read this channel's history.")
        return
    if not messages:
        await ctx.send("Nothing to summarize.")
        return

    messages.reverse()
    transcript = "\n".join(f"{m.author.display_name}: {m.content}" for m in messages if m.content)
    transcript = transcript[:4000]  # keep the request itself bounded
    if not transcript.strip():
        await ctx.send("Nothing to summarize.")
        return

    prompt_messages = [
        {"role": "system", "content": "Summarize this Discord conversation in 3-5 short bullet points. Be concise, no fluff."},
        {"role": "user", "content": transcript},
    ]

    try:
        async with ctx.channel.typing():
            summary, _ = await chat_async(prompt_messages, SUMMARY_MAX_TOKENS, temperature=0.3)
            summary = strip_custom_emojis(filter_cursed_words(summary)) or "I couldn't generate a summary."
        with plain_messages():
            await ctx.send(
                f"{EMOJI['note']} **Summary of last {len(messages)} messages:**\n{summary[:1900]}",
                allowed_mentions=discord.AllowedMentions.none(),
            )
    except Exception as e:
        print(f"Summarize error: {e}")
        with plain_messages():
            await ctx.send(f"{EMOJI['cross']} Couldn't summarize right now.")
