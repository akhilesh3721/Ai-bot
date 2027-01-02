import asyncio
import json
import math
import random
import re
import time
from datetime import timedelta

import discord
import wavelink

from memory import clear_memory, forget_profile, remember_fact, set_nickname
from search import web_search
from web_fetch import fetch_url

from .config import (
    MODE_ADMIN_ONLY,
    MODE_PROMPTS,
    OWNER_ID,
    TIME_PATTERN,
    TIME_UNITS,
    EMOJI,
)
from .core import bot
from .embeds import ACCENT_DANGER, ACCENT_GOLD, ACCENT_SUCCESS, ACCENT_WARN, meter_bar
from .storage import (
    ai_modes,
    blocked_users,
    get_guild_prefix,
    mode_key,
    prefixes,
    save_ai_modes,
    save_blocklist,
    save_prefixes,
    bot_stats,
)

MAX_TOOL_STEPS = 5
MAX_TOOL_RESULT_CHARS = 2400

_POS_NAME_MAP = {
    "1": 0, "top left": 0, "topleft": 0, "tl": 0, "upper left": 0,
    "2": 1, "top middle": 1, "top center": 1, "top": 1, "tm": 1, "tc": 1, "upper middle": 1,
    "3": 2, "top right": 2, "topright": 2, "tr": 2, "upper right": 2,
    "4": 3, "middle left": 3, "center left": 3, "left": 3, "ml": 3, "cl": 3,
    "5": 4, "middle": 4, "center": 4, "centre": 4, "mid": 4, "mm": 4, "cc": 4,
    "6": 5, "middle right": 5, "center right": 5, "right": 5, "mr": 5, "cr": 5,
    "7": 6, "bottom left": 6, "bottomleft": 6, "bl": 6, "lower left": 6,
    "8": 7, "bottom middle": 7, "bottom center": 7, "bottom": 7, "bm": 7, "bc": 7, "lower middle": 7,
    "9": 8, "bottom right": 8, "bottomright": 8, "br": 8, "lower right": 8,
}


def _json_result(ok: bool, message: str, **extra) -> str:
    payload = {"ok": bool(ok), "message": str(message or "")[:1200]}
    for k, v in extra.items():
        payload[k] = v
    text = json.dumps(payload, ensure_ascii=False, default=str)
    return text[:MAX_TOOL_RESULT_CHARS]


def _parse_ttt_position(raw) -> int | None:
    if isinstance(raw, int) and not isinstance(raw, bool):
        if 1 <= raw <= 9:
            return raw - 1
        return None
    s = re.sub(r"[^a-z0-9 ]+", " ", str(raw or "").strip().lower()).strip()
    s = re.sub(r"\s+", " ", s)
    if s in _POS_NAME_MAP:
        return _POS_NAME_MAP[s]
    m = re.match(r"^(?:square|cell|spot|pos|position)\s*([1-9])$", s)
    if m:
        return int(m.group(1)) - 1
    return None


def _resolve_member_in_guild(guild, target: str):
    """Best-effort member lookup by mention, ID, username, or display name."""
    if guild is None or not target:
        return None
    raw = str(target).strip()
    m = re.match(r"^<@!?(\d+)>$", raw)
    uid = int(m.group(1)) if m else (int(raw) if raw.isdigit() else None)
    if uid is not None:
        return guild.get_member(uid)
    low = raw.lstrip("@").lower()
    for mem in getattr(guild, "members", None) or ():
        if (getattr(mem, "name", "") or "").lower() == low or (getattr(mem, "display_name", "") or "").lower() == low:
            return mem
    for mem in getattr(guild, "members", None) or ():
        if low in (getattr(mem, "display_name", "") or "").lower() or low in (getattr(mem, "name", "") or "").lower():
            return mem
    return None


async def _fetch_or_resolve_member(guild, target: str):
    mem = _resolve_member_in_guild(guild, target)
    if mem is not None:
        return mem
    raw = str(target or "").strip()
    m = re.match(r"^<@!?(\d+)>$", raw)
    uid = int(m.group(1)) if m else (int(raw) if raw.isdigit() else None)
    if uid is not None:
        from .modcases import resolve_member
        return await resolve_member(guild, uid)
    return None


def _make_tool_ctx(message):
    """Lightweight context shim exposing author/guild/channel/send/interaction=None for shared helpers."""
    class _ShimCtx:
        def __init__(self, msg):
            self.message = msg
            self.author = msg.author
            self.guild = msg.guild
            self.channel = msg.channel
            self.me = getattr(msg.guild, "me", None) if msg.guild else None
            self.interaction = None
            self.prefix = get_guild_prefix(msg)

        async def send(self, content=None, **kw):
            return await self.channel.send(content, **kw)

        async def reply(self, content=None, **kw):
            return await self.channel.send(content, **kw)

    return _ShimCtx(message)


def _format_tool_schema(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
            },
        },
    }


