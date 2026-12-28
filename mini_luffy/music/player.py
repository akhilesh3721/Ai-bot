import asyncio
import discord
import wavelink

from .settings import MUSIC_IDLE_TIMEOUT, guild_effect, guild_pitch, guild_speed, idle_disconnect_tasks, persistent_247


class LuffyPlayer(wavelink.Player):
    """Adds a 'home' text channel (for now-playing messages) on top of wavelink's Player."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.home: discord.abc.Messageable | None = None
        self._now_playing_message = None
        self.queue_lock = asyncio.Lock()
        self._filters_active = False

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
        async def _undo():
            _rollback()
        await _under_lock(_undo)
        return False, f"Couldn't play the previous track: {e}"
    title = str(getattr(previous, "title", None) or "Unknown track")[:100]
    return True, f"Playing previous track: **{title}**"


def cancel_idle_disconnect(guild_id):
    task = idle_disconnect_tasks.pop(guild_id, None)
    if task:
        task.cancel()

VOICE_STATUS_IDLE = "** 🎶 Waiting for song requests **"

async def update_voice_status(player: LuffyPlayer, text: str):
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
            await update_voice_status(player, VOICE_STATUS_IDLE)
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

