import asyncio
import re
import time
import discord
import wavelink

from ..config import EMOJI
from .settings import (
    DEFAULT_VC_STATUS_IDLE,
    DEFAULT_VC_STATUS_PLAYING,
    EMPTY_VC_AUTOPLAY_TIMEOUT,
    MUSIC_IDLE_TIMEOUT,
    autoplay_enabled,
    empty_vc_tasks,
    guild_effect,
    guild_pitch,
    guild_speed,
    idle_disconnect_tasks,
    persistent_247,
    save_music_settings,
    vc_status_enabled,
    vc_status_idle,
    vc_status_playing,
)


class LuffyPlayer(wavelink.Player):
    """Adds a 'home' text channel (for now-playing messages) on top of wavelink's Player."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.home: discord.abc.Messageable | None = None
        self._now_playing_message = None
        self.queue_lock = asyncio.Lock()
        self._filters_active = False
        self._needs_fresh_voice = False
        self._last_voice_issue: str | None = None
        self._last_idle_at: float | None = None
        self._auto_recovered_track_key = None

    async def on_voice_state_update(self, data, /):
        # Wavelink 3.5.x only calls _dispatch_voice_update() from on_voice_server_update().
        # When Discord sends VOICE_SERVER_UPDATE before VOICE_STATE_UPDATE (common on join,
        # channel move, or reconnect), Lavalink either never receives voice credentials or keeps
        # a stale sessionId — causing "shows playing" with completely silent audio.
        prev_sid = None
        prev_cid = None
        vs = getattr(self, "_voice_state", None)
        if isinstance(vs, dict):
            voice = vs.get("voice")
            if isinstance(voice, dict):
                prev_sid = voice.get("session_id")
            prev_cid = vs.get("channel_id")

        await super().on_voice_state_update(data)

        channel_id = data.get("channel_id") if isinstance(data, dict) else None
        if not channel_id:
            return
        new_sid = data.get("session_id")
        new_cid = str(channel_id)
        if (new_sid != prev_sid or new_cid != prev_cid) and _has_complete_voice_credentials(self):
            dispatch = getattr(self, "_dispatch_voice_update", None)
            if callable(dispatch):
                await dispatch()

def format_duration(ms):
    if not ms:
        return "Live/Unknown"
    seconds = int(ms / 1000)
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

def track_requester(track):
    """Who queued this track. wavelink 3 stores `track.extras` as an ExtrasNamespace (not a dict) even
    when you assign a dict, so read it both ways; tracks nobody queued (autoplay picks) say 'Autoplay'."""
    extras = getattr(track, "extras", None)
    if extras is None:
        return "Autoplay"
    if isinstance(extras, dict):
        return extras.get("requester") or "Autoplay"
    value = getattr(extras, "requester", None)
    if value is None:
        try:
            value = dict(extras).get("requester")
        except Exception:
            value = None
    return value or "Autoplay"

def has_previous_track(player):
    """True when wavelink's queue history has a track before the one currently playing."""
    try:
        history = getattr(getattr(player, "queue", None), "history", None)
        if history is None or len(history) == 0:
            return False
        items = list(history)
        current = getattr(player, "current", None)
        if current is not None and items and (items[-1] is current or items[-1] == current):
            items.pop()
        return bool(items)
    except Exception:
        return False


async def play_previous(player):
    """Groove-style Previous: pulls the last track before the current one out of history and plays it.
    Returns (ok, message)."""
    queue = getattr(player, "queue", None)
    history = getattr(queue, "history", None)
    if queue is None or history is None or len(history) == 0:
        return False, "No previous track found in history."
    original = list(history)
    original_mode = getattr(queue, "mode", None)
    current = getattr(player, "current", None)
    items = list(original)
    if current is not None and items and (items[-1] is current or items[-1] == current):
        items.pop()
    if not items:
        return False, "No previous track found in history."
    previous = items.pop()

    def _apply():
        history.clear()
        for t in items:
            history.put(t)
        queue.put_at(0, previous)
        if getattr(queue, "mode", None) == wavelink.QueueMode.loop:
            queue.mode = wavelink.QueueMode.normal

    def _rollback():
        try:
            history.clear()
            for t in original:
                history.put(t)
            if len(queue) and list(queue)[0] is previous:
                queue.delete(0)
            if original_mode is not None:
                queue.mode = original_mode
        except Exception:
            pass

    async def _under_lock(fn):
        lock = getattr(player, "queue_lock", None)
        if lock is None:
            return fn()
        async with lock:
            return fn()

    has_current = current is not None and (
        getattr(player, "playing", False) or getattr(player, "paused", False)
    )

    def _apply_and_pop():
        _apply()
        return None if has_current else queue.get()

    first = await _under_lock(_apply_and_pop)
    try:
        if has_current:
            await player.skip()
        else:
            await player.play(first)
    except Exception as e:
        await _under_lock(_rollback)
        return False, f"Couldn't play the previous track: {e}"
    title = str(getattr(previous, "title", None) or "Unknown track")[:100]
    return True, f"Playing previous track: **{title}**"


_bg_tasks: set[asyncio.Task] = set()
_MAX_SAVED_HISTORY = 50


def spawn_bg_task(coro) -> asyncio.Task | None:
    """Create an asyncio task and retain a strong reference until completion so Python's GC
    cannot cancel background watchdogs/probes mid-flight over long uptimes."""
    try:
        task = asyncio.create_task(coro)
    except RuntimeError:
        try:
            coro.close()
        except Exception:
            pass
        return None
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
    return task


def _find_queue_index(items: list, query: str) -> int | None:
    q = str(query or "").strip().lower()
    if not q:
        return None
    for i, t in enumerate(items):
        title = str(getattr(t, "title", "") or "").lower()
        if title == q:
            return i
    for i, t in enumerate(items):
        title = str(getattr(t, "title", "") or "").lower()
        author = str(getattr(t, "author", "") or "").lower()
        if q in title or q in f"{title} {author}":
            return i
    words = [w for w in q.split() if len(w) >= 2]
    if words:
        for i, t in enumerate(items):
            hay = f"{getattr(t, 'title', '')} {getattr(t, 'author', '')}".lower()
            if all(w in hay for w in words):
                return i
    return None