def get_tool_schemas(*, is_owner: bool = False) -> list[dict]:
    """OpenAI-compatible function schemas exposed to Mini Luffy AI.
    Owner-only tools are never exposed to non-owners."""
    tools = [
        _format_tool_schema(
            "play_music",
            "Search and play a song, URL, or playlist in the caller's voice channel (or queue it next/at end). User must be in VC.",
            {
                "query": {"type": "string", "description": "Song title, artist, search phrase, or URL."},
                "play_next": {"type": "boolean", "description": "If true, insert at position #1 right after the current song."},
            },
            ["query"],
        ),
        _format_tool_schema(
            "control_playback",
            "Control live music playback: pause, resume, skip, stop (clears queue), leave (disconnect), replay (seek to 0:00), or previous.",
            {
                "action": {
                    "type": "string",
                    "enum": ["pause", "resume", "skip", "stop", "leave", "replay", "previous"],
                }
            },
            ["action"],
        ),
        _format_tool_schema(
            "get_queue",
            "Inspect the currently playing song and numbered upcoming music queue (also optionally post the interactive queue panel).",
            {
                "page": {"type": "integer", "description": "1-based page number (default 1)."},
                "send_panel": {"type": "boolean", "description": "If true, also post the interactive Queue card in chat."},
            },
        ),
        _format_tool_schema(
            "remove_from_queue",
            "Remove an upcoming song from the music queue by 1-based position number OR title/artist match.",
            {
                "position": {"type": "integer", "description": "1-based queue position to remove."},
                "query": {"type": "string", "description": "Song title or artist substring to match and remove."},
            },
        ),
        _format_tool_schema(
            "move_in_queue",
            "Move an upcoming queued song from one 1-based position to another.",
            {
                "from_position": {"type": "integer"},
                "to_position": {"type": "integer"},
            },
            ["from_position", "to_position"],
        ),
        _format_tool_schema(
            "jump_to_queue",
            "Jump straight to a 1-based position in the queue (skipping earlier queued songs).",
            {"position": {"type": "integer"}},
            ["position"],
        ),
        _format_tool_schema(
            "clear_queue",
            "Clear all upcoming songs from the queue while keeping the current track playing.",
            {},
        ),
        _format_tool_schema(
            "shuffle_queue",
            "Shuffle the upcoming songs in the music queue.",
            {},
        ),
        _format_tool_schema(
            "set_loop_mode",
            "Set music loop mode: off, track, or queue.",
            {"mode": {"type": "string", "enum": ["off", "track", "queue"]}},
            ["mode"],
        ),
        _format_tool_schema(
            "set_volume",
            "Set music playback volume (0 to 100).",
            {"level": {"type": "integer", "description": "Volume percent 0..100."}},
            ["level"],
        ),
        _format_tool_schema(
            "seek_track",
            "Seek the current track to a timestamp like '90' (seconds) or '1:30' (mm:ss).",
            {"time_str": {"type": "string"}},
            ["time_str"],
        ),
        _format_tool_schema(
            "set_music_setting",
            "Toggle a guild music setting on or off.",
            {
                "setting": {
                    "type": "string",
                    "enum": ["autoplay", "247", "fairplay", "auto_lyrics", "controls_visible", "vc_status_enabled"],
                },
                "enabled": {"type": "boolean"},
            },
            ["setting", "enabled"],
        ),
        _format_tool_schema(
            "set_audio_fx",
            "Apply or clear audio effects/EQ/speed/pitch filters on playback.",
            {
                "effect": {
                    "type": "string",
                    "enum": ["off", "bassboost", "treble", "karaoke", "tremolo", "vibrato", "8d", "rotation", "nightcore", "vaporwave"],
                },
                "speed": {"type": "number", "description": "Playback speed 0.5 to 2.0 (1.0 normal)."},
                "pitch": {"type": "number", "description": "Pitch shift in semitones -12 to +12 (0 normal)."},
            },
        ),
        _format_tool_schema(
            "switch_audio_node",
            "Switch playback to the healthiest alternate Lavalink audio node (useful if audio lags/stutters).",
            {},
        ),
        _format_tool_schema(
            "play_ambience",
            "Start a looping ambience soundscape in voice.",
            {
                "preset": {
                    "type": "string",
                    "enum": ["rain", "thunder", "fire", "wind", "crickets", "birds", "cafe", "study"],
                }
            },
            ["preset"],
        ),
        _format_tool_schema(
            "start_music_session",
            "Curate and start/queue a multi-song vibe session mix.",
            {
                "languages": {"type": "array", "items": {"type": "string"}, "description": "e.g. ['hindi', 'malayalam', 'english']"},
                "genre": {"type": "string"},
                "mood": {"type": "string"},
                "artists": {"type": "string", "description": "Comma-separated artist names."},
                "size": {"type": "integer", "description": "Number of tracks (5-25)."},
                "replace_queue": {"type": "boolean"},
            },
        ),
        _format_tool_schema(
            "get_lyrics",
            "Fetch lyrics for the currently playing track or a named song and optionally send the interactive Lyrics card.",
            {
                "query": {"type": "string", "description": "Optional 'artist - song' or song title. Omit for current track."},
                "send_card": {"type": "boolean", "description": "Default true."},
            },
        ),
        _format_tool_schema(
            "send_now_playing",
            "Post the Studio Glass Now Playing card in this channel.",
            {},
        ),
        _format_tool_schema(
            "set_vc_status",
            "Customize or reset the server's voice channel status template (needs Manage Server or Manage Channels).",
            {
                "target": {"type": "string", "enum": ["playing", "idle", "reset", "on", "off"]},
                "template": {"type": "string", "description": "Template with optional vars like {title}, {author}, {requester}."},
            },
            ["target"],
        ),
        _format_tool_schema(
            "manage_playlist",
            "Manage the calling user's personal saved playlists.",
            {
                "action": {
                    "type": "string",
                    "enum": ["list", "view", "play", "save_current", "add", "remove", "create", "delete"],
                },
                "name": {"type": "string"},
                "query": {"type": "string"},
                "position": {"type": "integer", "description": "1-based position when removing from a playlist."},
            },
            ["action"],
        ),
        _format_tool_schema(
            "play_tictactoe_ai",
            "Start an interactive Tic-Tac-Toe game in this channel against Mini Luffy AI.",
            {
                "difficulty": {"type": "string", "enum": ["easy", "medium", "unbeatable"]},
                "ai_goes_first": {"type": "boolean", "description": "If true, AI plays X first."},
                "start_position": {"type": "string", "description": "Optional opening move for the human (1-9 or e.g. 'center', 'top left')."},
            },
        ),
        _format_tool_schema(
            "make_tictactoe_move",
            "Play a move for the user on the active Tic-Tac-Toe board in this channel (AI automatically replies with its move when VS AI).",
            {
                "position": {"type": "string", "description": "1-9 or name like 'top left', 'center', 'bottom right'."},
            },
            ["position"],
        ),
        _format_tool_schema(
            "play_fun",
            "Run a fun game command: 8ball, roast, ship, or guessthesong.",
            {
                "game": {"type": "string", "enum": ["8ball", "roast", "ship", "guessthesong"]},
                "question": {"type": "string"},
                "target_user": {"type": "string", "description": "Mention, ID, or display name."},
                "second_user": {"type": "string"},
            },
            ["game"],
        ),
        _format_tool_schema(
            "remember_user_info",
            "Save a nickname or personal fact the user asked you to remember.",
            {
                "kind": {"type": "string", "enum": ["nickname", "fact"]},
                "value": {"type": "string"},
            },
            ["kind", "value"],
        ),
        _format_tool_schema(
            "forget_user_memory",
            "Clear the user's saved profile (nickname/facts), chat memory, or both.",
            {"scope": {"type": "string", "enum": ["profile", "chat", "all"]}},
            ["scope"],
        ),
        _format_tool_schema(
            "set_reminder",
            "Set a timed reminder (e.g. duration='10m', '2h', '30s', '1d') that pings the user in this channel.",
            {
                "duration": {"type": "string"},
                "text": {"type": "string"},
            },
            ["duration", "text"],
        ),
        _format_tool_schema(
            "web_search_info",
            "Search the web for current/up-to-date facts, news, weather, prices, scores, or releases.",
            {"query": {"type": "string"}},
            ["query"],
        ),
        _format_tool_schema(
            "fetch_webpage",
            "Fetch and read text from a public HTTP/HTTPS URL.",
            {"url": {"type": "string"}},
            ["url"],
        ),
        _format_tool_schema(
            "set_ai_mode",
            "Switch Mini Luffy's personality mode for this server.",
            {"mode": {"type": "string", "enum": ["normal", "cook", "chill"]}},
            ["mode"],
        ),
        _format_tool_schema(
            "set_server_prefix",
            "Change this server's command prefix (requires Manage Server).",
            {"prefix": {"type": "string"}},
            ["prefix"],
        ),
        _format_tool_schema(
            "get_bot_info",
            "Read bot info: ping, help, nodes (Lavalink health), or aistatus.",
            {"topic": {"type": "string", "enum": ["ping", "help", "nodes", "aistatus"]}},
            ["topic"],
        ),
        _format_tool_schema(
            "mod_action",
            "Perform a moderation action ONLY when explicitly requested by a user with matching Discord permissions (strictly enforces Discord perms & role hierarchy).",
            {
                "action": {
                    "type": "string",
                    "enum": ["warn", "unwarn", "clearwarns", "timeout", "unmute", "kick", "ban", "unban", "purge", "lock", "unlock", "slowmode", "cases"],
                },
                "target_user": {"type": "string", "description": "Member mention, user ID, or display name."},
                "duration": {"type": "string", "description": "e.g. '10m', '1h', '30s' for timeout/slowmode."},
                "reason": {"type": "string"},
                "amount": {"type": "integer", "description": "Message count (1-100) for purge."},
                "case_id": {"type": "integer", "description": "Case ID for unwarn."},
            },
            ["action"],
        ),
    ]
    if is_owner:
        tools.append(
            _format_tool_schema(
                "owner_action",
                "Owner-only administrative actions (stats, block, unblock, lockai, unlockai, aicode).",
                {
                    "action": {"type": "string", "enum": ["stats", "block", "unblock", "lockai", "unlockai", "aicode"]},
                    "target": {"type": "string", "description": "User ID/mention or guild ID if applicable."},
                    "value": {"type": "integer", "description": "Optional uses count for aicode."},
                },
                ["action"],
            )
        )
    return tools


