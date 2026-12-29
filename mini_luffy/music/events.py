import asyncio
import time

import wavelink

from ..core import bot
from .card import cancel_now_playing_updates, disable_now_playing, send_now_playing
from .player import (
    LuffyPlayer,
    VOICE_STATUS_IDLE,
    apply_filters,
    cancel_empty_vc_timer,
    cancel_idle_disconnect,
    format_duration,
    has_human_listeners,
    is_autoplay_active,
    mark_player_needs_fresh_voice,
    render_voice_status,
    schedule_empty_vc_autoplay_stop,
    schedule_idle_disconnect,
    track_requester,
    update_voice_status,
)
from .views import recent_tracks
from .cmd_lyrics import send_auto_lyrics, stop_live
from .settings import auto_lyrics_enabled
from ..songgame import guessing_active
from ..config import EMOJI


@bot.listen()
async def on_wavelink_track_start(payload: wavelink.TrackStartEventPayload):
    player: LuffyPlayer = payload.player
    if not player:
        return
    cancel_idle_disconnect(player.guild.id)
    player._last_idle_at = None
    if has_human_listeners(player):
        cancel_empty_vc_timer(player.guild.id)
    elif is_autoplay_active(player, player.guild.id):
        # Do not reset an existing countdown, so consecutive 3-min tracks still stop after 10 min empty.
        schedule_empty_vc_autoplay_stop(player, reset=False)

    filter_task = asyncio.create_task(apply_filters(player, only_if_needed=True))

    if guessing_active.get(player.guild.id):
        try:
            await filter_task
        except Exception as e:
            print(f"[Music] apply_filters failed: {e}")
        return  # minigame round in progress - don't spoil the title/artist

    # Voice-channel status first and on its own, so a card/send problem can never skip it.
    # (Discord shows the ** markers literally, giving the bold-looking "** Now Playing: ... **" style.)
    # TrackStartEventPayload.track is a freshly decoded copy from Lavalink (no requester extras,
    # and not the same object as player.current). Prefer the original Playable so requester info
    # survives and send_now_playing()'s current-track guard doesn't abort every automatic card.
    track = (
        getattr(payload, "original", None)
        or getattr(player, "current", None)
        or getattr(payload, "track", None)
    )
    if track is None:
        try:
            await filter_task
        except Exception as e:
            print(f"[Music] apply_filters failed: {e}")
        return
    title = str(getattr(track, "title", None) or "Unknown track")

    # Start rendering/posting the card immediately; voice status and filter updates run alongside it.
    card_task = asyncio.create_task(send_now_playing(player, track))
    try:
        await filter_task
    except Exception as e:
        print(f"[Music] apply_filters failed: {e}")
    await update_voice_status(player, render_voice_status(player, track=track))
    if auto_lyrics_enabled.get(player.guild.id) and getattr(player, "home", None) is not None:
        asyncio.create_task(send_auto_lyrics(player, track))
    try:
        recent_tracks[player.guild.id].append({
            "title": title,
            "uri": getattr(track, "uri", None),
            "duration": "Live" if getattr(track, "is_stream", False) else format_duration(getattr(track, "length", 0) or 0),
            "requester": str(track_requester(track) or "Autoplay"),
        })
    except Exception as e:
        print(f"[Music] recent_tracks append failed: {e!r}")
    try:
        await card_task
    except Exception as e:
        import traceback
        print(f"[Music] on_wavelink_track_start error: {e!r}")
        traceback.print_exc()

@bot.listen()
async def on_wavelink_track_end(payload: wavelink.TrackEndEventPayload):
    player: LuffyPlayer = payload.player
    if not player:
        return
    reason = str(getattr(payload, "reason", "") or "").lower()
    if reason == "replaced":
        return  # track swap (playnext, ambience, SoundCloud fallback) — don't flash ENDED or schedule idle leave
    guild_id = player.guild.id
    cancel_now_playing_updates(guild_id)
    stop_live(guild_id)
    mode = player.queue.mode
    history = getattr(player.queue, "history", None)
    if mode is wavelink.QueueMode.loop:
        # Natural end: wavelink replays the same loaded track. Force-skip clears
        # _loaded and either advances through queued items or stops if none remain.
        loaded = getattr(player.queue, "_loaded", None)
        if loaded is not None or not player.queue.is_empty:
            return
    elif mode is wavelink.QueueMode.loop_all and (
        not player.queue.is_empty or (history is not None and len(history) > 0)
    ):
        return  # loop-all will replay history; a new track_start refreshes the card
    if player.queue.is_empty and not player.playing and not player.paused:
        player._last_idle_at = time.monotonic()
        if player.autoplay != wavelink.AutoPlayMode.enabled:
            await update_voice_status(player, render_voice_status(player, idle=True))
        elif not has_human_listeners(player):
            schedule_empty_vc_autoplay_stop(player, reset=False)
        await disable_now_playing(guild_id, ended_label="ENDED", player=player)
        schedule_idle_disconnect(player)


_last_error_notice = {}  # guild_id -> monotonic time of the last "track failed" message (Discord rate limits)
ERROR_NOTICE_COOLDOWN = 30

def _is_fallback(track):
    extras = getattr(track, "extras", None)
    if extras is None:
        return False
    if isinstance(extras, dict):
        return bool(extras.get("fallback"))
    return bool(getattr(extras, "fallback", False))

async def _notify_home(player, text):
    """Posts at most one failure notice per cooldown so a run of bad tracks can't get the bot rate limited."""
    now = time.monotonic()
    if not player.home or now - _last_error_notice.get(player.guild.id, 0) < ERROR_NOTICE_COOLDOWN:
        return
    _last_error_notice[player.guild.id] = now
    try:
        await player.home.send(text)
    except Exception as e:
        print(f"[Music] Couldn't send failure notice: {e!r}")

