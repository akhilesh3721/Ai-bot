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
    STALE_IDLE_RECONNECT_SECONDS,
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
            fn()
            return
        async with lock:
            fn()

    await _under_lock(_apply)
    has_current = current is not None and (
        getattr(player, "playing", False) or getattr(player, "paused", False)
    )
    try:
        if has_current:
            await player.skip()
        else:
            first = queue.get()
            await player.play(first)
    except Exception as e:
        await _under_lock(_rollback)
        return False, f"Couldn't play the previous track: {e}"
    title = str(getattr(previous, "title", None) or "Unknown track")[:100]
    return True, f"Playing previous track: **{title}**"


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


def player_health_issue(player: LuffyPlayer | None, guild=None) -> str | None:
    """Return None when the voice player looks healthy, or a short reason string if it should
    be cleanly reconnected (e.g. zombie 24/7 session, dropped node, missing voice credentials)."""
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

    if not getattr(player, "playing", False) and not getattr(player, "paused", False):
        last_idle = getattr(player, "_last_idle_at", None)
        if isinstance(last_idle, (int, float)) and (time.monotonic() - last_idle) >= STALE_IDLE_RECONNECT_SECONDS:
            return "stale idle 24/7 session"
    return None


async def connect_fresh_player(channel) -> LuffyPlayer:
    """Connect a fresh LuffyPlayer to ``channel`` with self-deaf enabled when supported."""
    try:
        player = await channel.connect(cls=LuffyPlayer, self_deaf=True)
    except TypeError:
        player = await channel.connect(cls=LuffyPlayer)
    player._needs_fresh_voice = False
    player._last_voice_issue = None
    player._last_idle_at = None
    return player


async def reconnect_player(guild, channel, home=None, *, old_player: LuffyPlayer | None = None) -> LuffyPlayer:
    """Force-disconnect a stale/zombie player and reconnect cleanly on a healthy Lavalink node,
    preserving queue, loop mode, autoplay preference, volume, and home channel."""
    old_player = old_player if old_player is not None else getattr(guild, "voice_client", None)
    saved_queue = []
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
            await old_player.disconnect(force=True)
        except TypeError:
            try:
                await old_player.disconnect()
            except Exception:
                pass
        except Exception as e:
            print(f"[Music] Force disconnect during reconnect failed: {e!r}")

        # Let Discord finish tearing down the stale voice session before rejoining.
        await asyncio.sleep(0.35)

    new_player = await connect_fresh_player(channel)
    new_player.home = saved_home or channel
    new_player.autoplay = saved_autoplay
    if saved_mode is not None:
        try:
            new_player.queue.mode = saved_mode
        except Exception:
            pass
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


def _schedule_playback_watchdog(player: LuffyPlayer, track, *, guild, channel):
    """Detects the silent 'Now Playing but 0ms progress' zombie-voice bug after 24/7 idle and
    automatically reconnects the voice session once to resume audio."""
    if getattr(track, "is_stream", False):
        return
    track_key = _track_identity(track)

    async def _watch():
        try:
            await asyncio.sleep(6)
            if getattr(guild, "voice_client", None) is not player:
                return
            if not _same_track(getattr(player, "current", None), track):
                return
            if getattr(player, "paused", False) or not has_human_listeners(player):
                return
            pos = int(getattr(player, "position", 0) or 0)
            if pos > 500:
                return

            # Give slow public nodes one extra grace window before reconnecting.
            await asyncio.sleep(3)
            if getattr(guild, "voice_client", None) is not player:
                return
            if not _same_track(getattr(player, "current", None), track):
                return
            if getattr(player, "paused", False) or not has_human_listeners(player):
                return
            pos = int(getattr(player, "position", 0) or 0)
            if pos > 500:
                return
            if getattr(player, "_auto_recovered_track_key", None) == track_key:
                return

            title = str(getattr(track, "title", None) or "Unknown track")[:80]
            print(f"[Music] Silent/stalled playback detected on '{title}' (pos={pos}ms) — reconnecting voice session.")
            from .node import ensure_lavalink_connected
            await ensure_lavalink_connected()
            # Re-check state after awaiting reconnect so a pause/skip/leave mid-wait isn't overwritten.
            if getattr(guild, "voice_client", None) is not player:
                return
            if not _same_track(getattr(player, "current", None), track):
                return
            if getattr(player, "paused", False) or not has_human_listeners(player):
                return
            if int(getattr(player, "position", 0) or 0) > 500:
                return
            target_channel = getattr(player, "channel", None) or channel
            new_player = await reconnect_player(guild, target_channel, home=getattr(player, "home", None), old_player=player)
            new_player._auto_recovered_track_key = track_key
            await new_player.play(track, paused=False)
        except asyncio.CancelledError:
            return
        except Exception as e:
            print(f"[Music] Playback watchdog recovery failed: {e!r}")

    asyncio.create_task(_watch())