def build_live_context_snapshot(message) -> str:
    """Compact live snapshot of music player, queue, active TTT board, user playlists & perms.
    Never includes guild custom emojis."""
    guild = getattr(message, "guild", None)
    channel = getattr(message, "channel", None)
    author = getattr(message, "author", None)
    if guild is None or author is None:
        return ""

    from .music.settings import (
        auto_lyrics_enabled,
        autoplay_enabled,
        fairplay_enabled,
        guild_effect,
        guild_pitch,
        guild_speed,
        has_dj_permission,
        persistent_247,
    )
    from .music.playlists import get_user_playlists
    from .games import TICTACTOE_GAMES

    parts = []
    # Permissions snapshot (informational — executor always re-checks!)
    is_owner = getattr(author, "id", None) == OWNER_ID
    perms = getattr(author, "guild_permissions", None)
    p_flags = []
    if is_owner:
        p_flags.append("OWNER")
    if has_dj_permission(author):
        p_flags.append("DJ")
    if getattr(perms, "manage_guild", False):
        p_flags.append("ManageServer")
    if getattr(perms, "moderate_members", False):
        p_flags.append("Mod")
    if getattr(perms, "ban_members", False):
        p_flags.append("Ban")
    if getattr(perms, "kick_members", False):
        p_flags.append("Kick")
    if getattr(perms, "manage_messages", False):
        p_flags.append("ManageMsg")
    if getattr(perms, "manage_channels", False):
        p_flags.append("ManageCh")
    if p_flags:
        parts.append(f"Caller perms: {', '.join(p_flags)}")
    vc = getattr(getattr(author, "voice", None), "channel", None)
    parts.append(f"Caller in VC: {vc.name if vc else 'No'}")

    player = getattr(guild, "voice_client", None)
    if player is not None and getattr(player, "connected", False):
        cur = getattr(player, "current", None)
        if cur is not None:
            state = "paused" if getattr(player, "paused", False) else "playing"
            title = str(getattr(cur, "title", "Unknown"))[:70]
            art = str(getattr(cur, "author", ""))[:40]
            parts.append(f"Audio: {state} '{title}' by {art} | vol={int(getattr(player, 'volume', 100) or 0)}%")
        else:
            parts.append(f"Audio: idle in VC | vol={int(getattr(player, 'volume', 100) or 0)}%")
        mode = getattr(getattr(player, "queue", None), "mode", None)
        loop_lbl = "track" if mode == wavelink.QueueMode.loop else ("queue" if mode == wavelink.QueueMode.loop_all else "off")
        fx = guild_effect.get(guild.id) or "off"
        parts.append(
            f"Settings: loop={loop_lbl}, autoplay={'on' if autoplay_enabled.get(guild.id) else 'off'}, "
            f"24/7={'on' if persistent_247.get(guild.id) else 'off'}, fairplay={'on' if fairplay_enabled.get(guild.id) else 'off'}, "
            f"auto_lyrics={'on' if auto_lyrics_enabled.get(guild.id) else 'off'}, fx={fx}, "
            f"speed={guild_speed.get(guild.id, 1.0):g}x, pitch={guild_pitch.get(guild.id, 0.0):+.1f}st"
        )
        items = list(getattr(player, "queue", ()) or ())
        if items:
            q_lines = [f"#{i}: {str(getattr(t, 'title', '?'))[:45]}" for i, t in enumerate(items[:12], 1)]
            more = f" (+{len(items) - 12} more)" if len(items) > 12 else ""
            parts.append("Queue: " + "; ".join(q_lines) + more)
        else:
            parts.append("Queue: empty")
    else:
        parts.append("Audio: not connected to VC")

    try:
        pls = list(get_user_playlists(author.id).keys())
        if pls:
            parts.append("Caller playlists: " + ", ".join(pls[:10]))
    except Exception:
        pass

    if channel is not None:
        ttt = TICTACTOE_GAMES.get((guild.id, channel.id))
        if ttt is not None and not ttt.finished:
            board_str = " ".join(f"{i + 1}:{c or '.'}" for i, c in enumerate(ttt.board))
            vs_txt = f"VS AI ({ttt.ai_difficulty})" if getattr(ttt, "vs_ai", False) else "PvP"
            parts.append(f"Active Tic-Tac-Toe ({vs_txt}, turn={ttt.turn}): [{board_str}]")

    return (
        "Live bot state (use exact queue numbers/titles when acting; act directly with tools when the user asks you to do something):\n"
        + "\n".join(parts)
    )[:1200]


def _require_dj(author) -> str | None:
    from .music.settings import has_dj_permission
    if not has_dj_permission(author):
        return _json_result(False, "Caller lacks DJ role or Manage Server permission.")
    return None


async def _exec_play_music(message, args: dict) -> str:
    from .music.cmd_play import _eta_for_new_track, _queue_position_of, _queued_track_embed, ensure_voice
    from .music.card import refresh_now_playing
    from .music.player import apply_fairplay_order, format_duration, safe_start_playback, search_track
    from .music.settings import fairplay_enabled, save_music_settings
    from .embeds import ACCENT_MUSIC

    query = str(args.get("query") or "").strip()
    play_next = bool(args.get("play_next", False))
    if not query:
        return _json_result(False, "No song query or URL provided.")
    ctx = _make_tool_ctx(message)
    errors = []

    async def _capture(text):
        errors.append(str(text))

    player = await ensure_voice(ctx, notify=_capture)
    if player is None:
        return _json_result(False, errors[0] if errors else "Couldn't join voice channel.")
    result = await search_track(query, preferred_node=getattr(player, "node", None))
    if result is None or (isinstance(result, wavelink.Playlist) and not result.tracks):
        return _json_result(False, f"Couldn't find any song for '{query[:80]}'.")

    first = None
    was_playing = False
    pos_added = None
    embed_to_send = None
    try:
        eta_before = _eta_for_new_track(player)
        async with player.queue_lock:
            was_playing = bool(player.playing or player.paused)
            if isinstance(result, wavelink.Playlist):
                if play_next:
                    for t in reversed(result.tracks):
                        t.extras = {"requester": message.author.display_name}
                        player.queue.put_at(0, t)
                    added = len(result.tracks)
                else:
                    for t in result.tracks:
                        t.extras = {"requester": message.author.display_name}
                    added = await player.queue.put_wait(result)
                    if fairplay_enabled[message.guild.id]:
                        apply_fairplay_order(player)
                if not was_playing:
                    first = player.queue.get()
                msg_out = f"Queued playlist '{result.name[:80]}' ({added} tracks)."
                embed_to_send = discord.Embed(
                    title=f"{EMOJI['openfolder']} {result.name[:100]}",
                    description=f"Queued **{added}** song(s) via AI.",
                    color=ACCENT_MUSIC,
                )
            else:
                result.extras = {"requester": message.author.display_name}
                if play_next:
                    player.queue.put_at(0, result)
                    pos_added = 1
                else:
                    await player.queue.put_wait(result)
                    if fairplay_enabled[message.guild.id]:
                        apply_fairplay_order(player)
                    pos_added = _queue_position_of(player, result)
                if was_playing:
                    embed_to_send = _queued_track_embed(
                        result,
                        heading=f"{EMOJI['queue']} " + ("Queued Up Next" if play_next else "Added to Queue"),
                        position=pos_added,
                        eta_ms=None if play_next else eta_before,
                        requester=message.author.display_name,
                    )
                    msg_out = f"Queued '{result.title[:80]}' at position #{pos_added}."
                else:
                    first = player.queue.get()
                    msg_out = f"Now playing '{result.title[:80]}' by {getattr(result, 'author', 'Unknown')}."
        if first is not None:
            player, _ = await safe_start_playback(
                player,
                first,
                guild=message.guild,
                channel=getattr(player, "channel", None) or getattr(getattr(message.author, "voice", None), "channel", None),
                home=message.channel,
            )
        save_music_settings()
    except Exception as e:
        if first is not None:
            try:
                async with player.queue_lock:
                    player.queue.put_at(0, first)
            except Exception:
                pass
        return _json_result(False, f"Playback error: {e}")

    if embed_to_send is not None:
        try:
            await message.channel.send(embed=embed_to_send)
        except Exception:
            pass
    if was_playing and getattr(player, "current", None):
        await refresh_now_playing(player)
    return _json_result(True, msg_out, started=not was_playing, position=pos_added)


