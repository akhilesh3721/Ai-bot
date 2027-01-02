import asyncio
import discord
from memory import bump_interaction, remember_fact, save_memory, set_nickname

from .aigate import ai_allowed, locked_notice_due, locked_text
from .ai import build_messages, clean_prompt, detect_language_style, filter_cursed_words, is_command_message, is_rate_limited, parse_remember_command, resolve_should_respond, strip_custom_emojis
from .ai_tools import MAX_TOOL_STEPS, execute_tool_call, get_tool_schemas
from .config import (
    BLOCKED_MESSAGE,
    CHANNEL_HISTORY_MSG_CHAR_CAP,
    FAST_MODELS,
    FAST_TIMEOUT_SECONDS,
    MODE_MAX_TOKENS,
    MODE_TEMPERATURE,
    OWNER_ID,
    REPLY_MAX_TOKENS,
    SMART_MAX_TOKENS,
    SMART_MODELS,
    SMART_TIMEOUT_SECONDS,
)
from .core import bot
from .llm import SMART_MODEL_OPTIONS, chat_async, chat_with_tools_async
from .routing import is_heavy_prompt
from .vision import describe_image, image_data_url, vision_error_reply
from .music.card import disable_now_playing
from .music.cmd_lyrics import stop_live
from .music.cmd_queue import handle_song_request
from .music.node import connect_lavalink, restore_music_state, start_music_supervisor
from .music.player import (
    cancel_empty_vc_timer,
    cancel_idle_disconnect,
    has_human_listeners,
    is_autoplay_active,
    schedule_empty_vc_autoplay_stop,
    spawn_bg_task,
)
from .music.settings import songrequest_channels
from .plain import plain_messages
from .reactions import handle_situational_reactions
from .slash import apply_slash_descriptions
from .songgame import active_games, handle_song_guess
from .storage import allowed_channels, blocked_users, channel_history, get_ai_mode, get_guild_prefix
from .config import EMOJI

import time as _time

_blocked_notice_at: dict[int, float] = {}
_BLOCKED_NOTICE_COOLDOWN = 60.0
_NO_MENTIONS = discord.AllowedMentions.none()


def _split_discord_message(text: str, limit: int = 2000) -> list[str]:
    """Split text into <=limit chunks while preserving fenced code blocks across chunks."""
    text = str(text or "")
    if len(text) <= limit:
        return [text] if text else [""]
    chunks: list[str] = []
    remaining = text
    open_fence = ""
    while remaining:
        budget = limit - (len(open_fence) + 5 if open_fence else 0)
        if len(remaining) <= budget:
            chunk = (f"{open_fence}\n{remaining}" if open_fence else remaining)
            chunks.append(chunk[:limit])
            break
        split_at = remaining.rfind("\n", 0, budget)
        if split_at < budget // 3:
            split_at = remaining.rfind(" ", 0, budget)
        if split_at <= 0:
            split_at = budget
        piece = remaining[:split_at]
        remaining = remaining[split_at:].lstrip("\n")
        if open_fence:
            piece = f"{open_fence}\n{piece}"
        # Track odd number of triple-backtick fences in this piece
        fences = []
        for line in piece.splitlines():
            stripped = line.strip()
            if stripped.startswith("```"):
                if fences:
                    fences.pop()
                else:
                    fences.append(stripped)
        if fences:
            open_fence = fences[-1]
            if len(piece) + 4 <= limit:
                piece = piece + "\n```"
        else:
            open_fence = ""
        chunks.append(piece[:limit])
    return chunks or [text[:limit]]


