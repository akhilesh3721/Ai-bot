import asyncio

from .ai import filter_cursed_words
from .aigate import ai_allowed_ctx, locked_text
from .config import SUMMARY_MAX_TOKENS, TIME_PATTERN, TIME_UNITS
from .core import bot
from .llm import chat_async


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
        await ctx.send("⏰ Use a format like `10m`, `2h`, `30s`, or `1d`.")
        return

    amount, unit = match.groups()
    seconds = int(amount) * TIME_UNITS[unit]
    if seconds > 7 * 86400:
        await ctx.send("⏰ Max reminder time is 7 days.")
        return

    await ctx.send(f"⏰ Got it, I'll remind you in {time_str}.")
    author = ctx.author
    channel = ctx.channel

    async def fire_reminder():
        await asyncio.sleep(seconds)
        text_trimmed = str(text)[:1800]
        try:
            await channel.send(f"🔔 {author.mention} reminder: {text_trimmed}")
        except Exception as e:
            print(f"Reminder failed: {e}")
            try:
                await author.send(f"🔔 Reminder: {text_trimmed}")
            except Exception:
                pass

    _spawn_reminder(fire_reminder())

# --- SUMMARIZE ---
@bot.command()
async def summarize(ctx, count: int = 20):
    if not ai_allowed_ctx(ctx):
        await ctx.send(locked_text())
        return
    count = max(1, min(count, 100))
    try:
        messages = [m async for m in ctx.channel.history(limit=count) if not m.author.bot]
    except Exception as e:
        print(f"Summarize history error: {e}")
        await ctx.send("❌ Couldn't read this channel's history.")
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
            summary = filter_cursed_words(summary) or "I couldn't generate a summary."
        await ctx.send(f"📝 **Summary of last {len(messages)} messages:**\n{summary[:1900]}")
    except Exception as e:
        print(f"Summarize error: {e}")
        await ctx.send("❌ Couldn't summarize right now.")