async def _exec_control_playback(message, args: dict) -> str:
    from .music.card import cancel_now_playing_updates, disable_now_playing, refresh_now_playing, schedule_now_playing_updates
    from .music.cmd_lyrics import stop_live
    from .music.player import cancel_empty_vc_timer, cancel_idle_disconnect, play_previous, render_voice_status, schedule_idle_disconnect, update_voice_status
    from .music.settings import persistent_247, save_music_settings

    err = _require_dj(message.author)
    if err:
        return err
    action = str(args.get("action") or "").lower()
    player = getattr(message.guild, "voice_client", None)
    if player is None:
        return _json_result(False, "Not connected to a voice channel.")

    if action == "pause":
        if not player.current or player.paused:
            return _json_result(False, "Nothing is currently playing to pause.")
        await player.pause(True)
        cancel_now_playing_updates(message.guild.id)
        await refresh_now_playing(player)
        return _json_result(True, "Paused playback.")
    if action == "resume":
        if not player.paused:
            return _json_result(False, "Playback isn't paused.")
        await player.pause(False)
        if player.current:
            schedule_now_playing_updates(player)
            await refresh_now_playing(player)
        return _json_result(True, "Resumed playback.")
    if action == "skip":
        if not (player.playing or player.paused or player.current):
            return _json_result(False, "Nothing is playing to skip.")
        title = getattr(player.current, "title", "track")
        await player.skip()
        return _json_result(True, f"Skipped '{title}'.")
    if action == "previous":
        ok, msg = await play_previous(player)
        return _json_result(ok, msg)
    if action == "replay":
        if not player.current or getattr(player.current, "is_stream", False):
            return _json_result(False, "No seekable track playing.")
        await player.seek(0)
        await refresh_now_playing(player)
        return _json_result(True, "Restarted the current track from 0:00.")
    if action == "stop":
        async with player.queue_lock:
            saved_items, saved_mode = list(player.queue), player.queue.mode
            player.queue.reset()
        try:
            await player.stop()
        except Exception as e:
            async with player.queue_lock:
                player.queue.clear()
                for q in saved_items:
                    player.queue.put(q)
                player.queue.mode = saved_mode
            return _json_result(False, f"Couldn't stop playback: {e}")
        cancel_now_playing_updates(message.guild.id)
        stop_live(message.guild.id)
        cancel_empty_vc_timer(message.guild.id)
        player._last_idle_at = time.monotonic()
        await update_voice_status(player, render_voice_status(player, idle=True))
        await disable_now_playing(message.guild.id, ended_label="STOPPED", player=player)
        if not persistent_247[message.guild.id]:
            schedule_idle_disconnect(player)
        return _json_result(True, "Stopped playback and cleared the queue.")
    if action == "leave":
        async with player.queue_lock:
            saved_items, saved_mode = list(player.queue), player.queue.mode
            player.queue.reset()
        try:
            await update_voice_status(player, None)
            await player.disconnect()
        except Exception as e:
            async with player.queue_lock:
                player.queue.clear()
                for q in saved_items:
                    player.queue.put(q)
                player.queue.mode = saved_mode
            return _json_result(False, f"Couldn't disconnect: {e}")
        cancel_idle_disconnect(message.guild.id)
        cancel_empty_vc_timer(message.guild.id)
        persistent_247[message.guild.id] = False
        save_music_settings()
        cancel_now_playing_updates(message.guild.id)
        stop_live(message.guild.id)
        await disable_now_playing(message.guild.id, ended_label="DISCONNECTED", player=player)
        return _json_result(True, "Left the voice channel.")
    return _json_result(False, f"Unknown playback action '{action}'.")


async def _exec_get_queue(message, args: dict) -> str:
    from .music.player import format_duration
    from .music.views import QueueView

    player = getattr(message.guild, "voice_client", None)
    if player is None or (not getattr(player, "current", None) and player.queue.is_empty):
        return _json_result(False, "Queue is empty.")
    page = max(1, int(args.get("page") or 1))
    if args.get("send_panel"):
        try:
            view = QueueView(player, page=page)
            await message.channel.send(view=view)
        except Exception:
            pass
    items = list(player.queue)
    cur = getattr(player, "current", None)
    tracks = [
        {"pos": i, "title": str(getattr(t, "title", "?"))[:80], "author": str(getattr(t, "author", ""))[:50],
         "duration": "Live" if getattr(t, "is_stream", False) else format_duration(getattr(t, "length", 0) or 0)}
        for i, t in enumerate(items[:25], 1)
    ]
    return _json_result(
        True,
        f"{len(items)} upcoming track(s).",
        current=str(getattr(cur, "title", ""))[:80] if cur else None,
        total=len(items),
        tracks=tracks,
    )


async def _exec_queue_edit(name: str, message, args: dict) -> str:
    from .music.card import refresh_now_playing
    from .music.player import clear_upcoming_queue, jump_to_queue, move_in_queue, remove_from_queue

    err = _require_dj(message.author)
    if err:
        return err
    player = getattr(message.guild, "voice_client", None)
    if player is None:
        return _json_result(False, "Not connected to voice.")

    if name == "remove_from_queue":
        ok, msg, _ = await remove_from_queue(player, position=args.get("position"), query=args.get("query"))
    elif name == "move_in_queue":
        ok, msg, _ = await move_in_queue(player, args.get("from_position"), args.get("to_position"))
    elif name == "jump_to_queue":
        ok, msg, _ = await jump_to_queue(player, args.get("position"), guild=message.guild, channel=getattr(player, "channel", None), home=message.channel)
    elif name == "clear_queue":
        ok, msg, _ = await clear_upcoming_queue(player)
    elif name == "shuffle_queue":
        async with player.queue_lock:
            if len(player.queue) < 2:
                return _json_result(False, "Need at least 2 queued tracks to shuffle.")
            player.queue.shuffle()
        ok, msg = True, "Shuffled the upcoming queue."
    else:
        return _json_result(False, "Unknown queue action.")
    if ok and getattr(player, "current", None):
        await refresh_now_playing(player)
    return _json_result(ok, msg)


