import asyncio
import time
import wavelink

from ..core import bot
from .player import (
    LuffyPlayer,
    apply_filters,
    connect_fresh_player,
    has_human_listeners,
    mark_player_needs_fresh_voice,
    render_voice_status,
    schedule_empty_vc_autoplay_stop,
    update_voice_status,
)
from .settings import LAVALINK_NODES, _saved_settings, autoplay_enabled, persistent_247


def _mark_node_players_stale(node, reason: str):
    """Mark any active guild voice player bound to ``node`` so the next ,play reconnects cleanly."""
    try:
        guilds = getattr(bot, "guilds", ()) or ()
    except Exception:
        return
    for guild in guilds:
        player = getattr(guild, "voice_client", None)
        if player is None:
            continue
        pnode = getattr(player, "node", None)
        if node is None or pnode is None or pnode is node or getattr(pnode, "identifier", None) == getattr(node, "identifier", object()):
            mark_player_needs_fresh_voice(player, reason)


def _make_nodes():
    scheme = lambda ssl: "https" if ssl else "http"
    return [
        wavelink.Node(identifier=f"{host}:{port}", uri=f"{scheme(ssl)}://{host}:{port}", password=password)
        for host, port, password, ssl in LAVALINK_NODES
    ]

def _connected_nodes():
    try:
        return [n for n in wavelink.Pool.nodes.values() if n.status is wavelink.NodeStatus.CONNECTED]
    except Exception:
        return []


def node_health_snapshot(node) -> dict:
    """Safely extract live load/player/frame metrics from a wavelink.Node."""
    info = {
        "id": getattr(node, "identifier", "unknown"),
        "players": None,
        "playing": None,
        "cpu_pct": None,
        "mem_pct": None,
        "frame_deficit": None,
        "frame_nulled": None,
        "score": 50.0,
    }
    stats = getattr(node, "stats", None)
    if stats is None:
        return info
    try:
        info["players"] = getattr(stats, "players", None)
        info["playing"] = getattr(stats, "playing", None)
        cpu = getattr(stats, "cpu", None)
        if cpu is not None:
            load = getattr(cpu, "lavalink_load", None)
            if load is None:
                load = getattr(cpu, "system_load", None)
            if isinstance(load, (int, float)):
                info["cpu_pct"] = round(max(0.0, float(load)) * 100.0, 1)
        mem = getattr(stats, "memory", None)
        if mem is not None:
            used = getattr(mem, "used", None)
            alloc = getattr(mem, "allocated", None) or getattr(mem, "reservable", None)
            if isinstance(used, (int, float)) and isinstance(alloc, (int, float)) and alloc > 0:
                info["mem_pct"] = round(max(0.0, min(100.0, (used / alloc) * 100.0)), 1)
        frames = getattr(stats, "frames", None)
        if frames is not None:
            info["frame_deficit"] = getattr(frames, "deficit", None)
            info["frame_nulled"] = getattr(frames, "nulled", None)
    except Exception:
        pass
    # Lower score = healthier node for smooth stutter-free audio
    score = 0.0
    if info["cpu_pct"] is not None:
        score += info["cpu_pct"] * 1.4
    if info["playing"] is not None:
        score += float(info["playing"]) * 1.2
    if info["mem_pct"] is not None:
        score += info["mem_pct"] * 0.25
    if info["frame_deficit"]:
        score += float(info["frame_deficit"]) * 0.5
    if info["frame_nulled"]:
        score += float(info["frame_nulled"]) * 0.8
    info["score"] = round(score, 2)
    return info


def best_connected_node(exclude=None):
    """Return the healthiest connected Lavalink node (lowest CPU/load/frame-loss score)."""
    candidates = [n for n in _connected_nodes() if exclude is None or n is not exclude]
    if not candidates:
        return None
    return min(candidates, key=lambda n: node_health_snapshot(n)["score"])