async def safe_start_playback(
    player: LuffyPlayer,
    track,
    *,
    guild,
    channel,
    home=None,
    start_ms: int = 0,
) -> tuple[LuffyPlayer, bool]:
    """Starts playback with paused=False, automatically reconnecting a stale/zombie player on
    failure, and watches briefly for the silent 0ms-progress bug. Returns (active_player, reconnected)."""
    reconnected = False
    player._last_idle_at = None
    play_kwargs = {"paused": False}
    if start_ms > 0:
        play_kwargs["start"] = start_ms

    try:
        await player.play(track, **play_kwargs)
    except Exception as first_err:
        print(f"[Music] player.play() failed ({first_err!r}) — reconnecting voice player and retrying once.")
        from .node import ensure_lavalink_connected
        await ensure_lavalink_connected()
        player = await reconnect_player(guild, channel, home=home or getattr(player, "home", None), old_player=player)
        reconnected = True
        await player.play(track, **play_kwargs)

    player._auto_recovered_track_key = None if not reconnected else _track_identity(track)
    _schedule_playback_watchdog(player, track, guild=guild, channel=channel)
    return player, reconnected

SEARCH_TIMEOUT = 8  # seconds per source; public Lavalink nodes shouldn't stall commands longer


async def _search_source(query: str, source: str | None = None):
    try:
        kw = {"source": source} if source else {}
        return await asyncio.wait_for(wavelink.Playable.search(query, **kw), timeout=SEARCH_TIMEOUT)
    except asyncio.TimeoutError:
        print(f"[Music] Search timed out ({source or 'youtube'}) for: {query}")
    except Exception as e:
        print(f"[Music] Search failed ({source or 'youtube'}): {e}")
    return None


async def search_track(query: str):
    """Search for one track/playlist. Direct links use YouTube/default only. Text queries start
    YouTube and SoundCloud together, prefer YouTube when it answers, and cancel the loser so a
    slow/hung source can never hold ,play hostage for long."""
    is_direct_link = query.strip().lower().startswith(("http://", "https://"))
    results = None
    if is_direct_link:
        results = await _search_source(query)
    else:
        yt_task = asyncio.create_task(_search_source(query))
        sc_task = asyncio.create_task(_search_source(query, "scsearch"))
        try:
            results = await yt_task
            if not results:
                results = await sc_task
        finally:
            for task in (yt_task, sc_task):
                if not task.done():
                    task.cancel()
            for task in (yt_task, sc_task):
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
    if not results:
        return None
    if isinstance(results, wavelink.Playlist):
        return results
    try:
        return results[0]
    except (TypeError, IndexError):
        return None

async def search_tracks(query: str, limit: int = 10):
    """Returns a de-duplicated list of individual tracks (YouTube first, topped up from SoundCloud). Never raises."""
    query = (query or "").strip()
    limit = max(1, int(limit or 10))
    if not query:
        return []

    async def _one(**kw):
        try:
            res = await asyncio.wait_for(wavelink.Playable.search(query, **kw), timeout=SEARCH_TIMEOUT)
        except Exception as e:
            print(f"[Music] search {kw or 'default'} failed: {e}")
            return []
        return [] if isinstance(res, wavelink.Playlist) else list(res or [])

    yt = await _one()
    found = yt[:limit]
    if len(found) < 5:
        seen_keys = set()
        for t in found:
            key = (str(getattr(t, "title", "")).lower().strip(), getattr(t, "length", 0) // 5000)
            seen_keys.add(key)
        for t in await _one(source="scsearch"):
            key = (str(getattr(t, "title", "")).lower().strip(), getattr(t, "length", 0) // 5000)
            if key not in seen_keys:
                seen_keys.add(key)
                found.append(t)
            if len(found) >= limit:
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

    await player.set_filters(filters)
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