@bot.listen()
async def on_wavelink_track_exception(payload: wavelink.TrackExceptionEventPayload):
    player: LuffyPlayer = payload.player
    if not player:
        return
    track = payload.track
    title = getattr(track, "title", None) or "Unknown track"
    guild_id = player.guild.id
    print(f"[Music] Track exception on '{title}': {payload.exception}")
    cancel_now_playing_updates(guild_id)
    stop_live(guild_id)

    # YouTube often refuses server IPs ("This video requires login"). Instead of dropping the song,
    # find the same song on SoundCloud once and play that.
    from .player import _same_track
    if not _is_fallback(track):
        try:
            query = f"{title} {getattr(track, 'author', '') or ''}".strip()
            found = await asyncio.wait_for(wavelink.Playable.search(query, source="scsearch"), timeout=12)
            # Re-check after awaiting search so we never hijack a track the user switched to or stopped.
            if not getattr(player, "connected", False):
                return
            cur = getattr(player, "current", None)
            if cur is not None and not _same_track(cur, track):
                return
            alt = None
            if found and not isinstance(found, wavelink.Playlist):
                if isinstance(found, (list, tuple)):
                    alt = found[0] if found else None
                else:
                    alt = found
            if alt is not None and not isinstance(alt, wavelink.Playlist):
                alt.extras = {"requester": track_requester(track), "fallback": True}
                try:
                    await player.play(alt, paused=False)
                except Exception:
                    try:
                        async with player.queue_lock:
                            player.queue.put_at(0, alt)
                    except Exception:
                        pass
                    raise
                await _notify_home(player, f"{EMOJI['warn_anim']} **{title[:80]}** was blocked on YouTube - playing a SoundCloud version instead.")
                return
        except Exception as e:
            print(f"[Music] SoundCloud fallback failed: {e!r}")

    if not getattr(player, "connected", False):
        return
    if not player.queue.is_empty:
        next_track = None
        try:
            async with player.queue_lock:
                if player.queue.mode is wavelink.QueueMode.loop:
                    player.queue.mode = wavelink.QueueMode.normal
                next_track = player.queue.get()
            await player.play(next_track, paused=False)
            await _notify_home(player, f"{EMOJI['warn_anim']} **{title[:80]}** failed to play - skipping to **{next_track.title[:80]}**.")
        except Exception as e:
            if next_track is not None:
                try:
                    async with player.queue_lock:
                        player.queue.put_at(0, next_track)
                except Exception:
                    pass
            print(f"[Music] Failed to recover after track exception: {e}")
            await _notify_home(player, f"{EMOJI['cross']} That track failed and I couldn't start the next one.")
    else:
        player._last_idle_at = time.monotonic()
        await _notify_home(player, f"{EMOJI['cross']} **{title[:80]}** failed to play and the queue is empty.")
        try:
            await update_voice_status(player, render_voice_status(player, idle=True))
        except Exception:
            pass
        await disable_now_playing(guild_id, ended_label="ENDED", player=player)
        schedule_idle_disconnect(player)


@bot.listen()
async def on_wavelink_track_stuck(payload: wavelink.TrackStuckEventPayload):
    player: LuffyPlayer = payload.player
    if not player:
        return
    threshold = getattr(payload, "threshold", getattr(payload, "threshold_ms", None))
    title = getattr(getattr(payload, "track", None), "title", None) or "Unknown track"
    node = getattr(player, "node", None)
    from .node import node_health_snapshot
    snap = node_health_snapshot(node) if node is not None else {"id": "unknown", "cpu_pct": None}
    cpu_bit = f", cpu={snap['cpu_pct']}%" if snap["cpu_pct"] is not None else ""
    print(f"[Music] Track stuck: {title} (threshold {threshold}ms, node={snap['id']}{cpu_bit})")
    await _notify_home(
        player,
        f"{EMOJI['warn_anim']} **{title[:80]}** got stuck on `{snap['id']}` — skipping...",
    )
    try:
        await player.skip()
    except Exception as e:
        print(f"[Music] Failed to skip stuck track: {e}")


@bot.listen()
async def on_wavelink_websocket_closed(payload):
    """Discord voice websocket closures (e.g. 4006 invalid session, 4009 timeout, 4015 server crash)
    leave the player in a zombie state that looks 'connected' and 'playing' with no audio. Flag it
    so the next ,play transparently reconnects with a fresh Discord voice session."""
    player: LuffyPlayer = getattr(payload, "player", None)
    if player is None:
        return
    code = getattr(payload, "code", None)
    by_remote = getattr(payload, "by_remote", None)
    reason = getattr(payload, "reason", None)
    if code == 1000 and not by_remote:
        return
    guild = getattr(player, "guild", None)
    guild_id = getattr(guild, "id", "unknown")
    print(f"[Music] Voice websocket closed for guild {guild_id} (code={code}, by_remote={by_remote}, reason={reason!r}) — marking for fresh reconnect.")
    mark_player_needs_fresh_voice(player, f"voice websocket closed ({code})")
    if guild is not None and not getattr(player, "playing", False):
        player._last_idle_at = time.monotonic()


@bot.listen()
async def on_wavelink_inactive_player(payload):
    """Track when wavelink considers a player inactive (e.g. 24/7 idle) so the next ,play refreshes it."""
    player: LuffyPlayer = payload if isinstance(payload, LuffyPlayer) else getattr(payload, "player", None)
    if player is None:
        return
    player._last_idle_at = time.monotonic()
    guild = getattr(player, "guild", None)
    if guild is not None and is_autoplay_active(player, guild.id) and not has_human_listeners(player):
        schedule_empty_vc_autoplay_stop(player, reset=False)

