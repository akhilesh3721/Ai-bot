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
    spawn_bg_task,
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
    guild = getattr(player, "guild", None)
    if guild is None:
        return
    active_vc = getattr(guild, "voice_client", None)
    if active_vc is not None and active_vc is not player:
        return  # stale event from an already-replaced player during failover
    guild_id = guild.id
    cancel_idle_disconnect(guild_id)
    player._last_idle_at = None
    if has_human_listeners(player):
        cancel_empty_vc_timer(guild_id)
    elif is_autoplay_active(player, guild_id):
        # Do not reset an existing countdown, so consecutive 3-min tracks still stop after 10 min empty.
        schedule_empty_vc_autoplay_stop(player, reset=False)

    filter_task = spawn_bg_task(apply_filters(player, only_if_needed=True))

    async def _await_filters():
        if filter_task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(filter_task), timeout=7.0)
        except Exception as e:
            print(f"[Music] apply_filters failed: {e}")

    if guessing_active.get(guild_id):
        await _await_filters()
        return  # minigame round in progress - don't spoil the title/artist

    track = (
        getattr(payload, "original", None)
        or getattr(player, "current", None)
        or getattr(payload, "track", None)
    )
    if track is None:
        await _await_filters()
        return
    title = str(getattr(track, "title", None) or "Unknown track")

    # Start rendering/posting the card immediately; voice status and filter updates run alongside it.
    card_task = spawn_bg_task(send_now_playing(player, track))
    await _await_filters()
    await update_voice_status(player, render_voice_status(player, track=track))
    if auto_lyrics_enabled.get(guild_id) and getattr(player, "home", None) is not None:
        spawn_bg_task(send_auto_lyrics(player, track))
    try:
        recent_tracks[guild_id].append({
            "title": title,
            "uri": getattr(track, "uri", None),
            "duration": "Live" if getattr(track, "is_stream", False) else format_duration(getattr(track, "length", 0) or 0),
            "requester": str(track_requester(track) or "Autoplay"),
        })
    except Exception as e:
        print(f"[Music] recent_tracks append failed: {e!r}")
    if card_task is not None:
        try:
            await card_task
        except Exception as e:
            import traceback
            print(f"[Music] on_wavelink_track_start error: {e!r}")
            traceback.print_exc()


async def _ensure_queue_advances(player: LuffyPlayer, guild, reason: str):
    """After a track ends with songs still queued, wait briefly for Wavelink's auto-advance;
    if it silently stalled (common on public nodes after long uptime), kick it forward."""
    from .node import advance_stalled_queue, is_guild_recovering
    try:
        await asyncio.sleep(2.5)
    except asyncio.CancelledError:
        return
    live = getattr(guild, "voice_client", None)
    if live is None or live is not player or not getattr(live, "connected", False):
        return
    if guessing_active.get(guild.id) or is_guild_recovering(guild.id):
        return
    if getattr(live, "playing", False) or getattr(live, "paused", False):
        return
    if not getattr(live, "queue", None) or live.queue.is_empty:
        return
    if not has_human_listeners(live):
        return
    await advance_stalled_queue(live, reason=f"track_end ({reason})")