async def _exec_music_misc(name: str, message, args: dict) -> str:
    from .music.card import refresh_now_playing, send_now_playing
    from .music.cmd_lyrics import _send_lyrics
    from .music.cmd_play import AMBIENCE_PRESETS, _start_ambience
    from .music.cmd_queue import parse_seek_time
    from .music.cmd_session import _curate_tracks, _default_state, _normalize_languages
    from .music.node import switch_player_node
    from .music.player import (
        apply_fairplay_order,
        apply_filters,
        cancel_empty_vc_timer,
        cancel_idle_disconnect,
        format_duration,
        has_human_listeners,
        render_voice_status,
        safe_start_playback,
        schedule_empty_vc_autoplay_stop,
        schedule_idle_disconnect,
        update_voice_status,
    )
    from .music.settings import (
        VALID_EFFECTS,
        auto_lyrics_enabled,
        autoplay_enabled,
        controls_visible,
        fairplay_enabled,
        guild_effect,
        guild_pitch,
        guild_speed,
        persistent_247,
        save_music_settings,
        vc_status_enabled,
        vc_status_idle,
        vc_status_playing,
    )

    gid = message.guild.id
    player = getattr(message.guild, "voice_client", None)

    if name == "send_now_playing":
        from .songgame import guessing_active
        if guessing_active.get(gid):
            return _json_result(False, "Guess the Song is active — no peeking!")
        if player is None or not player.current:
            return _json_result(False, "Nothing is playing.")
        player.home = message.channel
        await send_now_playing(player, player.current)
        return _json_result(True, "Posted the Now Playing card.")

    if name == "get_lyrics":
        query = args.get("query")
        send_card = args.get("send_card", True)
        if not query and (player is None or not player.current):
            return _json_result(False, "Nothing is playing and no song query was given.")
        if send_card:
            await _send_lyrics(_make_tool_ctx(message), query=query)
            return _json_result(True, f"Sent lyrics card for {query or getattr(player.current, 'title', 'current song')}.")
        from .music.cmd_lyrics import fetch_lyrics, lookup_candidates
        if query:
            artist, sep, title = query.partition(" - ")
            cands = [(artist.strip(), title.strip())] if sep else [("", query.strip())]
        else:
            cands = lookup_candidates(player.current)
        found = await fetch_lyrics(cands, None)
        if not found:
            return _json_result(False, "Couldn't find lyrics for that song.")
        plain_txt = found.get("plain") or "\n".join(line for _, line in (found.get("synced") or []))
        return _json_result(True, "Fetched lyrics.", lyrics=plain_txt[:1500])

    if name == "play_ambience":
        preset = str(args.get("preset") or "").lower()
        if preset not in AMBIENCE_PRESETS:
            return _json_result(False, f"Unknown preset. Choose from: {', '.join(AMBIENCE_PRESETS)}.")
        await _start_ambience(_make_tool_ctx(message), preset)
        return _json_result(True, f"Started '{preset}' ambience.")

    if name == "start_music_session":
        from .music.cmd_play import ensure_voice
        replace = bool(args.get("replace_queue", False))
        if replace:
            err = _require_dj(message.author)
            if err:
                return err
        errors = []
        player = await ensure_voice(_make_tool_ctx(message), notify=lambda t: _noop_append(errors, t))
        if player is None:
            return _json_result(False, errors[0] if errors else "Couldn't join voice channel.")
        state = _default_state(message.author.id)
        if args.get("languages"):
            state["languages"] = _normalize_languages(args["languages"])
        if args.get("genre"):
            state["genre"] = str(args["genre"]).lower()
        if args.get("mood"):
            state["style"] = str(args["mood"]).lower()
        if args.get("artists"):
            state["artists"] = str(args["artists"])
        if args.get("size"):
            try:
                state["size"] = max(5, min(25, int(args["size"])))
            except (TypeError, ValueError):
                pass
        tracks = await _curate_tracks(state, preferred_node=getattr(player, "node", None))
        if not tracks:
            return _json_result(False, "Couldn't find tracks matching that session.")
        for t in tracks:
            t.extras = {"requester": f"{message.author.display_name} (session)"}
        first = None
        async with player.queue_lock:
            saved = (list(player.queue), player.queue.mode)
            if replace:
                player.queue.reset()
            for t in tracks:
                await player.queue.put_wait(t)
            if not replace and fairplay_enabled[gid]:
                apply_fairplay_order(player)
            if replace or (not player.playing and not player.paused):
                first = player.queue.get()
        if first is not None:
            try:
                player, _ = await safe_start_playback(player, first, guild=message.guild, channel=player.channel, home=message.channel)
            except Exception as e:
                async with player.queue_lock:
                    player.queue.clear()
                    for t in saved[0]:
                        player.queue.put(t)
                    player.queue.mode = saved[1]
                return _json_result(False, f"Couldn't start session: {e}")
        return _json_result(True, f"Curated and queued {len(tracks)} track(s) for your session.", first=getattr(tracks[0], "title", None))

    # All remaining music actions require DJ permission.
    err = _require_dj(message.author)
    if err:
        return err

    if name == "set_loop_mode":
        if player is None:
            return _json_result(False, "Not connected to voice.")
        mode = str(args.get("mode") or "off").lower()
        mapping = {"off": wavelink.QueueMode.normal, "track": wavelink.QueueMode.loop, "queue": wavelink.QueueMode.loop_all}
        if mode not in mapping:
            return _json_result(False, "Loop mode must be off, track, or queue.")
        player.queue.mode = mapping[mode]
        if player.current:
            await refresh_now_playing(player)
        return _json_result(True, f"Loop mode set to {mode}.")

    if name == "set_volume":
        if player is None:
            return _json_result(False, "Not connected to voice.")
        try:
            level = int(args.get("level"))
        except (TypeError, ValueError):
            return _json_result(False, "Volume must be an integer 0..100.")
        if not 0 <= level <= 100:
            return _json_result(False, "Volume must be between 0 and 100.")
        await player.set_volume(level)
        if player.current:
            await refresh_now_playing(player)
        return _json_result(True, f"Volume set to {level}%.")

    if name == "seek_track":
        if player is None or not player.current:
            return _json_result(False, "Nothing is playing.")
        if getattr(player.current, "is_stream", False):
            return _json_result(False, "Can't seek on a live stream.")
        secs = parse_seek_time(str(args.get("time_str") or ""))
        if secs is None:
            return _json_result(False, "Invalid time format (use e.g. '90' or '1:30').")
        dur_ms = int(getattr(player.current, "length", 0) or 0)
        if dur_ms and secs * 1000 >= dur_ms:
            return _json_result(False, f"Past end of track ({format_duration(dur_ms)}).")
        await player.seek(secs * 1000)
        await refresh_now_playing(player)
        return _json_result(True, f"Seeked to {format_duration(secs * 1000)}.")

    if name == "set_music_setting":
        setting = str(args.get("setting") or "")
        on = bool(args.get("enabled"))
        if setting == "autoplay":
            autoplay_enabled[gid] = on
            if player:
                player.autoplay = wavelink.AutoPlayMode.enabled if on else wavelink.AutoPlayMode.partial
                if on and not has_human_listeners(player):
                    schedule_empty_vc_autoplay_stop(player, reset=True)
                elif not on:
                    cancel_empty_vc_timer(gid)
        elif setting == "247":
            persistent_247[gid] = on
            if player:
                if on:
                    cancel_idle_disconnect(gid)
                elif not player.playing and not player.paused:
                    schedule_idle_disconnect(player)
        elif setting == "fairplay":
            fairplay_enabled[gid] = on
        elif setting == "auto_lyrics":
            auto_lyrics_enabled[gid] = on
        elif setting == "controls_visible":
            controls_visible[gid] = on
        elif setting == "vc_status_enabled":
            vc_status_enabled[gid] = on
            if player and not on:
                await update_voice_status(player, None)
        else:
            return _json_result(False, f"Unknown setting '{setting}'.")
        save_music_settings()
        if player and player.current:
            await refresh_now_playing(player)
        return _json_result(True, f"Turned {setting} {'ON' if on else 'OFF'}.")

    if name == "set_audio_fx":
        if player is None:
            return _json_result(False, "Not connected to voice.")
        prev = (guild_effect[gid], guild_speed[gid], guild_pitch[gid])
        if "effect" in args and args["effect"] is not None:
            fx = str(args["effect"]).lower()
            if fx in ("off", "flat", "none", "reset"):
                guild_effect[gid] = None
                if "speed" not in args:
                    guild_speed[gid] = 1.0
                if "pitch" not in args:
                    guild_pitch[gid] = 0.0
            elif fx in VALID_EFFECTS:
                guild_effect[gid] = fx
            else:
                return _json_result(False, f"Unknown effect '{fx}'.")
        if "speed" in args and args["speed"] is not None:
            try:
                spd = float(args["speed"])
                if not math.isfinite(spd) or not 0.5 <= spd <= 2.0:
                    return _json_result(False, "Speed must be between 0.5 and 2.0.")
                guild_speed[gid] = spd
            except (TypeError, ValueError):
                return _json_result(False, "Invalid speed.")
        if "pitch" in args and args["pitch"] is not None:
            try:
                pt = float(args["pitch"])
                if not math.isfinite(pt) or not -12.0 <= pt <= 12.0:
                    return _json_result(False, "Pitch must be between -12 and +12 semitones.")
                guild_pitch[gid] = pt
            except (TypeError, ValueError):
                return _json_result(False, "Invalid pitch.")
        try:
            await apply_filters(player)
        except Exception as e:
            guild_effect[gid], guild_speed[gid], guild_pitch[gid] = prev
            return _json_result(False, f"Failed to apply filters: {e}")
        save_music_settings()
        if player.current:
            await refresh_now_playing(player)
        return _json_result(True, f"Updated FX: effect={guild_effect[gid] or 'off'}, speed={guild_speed[gid]:g}x, pitch={guild_pitch[gid]:+.1f}st.")

    if name == "switch_audio_node":
        if player is None:
            return _json_result(False, "Not connected to voice.")
        ok, msg = await switch_player_node(player)
        return _json_result(ok, msg)

    if name == "set_vc_status":
        perms = getattr(message.author, "guild_permissions", None)
        if message.author.id != OWNER_ID and not (getattr(perms, "manage_guild", False) or getattr(perms, "manage_channels", False)):
            return _json_result(False, "Needs Manage Server or Manage Channels permission.")
        target = str(args.get("target") or "").lower()
        tpl = str(args.get("template") or "").strip()[:400]
        if target == "playing" and tpl:
            vc_status_playing[gid] = tpl
            vc_status_enabled[gid] = True
            save_music_settings()
            if player and player.current:
                await update_voice_status(player, render_voice_status(player, track=player.current))
            return _json_result(True, f"Updated playing VC status template to: {tpl}")
        if target == "idle" and tpl:
            vc_status_idle[gid] = tpl
            vc_status_enabled[gid] = True
            save_music_settings()
            if player and not player.current:
                await update_voice_status(player, render_voice_status(player, idle=True))
            return _json_result(True, f"Updated idle VC status template to: {tpl}")
        if target == "reset":
            vc_status_playing[gid] = None
            vc_status_idle[gid] = None
            vc_status_enabled[gid] = True
            save_music_settings()
            if player:
                await update_voice_status(player, render_voice_status(player, track=player.current) if player.current else render_voice_status(player, idle=True))
            return _json_result(True, "Reset VC status templates to defaults.")
        if target in ("on", "off"):
            vc_status_enabled[gid] = (target == "on")
            save_music_settings()
            if player:
                await update_voice_status(player, None if target == "off" else (render_voice_status(player, track=player.current) if player.current else render_voice_status(player, idle=True)))
            return _json_result(True, f"Turned VC status {target.upper()}.")
        return _json_result(False, "Provide target ('playing'/'idle' with template, or 'reset'/'on'/'off').")

    return _json_result(False, f"Unknown music tool '{name}'.")


async def _noop_append(lst, val):
    lst.append(str(val))