async def remove_from_queue(player, *, position: int | None = None, query: str | None = None):
    """Remove an upcoming track by 1-based position or title/artist match.
    Returns (ok, message, removed_track)."""
    if player is None:
        return False, "Not connected to voice.", None
    async with player.queue_lock:
        items = list(player.queue)
        if not items:
            return False, "The queue is empty.", None
        idx = None
        if position is not None:
            try:
                pos = int(position)
            except (TypeError, ValueError):
                return False, "Invalid queue position.", None
            if not 1 <= pos <= len(items):
                return False, f"Pick a position between 1 and {len(items)}.", None
            idx = pos - 1
        elif query:
            idx = _find_queue_index(items, query)
            if idx is None:
                return False, f"Couldn't find `{query[:60]}` in the queue.", None
        else:
            return False, "Specify a queue position or song title to remove.", None
        removed = items.pop(idx)
        player.queue.clear()
        for t in items:
            player.queue.put(t)
    title = str(getattr(removed, "title", None) or "Unknown track")[:100]
    return True, f"Removed **#{idx + 1}: {title}** from the queue.", removed


async def move_in_queue(player, from_position: int, to_position: int):
    """Move a queued track from one 1-based position to another. Returns (ok, message, moved_track)."""
    if player is None:
        return False, "Not connected to voice.", None
    async with player.queue_lock:
        items = list(player.queue)
        if len(items) < 2:
            return False, "Need at least 2 tracks in the queue to move.", None
        try:
            src = int(from_position)
            dst = int(to_position)
        except (TypeError, ValueError):
            return False, "Invalid queue position.", None
        if not (1 <= src <= len(items) and 1 <= dst <= len(items)):
            return False, f"Positions must be between 1 and {len(items)}.", None
        if src == dst:
            return True, f"Track is already at position #{src}.", items[src - 1]
        moved = items.pop(src - 1)
        items.insert(dst - 1, moved)
        player.queue.clear()
        for t in items:
            player.queue.put(t)
    title = str(getattr(moved, "title", None) or "Unknown track")[:100]
    return True, f"Moved **{title}** from `#{src}` to `#{dst}`.", moved


async def clear_upcoming_queue(player):
    """Clear upcoming tracks without stopping the current song. Returns (ok, message, count)."""
    if player is None:
        return False, "Not connected to voice.", 0
    async with player.queue_lock:
        count = len(player.queue)
        if count == 0:
            return False, "The queue is already empty.", 0
        player.queue.clear()
    return True, f"Cleared **{count}** upcoming track(s) from the queue.", count


async def jump_to_queue(player, position: int, *, guild=None, channel=None, home=None):
    """Jump straight to 1-based queue position (removing earlier queued items). Returns (ok, message, track)."""
    if player is None:
        return False, "Not connected to voice.", None
    guild = guild or getattr(player, "guild", None)
    channel = channel or getattr(player, "channel", None)
    saved_items, saved_mode = [], None
    target = None
    async with player.queue_lock:
        items = list(player.queue)
        if not items:
            return False, "The queue is empty.", None
        try:
            pos = int(position)
        except (TypeError, ValueError):
            return False, "Invalid queue position.", None
        if not 1 <= pos <= len(items):
            return False, f"Pick a position between 1 and {len(items)}.", None
        saved_items = list(items)
        saved_mode = getattr(player.queue, "mode", None)
        target = items[pos - 1]
        remaining = items[pos:]
        player.queue.clear()
        for t in remaining:
            player.queue.put(t)
        if saved_mode == wavelink.QueueMode.loop:
            player.queue.mode = wavelink.QueueMode.normal
    try:
        player, _ = await safe_start_playback(
            player,
            target,
            guild=guild,
            channel=channel,
            home=home or getattr(player, "home", None),
        )
    except Exception as e:
        live = getattr(guild, "voice_client", None) or player
        try:
            async with live.queue_lock:
                live.queue.clear()
                for t in saved_items:
                    live.queue.put(t)
                if saved_mode is not None:
                    live.queue.mode = saved_mode
        except Exception:
            pass
        return False, f"Couldn't jump to that track: {e}", None
    title = str(getattr(target, "title", None) or "Unknown track")[:100]
    return True, f"Jumped to **#{pos}: {title}**.", target


def cancel_idle_disconnect(guild_id):
    task = idle_disconnect_tasks.pop(guild_id, None)
    if task:
        task.cancel()

VOICE_STATUS_IDLE = DEFAULT_VC_STATUS_IDLE

VC_STATUS_VARIABLES = (
    ("{title}", "Current track title"),
    ("{author} / {artist}", "Track artist or channel"),
    ("{duration}", "Track length (or Live)"),
    ("{requester}", "Who queued the track"),
    ("{source}", "YouTube, SoundCloud, Spotify, etc."),
    ("{queue}", "Upcoming tracks count"),
    ("{volume}", "Current volume (0–100)"),
    ("{loop}", "Off / Track / Queue"),
    ("{autoplay}", "On / Off"),
    ("{247}", "On / Off"),
    ("{channel}", "Voice channel name"),
    ("{listeners}", "Human listeners in VC"),
    ("{server}", "Server name"),
    ("{bot}", "Bot display name"),
)


def _vc_status_vars(player: LuffyPlayer | None, *, track=None, guild=None) -> dict[str, str]:
    guild = guild or (getattr(player, "guild", None) if player is not None else None)
    channel = getattr(player, "channel", None) if player is not None else None
    track = track if track is not None else (getattr(player, "current", None) if player is not None else None)
    gid = getattr(guild, "id", None)

    if track is not None:
        title = str(getattr(track, "title", None) or "Unknown track")[:120]
        author = str(getattr(track, "author", None) or "Unknown")[:80]
        duration = "Live" if getattr(track, "is_stream", False) else format_duration(getattr(track, "length", 0) or 0)
        requester = str(track_requester(track) or "Autoplay")[:50]
        source = source_label(track)
    else:
        title = "Nothing playing"
        author = "—"
        duration = "0:00"
        requester = "—"
        source = "—"

    q = getattr(player, "queue", None) if player is not None else None
    mode = getattr(q, "mode", None)
    if mode == wavelink.QueueMode.loop:
        loop_text = "Track"
    elif mode == wavelink.QueueMode.loop_all:
        loop_text = "Queue"
    else:
        loop_text = "Off"

    members = getattr(channel, "members", None) or ()
    listeners = sum(1 for m in members if not getattr(m, "bot", False))
    autoplay_on = bool(
        (player is not None and getattr(player, "autoplay", None) == wavelink.AutoPlayMode.enabled)
        or (gid is not None and autoplay_enabled.get(gid, False))
    )
    is_247 = bool(gid is not None and persistent_247.get(gid, False))
    vol = int(getattr(player, "volume", 100) or 0) if player is not None else 100
    bot_user = getattr(getattr(guild, "me", None), "display_name", None) or "Mini Luffy"

    return {
        "title": title,
        "author": author,
        "artist": author,
        "duration": duration,
        "requester": requester,
        "source": source,
        "queue": str(len(q) if q is not None else 0),
        "volume": str(vol),
        "loop": loop_text,
        "autoplay": "On" if autoplay_on else "Off",
        "247": "On" if is_247 else "Off",
        "channel": str(getattr(channel, "name", None) or "Voice")[:60],
        "listeners": str(listeners),
        "server": str(getattr(guild, "name", None) or "Server")[:60],
        "bot": str(bot_user)[:40],
    }