@bot.listen()
async def on_wavelink_track_end(payload: wavelink.TrackEndEventPayload):
    player: LuffyPlayer = payload.player
    if not player:
        return
    guild = getattr(player, "guild", None)
    if guild is None:
        return
    active_vc = getattr(guild, "voice_client", None)
    if active_vc is not None and active_vc is not player:
        return
    reason = str(getattr(payload, "reason", "") or "").lower()
    if reason == "replaced":
        return  # track swap (playnext, ambience, SoundCloud fallback) — don't flash ENDED or schedule idle leave
    guild_id = guild.id
    cancel_now_playing_updates(guild_id)
    stop_live(guild_id)
    mode = player.queue.mode
    history = getattr(player.queue, "history", None)
    if reason == "load_failed" and not player.queue.is_empty and not getattr(player, "paused", False):
        spawn_bg_task(_ensure_queue_advances(player, guild, reason))
        return
    if mode is wavelink.QueueMode.loop:
        loaded = getattr(player.queue, "_loaded", None)
        if loaded is not None or not player.queue.is_empty:
            if not player.playing and not player.paused and reason != "stopped":
                spawn_bg_task(_ensure_queue_advances(player, guild, reason))
            return
    elif mode is wavelink.QueueMode.loop_all and (
        not player.queue.is_empty or (history is not None and len(history) > 0)
    ):
        if not player.queue.is_empty and not player.playing and not player.paused and reason != "stopped":
            spawn_bg_task(_ensure_queue_advances(player, guild, reason))
        return  # loop-all will replay history; a new track_start refreshes the card
    if not player.queue.is_empty and not player.playing and not player.paused and reason not in ("stopped", "cleanup"):
        # Safety net: if Wavelink fails to auto-play the next queued track, resume it after 2.5s.
        spawn_bg_task(_ensure_queue_advances(player, guild, reason))
        return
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
    guild = getattr(player, "guild", None)
    guild_id = getattr(guild, "id", None)
    if guild_id is None:
        return
    print(f"[Music] Track exception on '{title}': {payload.exception}")
    cancel_now_playing_updates(guild_id)
    stop_live(guild_id)

    failed_node = getattr(player, "node", None)
    from .node import (
        ensure_lavalink_connected,
        ranked_connected_nodes,
        record_node_failure,
        record_node_success,
    )
    from .player import _same_track, reconnect_player, resolve_track_on_node, safe_start_playback, search_track

    record_node_failure(failed_node, f"track exception: {payload.exception}", cooldown=30.0)

    def _still_same_session(active_player) -> bool:
        if active_player is None or not getattr(active_player, "connected", False):
            return False
        if getattr(guild, "voice_client", None) is not active_player:
            return False
        cur = getattr(active_player, "current", None)
        return cur is None or _same_track(cur, track)

    if not _is_fallback(track):
        # 1. Try replaying the exact song on an alternate healthy Lavalink node first (beats IP bans/login walls).
        try:
            await ensure_lavalink_connected(allow_fallback=True, try_more=True)
            if not _still_same_session(player):
                return
            alt_nodes = ranked_connected_nodes(exclude=failed_node, include_cooled_down=False)
            for alt_node in alt_nodes[:2]:
                alt_track = await resolve_track_on_node(track, alt_node)
                if not _still_same_session(player):
                    return
                if alt_track is None:
                    continue
                alt_track.extras = {"requester": track_requester(track), "fallback": True}
                target_channel = getattr(player, "channel", None)
                if target_channel is None:
                    break
                player = await reconnect_player(
                    guild,
                    target_channel,
                    home=getattr(player, "home", None),
                    old_player=player,
                    exclude_nodes=failed_node,
                    preferred_node=alt_node,
                )
                player, _ = await safe_start_playback(
                    player,
                    alt_track,
                    guild=guild,
                    channel=target_channel,
                    home=getattr(player, "home", None),
                )
                record_node_success(getattr(player, "node", None))
                alt_id = getattr(getattr(player, "node", None), "identifier", "backup node")
                await _notify_home(
                    player,
                    f"{EMOJI['warn_anim']} **{title[:80]}** failed on `{getattr(failed_node, 'identifier', 'node')}` — switched to `{alt_id}`.",
                )
                return
        except Exception as e:
            print(f"[Music] Alternate-node track recovery failed: {e!r}")

        # 2. Fall back to SoundCloud across ranked healthy nodes (often works when YouTube blocks playback).
        try:
            query = f"{title} {getattr(track, 'author', '') or ''}".strip()
            alt = await search_track(query, preferred_node=getattr(player, "node", None), source_only="scsearch")
            # Re-check after awaiting search so we never hijack a track the user switched to or stopped.
            if not _still_same_session(player):
                return
            if alt is not None and not isinstance(alt, wavelink.Playlist):
                alt.extras = {"requester": track_requester(track), "fallback": True}
                try:
                    target_channel = getattr(player, "channel", None)
                    if target_channel is not None:
                        player, _ = await safe_start_playback(
                            player,
                            alt,
                            guild=guild,
                            channel=target_channel,
                            home=getattr(player, "home", None),
                        )
                    else:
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
        started_next = False
        for _ in range(3):
            if player.queue.is_empty or not getattr(player, "connected", False):
                break
            next_track = None
            try:
                async with player.queue_lock:
                    if player.queue.mode is wavelink.QueueMode.loop:
                        player.queue.mode = wavelink.QueueMode.normal
                    next_track = player.queue.get()
                target_channel = getattr(player, "channel", None)
                if target_channel is not None:
                    player, _ = await safe_start_playback(
                        player,
                        next_track,
                        guild=guild,
                        channel=target_channel,
                        home=getattr(player, "home", None),
                    )
                else:
                    await player.play(next_track, paused=False)
                await _notify_home(player, f"{EMOJI['warn_anim']} **{title[:80]}** failed to play - skipping to **{str(getattr(next_track, 'title', 'next track'))[:80]}**.")
                started_next = True
                break
            except Exception as e:
                print(f"[Music] Failed to start next track after exception: {e!r}")
                continue
        if not started_next:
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
    track = getattr(payload, "track", None)
    threshold = getattr(payload, "threshold", getattr(payload, "threshold_ms", None))
    title = getattr(track, "title", None) or "Unknown track"
    node = getattr(player, "node", None)
    guild = getattr(player, "guild", None)
    from .node import node_health_snapshot, ranked_connected_nodes, record_node_failure, switch_player_node
    from .player import _same_track

    record_node_failure(node, f"track stuck ({threshold}ms)", cooldown=35.0)
    snap = node_health_snapshot(node) if node is not None else {"id": "unknown", "cpu_pct": None}
    cpu_bit = f", cpu={snap['cpu_pct']}%" if snap["cpu_pct"] is not None else ""
    print(f"[Music] Track stuck: {title} (threshold {threshold}ms, node={snap['id']}{cpu_bit})")

    if (
        guild is not None
        and getattr(guild, "voice_client", None) is player
        and track is not None
        and not _is_fallback(track)
        and ranked_connected_nodes(exclude=node, include_cooled_down=False)
    ):
        try:
            ok, msg = await switch_player_node(player, exclude=node)
            if ok:
                await _notify_home(player, f"{EMOJI['warn_anim']} **{title[:80]}** got stuck — {msg}")
                return
        except Exception as e:
            print(f"[Music] Node switch on stuck track failed: {e!r}")

    if guild is not None and getattr(guild, "voice_client", None) is not player:
        return
    if track is not None and getattr(player, "current", None) is not None and not _same_track(player.current, track):
        return
    await _notify_home(
        player,
        f"{EMOJI['warn_anim']} **{title[:80]}** got stuck on `{snap['id']}` — skipping...",
    )
    try:
        await player.skip()
    except Exception as e:
        print(f"[Music] Failed to skip stuck track: {e}")