async def _exec_playlist(message, args: dict) -> str:
    from .music.playlists import (
        MAX_PLAYLISTS,
        MAX_TRACKS_PER_PLAYLIST,
        _clean_name,
        _mutable_user_playlists,
        _name_error,
        _queue_playlist_tracks,
        get_user_playlists,
        save_playlists,
    )
    from .music.player import search_track
    from .music.views import add_favorite_track

    action = str(args.get("action") or "").lower()
    raw_name = args.get("name")
    name = _clean_name(raw_name) if raw_name else None
    uid = message.author.id
    user_pls = get_user_playlists(uid)

    if action == "list":
        if not user_pls:
            return _json_result(True, "You don't have any saved playlists yet.", playlists=[])
        summary = [{"name": k, "count": len(v)} for k, v in user_pls.items()]
        return _json_result(True, f"You have {len(summary)} playlist(s).", playlists=summary)

    if action == "save_current":
        player = getattr(message.guild, "voice_client", None)
        if player is None or not player.current:
            return _json_result(False, "Nothing is currently playing.")
        status = add_favorite_track(uid, player.current)
        return _json_result(status in ("added", "exists"), f"Favourite status: {status} for '{getattr(player.current, 'title', '?')}'.")

    if not name:
        return _json_result(False, "Provide a playlist name.")
    if action == "view":
        tracks = user_pls.get(name)
        if tracks is None:
            return _json_result(False, f"Playlist '{name}' not found.")
        return _json_result(True, f"Playlist '{name}' has {len(tracks)} track(s).", tracks=[{"pos": i, "title": t.get("title")} for i, t in enumerate(tracks[:25], 1)])
    if action == "play":
        tracks = user_pls.get(name)
        if not tracks:
            return _json_result(False, f"Playlist '{name}' not found or empty.")
        await _queue_playlist_tracks(_make_tool_ctx(message), name, tracks)
        return _json_result(True, f"Queued playlist '{name}' ({len(tracks)} tracks).")
    if action == "create":
        err = _name_error(name)
        if err:
            return _json_result(False, err)
        mutable = _mutable_user_playlists(uid)
        if name in mutable:
            return _json_result(False, f"Playlist '{name}' already exists.")
        if len(mutable) >= MAX_PLAYLISTS:
            return _json_result(False, f"Playlist limit reached ({MAX_PLAYLISTS}).")
        mutable[name] = []
        save_playlists()
        return _json_result(True, f"Created playlist '{name}'.")
    if action == "delete":
        mutable = _mutable_user_playlists(uid)
        if name not in mutable:
            return _json_result(False, f"Playlist '{name}' not found.")
        mutable.pop(name, None)
        save_playlists()
        return _json_result(True, f"Deleted playlist '{name}'.")
    if action == "add":
        mutable = _mutable_user_playlists(uid)
        if name not in mutable:
            return _json_result(False, f"Playlist '{name}' not found.")
        if len(mutable[name]) >= MAX_TRACKS_PER_PLAYLIST:
            return _json_result(False, f"Playlist '{name}' is full ({MAX_TRACKS_PER_PLAYLIST}).")
        query = str(args.get("query") or "").strip()
        if not query:
            return _json_result(False, "Provide a song query/URL to add.")
        track = await search_track(query)
        if track is None or isinstance(track, wavelink.Playlist) or not getattr(track, "uri", None):
            return _json_result(False, f"Couldn't find '{query}' to add.")
        mutable[name].append({"title": str(track.title)[:200], "uri": track.uri, "length": max(0, int(getattr(track, "length", 0) or 0))})
        save_playlists()
        return _json_result(True, f"Added '{track.title[:80]}' to '{name}'.")
    if action == "remove":
        mutable = _mutable_user_playlists(uid)
        tracks = mutable.get(name)
        if not tracks:
            return _json_result(False, f"Playlist '{name}' not found or empty.")
        try:
            pos = int(args.get("position"))
        except (TypeError, ValueError):
            return _json_result(False, "Provide a 1-based position.")
        if not 1 <= pos <= len(tracks):
            return _json_result(False, f"Position must be 1..{len(tracks)}.")
        removed = tracks.pop(pos - 1)
        save_playlists()
        return _json_result(True, f"Removed '{removed.get('title', '?')}' from '{name}'.")
    return _json_result(False, f"Unknown playlist action '{action}'.")


