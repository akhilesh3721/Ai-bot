import asyncio
import discord
from memory import bump_interaction, remember_fact, save_memory, set_nickname

from .aigate import ai_allowed, locked_notice_due, locked_text
from .ai import build_messages, clean_prompt, detect_language_style, filter_cursed_words, is_command_message, is_rate_limited, parse_remember_command, should_respond
from .config import BLOCKED_MESSAGE, CHANNEL_HISTORY_MSG_CHAR_CAP, MODE_MAX_TOKENS, MODE_TEMPERATURE, REPLY_MAX_TOKENS, VISION_MAX_TOKENS, VISION_MODEL
from .core import bot
from .llm import chat_async, complete
from .music.card import disable_now_playing
from .music.cmd_lyrics import stop_live
from .music.cmd_queue import handle_song_request
from .music.node import connect_lavalink, restore_music_state
from .music.player import cancel_idle_disconnect
from .music.settings import songrequest_channels
from .reactions import handle_situational_reactions
from .slash import apply_slash_descriptions
from .songgame import active_games, handle_song_guess
from .storage import allowed_channels, blocked_users, channel_history, get_ai_mode, get_guild_prefix


# --- EVENTS ---
@bot.event
async def on_ready():
    print(f"✅ Logged in as {bot.user}")
    if not getattr(bot, "_slash_commands_synced", False):
        try:
            apply_slash_descriptions()
            synced = await bot.tree.sync()
            bot._slash_commands_synced = True
            print(f"✅ Synced {len(synced)} slash commands.")
        except Exception as e:
            print(f"Slash command sync failed: {e}")
    if not getattr(bot, "_music_initialized", False):
        bot._music_initialized = True
        await connect_lavalink()
        bot._restore_music_task = asyncio.create_task(restore_music_state())

@bot.event
async def on_voice_state_update(member, before, after):
    """Cleans up our bookkeeping (idle timers, card updater, stale views) if the bot gets
    disconnected from voice some way other than our own commands - manually kicked from the
    channel, the channel got deleted, etc. Doesn't touch persisted settings like 24/7 or DJ role."""
    bot_id = getattr(getattr(bot, "user", None), "id", None)
    if bot_id is None or member.id != bot_id:
        return
    if before.channel is not None and after.channel is None:
        guild_id = before.channel.guild.id
        cancel_idle_disconnect(guild_id)
        stop_live(guild_id)
        await disable_now_playing(guild_id)

# --- AI CHAT ---
@bot.event
async def on_message(message):
    if message.author.bot:
        return

    if message.author.id in blocked_users:
        if await should_respond(message):
            try:
                await message.channel.send(
                    f"{message.author.mention} {BLOCKED_MESSAGE}",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except Exception:
                pass
        return

    await bot.process_commands(message)

    if message.guild and message.guild.id in active_games and not is_command_message(message):
        try:
            await handle_song_guess(message)
        except Exception as e:
            print(f"[SongGame] guess handling failed: {e!r}")

    if not is_command_message(message):
        try:
            await handle_situational_reactions(message)
        except Exception as e:
            print(f"Situational reaction failed: {e!r}")

    if message.guild:
        sr = songrequest_channels.get(message.guild.id)
        if sr and message.channel.id == sr.get("channel_id") and not is_command_message(message):
            try:
                await handle_song_request(message)
            except Exception as e:
                print(f"[Music] song request failed: {e!r}")
            return

    guild_channel = allowed_channels.get(message.guild.id) if message.guild else None
    if guild_channel is not None and message.channel.id != guild_channel:
        return

    # Track channel history for context, regardless of whether we reply
    if message.content:
        channel_history[message.channel.id].append(
            (message.author.display_name, message.content[:CHANNEL_HISTORY_MSG_CHAR_CAP])
        )

    if not await should_respond(message):
        return

    if not ai_allowed(message):
        if message.guild and locked_notice_due(message.guild.id):
            await message.reply(locked_text(get_guild_prefix(message)), mention_author=False)
        return

    if is_rate_limited(message.author.id):
        await message.reply("⏳ Slow down a bit, give me a few seconds.", mention_author=False)
        return

    # IMAGE ANALYSIS (only for actual image attachments)
    image_attachment = None
    for attachment in message.attachments:
        content_type = (getattr(attachment, "content_type", None) or "").lower()
        filename = (getattr(attachment, "filename", None) or "").lower()
        if content_type.startswith("image/") or filename.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
            image_attachment = attachment
            break
    if image_attachment is not None:
        vision_messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": (
                    "Describe this image concisely (1-3 sentences): people/actions, "
                    "animals, Minecraft content, screenshot contents, or text shown."
                )},
                {"type": "image_url", "image_url": {"url": image_attachment.url}},
            ],
        }]
        try:
            async with message.channel.typing():
                result = await asyncio.to_thread(
                    complete, VISION_MODEL, vision_messages, VISION_MAX_TOKENS, stat="vision_uses"
                )
            await message.reply((filter_cursed_words(result) or "I couldn't describe that image.")[:2000], mention_author=False)
        except Exception as e:
            print(f"Vision Error: {e}")
            try:
                await message.reply("❌ Couldn't analyze that image right now.", mention_author=False)
            except Exception:
                pass
        return
    if message.attachments and not message.content.strip():
        try:
            await message.reply("❌ I can only analyze image attachments.", mention_author=False)
        except Exception:
            pass
        return

    prompt = clean_prompt(message)

    # "remember that I'm Akhil" / "call me Akhil" / "remember I like anime" are handled
    # deterministically (no LLM call) so the action always actually happens.
    user_id, username = message.author.id, message.author.name
    remember_action = parse_remember_command(prompt)
    if remember_action:
        value = remember_action["value"]
        if remember_action["type"] == "nickname":
            await asyncio.to_thread(set_nickname, user_id, username, value)
            text = f"Got it, I'll call you **{value}** from now on 👍"
        else:
            await asyncio.to_thread(remember_fact, user_id, username, value)
            text = f"Noted - I'll remember that: *{value}*"
        await message.reply(text, mention_author=False)

    await asyncio.to_thread(bump_interaction, user_id, username, detect_language_style(prompt))
    await asyncio.to_thread(save_memory, user_id, username, prompt)
    if remember_action:
        return
    messages = await asyncio.to_thread(build_messages, message, prompt)

    try:
        async with message.channel.typing():
            mode = get_ai_mode(message)
            reply, _ = await chat_async(
                messages,
                MODE_MAX_TOKENS.get(mode, REPLY_MAX_TOKENS),
                MODE_TEMPERATURE.get(mode, 0.6),
            )
            reply = reply or "I couldn't think of a response."
            reply = filter_cursed_words(reply)
        await message.reply(reply[:2000], mention_author=False)

    except Exception as e:
        print(str(e))
        if "rate_limit" in str(e).lower():
            await message.channel.send("⏳ API rate limit reached. Try again later.")
        else:
            await message.channel.send("❌ Something went wrong")

# =========================
# START BOT