async def _recover_from_dave_error(player: LuffyPlayer, failed_node):
    guild = getattr(player, "guild", None)
    channel = getattr(player, "channel", None)
    track = getattr(player, "current", None)
    if guild is None or channel is None:
        return
    from .node import ensure_lavalink_connected, ranked_connected_nodes, record_node_success
    from .player import _same_track, reconnect_player, resolve_track_on_node, safe_start_playback

    try:
        await ensure_lavalink_connected(allow_fallback=True, try_more=True)
        if getattr(guild, "voice_client", None) is not player:
            return
        alt_nodes = ranked_connected_nodes(exclude=failed_node, include_cooled_down=False)
        if not alt_nodes:
            await _notify_home(
                player,
                f"{EMOJI['warn_anim']} Audio node `{getattr(failed_node, 'identifier', 'node')}` doesn't support Discord DAVE voice encryption (error 4017) and no backup node is available.",
            )
            return
        target = alt_nodes[0]
        pos = max(0, int(getattr(player, "position", 0) or 0))
        is_stream = bool(getattr(track, "is_stream", False)) if track else False
        was_paused = bool(getattr(player, "paused", False))
        new_player = await reconnect_player(
            guild,
            channel,
            home=getattr(player, "home", None),
            old_player=player,
            exclude_nodes=failed_node,
            preferred_node=target,
        )
        if track is not None and not was_paused and _same_track(track, getattr(player, "current", None)):
            alt_track = await resolve_track_on_node(track, getattr(new_player, "node", None)) or track
            new_player, _ = await safe_start_playback(
                new_player,
                alt_track,
                guild=guild,
                channel=channel,
                home=getattr(player, "home", None),
                start_ms=0 if is_stream else pos,
            )
        record_node_success(getattr(new_player, "node", None))
        await _notify_home(
            new_player,
            f"{EMOJI['warn_anim']} Switched from `{getattr(failed_node, 'identifier', 'node')}` (DAVE/4017 unsupported) to **`{getattr(getattr(new_player, 'node', None), 'identifier', 'backup')}`**.",
        )
    except Exception as e:
        print(f"[Music] DAVE (4017) failover failed: {e!r}")


@bot.listen()
async def on_wavelink_websocket_closed(payload):
    """Discord voice websocket closures (e.g. 4006 invalid session, 4009 timeout, 4015 server crash,
    4017 DAVE E2EE required) leave the player silent/zombie. Flag it and auto-recover active playback."""
    player: LuffyPlayer = getattr(payload, "player", None)
    if player is None:
        return
    code = getattr(payload, "code", None)
    by_remote = getattr(payload, "by_remote", None)
    reason = getattr(payload, "reason", None)
    if code == 1000 and not by_remote:
        return
    guild = getattr(player, "guild", None)
    active = getattr(guild, "voice_client", None) if guild is not None else None
    if active is not None and active is not player:
        return  # stale close event from an already-replaced player during reconnect
    guild_id = getattr(guild, "id", "unknown")
    node = getattr(player, "node", None)
    if code == 4017:
        print(f"[Music] Voice websocket closed with 4017 (DAVE E2EE required) on node '{getattr(node, 'identifier', 'unknown')}' for guild {guild_id} — penalizing node and failing over.")
        from .node import mark_node_dave_unsupported
        mark_node_dave_unsupported(node, "voice ws 4017 (DAVE required)")
        mark_player_needs_fresh_voice(player, "DAVE E2EE required (4017)")
        if guild is not None:
            spawn_bg_task(_recover_from_dave_error(player, node))
        return
    print(f"[Music] Voice websocket closed for guild {guild_id} (code={code}, by_remote={by_remote}, reason={reason!r}) — marking for fresh reconnect.")
    if code in (4006, 4009, 4015, 4021, 1006):
        from .node import record_node_failure, recover_active_player
        record_node_failure(node, f"voice ws closed ({code})", cooldown=20.0)
        mark_player_needs_fresh_voice(player, f"voice websocket closed ({code})")
        has_work = getattr(player, "current", None) is not None or not getattr(getattr(player, "queue", None), "is_empty", True)
        if guild is not None and has_work and not getattr(player, "paused", False) and has_human_listeners(player):
            spawn_bg_task(recover_active_player(player, f"voice ws closed ({code})", exclude_node=node, resume_position=True))
            return
    else:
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