async def _exec_mod_action(message, args: dict) -> str:
    from .modcases import (
        MAX_TIMEOUT_SECONDS,
        active_warning_count,
        add_case,
        build_case_result_embed,
        build_member_cases_embed,
        get_case,
        hierarchy_error,
        member_cases,
        post_mod_log,
        resolve_member,
        save_mod_cases,
    )
    from .moderation import _audit_reason, _bot_permissions

    action = str(args.get("action") or "").lower()
    guild = message.guild
    channel = message.channel
    author = message.author
    ctx = _make_tool_ctx(message)
    g_perms = getattr(author, "guild_permissions", None)
    ch_perms = channel.permissions_for(author) if hasattr(channel, "permissions_for") else g_perms
    b_perms = _bot_permissions(ctx)
    reason = str(args.get("reason") or "Requested via AI assistant").strip()[:450]
    audit = _audit_reason(author, reason)
    is_owner = author.id == OWNER_ID

    def _has_g(flag): return is_owner or bool(getattr(g_perms, flag, False))
    def _has_ch(flag): return is_owner or bool(getattr(ch_perms, flag, False))

    if action == "purge":
        if not _has_ch("manage_messages"):
            return _json_result(False, "You need Manage Messages in this channel.")
        if not getattr(b_perms, "manage_messages", False):
            return _json_result(False, "I'm missing Manage Messages permission.")
        try:
            amount = max(1, min(100, int(args.get("amount") or 0)))
        except (TypeError, ValueError):
            return _json_result(False, "Provide amount (1-100).")
        deleted = await channel.purge(limit=amount + 1)
        return _json_result(True, f"Purged {len(deleted)} message(s).")

    if action in ("lock", "unlock"):
        if not _has_ch("manage_channels"):
            return _json_result(False, "You need Manage Channels.")
        if isinstance(channel, discord.Thread):
            return _json_result(False, "Can't lock/unlock threads with channel overwrites.")
        target_role = guild.default_role
        overwrite = channel.overwrites_for(target_role)
        overwrite.send_messages = False if action == "lock" else None
        await channel.set_permissions(target_role, overwrite=overwrite, reason=audit)
        return _json_result(True, f"{'Locked' if action == 'lock' else 'Unlocked'} #{channel.name}.")

    if action == "slowmode":
        if not _has_ch("manage_channels"):
            return _json_result(False, "You need Manage Channels.")
        raw = str(args.get("duration") or "0").strip().lower()
        if raw in ("0", "0s", "off"):
            secs = 0
        elif raw.isdigit():
            secs = int(raw)
        else:
            m = TIME_PATTERN.match(raw)
            if not m:
                return _json_result(False, "Invalid slowmode duration (e.g. '10s', '2m', '0').")
            secs = int(m.group(1)) * TIME_UNITS[m.group(2)]
        if not 0 <= secs <= 21600:
            return _json_result(False, "Slowmode must be between 0 and 21600 seconds.")
        await channel.edit(slowmode_delay=secs, reason=audit)
        return _json_result(True, f"Set slowmode in #{channel.name} to {secs}s.")

    if action == "unban":
        if not _has_g("ban_members"):
            return _json_result(False, "You need Ban Members permission.")
        raw = str(args.get("target_user") or "").strip()
        m = re.match(r"^<@!?(\d+)>$", raw)
        uid = int(m.group(1)) if m else (int(raw) if raw.isdigit() else None)
        if uid is None:
            return _json_result(False, "Provide the user ID to unban.")
        await guild.unban(discord.Object(id=uid), reason=audit)
        case = add_case(guild.id, "unban", author.id, uid, reason)
        await post_mod_log(ctx, case, "Unban")
        return _json_result(True, f"Unbanned user ID {uid} (case #{case['id']}).")

    # Actions requiring a guild member target:
    target_str = str(args.get("target_user") or "").strip()
    if not target_str:
        return _json_result(False, "Specify target_user.")
    member = await _fetch_or_resolve_member(guild, target_str)
    if member is None:
        return _json_result(False, f"Couldn't find member '{target_str}'.")

    if action == "cases":
        if not (_has_g("manage_messages") or _has_g("moderate_members")):
            return _json_result(False, "You need Manage Messages or Timeout Members to view mod cases.")
        from .modcases import CasesPager
        pager = CasesPager(guild, member, 0)
        pager.message = await channel.send(embed=pager.embed(), view=pager)
        return _json_result(True, f"Posted mod cases for {member.display_name}.")

    if action == "unwarn":
        if not _has_g("manage_messages"):
            return _json_result(False, "You need Manage Messages to remove warnings.")
        h_err = hierarchy_error(ctx, member, "edit warnings for")
        if h_err:
            return _json_result(False, h_err)
        try:
            cid = int(args.get("case_id"))
        except (TypeError, ValueError):
            return _json_result(False, "Provide case_id to remove.")
        case = get_case(guild.id, cid)
        if not case or case.get("type") != "warn" or case.get("target_id") != member.id or case.get("removed"):
            return _json_result(False, f"Active warn case #{cid} not found for {member.display_name}.")
        case["removed"] = True
        case["removed_by"] = author.id
        save_mod_cases()
        return _json_result(True, f"Removed warning case #{cid} from {member.display_name}.")

    if action == "clearwarns":
        if not _has_g("manage_messages"):
            return _json_result(False, "You need Manage Messages to clear warnings.")
        h_err = hierarchy_error(ctx, member, "clear warnings for")
        if h_err:
            return _json_result(False, h_err)
        warns = [c for c in member_cases(guild.id, member.id, warnings_only=True) if not c.get("removed")]
        if not warns:
            return _json_result(False, f"{member.display_name} has no active warnings.")
        for c in warns:
            c["removed"] = True
            c["removed_by"] = author.id
        save_mod_cases()
        return _json_result(True, f"Cleared {len(warns)} active warning(s) from {member.display_name}.")

    if action == "warn":
        if not _has_g("manage_messages"):
            return _json_result(False, "You need Manage Messages to warn members.")
        h_err = hierarchy_error(ctx, member, "warn")
        if h_err:
            return _json_result(False, h_err)
        case = add_case(guild.id, "warn", author.id, member.id, reason)
        await post_mod_log(ctx, case, "Warn")
        await channel.send(embed=build_case_result_embed(case, "Warn", author, member, ACCENT_WARN))
        return _json_result(True, f"Warned {member.display_name} (case #{case['id']}, total active warns: {active_warning_count(guild.id, member.id)}).")

    if action == "timeout":
        if not _has_g("moderate_members"):
            return _json_result(False, "You need Timeout Members permission.")
        h_err = hierarchy_error(ctx, member, "timeout")
        if h_err:
            return _json_result(False, h_err)
        raw_dur = str(args.get("duration") or "10m").strip().lower()
        m = TIME_PATTERN.match(raw_dur)
        if not m:
            return _json_result(False, "Invalid duration (use e.g. '10m', '1h', '1d').")
        secs = int(m.group(1)) * TIME_UNITS[m.group(2)]
        if secs > MAX_TIMEOUT_SECONDS:
            return _json_result(False, "Max timeout duration is 28 days.")
        await member.timeout(timedelta(seconds=secs), reason=audit)
        case = add_case(guild.id, "timeout", author.id, member.id, reason, duration=raw_dur)
        await post_mod_log(ctx, case, "Timeout")
        await channel.send(embed=build_case_result_embed(case, "Timeout", author, member, ACCENT_WARN))
        return _json_result(True, f"Timed out {member.display_name} for {raw_dur} (case #{case['id']}).")

    if action == "unmute":
        if not _has_g("moderate_members"):
            return _json_result(False, "You need Timeout Members permission.")
        h_err = hierarchy_error(ctx, member, "unmute")
        if h_err:
            return _json_result(False, h_err)
        await member.timeout(None, reason=audit)
        case = add_case(guild.id, "unmute", author.id, member.id, reason)
        await post_mod_log(ctx, case, "Unmute")
        return _json_result(True, f"Removed timeout from {member.display_name} (case #{case['id']}).")

    if action == "kick":
        if not _has_g("kick_members"):
            return _json_result(False, "You need Kick Members permission.")
        h_err = hierarchy_error(ctx, member, "kick")
        if h_err:
            return _json_result(False, h_err)
        await member.kick(reason=audit)
        case = add_case(guild.id, "kick", author.id, member.id, reason)
        await post_mod_log(ctx, case, "Kick")
        await channel.send(embed=build_case_result_embed(case, "Kick", author, member, ACCENT_DANGER))
        return _json_result(True, f"Kicked {member.display_name} (case #{case['id']}).")

    if action == "ban":
        if not _has_g("ban_members"):
            return _json_result(False, "You need Ban Members permission.")
        h_err = hierarchy_error(ctx, member, "ban")
        if h_err:
            return _json_result(False, h_err)
        await guild.ban(member, reason=audit, delete_message_seconds=0)
        case = add_case(guild.id, "ban", author.id, member.id, reason)
        await post_mod_log(ctx, case, "Ban")
        await channel.send(embed=build_case_result_embed(case, "Ban", author, member, ACCENT_DANGER))
        return _json_result(True, f"Banned {member.display_name} (case #{case['id']}).")

    return _json_result(False, f"Unknown moderation action '{action}'.")


async def _exec_owner_action(message, args: dict) -> str:
    if message.author.id != OWNER_ID:
        return _json_result(False, "Owner-only action denied.")
    from .aigate import _data as ai_data, _save as ai_save
    import secrets

    action = str(args.get("action") or "").lower()
    target = str(args.get("target") or "").strip()
    if action == "stats":
        return _json_result(True, "Bot stats.", guilds=len(bot.guilds), stats=dict(bot_stats))
    if action in ("block", "unblock"):
        m = re.match(r"^<@!?(\d+)>$", target)
        uid = int(m.group(1)) if m else (int(target) if target.isdigit() else None)
        if uid is None:
            return _json_result(False, "Provide a valid user ID/mention.")
        if action == "block":
            if uid == OWNER_ID:
                return _json_result(False, "Can't block the owner.")
            blocked_users.add(uid)
            save_blocklist()
            return _json_result(True, f"Blocked user {uid}.")
        blocked_users.discard(uid)
        save_blocklist()
        return _json_result(True, f"Unblocked user {uid}.")
    if action in ("lockai", "unlockai"):
        gid = int(target) if target.isdigit() else message.guild.id
        unlocked = ai_data.setdefault("unlocked_guilds", [])
        if action == "lockai":
            ai_data["unlocked_guilds"] = [g for g in unlocked if g != gid]
            ai_save()
            return _json_result(True, f"Locked AI in guild {gid}.")
        if gid not in unlocked:
            unlocked.append(gid)
            ai_save()
        return _json_result(True, f"Unlocked AI in guild {gid}.")
    if action == "aicode":
        uses = max(1, min(100, int(args.get("value") or 1)))
        code = secrets.token_urlsafe(6).upper()
        ai_data.setdefault("codes", {})[code] = uses
        if not ai_save():
            ai_data["codes"].pop(code, None)
            return _json_result(False, "Failed to save unlock code.")
        try:
            await message.author.send(f"Generated AI unlock code (`{uses}` uses): `{code}`")
            return _json_result(True, "Generated unlock code and DMed it to you (never posted publicly).")
        except Exception:
            return _json_result(False, "Generated code, but couldn't DM you. Run ,aicode in a private channel.")
    return _json_result(False, f"Unknown owner action '{action}'.")