def render_voice_status(
    player: LuffyPlayer | None,
    *,
    track=None,
    template: str | None = None,
    idle: bool = False,
    guild=None,
    ignore_enabled: bool = False,
) -> str | None:
    """Safely render a customizable VC status template with emojis & variables.
    Unknown {placeholders} are left intact and never raise KeyError."""
    guild = guild or (getattr(player, "guild", None) if player is not None else None)
    gid = getattr(guild, "id", None)
    if not ignore_enabled and gid is not None and not vc_status_enabled[gid]:
        return None
    if template is None:
        if idle or (track is None and not getattr(player, "current", None)):
            template = (gid is not None and vc_status_idle[gid]) or DEFAULT_VC_STATUS_IDLE
        else:
            template = (gid is not None and vc_status_playing[gid]) or DEFAULT_VC_STATUS_PLAYING
    mapping = _vc_status_vars(player, track=track, guild=guild)
    rendered = re.sub(
        r"\{([a-zA-Z0-9_]+)\}",
        lambda m: mapping.get(m.group(1).lower(), m.group(0)),
        str(template),
    ).strip()
    return rendered[:500] if rendered else None


async def update_voice_status(player: LuffyPlayer, text: str | None):
    """Sets Discord's native voice-channel status text. Needs a recent enough discord.py -
    if this silently does nothing, your discord.py version may not support VoiceChannel.edit(status=...) yet."""
    if not player or not player.channel:
        return
    try:
        await player.channel.edit(status=text[:500] if text else None)
    except Exception as e:
        print(f"Failed to update voice status: {e}")

def schedule_idle_disconnect(player: LuffyPlayer):
    guild_id = player.guild.id
    cancel_idle_disconnect(guild_id)

    async def _idle():
        try:
            await asyncio.sleep(MUSIC_IDLE_TIMEOUT)
        except asyncio.CancelledError:
            return
        if getattr(player.guild, "voice_client", None) is not player:
            return
        if persistent_247[guild_id]:
            await update_voice_status(player, render_voice_status(player, idle=True))
            return
        if player.connected and not player.playing and not player.paused:
            try:
                await player.disconnect()
            except Exception as e:
                print(f"[Music] idle disconnect failed: {e!r}")

    task = asyncio.create_task(_idle())
    idle_disconnect_tasks[guild_id] = task

    def _done(_task):
        if idle_disconnect_tasks.get(guild_id) is _task:
            idle_disconnect_tasks.pop(guild_id, None)

    task.add_done_callback(_done)


def is_autoplay_active(player: LuffyPlayer | None, guild_id: int) -> bool:
    """True if autoplay is enabled on the live player or persisted settings."""
    if player is not None and getattr(player, "autoplay", None) == wavelink.AutoPlayMode.enabled:
        return True
    return bool(autoplay_enabled.get(guild_id, False))


def has_human_listeners(player: LuffyPlayer | None) -> bool:
    """True when at least one non-bot user is in the player's voice channel."""
    channel = getattr(player, "channel", None) if player is not None else None
    if channel is None:
        return False
    members = getattr(channel, "members", None) or ()
    return any(not getattr(m, "bot", False) for m in members)


def is_empty_vc_timer_running(guild_id: int) -> bool:
    task = empty_vc_tasks.get(guild_id)
    return task is not None and not task.done()


def cancel_empty_vc_timer(guild_id: int):
    task = empty_vc_tasks.pop(guild_id, None)
    if task and not task.done():
        task.cancel()


