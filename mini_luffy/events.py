import asyncio
import discord
from memory import bump_interaction, remember_fact, save_memory, set_nickname

from .aigate import ai_allowed, locked_notice_due, locked_text
from .ai import build_messages, clean_prompt, detect_language_style, filter_cursed_words, is_command_message, is_rate_limited, parse_remember_command, should_respond, strip_custom_emojis
from .config import (
    BLOCKED_MESSAGE,
    CHANNEL_HISTORY_MSG_CHAR_CAP,
    FAST_MODELS,
    FAST_TIMEOUT_SECONDS,
    MODE_MAX_TOKENS,
    MODE_TEMPERATURE,
    REPLY_MAX_TOKENS,
    SMART_MAX_TOKENS,
    SMART_MODELS,
    SMART_TIMEOUT_SECONDS,
)
from .core import bot
from .llm import SMART_MODEL_OPTIONS, chat_async
from .routing import is_heavy_prompt
from .vision import describe_image, image_data_url, vision_error_reply
from .music.card import disable_now_playing
from .music.cmd_lyrics import stop_live
from .music.cmd_queue import handle_song_request
from .music.node import connect_lavalink, restore_music_state
from .music.player import (
    cancel_empty_vc_timer,
    cancel_idle_disconnect,
    has_human_listeners,
    is_autoplay_active,
    schedule_empty_vc_autoplay_stop,
)
from .music.settings import songrequest_channels
from .plain import plain_messages
from .reactions import handle_situational_reactions
from .slash import apply_slash_descriptions
from .songgame import active_games, handle_song_guess
from .storage import allowed_channels, blocked_users, channel_history, get_ai_mode, get_guild_prefix
from .config import EMOJI


# --- EVENTS ---
@bot.event
async def on_ready():
    print(f"✅ Logged in as {bot.user}")
    if not getattr(bot, "_slash_commands_synced", False):
        try:
            apply_slash_descriptions()
            local_cmds = [c.name for c in bot.tree.get_commands()]
            synced = await bot.tree.sync()
            bot._slash_commands_synced = True
            print(f"✅ Synced {len(synced)}/{len(local_cmds)} global slash commands.")
        except Exception as e:
            import traceback
            print(f"❌ Slash command sync failed: {e!r}")
            traceback.print_exc()
    if not getattr(bot, "_music_initialized", False):
        bot._music_initialized = True
        await connect_lavalink()
        bot._restore_music_task = asyncio.create_task(restore_music_state())

@bot.event
async def on_voice_state_update(member, before, after):
    """Cleans up bookkeeping (idle timers, empty-VC autoplay timer, card updater, stale views) if
    the bot gets disconnected, and automatically stops autoplay if no human stays in VC for 10 min."""
    bot_id = getattr(getattr(bot, "user", None), "id", None)
    before_ch = getattr(before, "channel", None)
    after_ch = getattr(after, "channel", None)
    if bot_id is not None and member.id == bot_id:
        if before_ch is not None and after_ch is None:
            guild_id = before_ch.guild.id
            current_vc = getattr(before_ch.guild, "voice_client", None)
            if current_vc is None or not getattr(current_vc, "connected", False):
                cancel_idle_disconnect(guild_id)
                cancel_empty_vc_timer(guild_id)
                stop_live(guild_id)
                await disable_now_playing(guild_id)
        elif after_ch is not None and before_ch != after_ch:
            player = getattr(after_ch.guild, "voice_client", None)
            if player is not None:
                if has_human_listeners(player):
                    cancel_empty_vc_timer(after_ch.guild.id)
                elif is_autoplay_active(player, after_ch.guild.id):
                    schedule_empty_vc_autoplay_stop(player, reset=True)
        return

    # Ignore non-channel changes (mute/deafen/streaming).
    if before_ch == after_ch or getattr(member, "bot", False):
        return
    guild = getattr(member, "guild", None) or getattr(before_ch, "guild", None) or getattr(after_ch, "guild", None)
    if guild is None:
        return
    player = getattr(guild, "voice_client", None)
    if player is None or getattr(player, "channel", None) is None:
        return
    bot_ch_id = getattr(player.channel, "id", None)
    touched_bot_ch = (
        (before_ch is not None and getattr(before_ch, "id", None) == bot_ch_id)
        or (after_ch is not None and getattr(after_ch, "id", None) == bot_ch_id)
    )
    if not touched_bot_ch:
        return
    if has_human_listeners(player):
        cancel_empty_vc_timer(guild.id)
    elif is_autoplay_active(player, guild.id):
        schedule_empty_vc_autoplay_stop(player, reset=False)

def remember_bot_reply(channel_id, text):
    if not text:
        return
    bot_name = getattr(getattr(bot, "user", None), "display_name", None) or "Mini Luffy"
    try:
        channel_history[channel_id].append((bot_name, str(text)[:CHANNEL_HISTORY_MSG_CHAR_CAP]))
    except Exception:
        pass