async def switch_player_node(player: LuffyPlayer):
    """Move an active player onto the healthiest alternative Lavalink node while preserving state.
    Returns (ok, message)."""
    current_node = getattr(player, "node", None)
    old_id = getattr(current_node, "identifier", "unknown")
    if len(_connected_nodes()) < 2:
        try:
            disconnected = [
                n for n in wavelink.Pool.nodes.values()
                if n.status is not wavelink.NodeStatus.CONNECTED
            ]
            if disconnected:
                await asyncio.wait_for(wavelink.Pool.reconnect(), timeout=10)
        except Exception:
            pass
        await _connect_all(skip_known=True)
    target = best_connected_node(exclude=current_node)
    if target is None:
        if current_node is not None:
            return False, f"No alternate Lavalink node is online right now (still on `{old_id}`)."
        return False, "No Lavalink node is online right now."

    new_id = getattr(target, "identifier", "unknown")
    track = getattr(player, "current", None)
    position = max(0, int(getattr(player, "position", 0) or 0))
    is_stream = bool(getattr(track, "is_stream", False)) if track else False
    was_paused = bool(getattr(player, "paused", False))
    vol = int(getattr(player, "volume", 100) or 100)

    # Prefer wavelink's native switch_node when available (seamless move without dropping VC)
    if hasattr(player, "switch_node"):
        try:
            await asyncio.wait_for(player.switch_node(target), timeout=10)
            if track is not None and not is_stream and abs(int(getattr(player, "position", 0) or 0) - position) > 4000:
                await player.seek(position)
            snap = node_health_snapshot(target)
            cpu_bit = f" • CPU `{snap['cpu_pct']}%`" if snap["cpu_pct"] is not None else ""
            return True, f"Switched audio node `{old_id}` → **`{new_id}`**{cpu_bit}."
        except Exception as e:
            print(f"[Music] switch_node failed ({old_id} -> {new_id}): {e!r}")

    # Fallback: reconnect cleanly on the healthiest node and resume at the exact timestamp
    channel = getattr(player, "channel", None)
    home = getattr(player, "home", None)
    saved_queue = list(getattr(player, "queue", ()) or ())
    saved_mode = getattr(getattr(player, "queue", None), "mode", None)
    saved_autoplay = getattr(player, "autoplay", None)
    if channel is None:
        return False, f"Couldn't switch from `{old_id}` — not in a voice channel."
    try:
        await player.disconnect(force=True)
    except TypeError:
        try:
            await player.disconnect()
        except Exception:
            pass
    except Exception:
        pass
    await asyncio.sleep(0.35)
    new_player = await connect_fresh_player(channel)
    new_player.home = home
    if saved_mode is not None:
        new_player.queue.mode = saved_mode
    if saved_autoplay is not None:
        new_player.autoplay = saved_autoplay
    for queued in saved_queue:
        new_player.queue.put(queued)
    try:
        await new_player.set_volume(vol)
    except Exception:
        pass
    try:
        await apply_filters(new_player, only_if_needed=True)
    except Exception as e:
        print(f"[Music] Reapply filters after node switch failed: {e!r}")
    if track is not None:
        await new_player.play(track, start=0 if is_stream else position, paused=was_paused)
    active_id = getattr(getattr(new_player, "node", None), "identifier", new_id)
    return True, f"Reconnected audio `{old_id}` → **`{active_id}`** at `{position // 1000}s`."


async def _connect_all(skip_known=True):
    """Tries every configured node on its own, so one dead host never blocks the others.
    Returns how many are connected afterwards. Existing pool nodes are reconnected separately
    (wavelink refuses Pool.connect for an identifier already in the Pool)."""
    known = set()
    try:
        known = set(wavelink.Pool.nodes.keys()) if skip_known else set()
    except Exception:
        pass

    async def _one(node):
        try:
            await asyncio.wait_for(wavelink.Pool.connect(nodes=[node], client=bot, cache_capacity=None), timeout=8)
            if node.status is wavelink.NodeStatus.CONNECTED:
                print(f"✅ Lavalink node connected: {node.identifier}")
            else:
                print(f"❌ Lavalink node failed: {node.identifier}")
        except Exception as e:
            print(f"❌ Lavalink node failed: {node.identifier} ({e})")

    todo = [n for n in _make_nodes() if n.identifier not in known]
    await asyncio.gather(*(_one(n) for n in todo))
    return len(_connected_nodes())