async def execute_tool_call(name: str, raw_args: str, message) -> str:
    """Safely parse and execute one AI tool call under the calling user's real Discord permissions."""
    try:
        args = json.loads(raw_args) if raw_args else {}
        if not isinstance(args, dict):
            args = {}
    except Exception:
        return _json_result(False, "Invalid JSON arguments for tool call.")

    try:
        if name == "play_music":
            return await _exec_play_music(message, args)
        if name == "control_playback":
            return await _exec_control_playback(message, args)
        if name == "get_queue":
            return await _exec_get_queue(message, args)
        if name in ("remove_from_queue", "move_in_queue", "jump_to_queue", "clear_queue", "shuffle_queue"):
            return await _exec_queue_edit(name, message, args)
        if name in ("set_loop_mode", "set_volume", "seek_track", "set_music_setting", "set_audio_fx", "switch_audio_node", "play_ambience", "start_music_session", "get_lyrics", "send_now_playing", "set_vc_status"):
            return await _exec_music_misc(name, message, args)
        if name == "manage_playlist":
            return await _exec_playlist(message, args)
        if name == "play_tictactoe_ai":
            from .games import start_ai_tictactoe
            pos = _parse_ttt_position(args.get("start_position")) if args.get("start_position") is not None else None
            ok, msg, _ = await start_ai_tictactoe(
                message.guild,
                message.channel,
                message.author,
                difficulty=str(args.get("difficulty") or "unbeatable"),
                ai_goes_first=bool(args.get("ai_goes_first", False)),
                start_position=pos,
            )
            return _json_result(ok, msg)
        if name == "make_tictactoe_move":
            from .games import TICTACTOE_GAMES
            view = TICTACTOE_GAMES.get((message.guild.id, message.channel.id))
            if view is None:
                return _json_result(False, "No active Tic-Tac-Toe game in this channel. Start one with play_tictactoe_ai!")
            pos = _parse_ttt_position(args.get("position"))
            if pos is None:
                return _json_result(False, "Invalid board square. Use 1-9 or names like 'top left', 'center', 'bottom right'.")
            ok, msg, info = await view.play_move_from_chat(message.author.id, pos, message.guild)
            return _json_result(ok, msg, **(info or {}))
        if name == "play_fun":
            from .games import EIGHT_BALL_RESPONSES, ROASTS, _ship_tier
            import hashlib
            game = str(args.get("game") or "").lower()
            if game == "8ball":
                ans, tone = random.choice(EIGHT_BALL_RESPONSES)
                q = str(args.get("question") or "").strip()[:300]
                color = ACCENT_SUCCESS if tone == "pos" else (ACCENT_GOLD if tone == "mid" else ACCENT_DANGER)
                emb = discord.Embed(title=f"{EMOJI['eightball']} Magic 8-Ball", description=(f"> *{q}*\n\n" if q else "") + f"**{ans}**", color=color)
                await message.channel.send(embed=emb)
                return _json_result(True, f"8-ball answered: {ans}")
            if game == "roast":
                mem = await _fetch_or_resolve_member(message.guild, args.get("target_user")) if args.get("target_user") else message.author
                mem = mem or message.author
                line = random.choice(ROASTS)
                emb = discord.Embed(title=f"{EMOJI['fire_anim']} Certified Roast", description=f"{mem.mention}, {line} {EMOJI['skull']}", color=discord.Color.from_rgb(255, 90, 31))
                await message.channel.send(embed=emb)
                return _json_result(True, f"Roasted {mem.display_name}: {line}")
            if game == "ship":
                m1 = await _fetch_or_resolve_member(message.guild, args.get("target_user")) if args.get("target_user") else message.author
                m2 = await _fetch_or_resolve_member(message.guild, args.get("second_user")) if args.get("second_user") else message.author
                m1, m2 = m1 or message.author, m2 or message.author
                low, high = sorted((m1.id, m2.id))
                pct = int.from_bytes(hashlib.sha256(f"{low}:{high}".encode()).digest()[:8], "big") % 101
                tier, color, verdict = _ship_tier(pct)
                bar = meter_bar(pct, 100, width=10, filled=EMOJI["ship_heart"], empty=EMOJI["ttt_empty"])
                emb = discord.Embed(title=f"{EMOJI['ship_heart']} {m1.display_name} × {m2.display_name}", description=f"{bar} **{pct}%**\n\n**{tier}** — *{verdict}*", color=color)
                await message.channel.send(embed=emb)
                return _json_result(True, f"Shipped {m1.display_name} x {m2.display_name}: {pct}% ({verdict}).")
            if game == "guessthesong":
                from .songgame import guessthesong
                await guessthesong(_make_tool_ctx(message))
                return _json_result(True, "Triggered Guess the Song.")
            return _json_result(False, f"Unknown fun game '{game}'.")
        if name == "remember_user_info":
            kind = str(args.get("kind") or "fact").lower()
            val = str(args.get("value") or "").strip()[:200]
            if not val:
                return _json_result(False, "Empty value.")
            if kind == "nickname":
                await asyncio.to_thread(set_nickname, message.author.id, message.author.name, val[:50])
                return _json_result(True, f"Saved nickname '{val[:50]}'.")
            await asyncio.to_thread(remember_fact, message.author.id, message.author.name, val)
            return _json_result(True, f"Remembered fact: '{val}'.")
        if name == "forget_user_memory":
            scope = str(args.get("scope") or "all").lower()
            if scope in ("profile", "all"):
                await asyncio.to_thread(forget_profile, message.author.id)
            if scope in ("chat", "all"):
                await asyncio.to_thread(clear_memory, message.author.id)
            return _json_result(True, f"Cleared user memory scope '{scope}'.")
        if name == "set_reminder":
            from .utility import _spawn_reminder
            raw_dur = str(args.get("duration") or "").strip().lower()
            text = str(args.get("text") or "").strip()[:400]
            m = TIME_PATTERN.match(raw_dur)
            if not m or not text:
                return _json_result(False, "Provide valid duration (e.g. '10m', '2h') and reminder text.")
            secs = int(m.group(1)) * TIME_UNITS[m.group(2)]
            if secs <= 0 or secs > 7 * 86400:
                return _json_result(False, "Reminder must be between 1s and 7d.")
            ch, auth = message.channel, message.author

            async def _remind():
                await asyncio.sleep(secs)
                try:
                    await ch.send(
                        f"{EMOJI['bell']} {auth.mention} Reminder: {text}",
                        allowed_mentions=discord.AllowedMentions(users=[auth], everyone=False, roles=False, replied_user=False),
                    )
                except Exception:
                    pass

            _spawn_reminder(_remind())
            return _json_result(True, f"Reminder set for {raw_dur}: '{text}'.")
        if name == "web_search_info":
            q = str(args.get("query") or "").strip()
            res = await asyncio.to_thread(web_search, q)
            return _json_result(bool(res), "Web search results." if res else "No web results (or search unconfigured).", results=(res or "")[:1800])
        if name == "fetch_webpage":
            url = str(args.get("url") or "").strip()
            res = await asyncio.to_thread(fetch_url, url)
            return _json_result(bool(res.get("ok")), res.get("error") or "Fetched page.", text=str(res.get("text") or "")[:1800])
        if name == "set_ai_mode":
            mode = str(args.get("mode") or "").lower()
            if mode != "normal" and mode not in MODE_PROMPTS:
                return _json_result(False, "Mode must be normal, cook, or chill.")
            if MODE_ADMIN_ONLY and message.author.id != OWNER_ID and not getattr(getattr(message.author, "guild_permissions", None), "manage_guild", False):
                return _json_result(False, "Only Manage Server members can switch AI mode.")
            key = mode_key(message.guild, message.author)
            if mode == "normal":
                ai_modes.pop(key, None)
            else:
                ai_modes[key] = mode
            save_ai_modes()
            return _json_result(True, f"AI mode switched to '{mode}'.")
        if name == "set_server_prefix":
            if message.author.id != OWNER_ID and not getattr(getattr(message.author, "guild_permissions", None), "manage_guild", False):
                return _json_result(False, "Needs Manage Server permission.")
            pfx = str(args.get("prefix") or "").strip()[:5]
            if not pfx:
                return _json_result(False, "Prefix cannot be empty.")
            prefixes[message.guild.id] = pfx
            save_prefixes()
            return _json_result(True, f"Server prefix updated to '{pfx}'.")
        if name == "get_bot_info":
            topic = str(args.get("topic") or "ping").lower()
            if topic == "ping":
                lat = bot.latency
                ms = round(lat * 1000) if math.isfinite(lat) else -1
                return _json_result(True, f"Gateway latency: {ms}ms." if ms >= 0 else "Latency unavailable.")
            if topic == "nodes":
                from .music.node import _connected_nodes, node_health_snapshot
                snaps = [node_health_snapshot(n) for n in _connected_nodes()]
                return _json_result(True, f"{len(snaps)} Lavalink node(s) online.", nodes=snaps)
            if topic == "aistatus":
                from .aigate import ai_allowed
                return _json_result(True, f"AI enabled here: {ai_allowed(message)}.")
            return _json_result(True, f"Use {get_guild_prefix(message)}help for the full interactive command menu.")
        if name == "mod_action":
            return await _exec_mod_action(message, args)
        if name == "owner_action":
            return await _exec_owner_action(message, args)
        return _json_result(False, f"Unknown tool '{name}'.")
    except Exception as e:
        print(f"[AI Tools] {name} failed: {e!r}")
        return _json_result(False, f"Action failed: {e}")