# --- AI CHAT ---
@bot.event
async def on_message(message):
    if message.author.bot:
        return
    if message.guild is None:
        return  # DMs are intentionally not supported

    if message.author.id in blocked_users:
        if await should_respond(message):
            try:
                with plain_messages():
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
            with plain_messages():
                await message.reply(locked_text(get_guild_prefix(message)), mention_author=False)
        return

    if is_rate_limited(message.author.id):
        with plain_messages():
            await message.reply(f"{EMOJI['loading']} Slow down a bit, give me a few seconds.", mention_author=False)
        return

    prompt = clean_prompt(message)

    # IMAGE ANALYSIS (only for actual image attachments)
    image_attachment = None
    for attachment in message.attachments:
        content_type = (getattr(attachment, "content_type", None) or "").lower()
        filename = (getattr(attachment, "filename", None) or "").lower()
        if content_type.startswith("image/") or filename.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
            image_attachment = attachment
            break
    if image_attachment is not None:
        if prompt.strip() != "Hello":
            vision_text = (
                f"[The user attached an image] {prompt} - use the image to answer them directly, "
                "following your normal personality and rules."
            )
        else:
            vision_text = (
                "[The user attached an image] Describe what's in this image concisely (1-3 sentences): "
                "people/actions, animals, Minecraft content, screenshot contents, or text shown. "
                "Add a short natural reaction if it's funny or interesting."
            )
        try:
            vision_messages = await asyncio.to_thread(build_messages, message, vision_text)
            image_url = await image_data_url(image_attachment)
            vision_messages[-1] = {
                "role": "user",
                "content": [
                    {"type": "text", "text": vision_text},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            }
            async with message.channel.typing():
                result = await describe_image(vision_messages)
            reply_text = (strip_custom_emojis(filter_cursed_words(result)) or "I couldn't describe that image.")[:2000]
            with plain_messages():
                await message.reply(reply_text, mention_author=False)
            remember_bot_reply(message.channel.id, reply_text)
        except Exception as e:
            print(f"Vision Error: {e!r}")
            # Always try to inform the user, even if reply fails silently.
            user_msg = vision_error_reply(e)
            try:
                with plain_messages():
                    await message.reply(user_msg, mention_author=False)
            except Exception:
                pass
        return
    if message.attachments and not message.content.strip():
        try:
            with plain_messages():
                await message.reply(f"{EMOJI['cross']} I can only analyze image attachments.", mention_author=False)
        except Exception:
            pass
        return

    # "remember that I'm Akhil" / "call me Akhil" / "remember I like anime" are handled
    # deterministically (no LLM call) so the action always actually happens.
    user_id, username = message.author.id, message.author.name
    remember_action = parse_remember_command(prompt)
    if remember_action:
        value = remember_action["value"]
        if remember_action["type"] == "nickname":
            await asyncio.to_thread(set_nickname, user_id, username, value)
            text = f"Got it, I'll call you **{value}** from now on {EMOJI['thumbsup']}"
        else:
            await asyncio.to_thread(remember_fact, user_id, username, value)
            text = f"Noted - I'll remember that: *{value}*"
        with plain_messages():
            await message.reply(text, mention_author=False)
        remember_bot_reply(message.channel.id, text)

    await asyncio.to_thread(bump_interaction, user_id, username, detect_language_style(prompt))
    if remember_action:
        await asyncio.to_thread(save_memory, user_id, username, prompt)
        return
    # Build the prompt BEFORE saving this message so memory doesn't include the
    # current message as its own "previous memory".
    messages = await asyncio.to_thread(build_messages, message, prompt)
    await asyncio.to_thread(save_memory, user_id, username, prompt)

    try:
        async with message.channel.typing():
            mode = get_ai_mode(message)
            heavy = is_heavy_prompt(prompt)
            if heavy:
                models = SMART_MODELS
                max_tokens = max(MODE_MAX_TOKENS.get(mode, REPLY_MAX_TOKENS), SMART_MAX_TOKENS)
                timeout = SMART_TIMEOUT_SECONDS
                print(f"AI route: smart ({len(prompt)} chars)")
            else:
                models = FAST_MODELS
                max_tokens = MODE_MAX_TOKENS.get(mode, REPLY_MAX_TOKENS)
                timeout = FAST_TIMEOUT_SECONDS
                print(f"AI route: fast ({len(prompt)} chars)")
            reply, _ = await chat_async(
                messages,
                max_tokens,
                MODE_TEMPERATURE.get(mode, 0.6),
                models=models,
                timeout=timeout,
                extra_model_options=SMART_MODEL_OPTIONS if heavy else None,
            )
            reply = strip_custom_emojis(filter_cursed_words(reply)) or "I couldn't think of a response."
        with plain_messages():
            await message.reply(reply[:2000], mention_author=False)
        remember_bot_reply(message.channel.id, reply)

    except Exception as e:
        print(f"Chat error: {e!r}")
        error_text = str(e).lower()
        with plain_messages():
            if "429" in error_text or "rate limit" in error_text or "rate_limit" in error_text:
                await message.channel.send(f"{EMOJI['loading']} API rate limit reached. Try again later.")
            elif "timeout" in error_text or "timed out" in error_text:
                await message.channel.send(f"{EMOJI['loading']} The AI took too long to reply. Please try again.")
            else:
                await message.channel.send(f"{EMOJI['cross']} Something went wrong while replying. Please try again.")

# =========================
# START BOT