def schedule_empty_vc_autoplay_stop(player: LuffyPlayer, *, reset: bool = False):
    """Stop autoplay (and clear/stop endless playback) if no human stays in VC for 10 minutes.
    Does not reset an already-running countdown unless ``reset=True``, so new 3-minute autoplay
    tracks won't endlessly push back the 10-minute deadline."""
    guild = getattr(player, "guild", None)
    if guild is None:
        return
    guild_id = guild.id
    if not is_autoplay_active(player, guild_id):
        cancel_empty_vc_timer(guild_id)
        return
    if not reset and is_empty_vc_timer_running(guild_id):
        return
    cancel_empty_vc_timer(guild_id)

    async def _stop_empty_autoplay():
        try:
            await asyncio.sleep(EMPTY_VC_AUTOPLAY_TIMEOUT)
        except asyncio.CancelledError:
            return
        active = getattr(guild, "voice_client", None)
        if active is not player or not getattr(player, "connected", False):
            return
        if has_human_listeners(player):
            return
        if not is_autoplay_active(player, guild_id):
            return

        # Turn autoplay off cleanly so Lavalink won't pick more tracks in an empty VC.
        player.autoplay = wavelink.AutoPlayMode.partial
        autoplay_enabled[guild_id] = False
        save_music_settings()

        auto_queue = getattr(player, "auto_queue", None)
        if auto_queue is not None:
            try:
                auto_queue.clear()
            except Exception:
                pass

        was_active = bool(
            getattr(player, "playing", False)
            or getattr(player, "paused", False)
            or getattr(player, "current", None) is not None
        )
        if was_active:
            from .card import cancel_now_playing_updates, disable_now_playing
            from .cmd_lyrics import stop_live
            cancel_now_playing_updates(guild_id)
            stop_live(guild_id)
            try:
                await player.stop()
            except Exception as e:
                print(f"[Music] Failed to stop autoplay in empty VC (guild {guild_id}): {e!r}")
            await update_voice_status(player, render_voice_status(player, idle=True))
            await disable_now_playing(guild_id, ended_label="AUTOPLAY STOPPED", player=player)
        else:
            await update_voice_status(player, render_voice_status(player, idle=True))

        player._last_idle_at = time.monotonic()
        home = getattr(player, "home", None)
        if home is not None:
            try:
                mins = max(1, EMPTY_VC_AUTOPLAY_TIMEOUT // 60)
                suffix = " (staying in VC for 24/7 mode)." if persistent_247[guild_id] else "."
                await home.send(
                    f"{EMOJI['autoplay']} No one has been in voice for **{mins} minutes** — stopped autoplay{suffix}"
                )
            except Exception as e:
                print(f"[Music] Couldn't send empty-VC autoplay notice: {e!r}")

        if not persistent_247[guild_id]:
            schedule_idle_disconnect(player)

    task = asyncio.create_task(_stop_empty_autoplay())
    empty_vc_tasks[guild_id] = task

    def _done(_task):
        if empty_vc_tasks.get(guild_id) is _task:
            empty_vc_tasks.pop(guild_id, None)

    task.add_done_callback(_done)


def mark_player_needs_fresh_voice(player: LuffyPlayer | None, reason: str):
    if player is None:
        return
    player._needs_fresh_voice = True
    player._last_voice_issue = reason


_reconnect_locks: dict[int, asyncio.Lock] = {}
_MAX_PLAYBACK_FAILOVER_ATTEMPTS = 3
_MAX_SEARCH_NODES = 3


def prune_reconnect_locks(active_guild_ids: set[int]):
    for gid in list(_reconnect_locks.keys()):
        if gid == 0 or gid in active_guild_ids:
            continue
        lock = _reconnect_locks.get(gid)
        if lock is not None and not lock.locked():
            _reconnect_locks.pop(gid, None)


def _get_reconnect_lock(guild_id: int | None) -> asyncio.Lock:
    key = int(guild_id) if guild_id is not None else 0
    lock = _reconnect_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _reconnect_locks[key] = lock
    return lock


def _has_complete_voice_credentials(player) -> bool:
    """Return True strictly when session_id/sessionId, endpoint, and token are all present."""
    vs = getattr(player, "_voice_state", None)
    if not isinstance(vs, dict):
        return False
    voice = vs.get("voice")
    if not isinstance(voice, dict) or not voice:
        return False
    sid = voice.get("session_id") or voice.get("sessionId")
    return bool(sid and voice.get("endpoint") and voice.get("token"))


def _has_voice_credentials(player) -> bool:
    vs = getattr(player, "_voice_state", None)
    if not isinstance(vs, dict):
        return True
    voice = vs.get("voice")
    if not isinstance(voice, dict) or not voice:
        return True
    return _has_complete_voice_credentials(player)


async def _wait_for_voice_ready(player, *, timeout: float = 3.0):
    """Briefly wait for Discord's VOICE_STATE_UPDATE/VOICE_SERVER_UPDATE handshake if a partial
    voice dict exists. Returns immediately when ready or when _voice_state is absent/empty."""
    if getattr(player, "connected", False) and _has_voice_credentials(player):
        return
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        await asyncio.sleep(0.15)
        if getattr(player, "connected", False) and _has_voice_credentials(player):
            return


async def _wait_for_disconnect_clear(guild, old_player, *, min_settle: float = 0.55, max_wait: float = 2.0):
    """Let Discord finish tearing down a stale voice session before reconnecting so the old
    VOICE_STATE_UPDATE(channel_id=None) does not race with the new channel.connect()."""
    start = time.monotonic()
    deadline = start + max(min_settle, max_wait)
    while time.monotonic() < deadline:
        vc = getattr(guild, "voice_client", None) if guild is not None else None
        me = getattr(guild, "me", None) if guild is not None else None
        me_voice = getattr(me, "voice", None) if me is not None else None
        me_channel = getattr(me_voice, "channel", None) if me_voice is not None else None
        elapsed = time.monotonic() - start
        if vc is not old_player and me_channel is None and elapsed >= min_settle:
            return
        await asyncio.sleep(0.1)
    # If discord.py still holds the dead VoiceProtocol reference, force local cleanup.
    if guild is not None and getattr(guild, "voice_client", None) is old_player:
        cleanup = getattr(old_player, "cleanup", None)
        if callable(cleanup):
            try:
                cleanup()
            except Exception:
                pass


def player_health_issue(player: LuffyPlayer | None, guild=None) -> str | None:
    """Return None when the voice player looks healthy, or a short reason string if it should
    be cleanly reconnected (e.g. zombie session, dropped node, missing voice credentials).
    Idle 24/7 age alone does NOT force a disconnect — playback tries directly first and only
    reconnects if play() fails or stalls at 0ms."""
    if player is None:
        return "missing player"
    if not getattr(player, "connected", False):
        return "not connected"
    if getattr(player, "_needs_fresh_voice", False):
        return getattr(player, "_last_voice_issue", None) or "voice session invalidated"
    channel = getattr(player, "channel", None)
    if channel is None:
        return "no voice channel"
    guild = guild or getattr(player, "guild", None)
    if guild is not None:
        me = getattr(guild, "me", None)
        me_voice = getattr(me, "voice", None) if me is not None else None
        me_channel = getattr(me_voice, "channel", None) if me_voice is not None else None
        if me is not None and (me_voice is None or me_channel is None):
            return "discord voice dropped"
        if me_channel is not None and getattr(me_channel, "id", None) != getattr(channel, "id", None):
            return "voice channel mismatch"
    node = getattr(player, "node", None)
    if node is None or getattr(node, "status", None) is not wavelink.NodeStatus.CONNECTED:
        return "lavalink node disconnected"

    vs = getattr(player, "_voice_state", None)
    if isinstance(vs, dict):
        voice = vs.get("voice")
        if isinstance(voice, dict) and voice:
            sid = voice.get("session_id") or voice.get("sessionId")
            if not sid or not voice.get("endpoint") or not voice.get("token"):
                return "missing lavalink voice credentials"
    return None


async def _connect_with_node(channel, node=None) -> LuffyPlayer:
    if node is not None:
        def _factory(client, ch):
            try:
                return LuffyPlayer(client, ch, nodes=[node])
            except TypeError:
                return LuffyPlayer(client, ch)

        try:
            return await asyncio.wait_for(channel.connect(cls=_factory, self_deaf=True), timeout=12)
        except TypeError:
            pass
    try:
        return await asyncio.wait_for(channel.connect(cls=LuffyPlayer, self_deaf=True), timeout=12)
    except TypeError:
        return await asyncio.wait_for(channel.connect(cls=LuffyPlayer), timeout=12)


async def connect_fresh_player(channel, *, exclude_nodes=None, preferred_node=None) -> LuffyPlayer:
    """Connect a fresh LuffyPlayer to ``channel`` using the healthiest available Lavalink node
    (falling through other healthy nodes if connecting fails), with self-deaf enabled."""
    from .node import ranked_connected_nodes, record_node_failure

    candidates = ranked_connected_nodes(exclude=exclude_nodes, include_cooled_down=True)
    if preferred_node is not None:
        pref_id = getattr(preferred_node, "identifier", None)
        pref_match = [n for n in candidates if getattr(n, "identifier", None) == pref_id]
        if pref_match:
            candidates = pref_match + [n for n in candidates if getattr(n, "identifier", None) != pref_id]
        elif exclude_nodes is None or preferred_node not in (
            exclude_nodes if isinstance(exclude_nodes, (list, tuple, set)) else (exclude_nodes,)
        ):
            candidates.insert(0, preferred_node)

    if not candidates:
        player = await _connect_with_node(channel, None)
        player._needs_fresh_voice = False
        player._last_voice_issue = None
        player._last_idle_at = None
        await _wait_for_voice_ready(player)
        return player

    last_err = None
    guild = getattr(channel, "guild", None)
    for node in candidates[:_MAX_PLAYBACK_FAILOVER_ATTEMPTS]:
        try:
            player = await _connect_with_node(channel, node)
            player._needs_fresh_voice = False
            player._last_voice_issue = None
            player._last_idle_at = None
            await _wait_for_voice_ready(player)
            return player
        except Exception as e:
            last_err = e
            nid = getattr(node, "identifier", "unknown")
            print(f"[Music] Voice connect failed on node '{nid}': {e!r}")
            record_node_failure(node, f"connect: {e}", cooldown=30.0)
            # Clean up any half-attached voice client before trying the next node.
            dangling = getattr(guild, "voice_client", None) if guild is not None else None
            if dangling is not None:
                try:
                    await dangling.disconnect(force=True)
                except Exception:
                    try:
                        await dangling.disconnect()
                    except Exception:
                        pass
                await _wait_for_disconnect_clear(guild, dangling, min_settle=0.4, max_wait=1.2)
    raise last_err if last_err is not None else RuntimeError("Could not connect to any Lavalink node.")


async def reconnect_player(
    guild,
    channel,
    home=None,
    *,
    old_player: LuffyPlayer | None = None,
    exclude_nodes=None,
    preferred_node=None,
) -> LuffyPlayer:
    """Force-disconnect a stale/zombie player and reconnect cleanly on a healthy Lavalink node,
    preserving queue, loop mode, autoplay preference, volume, and home channel.
    Serialized per guild so concurrent callers (e.g. ,play + watchdog) cannot fight."""
    lock = _get_reconnect_lock(getattr(guild, "id", None))
    async with lock:
        old_player = old_player if old_player is not None else getattr(guild, "voice_client", None)
        saved_queue = []
        saved_history = []
        saved_mode = None
        saved_autoplay = (
            wavelink.AutoPlayMode.enabled if autoplay_enabled[guild.id] else wavelink.AutoPlayMode.partial
        )
        saved_volume = 100
        saved_home = home
        if old_player is not None:
            try:
                saved_queue = list(getattr(old_player, "queue", ()) or ())
            except Exception:
                saved_queue = []
            try:
                old_hist = getattr(getattr(old_player, "queue", None), "history", None)
                if old_hist is not None:
                    saved_history = list(old_hist)[-_MAX_SAVED_HISTORY:]
            except Exception:
                saved_history = []
            saved_mode = getattr(getattr(old_player, "queue", None), "mode", None)
            old_auto = getattr(old_player, "autoplay", None)
            if old_auto is not None:
                saved_autoplay = old_auto
            try:
                vol = getattr(old_player, "volume", None)
                if isinstance(vol, (int, float)) and 0 <= int(vol) <= 100:
                    saved_volume = int(vol)
            except Exception:
                saved_volume = 100
            if saved_home is None:
                saved_home = getattr(old_player, "home", None)

            if getattr(guild, "id", None) is not None:
                cancel_idle_disconnect(guild.id)
                try:
                    from .card import cancel_now_playing_updates
                    cancel_now_playing_updates(guild.id)
                except Exception:
                    pass

            try:
                await asyncio.wait_for(old_player.disconnect(force=True), timeout=6)
            except TypeError:
                try:
                    await asyncio.wait_for(old_player.disconnect(), timeout=6)
                except Exception:
                    pass
            except Exception as e:
                print(f"[Music] Force disconnect during reconnect failed: {e!r}")

            await _wait_for_disconnect_clear(guild, old_player, min_settle=0.55, max_wait=2.0)

        new_player = await connect_fresh_player(
            channel,
            exclude_nodes=exclude_nodes,
            preferred_node=preferred_node,
        )
        new_player.home = saved_home or channel
        new_player.autoplay = saved_autoplay
        if saved_mode is not None:
            try:
                new_player.queue.mode = saved_mode
            except Exception:
                pass
        if saved_history:
            new_hist = getattr(getattr(new_player, "queue", None), "history", None)
            if new_hist is not None:
                for past in saved_history:
                    try:
                        new_hist.put(past)
                    except Exception:
                        break
        for queued in saved_queue:
            try:
                new_player.queue.put(queued)
            except Exception:
                pass
        if saved_volume != 100:
            try:
                await new_player.set_volume(saved_volume)
            except Exception:
                pass
        if getattr(guild, "id", None) is not None and (
            guild_effect[guild.id] or guild_speed[guild.id] != 1.0 or guild_pitch[guild.id] != 0
        ):
            try:
                await apply_filters(new_player, only_if_needed=True)
            except Exception as e:
                print(f"[Music] Reapply filters after reconnect failed: {e!r}")
        return new_player


def _track_identity(track) -> str:
    return str(
        getattr(track, "encoded", None)
        or getattr(track, "identifier", None)
        or getattr(track, "uri", None)
        or getattr(track, "title", None)
        or id(track)
    )


def _same_track(a, b) -> bool:
    if a is None or b is None:
        return False
    if a is b:
        return True
    return _track_identity(a) == _track_identity(b)


def _copy_track_extras(src_track, dst_track):
    extras = getattr(src_track, "extras", None)
    if extras is None:
        return
    if isinstance(extras, dict):
        dst_track.extras = dict(extras)
        return
    try:
        dst_track.extras = dict(extras)
    except Exception:
        req = track_requester(src_track)
        dst_track.extras = {"requester": req}


async def _playable_search(query: str, *, source: str | None = None, node=None):
    kw = {}
    if source:
        kw["source"] = source
    if node is not None:
        kw["node"] = node
    try:
        return await asyncio.wait_for(wavelink.Playable.search(query, **kw), timeout=SEARCH_TIMEOUT)
    except TypeError:
        if "node" in kw:
            kw.pop("node", None)
            return await asyncio.wait_for(wavelink.Playable.search(query, **kw), timeout=SEARCH_TIMEOUT)
        raise


async def resolve_track_on_node(track, node, *, fallback_sc: bool = False):
    """Re-resolve ``track`` on ``node`` (useful after switching Lavalink nodes when a cached
    encoded track string fails across nodes or YouTube blocks one node's IP)."""
    if track is None or node is None:
        return None
    uri = str(getattr(track, "uri", None) or "").strip()
    title = str(getattr(track, "title", None) or "").strip()
    author = str(getattr(track, "author", None) or "").strip()
    queries = []
    if not fallback_sc and uri.lower().startswith(("http://", "https://")):
        queries.append((uri, None))
    text = f"{title} {author}".strip()
    if text:
        queries.append((text, "scsearch" if fallback_sc else None))
        if not fallback_sc:
            queries.append((text, "scsearch"))
    for query, source in queries:
        try:
            found = await _playable_search(query, source=source, node=node)
        except Exception:
            continue
        if not found or isinstance(found, wavelink.Playlist):
            continue
        candidate = found[0] if isinstance(found, (list, tuple)) else found
        if candidate is not None and not isinstance(candidate, wavelink.Playlist):
            _copy_track_extras(track, candidate)
            return candidate
    return None


async def _is_server_voice_disconnected(player) -> bool:
    """Ask Lavalink's REST API whether its side of the voice socket is actually connected.
    Returns True ONLY when Lavalink explicitly reports connected=False (never on errors/stubs)."""
    node = getattr(player, "node", None)
    guild = getattr(player, "guild", None)
    fetch_info = getattr(node, "fetch_player_info", None)
    if not callable(fetch_info) or guild is None:
        return False
    try:
        info = await asyncio.wait_for(fetch_info(guild.id), timeout=3.0)
        state = getattr(info, "state", None)
        if state is None:
            return False
        if isinstance(state, dict):
            return state.get("connected") is False
        return getattr(state, "connected", True) is False
    except Exception:
        return False


def _schedule_playback_watchdog(player: LuffyPlayer, track, *, guild, channel):
    """Detects the silent 'Now Playing but 0ms progress' or server-side disconnected voice zombie
    bug and automatically reconnects once (switching to a healthier node if one exists)."""
    if getattr(track, "is_stream", False):
        return
    track_key = _track_identity(track)

    async def _watch():
        try:
            await asyncio.sleep(5)
            if getattr(guild, "voice_client", None) is not player:
                return
            if not _same_track(getattr(player, "current", None), track):
                return
            if getattr(player, "paused", False) or not has_human_listeners(player):
                return
            if not getattr(player, "connected", False):
                return
            pos = int(getattr(player, "position", 0) or 0)
            server_dead = await _is_server_voice_disconnected(player)
            if pos > 500 and not server_dead:
                return

            # Give slow public nodes one extra grace window before reconnecting.
            await asyncio.sleep(3)
            if getattr(guild, "voice_client", None) is not player:
                return
            if not _same_track(getattr(player, "current", None), track):
                return
            if getattr(player, "paused", False) or not has_human_listeners(player):
                return
            if not getattr(player, "connected", False):
                return
            pos = int(getattr(player, "position", 0) or 0)
            server_dead = await _is_server_voice_disconnected(player)
            if pos > 500 and not server_dead:
                return
            if getattr(player, "_auto_recovered_track_key", None) == track_key:
                return

            # Avoid fighting another reconnect already in flight for this guild.
            guild_lock = _get_reconnect_lock(getattr(guild, "id", None))
            if guild_lock.locked():
                return

            stalled_node = getattr(player, "node", None)
            title = str(getattr(track, "title", None) or "Unknown track")[:80]
            why = "Lavalink voice disconnected" if server_dead else f"pos={pos}ms"
            print(f"[Music] Silent/stalled playback detected on '{title}' ({why}) — recovering voice/node session.")
            from .node import ensure_lavalink_connected, ranked_connected_nodes, record_node_failure, record_node_success

            record_node_failure(stalled_node, f"silent playback ({why})", cooldown=35.0)
            await ensure_lavalink_connected(allow_fallback=True, try_more=True)
            # Re-check state after awaiting reconnect so a pause/skip/leave mid-wait isn't overwritten.
            if getattr(guild, "voice_client", None) is not player:
                return
            if not _same_track(getattr(player, "current", None), track):
                return
            if getattr(player, "paused", False) or not has_human_listeners(player):
                return
            if not getattr(player, "connected", False):
                return
            if int(getattr(player, "position", 0) or 0) > 500 and not await _is_server_voice_disconnected(player):
                return

            alt_nodes = ranked_connected_nodes(exclude=stalled_node, include_cooled_down=False)
            exclude = stalled_node if alt_nodes else None
            target_channel = getattr(player, "channel", None) or channel
            new_player = await reconnect_player(
                guild,
                target_channel,
                home=getattr(player, "home", None),
                old_player=player,
                exclude_nodes=exclude,
            )
            new_player._auto_recovered_track_key = track_key
            try:
                await new_player.play(track, paused=False)
                record_node_success(getattr(new_player, "node", None))
            except Exception:
                alt_track = await resolve_track_on_node(track, getattr(new_player, "node", None))
                if alt_track is None:
                    raise
                await new_player.play(alt_track, paused=False)
                record_node_success(getattr(new_player, "node", None))
        except asyncio.CancelledError:
            return
        except Exception as e:
            print(f"[Music] Playback watchdog recovery failed: {e!r}")

    spawn_bg_task(_watch())


async def safe_start_playback(
    player: LuffyPlayer,
    track,
    *,
    guild,
    channel,
    home=None,
    start_ms: int = 0,
) -> tuple[LuffyPlayer, bool]:
    """Starts playback with paused=False (no unnecessary disconnect on healthy idle 24/7 sessions).
    On failure, records the failing node, activates backup/fallback nodes, reconnects cleanly, and
    retries across up to 3 nodes — re-resolving the track on the new node if needed.
    Returns (active_player, reconnected)."""
    from .node import ensure_lavalink_connected, ranked_connected_nodes, record_node_failure, record_node_success

    reconnected = False
    player._last_idle_at = None
    play_kwargs = {"paused": False}
    if start_ms > 0:
        play_kwargs["start"] = start_ms

    try:
        await player.play(track, **play_kwargs)
        record_node_success(getattr(player, "node", None))
        player._auto_recovered_track_key = None
        _schedule_playback_watchdog(player, track, guild=guild, channel=channel)
        return player, False
    except Exception as first_err:
        last_err = first_err
        failed_node = getattr(player, "node", None)
        print(f"[Music] player.play() failed on '{getattr(failed_node, 'identifier', 'unknown')}' ({first_err!r}) — failing over.")
        record_node_failure(failed_node, f"play: {first_err}", cooldown=45.0)

    await ensure_lavalink_connected(allow_fallback=True, try_more=True)
    tried_node_ids: set[str] = set()
    if failed_node is not None and getattr(failed_node, "identifier", None):
        tried_node_ids.add(str(failed_node.identifier))
    retried_same_node = False
    saved_home = home or getattr(player, "home", None)

    for _attempt in range(_MAX_PLAYBACK_FAILOVER_ATTEMPTS):
        alt_candidates = ranked_connected_nodes(exclude=tried_node_ids, include_cooled_down=True)
        if alt_candidates:
            target_node = alt_candidates[0]
            exclude = tried_node_ids
        elif not retried_same_node:
            # No alternate node exists — still do one fresh voice reconnect to clear stale 24/7 sessions.
            retried_same_node = True
            target_node = None
            exclude = None
        else:
            break

        try:
            player = await reconnect_player(
                guild,
                channel,
                home=saved_home,
                old_player=player,
                exclude_nodes=exclude,
                preferred_node=target_node,
            )
            reconnected = True
        except Exception as conn_err:
            last_err = conn_err
            if target_node is not None and getattr(target_node, "identifier", None):
                tried_node_ids.add(str(target_node.identifier))
                record_node_failure(target_node, f"reconnect: {conn_err}", cooldown=45.0)
            continue

        active_node = getattr(player, "node", None)
        active_id = getattr(active_node, "identifier", None)
        try:
            await player.play(track, **play_kwargs)
            record_node_success(active_node)
            player._auto_recovered_track_key = _track_identity(track)
            _schedule_playback_watchdog(player, track, guild=guild, channel=channel)
            return player, reconnected
        except Exception as play_err:
            last_err = play_err
            print(f"[Music] Failover play() failed on '{active_id}' ({play_err!r}) — trying track re-resolve.")
            resolved = await resolve_track_on_node(track, active_node)
            if resolved is not None:
                try:
                    await player.play(resolved, **play_kwargs)
                    record_node_success(active_node)
                    player._auto_recovered_track_key = _track_identity(resolved)
                    _schedule_playback_watchdog(player, resolved, guild=guild, channel=channel)
                    return player, reconnected
                except Exception as resolve_play_err:
                    last_err = resolve_play_err
            if active_node is not None:
                record_node_failure(active_node, f"failover play: {last_err}", cooldown=45.0)
            if active_id:
                tried_node_ids.add(str(active_id))

    raise last_err


SEARCH_TIMEOUT = 8  # seconds per source; public Lavalink nodes shouldn't stall commands longer


async def _search_source(query: str, source: str | None = None, *, node=None):
    """Returns (results, had_error) so callers can penalize failing nodes without penalizing
    healthy nodes that simply returned zero matches or have a single broken plugin (e.g. scsearch)."""
    from .node import record_node_failure, record_node_source_failure, record_node_success

    t0 = time.monotonic()
    try:
        res = await _playable_search(query, source=source, node=node)
        record_node_success(node, latency_ms=(time.monotonic() - t0) * 1000.0)
        return res, False
    except asyncio.TimeoutError:
        nid = getattr(node, "identifier", "default")
        print(f"[Music] Search timed out ({source or 'youtube'} @ {nid}) for: {query}")
        if source == "scsearch":
            record_node_source_failure(node, "scsearch", "timeout", cooldown=180.0)
        else:
            record_node_failure(node, "search timeout", cooldown=30.0)
        return None, True
    except Exception as e:
        nid = getattr(node, "identifier", "default")
        print(f"[Music] Search failed ({source or 'youtube'} @ {nid}): {e}")
        # Do NOT cool down an entire healthy node just because SoundCloud lookup failed on it.
        if source == "scsearch":
            record_node_source_failure(node, "scsearch", str(e), cooldown=300.0)
        else:
            record_node_failure(node, f"search: {e}", cooldown=30.0)
        return None, True


def _search_node_candidates(preferred_node=None) -> list:
    from .node import ranked_connected_nodes

    candidates = ranked_connected_nodes(include_cooled_down=True)
    if preferred_node is not None:
        pref_id = getattr(preferred_node, "identifier", None)
        pref_match = [n for n in candidates if getattr(n, "identifier", None) == pref_id]
        if pref_match and pref_match[0] in candidates:
            candidates = pref_match + [n for n in candidates if getattr(n, "identifier", None) != pref_id]
    if not candidates:
        return [None]
    return candidates[:_MAX_SEARCH_NODES]


def _pick_search_result(results):
    if not results:
        return None
    if isinstance(results, wavelink.Playlist):
        return results
    try:
        return results[0]
    except (TypeError, IndexError):
        return None


async def search_track(query: str, *, preferred_node=None, source_only: str | None = None):
    """Search for one track/playlist across ranked healthy Lavalink nodes.
    Direct links try each node in order. Text queries search YouTube and SoundCloud in parallel
    per node (skipping cooled-down sources like broken scsearch), prefer YouTube when it answers,
    cancel the loser, and fall back to the next node on errors/timeouts or empty results."""
    from .node import is_node_source_cooled_down

    is_direct_link = query.strip().lower().startswith(("http://", "https://"))
    candidates = _search_node_candidates(preferred_node)
    sc_backup = None

    for node in candidates:
        if is_direct_link or source_only:
            src = None if is_direct_link else source_only
            if src == "scsearch" and is_node_source_cooled_down(node, "scsearch") and node is not candidates[-1]:
                continue
            results, _had_err = await _search_source(query, source=src, node=node)
            picked = _pick_search_result(results)
            if picked is not None:
                return picked
            continue

        use_sc = not is_node_source_cooled_down(node, "scsearch")
        yt_task = asyncio.create_task(_search_source(query, None, node=node))
        sc_task = asyncio.create_task(_search_source(query, "scsearch", node=node)) if use_sc else None
        yt_res, yt_err = None, False
        sc_res, sc_err = None, False
        try:
            yt_res, yt_err = await yt_task
            picked_yt = _pick_search_result(yt_res)
            if picked_yt is not None:
                return picked_yt
            if sc_task is not None:
                sc_res, sc_err = await sc_task
                picked_sc = _pick_search_result(sc_res)
                if picked_sc is not None:
                    if not yt_err:
                        return picked_sc
                    if sc_backup is None:
                        sc_backup = picked_sc
        finally:
            for task in (yt_task, sc_task):
                if task is not None and not task.done():
                    task.cancel()
            for task in (yt_task, sc_task):
                if task is not None:
                    try:
                        await task
                    except (asyncio.CancelledError, Exception):
                        pass

        if sc_backup is not None and not sc_err:
            continue
    return sc_backup


async def search_tracks(query: str, limit: int = 10, *, preferred_node=None):
    """Returns a de-duplicated list of individual tracks (YouTube first, topped up from SoundCloud),
    falling back to alternate healthy Lavalink nodes when needed. Never raises."""
    from .node import is_node_source_cooled_down

    query = (query or "").strip()
    limit = max(1, int(limit or 10))
    if not query:
        return []

    async def _one(node, source=None):
        res, _err = await _search_source(query, source=source, node=node)
        if not res or isinstance(res, wavelink.Playlist):
            return []
        try:
            return list(res)
        except TypeError:
            return [res]

    found = []
    for node in _search_node_candidates(preferred_node):
        yt = await _one(node)
        found = yt[:limit]
        if len(found) < 5 and not is_node_source_cooled_down(node, "scsearch"):
            seen_keys = {
                (str(getattr(t, "title", "")).lower().strip(), (getattr(t, "length", 0) or 0) // 5000)
                for t in found
            }
            for t in await _one(node, source="scsearch"):
                key = (str(getattr(t, "title", "")).lower().strip(), (getattr(t, "length", 0) or 0) // 5000)
                if key not in seen_keys:
                    seen_keys.add(key)
                    found.append(t)
                if len(found) >= limit:
                    break
        if found:
            break

    seen, out = set(), []
    for t in found:
        title = str(getattr(t, "title", "") or "").lower().strip()
        length = getattr(t, "length", 0) or 0
        key = (title, length // 5000)  # same title + ~same length = duplicate upload
        if not title or key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out[:limit]

def apply_fairplay_order(player: LuffyPlayer):
    """Round-robins the queue by requester so one person spamming ,play can't flood everyone else out.
    Callers should hold ``player.queue_lock`` while mutating the queue."""
    items = list(player.queue)
    if len(items) < 2:
        return
    buckets, order = {}, []
    for track in items:
        req = track_requester(track)
        if req not in buckets:
            buckets[req] = []
            order.append(req)
        buckets[req].append(track)
    interleaved = []
    while any(buckets[req] for req in order):
        for req in order:
            if buckets[req]:
                interleaved.append(buckets[req].pop(0))
    player.queue.clear()
    for track in interleaved:
        player.queue.put(track)

async def apply_filters(player: LuffyPlayer, *, only_if_needed: bool = False):
    guild = getattr(player, "guild", None)
    if guild is None:
        return
    guild_id = guild.id
    effect = guild_effect[guild_id]
    speed = guild_speed[guild_id] or 1.0
    pitch_semitones = guild_pitch[guild_id] or 0
    has_active = bool(effect) or speed != 1.0 or pitch_semitones != 0

    # Avoid flushing Lavalink's audio pipeline with an empty PATCH on every track start
    if only_if_needed and not has_active and not getattr(player, "_filters_active", False):
        return

    filters = wavelink.Filters()
    if effect == "bassboost":
        filters.equalizer.set(bands=[{"band": 0, "gain": 0.25}, {"band": 1, "gain": 0.2}, {"band": 2, "gain": 0.15}])
    elif effect == "treble":
        filters.equalizer.set(bands=[{"band": 12, "gain": 0.25}, {"band": 13, "gain": 0.25}, {"band": 14, "gain": 0.2}])
    elif effect == "karaoke":
        filters.karaoke.set(level=1.0, mono_level=1.0, filter_band=220.0, filter_width=100.0)
    elif effect == "tremolo":
        filters.tremolo.set(frequency=5.0, depth=0.5)
    elif effect == "vibrato":
        filters.vibrato.set(frequency=5.0, depth=0.5)
    elif effect == "8d":
        filters.rotation.set(rotation_hz=0.15)
    elif effect == "rotation":
        filters.rotation.set(rotation_hz=0.25)

    if effect in ("nightcore", "vaporwave") or speed != 1.0 or pitch_semitones != 0:
        if effect == "nightcore":
            ts_speed, ts_pitch = 1.17, 1.15
        elif effect == "vaporwave":
            ts_speed, ts_pitch = 0.85, 0.85
        else:
            ts_speed, ts_pitch = speed, 2 ** (pitch_semitones / 12)
        filters.timescale.set(speed=ts_speed, pitch=ts_pitch, rate=1.0)

    await asyncio.wait_for(player.set_filters(filters), timeout=6.0)
    player._filters_active = has_active


def source_label(track):
    """Human-readable source badge for a track (YouTube, SoundCloud, Spotify, Live, etc.)."""
    if bool(getattr(track, "is_stream", False)):
        return "Live Stream"
    source = str(getattr(track, "source", "") or "").lower()
    uri = str(getattr(track, "uri", "") or "").lower()
    if "spotify" in source or "open.spotify.com" in uri:
        return "Spotify"
    if "soundcloud" in source or "soundcloud.com" in uri:
        return "SoundCloud"
    if "youtube" in source or "youtu.be" in uri or "youtube.com" in uri:
        return "YouTube"
    if "deezer" in source or "deezer.com" in uri:
        return "Deezer"
    if "bandcamp" in source or "bandcamp.com" in uri:
        return "Bandcamp"
    return source.capitalize() if source else "Audio"


def queue_duration_ms(player):
    """Total duration in ms of upcoming queued tracks (excluding live streams)."""
    total = 0
    for track in getattr(player, "queue", ()) or ():
        if getattr(track, "is_stream", False):
            continue
        try:
            total += max(0, int(getattr(track, "length", 0) or 0))
        except (TypeError, ValueError):
            continue
    return total


CARD_WIDTH, CARD_HEIGHT = 900, 280