async def _safe_plain_reply(message, text: str, *, use_reply: bool = True):
    """Send plain message(s) with AllowedMentions.none(), falling back to channel.send if reply fails."""
    chunks = _split_discord_message(text, 2000)
    sent_any = False
    for idx, chunk in enumerate(chunks):
        if not chunk:
            continue
        try:
            with plain_messages():
                if use_reply and idx == 0:
                    await message.reply(chunk, mention_author=False, allowed_mentions=_NO_MENTIONS)
                else:
                    await message.channel.send(chunk, allowed_mentions=_NO_MENTIONS)
            sent_any = True
        except (discord.HTTPException, discord.Forbidden, discord.NotFound):
            if use_reply and idx == 0:
                try:
                    with plain_messages():
                        await message.channel.send(chunk, allowed_mentions=_NO_MENTIONS)
                    sent_any = True
                except Exception:
                    return sent_any
            else:
                return sent_any
        except Exception:
            return sent_any
    return sent_any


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
        connected = await connect_lavalink()
        start_music_supervisor()
        if connected:
            bot._music_initialized = True
            bot._restore_music_task = spawn_bg_task(restore_music_state())
    else:
        start_music_supervisor()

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
            cancel_idle_disconnect(guild_id)
            cancel_empty_vc_timer(guild_id)
            stop_live(guild_id)
            await disable_now_playing(guild_id)
        elif after_ch is not None and before_ch != after_ch:
            player = getattr(after_ch.guild, "voice_client", None)
            if player is not None:
                members = getattr(after_ch, "members", None)
                humans = any(not getattr(m, "bot", False) for m in members) if members is not None else has_human_listeners(player)
                if humans:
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
        should_reply, _ = await resolve_should_respond(message)
        if should_reply:
            now = _time.monotonic()
            if len(_blocked_notice_at) > 512:
                cutoff = now - _BLOCKED_NOTICE_COOLDOWN
                for uid, ts in list(_blocked_notice_at.items()):
                    if ts < cutoff:
                        _blocked_notice_at.pop(uid, None)
            if now - _blocked_notice_at.get(message.author.id, 0.0) >= _BLOCKED_NOTICE_COOLDOWN:
                _blocked_notice_at[message.author.id] = now
                try:
                    with plain_messages():
                        await message.channel.send(
                            f"{message.author.mention} {BLOCKED_MESSAGE}",
                            allowed_mentions=_NO_MENTIONS,
                        )
                except Exception:
                    pass
        return

    ctx = await bot.get_context(message)
    if ctx.valid:
        await bot.invoke(ctx)
        return

    if message.guild:
        sr = songrequest_channels.get(message.guild.id)
        if sr and message.channel.id == sr.get("channel_id") and not is_command_message(message):
            try:
                await handle_song_request(message)
            except Exception as e:
                print(f"[Music] song request failed: {e!r}")
            return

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

    guild_channel = allowed_channels.get(message.guild.id) if message.guild else None
    if guild_channel is not None and message.channel.id != guild_channel:
        return

    # Track channel history for non-command context (never logs secrets like ,unlockai <code>)
    if message.content and not is_command_message(message):
        channel_history[message.channel.id].append(
            (message.author.display_name, message.content[:CHANNEL_HISTORY_MSG_CHAR_CAP])
        )

    should_reply, reply_context = await resolve_should_respond(message)
    if not should_reply:
        return

    if not ai_allowed(message):
        if message.guild and locked_notice_due(message.guild.id):
            await _safe_plain_reply(message, locked_text(get_guild_prefix(message)))
        return

    if is_rate_limited(message.author.id):
        await _safe_plain_reply(message, f"{EMOJI['loading']} Slow down a bit, give me a few seconds.")
        return

    raw_prompt = clean_prompt(message, cap=None)
    prompt = clean_prompt(message)
    has_caption = raw_prompt != "Hello" or bool((getattr(message, "content", "") or "").strip())
    history_snapshot = list(channel_history.get(message.channel.id) or ())

    # IMAGE ANALYSIS (only for actual image attachments)
    image_attachment = None
    for attachment in message.attachments:
        content_type = (getattr(attachment, "content_type", None) or "").lower()
        filename = (getattr(attachment, "filename", None) or "").lower()
        if content_type.startswith("image/") or filename.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
            image_attachment = attachment
            break
    if image_attachment is not None:
        if has_caption:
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
            vision_messages = await asyncio.to_thread(
                build_messages,
                message,
                vision_text,
                raw_prompt=raw_prompt,
                history_snapshot=history_snapshot,
                reply_context=reply_context,
            )
            image_url = await image_data_url(image_attachment)
            vision_messages[-1] = {
                "role": "user",
                "content": [
                    {"type": "text", "text": vision_text},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            }
            async with message.channel.typing():
                result = await describe_image(vision_messages, message=message)
            reply_text = (strip_custom_emojis(filter_cursed_words(result)) or "I couldn't describe that image.")[:2000]
        except Exception as e:
            print(f"Vision Error: {e!r}")
            await _safe_plain_reply(message, vision_error_reply(e))
            return
        if await _safe_plain_reply(message, reply_text):
            remember_bot_reply(message.channel.id, reply_text)
        return
    if message.attachments and not (getattr(message, "content", "") or "").strip():
        await _safe_plain_reply(message, f"{EMOJI['cross']} I can only analyze image attachments.")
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
        if await _safe_plain_reply(message, text):
            remember_bot_reply(message.channel.id, text)

    await asyncio.to_thread(bump_interaction, user_id, username, detect_language_style(prompt))
    if remember_action:
        await asyncio.to_thread(save_memory, user_id, username, prompt)
        return
    # Build the prompt BEFORE saving this message so memory doesn't include the
    # current message as its own "previous memory".
    messages = await asyncio.to_thread(
        build_messages,
        message,
        prompt,
        raw_prompt=raw_prompt,
        history_snapshot=history_snapshot,
        reply_context=reply_context,
        include_live_context=True,
    )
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

            is_owner = message.author.id == OWNER_ID
            tools = get_tool_schemas(is_owner=is_owner)
            extra_opts = SMART_MODEL_OPTIONS if heavy else None
            temp = MODE_TEMPERATURE.get(mode, 0.6)
            convo = list(messages)
            reply = ""
            executed_summaries: list[str] = []

            for step in range(MAX_TOOL_STEPS):
                try:
                    result, _ = await chat_with_tools_async(
                        convo,
                        max_tokens,
                        temp,
                        tools=tools,
                        tool_choice="auto",
                        models=models,
                        timeout=timeout,
                        extra_model_options=extra_opts,
                    )
                except Exception as tool_err:
                    # If no tools ran yet, fall back gracefully to standard chat without tools.
                    if step == 0 and not executed_summaries:
                        print(f"Tool calling unavailable, falling back to plain chat: {tool_err!r}")
                        reply, _ = await chat_async(
                            messages,
                            max_tokens,
                            temp,
                            models=models,
                            timeout=timeout,
                            extra_model_options=extra_opts,
                        )
                        break
                    if executed_summaries:
                        print(f"Tool follow-up failed after execution, returning summaries: {tool_err!r}")
                        reply = "\n".join(executed_summaries[:4])
                        break
                    raise

                tcalls = result.get("tool_calls") or []
                if not tcalls:
                    reply = result.get("content") or ""
                    break

                convo.append(result["assistant_message"])
                for tc in tcalls[:6]:
                    tc_name = tc["name"]
                    tc_out = await execute_tool_call(tc_name, tc.get("arguments", "{}"), message)
                    print(f"[AI Tool] {tc_name} -> {tc_out[:140]}")
                    try:
                        parsed = __import__("json").loads(tc_out)
                        if isinstance(parsed, dict) and parsed.get("message"):
                            executed_summaries.append(str(parsed["message"]))
                    except Exception:
                        pass
                    convo.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": tc_name,
                        "content": tc_out,
                    })
                if step == MAX_TOOL_STEPS - 1:
                    # Final summary turn without tools so the loop always ends cleanly.
                    try:
                        reply, _ = await chat_async(
                            convo,
                            max_tokens,
                            temp,
                            models=models,
                            timeout=timeout,
                            extra_model_options=extra_opts,
                        )
                    except Exception:
                        reply = ""

            if not reply.strip() and executed_summaries:
                reply = "\n".join(executed_summaries[:4])
            reply = strip_custom_emojis(filter_cursed_words(reply)) or "I couldn't think of a response."
    except Exception as e:
        print(f"Chat error: {e!r}")
        error_text = str(e).lower()
        if any(marker in error_text for marker in ("429", "rate limit", "rate_limit", "quota", "resource_exhausted")):
            await _safe_plain_reply(message, f"{EMOJI['loading']} API rate limit reached. Try again later.", use_reply=False)
        elif "timeout" in error_text or "timed out" in error_text:
            await _safe_plain_reply(message, f"{EMOJI['loading']} The AI took too long to reply. Please try again.", use_reply=False)
        else:
            await _safe_plain_reply(message, f"{EMOJI['cross']} Something went wrong while replying. Please try again.", use_reply=False)
        return

    if await _safe_plain_reply(message, reply):
        remember_bot_reply(message.channel.id, reply)

# =========================
# START BOT