async def connect_lavalink():
    """Connect to every configured Lavalink node at startup. Never blocks boot - if none connect,
    ensure_lavalink_connected() retries the next time music is used."""
    count = await _connect_all()
    if count:
        print(f"✅ Lavalink ready: {count}/{len(LAVALINK_NODES)} node(s) connected")
    else:
        print("❌ No Lavalink node connected. Will retry the next time a music command is used.")


_lavalink_connected = False  # kept in sync by the node ready/closed listeners below
_lavalink_reconnect_lock = asyncio.Lock()

async def ensure_lavalink_connected() -> bool:
    """Called before any music command runs. True if at least one node is alive; otherwise retries
    all nodes (public ones often come back) so the bot doesn't need a restart."""
    global _lavalink_connected
    if _connected_nodes():
        return True

    async with _lavalink_reconnect_lock:
        if _connected_nodes():
            return True
        print("[Music] No Lavalink node connected - retrying all nodes...")
        _lavalink_connected = False
        # Nodes that were once connected stay in wavelink's Pool; reconnect those first.
        try:
            disconnected = [
                node for node in wavelink.Pool.nodes.values()
                if node.status is not wavelink.NodeStatus.CONNECTED
            ]
            if disconnected:
                await asyncio.wait_for(wavelink.Pool.reconnect(), timeout=12)
        except Exception as e:
            print(f"[Music] Lavalink pool reconnect failed: {e!r}")
        if _connected_nodes():
            _lavalink_connected = True
            return True
        if await _connect_all(skip_known=True) == 0:
            return False
        _lavalink_connected = True
        return True

@bot.listen()
async def on_wavelink_node_ready(payload: wavelink.NodeReadyEventPayload):
    global _lavalink_connected
    _lavalink_connected = True
    resumed = getattr(payload, "resumed", False)
    if not resumed:
        _mark_node_players_stale(payload.node, "node restarted (unresumed)")
    print(f"✅ Lavalink node ready: {payload.node.identifier} (resumed: {resumed})")


@bot.listen()
async def on_wavelink_node_disconnected(payload):
    global _lavalink_connected
    _lavalink_connected = bool(_connected_nodes())
    _mark_node_players_stale(getattr(payload, "node", None), "node disconnected")
    print("⚠️ A Lavalink node disconnected" + ("" if _lavalink_connected else " - no nodes left, will reconnect on next music command."))

async def restore_music_state():
    """Called once on startup. Only auto-rejoins voice for guilds that had 24/7 mode on -
    otherwise the bot would randomly pop into voice channels after every redeploy. The queue
    itself isn't restored (Wavelink tracks aren't trivially JSON-serializable) - just the
    connection and your effect/speed/DJ/fairplay settings."""
    if not await ensure_lavalink_connected():
        print("[Music] Skipping 24/7 restore - no Lavalink node is connected.")
        return
    for guild_id, is_247 in list(persistent_247.items()):
        if not is_247:
            continue
        guild = bot.get_guild(guild_id)
        if not guild or guild.voice_client is not None:
            continue
        data = _saved_settings.get(str(guild_id), {})
        if not isinstance(data, dict):
            continue
        voice_channel_id = data.get("voice_channel_id")
        voice_channel = guild.get_channel(voice_channel_id) if voice_channel_id else None
        if not voice_channel:
            continue
        try:
            player = await connect_fresh_player(voice_channel)
            player.autoplay = (
                wavelink.AutoPlayMode.enabled if autoplay_enabled[guild_id] else wavelink.AutoPlayMode.partial
            )
            player._last_idle_at = time.monotonic()
            await update_voice_status(player, render_voice_status(player, idle=True))
            if autoplay_enabled[guild_id] and not has_human_listeners(player):
                schedule_empty_vc_autoplay_stop(player, reset=False)
            print(f"🔁 Restored 24/7 voice connection for guild {guild_id} (queue was not restored - re-play as needed)")
        except Exception as e:
            print(f"Failed to reconnect for 24/7 restore in guild {guild_id}: {e}")
