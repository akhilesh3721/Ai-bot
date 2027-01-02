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
    prune_reconnect_locks,
    render_voice_status,
    schedule_empty_vc_autoplay_stop,
    spawn_bg_task,
    update_voice_status,
)
from .settings import (
    FALLBACK_LAVALINK_NODES,
    LAVALINK_NODES,
    LAVALINK_RECONNECT_COOLDOWN,
    LAVALINK_USE_PUBLIC_FALLBACK,
    _saved_settings,
    autoplay_enabled,
    persistent_247,
)

_PRIMARY_NODE_IDS = {f"{host}:{port}" for host, port, _password, _ssl in LAVALINK_NODES}
_node_health: dict[str, dict] = {}  # node.identifier -> health/cooldown/stats/flap tracking
_last_pool_sweep_at: float = 0.0
_bg_recovery_task: asyncio.Task | None = None
_NODE_MAX_COOLDOWN = 300.0
_FLAP_WINDOW_SECONDS = 180.0


def _node_id(node) -> str:
    if isinstance(node, str):
        return node
    return str(getattr(node, "identifier", None) or "unknown")


def _excluded_ids(exclude) -> set[str]:
    if exclude is None:
        return set()
    if isinstance(exclude, str):
        return {exclude}
    if hasattr(exclude, "identifier"):
        return {_node_id(exclude)}
    try:
        return {_node_id(n) for n in exclude if n is not None}
    except TypeError:
        return {_node_id(exclude)}


def _health_entry(node) -> dict:
    nid = _node_id(node)
    entry = _node_health.get(nid)
    if entry is None:
        entry = {
            "failures": 0,
            "cooldown_until": 0.0,
            "last_error": None,
            "last_ok_at": 0.0,
            "latency_ms": None,
            "stats": None,
            "stats_failures": 0,
            "source_cooldowns": {},
            "flap_times": [],
            "version": None,
            "dave_ok": None,
        }
        _node_health[nid] = entry
    return entry


def _recent_flap_count(entry: dict) -> int:
    now = time.monotonic()
    times = [t for t in (entry.get("flap_times") or []) if (now - t) < _FLAP_WINDOW_SECONDS]
    entry["flap_times"] = times
    return len(times)


def is_primary_node(node) -> bool:
    return _node_id(node) in _PRIMARY_NODE_IDS


def is_node_cooled_down(node) -> bool:
    if node is None:
        return True
    entry = _node_health.get(_node_id(node))
    if not entry:
        return False
    return time.monotonic() < float(entry.get("cooldown_until", 0.0) or 0.0)


def record_node_source_failure(node, source: str, reason: str, *, cooldown: float = 300.0):
    """Cool down a single broken source (e.g. scsearch) on a node without penalizing healthy
    sources (e.g. YouTube) on that same node."""
    if node is None or not source:
        return
    entry = _health_entry(node)
    sc = entry.setdefault("source_cooldowns", {})
    sc[str(source).lower()] = time.monotonic() + float(cooldown)
    entry["last_error"] = f"{source}: {reason}"[:140]


def is_node_source_cooled_down(node, source: str | None) -> bool:
    if node is None or not source:
        return False
    entry = _node_health.get(_node_id(node))
    if not entry:
        return False
    until = float((entry.get("source_cooldowns") or {}).get(str(source).lower(), 0.0) or 0.0)
    return time.monotonic() < until


def clear_node_health(node, *, preserve_flaps: bool = False):
    if node is None:
        return
    entry = _health_entry(node)
    flaps = _recent_flap_count(entry) if preserve_flaps else 0
    if not preserve_flaps:
        entry["flap_times"] = []
    # Don't wipe failure/cooldown history for a node actively flapping on reconnect.
    if flaps >= 2:
        entry["cooldown_until"] = max(float(entry.get("cooldown_until", 0.0) or 0.0), time.monotonic() + min(120.0, 20.0 * flaps))
        return
    entry["failures"] = 0
    entry["cooldown_until"] = 0.0
    entry["last_error"] = None


def record_node_success(node, *, latency_ms: float | None = None):
    if node is None:
        return
    entry = _health_entry(node)
    entry["failures"] = 0
    entry["cooldown_until"] = 0.0
    entry["last_error"] = None
    entry["last_ok_at"] = time.monotonic()
    if isinstance(latency_ms, (int, float)) and latency_ms >= 0:
        prev = entry.get("latency_ms")
        # Smooth EWMA so a single spike doesn't dominate ranking
        entry["latency_ms"] = round(float(latency_ms) if prev is None else (prev * 0.65 + float(latency_ms) * 0.35), 1)


def record_node_failure(node, reason: str, *, cooldown: float = 45.0, severe: bool = False, is_disconnect: bool = False):
    if node is None:
        return
    entry = _health_entry(node)
    if is_disconnect:
        entry.setdefault("flap_times", []).append(time.monotonic())
        _recent_flap_count(entry)
    failures = int(entry.get("failures", 0) or 0) + (2 if severe else 1)
    entry["failures"] = min(failures, 10)
    entry["last_error"] = str(reason or "error")[:140]
    if cooldown > 0:
        # Exponential backoff capped at _NODE_MAX_COOLDOWN
        duration = min(_NODE_MAX_COOLDOWN, float(cooldown) * (1.6 ** max(0, failures - 1)))
        entry["cooldown_until"] = max(float(entry.get("cooldown_until", 0.0) or 0.0), time.monotonic() + duration)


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


def _make_nodes(entries=None):
    source = LAVALINK_NODES if entries is None else entries
    scheme = lambda ssl: "https" if ssl else "http"
    nodes = []
    for host, port, password, ssl in source:
        kw = {
            "identifier": f"{host}:{port}",
            "uri": f"{scheme(ssl)}://{host}:{port}",
            "password": password,
        }
        try:
            node = wavelink.Node(**kw, retries=3)
        except TypeError:
            node = wavelink.Node(**kw)
        nodes.append(node)
    return nodes


def _connected_nodes():
    try:
        return [n for n in wavelink.Pool.nodes.values() if n.status is wavelink.NodeStatus.CONNECTED]
    except Exception:
        return []


def _healthy_connected_nodes(exclude=None):
    excluded = _excluded_ids(exclude)
    return [
        n for n in _connected_nodes()
        if _node_id(n) not in excluded and not is_node_cooled_down(n)
    ]


def node_health_snapshot(node) -> dict:
    """Safely extract live load/player/frame/failure metrics from a wavelink.Node."""
    nid = _node_id(node)
    entry = _node_health.get(nid) or {}
    now = time.monotonic()
    cooldown_left = max(0.0, float(entry.get("cooldown_until", 0.0) or 0.0) - now)
    info = {
        "id": nid,
        "players": None,
        "playing": None,
        "cpu_pct": None,
        "mem_pct": None,
        "frame_deficit": None,
        "frame_nulled": None,
        "failures": int(entry.get("failures", 0) or 0),
        "cooldown_left": round(cooldown_left, 1),
        "last_error": entry.get("last_error"),
        "latency_ms": entry.get("latency_ms"),
        "version": entry.get("version"),
        "dave_ok": entry.get("dave_ok"),
        "primary": nid in _PRIMARY_NODE_IDS,
        "score": 50.0,
    }
    stats = entry.get("stats") or getattr(node, "stats", None)
    try:
        if isinstance(stats, dict):
            info["players"] = stats.get("players")
            info["playing"] = stats.get("playing")
            cpu = stats.get("cpu") or {}
            load = cpu.get("lavalink_load")
            if load is None:
                load = cpu.get("system_load")
            if isinstance(load, (int, float)):
                info["cpu_pct"] = round(max(0.0, float(load)) * 100.0, 1)
            mem = stats.get("memory") or {}
            used = mem.get("used")
            alloc = mem.get("allocated") or mem.get("reservable")
            if isinstance(used, (int, float)) and isinstance(alloc, (int, float)) and alloc > 0:
                info["mem_pct"] = round(max(0.0, min(100.0, (used / alloc) * 100.0)), 1)
            frames = stats.get("frames") or {}
            info["frame_deficit"] = frames.get("deficit")
            info["frame_nulled"] = frames.get("nulled")
        elif stats is not None:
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
    flaps = _recent_flap_count(entry) if entry else 0
    info["flaps"] = flaps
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
    if info["latency_ms"] is not None:
        score += min(40.0, float(info["latency_ms"]) / 25.0)
    if info["failures"]:
        score += float(info["failures"]) * 25.0
    if flaps:
        score += float(flaps) * 60.0
    if cooldown_left > 0:
        score += 1000.0 + cooldown_left
    if info["dave_ok"] is False:
        score += 2000.0  # Lavalink < 4.2.0 cannot send DAVE E2EE audio to Discord
    if not info["primary"]:
        score += 5.0  # slight preference for user's primary nodes when healthy
    info["score"] = round(score, 2)
    return info


def ranked_connected_nodes(exclude=None, *, include_cooled_down: bool = True) -> list:
    """Return connected nodes sorted from healthiest to worst (cooled-down nodes last)."""
    _schedule_stats_refresh()
    excluded = _excluded_ids(exclude)
    candidates = [n for n in _connected_nodes() if _node_id(n) not in excluded]
    if not include_cooled_down:
        candidates = [n for n in candidates if not is_node_cooled_down(n)]
    return sorted(
        candidates,
        key=lambda n: (is_node_cooled_down(n), node_health_snapshot(n)["score"]),
    )


def best_connected_node(exclude=None, *, allow_cooled_down: bool = True):
    """Return the healthiest connected Lavalink node (lowest CPU/load/frame-loss/failure score)."""
    ranked = ranked_connected_nodes(exclude=exclude, include_cooled_down=allow_cooled_down)
    return ranked[0] if ranked else None


async def switch_player_node(player: LuffyPlayer, *, exclude=None, target=None):
    """Move an active player onto the healthiest alternative Lavalink node while preserving state.
    Returns (ok, message)."""
    current_node = getattr(player, "node", None)
    old_id = _node_id(current_node)
    excluded = _excluded_ids(exclude)
    if current_node is not None:
        excluded.add(old_id)
    if target is None:
        if len(_healthy_connected_nodes(exclude=excluded)) < 1:
            await ensure_lavalink_connected(allow_fallback=True, try_more=True)
        target = best_connected_node(exclude=excluded, allow_cooled_down=False)
        if target is None:
            target = best_connected_node(exclude=excluded, allow_cooled_down=True)
    if target is None:
        if current_node is not None:
            return False, f"No alternate Lavalink node is online right now (still on `{old_id}`)."
        return False, "No Lavalink node is online right now."

    new_id = _node_id(target)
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
                await asyncio.wait_for(player.seek(position), timeout=5)
            try:
                await apply_filters(player, only_if_needed=True)
            except Exception:
                pass
            if track is not None and not was_paused:
                from .player import _schedule_playback_watchdog
                _schedule_playback_watchdog(
                    player,
                    track,
                    guild=getattr(player, "guild", None),
                    channel=getattr(player, "channel", None),
                )
            record_node_success(target)
            snap = node_health_snapshot(target)
            cpu_bit = f" • CPU `{snap['cpu_pct']}%`" if snap["cpu_pct"] is not None else ""
            return True, f"Switched audio node `{old_id}` → **`{new_id}`**{cpu_bit}."
        except Exception as e:
            record_node_failure(target, f"switch_node: {e}", cooldown=30.0)
            print(f"[Music] switch_node failed ({old_id} -> {new_id}): {e!r}")

    # Fallback: reconnect cleanly on the healthiest alternate node and resume at the exact timestamp
    from .player import reconnect_player, resolve_track_on_node

    guild = getattr(player, "guild", None)
    channel = getattr(player, "channel", None)
    home = getattr(player, "home", None)
    if channel is None or guild is None:
        return False, f"Couldn't switch from `{old_id}` — not in a voice channel."
    new_player = await reconnect_player(
        guild,
        channel,
        home=home,
        old_player=player,
        exclude_nodes=excluded,
        preferred_node=target,
    )
    active_node = getattr(new_player, "node", None) or target
    if track is not None:
        start_pos = 0 if is_stream else position
        try:
            await new_player.play(track, start=start_pos, paused=was_paused)
        except Exception:
            alt_track = await resolve_track_on_node(track, active_node)
            if alt_track is None:
                raise
            await new_player.play(alt_track, start=start_pos, paused=was_paused)
    record_node_success(active_node)
    active_id = _node_id(active_node)
    return True, f"Reconnected audio `{old_id}` → **`{active_id}`** at `{position // 1000}s`."


async def _wait_node_ready(node, timeout: float = 4.0) -> bool:
    """Wavelink 3.5.x Pool.connect() returns once the WS handshake opens, before op=ready arrives
    and sets status=CONNECTED. Poll briefly for CONNECTED before calling a node failed."""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        status = getattr(node, "status", None)
        if status is wavelink.NodeStatus.CONNECTED:
            return True
        if status is wavelink.NodeStatus.DISCONNECTED:
            return False
        if time.monotonic() >= deadline:
            return getattr(node, "status", None) is wavelink.NodeStatus.CONNECTED
        await asyncio.sleep(0.1)


async def _connect_all(entries=None, *, skip_known=True, label: str = "primary", timeout: float = 8.0):
    """Tries every configured node on its own, so one dead host never blocks the others.
    Returns how many nodes from ``entries`` are connected afterwards. Existing pool nodes are
    reconnected separately (wavelink refuses Pool.connect for an identifier already in the Pool)."""
    known = set()
    try:
        known = set(wavelink.Pool.nodes.keys()) if skip_known else set()
    except Exception:
        pass
    target_ids = {f"{host}:{port}" for host, port, _pw, _ssl in (LAVALINK_NODES if entries is None else entries)}

    async def _one(node):
        try:
            await asyncio.wait_for(wavelink.Pool.connect(nodes=[node], client=bot, cache_capacity=None), timeout=timeout)
            if await _wait_node_ready(node, timeout=4.0):
                clear_node_health(node, preserve_flaps=True)
                print(f"✅ Lavalink {label} node connected: {node.identifier}")
            else:
                record_node_failure(node, "connect did not reach CONNECTED", cooldown=45.0)
                print(f"❌ Lavalink {label} node failed: {node.identifier} (status={getattr(node, 'status', None)})")
        except Exception as e:
            record_node_failure(node, str(e), cooldown=60.0)
            print(f"❌ Lavalink {label} node failed: {node.identifier} ({e})")

    todo = [n for n in _make_nodes(entries) if n.identifier not in known]
    if todo:
        await asyncio.gather(*(_one(n) for n in todo))
    return sum(1 for n in _connected_nodes() if _node_id(n) in target_ids)


async def connect_lavalink() -> bool:
    """Connect to configured primary Lavalink nodes at startup. If none connect and public
    fallback is enabled, automatically try FALLBACK_LAVALINK_NODES as a second tier.
    Returns True if at least one node is connected."""
    global _lavalink_connected
    count = await _connect_all(LAVALINK_NODES, label="primary")
    if count:
        _lavalink_connected = True
        print(f"✅ Lavalink ready: {count}/{len(LAVALINK_NODES)} primary node(s) connected")
        return True
    if LAVALINK_USE_PUBLIC_FALLBACK and FALLBACK_LAVALINK_NODES:
        print(f"[Music] Primary Lavalink node(s) unavailable — trying {len(FALLBACK_LAVALINK_NODES)} public fallback node(s)...")
        fb_count = await _connect_all(FALLBACK_LAVALINK_NODES, label="fallback")
        if fb_count or _connected_nodes():
            _lavalink_connected = True
            print(f"✅ Lavalink ready on fallback: {fb_count}/{len(FALLBACK_LAVALINK_NODES)} fallback node(s) connected ({len(_connected_nodes())} total online)")
            return True
    _lavalink_connected = False
    print("❌ No Lavalink node connected. Will retry the next time a music command is used.")
    return False


_lavalink_connected = False  # kept in sync by the node ready/closed listeners below
_lavalink_reconnect_lock = asyncio.Lock()


async def ensure_lavalink_connected(*, allow_fallback: bool = True, try_more: bool = False, force: bool = False) -> bool:
    """Called before music commands and during playback/search failover.
    Returns True if at least one node is connected; tries disconnected pool nodes, unadded primary
    nodes, and (when needed) public fallback nodes automatically."""
    global _lavalink_connected, _last_pool_sweep_at
    healthy = _healthy_connected_nodes()
    if healthy and not try_more:
        _lavalink_connected = True
        return True
    if try_more and len(healthy) >= 2:
        _lavalink_connected = True
        return True

    async with _lavalink_reconnect_lock:
        healthy = _healthy_connected_nodes()
        if healthy and not try_more:
            _lavalink_connected = True
            return True
        if try_more and len(healthy) >= 2:
            _lavalink_connected = True
            return True

        connected_before = _connected_nodes()
        now = time.monotonic()
        if (
            not force
            and not connected_before
            and _last_pool_sweep_at > 0
            and (now - _last_pool_sweep_at) < LAVALINK_RECONNECT_COOLDOWN
        ):
            return False
        _last_pool_sweep_at = now

        if not connected_before:
            print("[Music] No Lavalink node connected - retrying primary & fallback nodes...")
            _lavalink_connected = False
        elif not healthy:
            print("[Music] All connected Lavalink nodes are unhealthy/cooled down - bringing up backups...")
        else:
            print("[Music] Searching for backup Lavalink nodes...")

        # 1. Reconnect nodes already in wavelink's Pool.
        try:
            disconnected = [
                node for node in wavelink.Pool.nodes.values()
                if node.status is not wavelink.NodeStatus.CONNECTED
            ]
            if disconnected:
                await asyncio.wait_for(wavelink.Pool.reconnect(), timeout=10)
                await asyncio.gather(*(_wait_node_ready(n, timeout=2.5) for n in disconnected))
        except Exception as e:
            print(f"[Music] Lavalink pool reconnect failed: {e!r}")

        # 2. Connect any unadded primary nodes.
        await _connect_all(LAVALINK_NODES, skip_known=True, label="primary")

        # 3. If still no healthy node (or try_more wants a backup), activate public fallback tier.
        healthy = _healthy_connected_nodes()
        need_fallback = (not healthy) or (try_more and len(healthy) < 2)
        if need_fallback and allow_fallback and LAVALINK_USE_PUBLIC_FALLBACK and FALLBACK_LAVALINK_NODES:
            await _connect_all(FALLBACK_LAVALINK_NODES, skip_known=True, label="fallback")

        connected_after = _connected_nodes()
        _lavalink_connected = bool(connected_after)
        return _lavalink_connected


def _schedule_bg_recovery():
    global _bg_recovery_task
    if _bg_recovery_task is not None and not _bg_recovery_task.done():
        return

    async def _recover():
        try:
            await asyncio.sleep(1.5)
            await ensure_lavalink_connected(allow_fallback=True, try_more=True, force=False)
        except Exception as e:
            print(f"[Music] Background Lavalink recovery failed: {e!r}")

    try:
        _bg_recovery_task = asyncio.create_task(_recover())
    except RuntimeError:
        pass


def mark_node_dave_unsupported(node, reason: str):
    """Flag a Lavalink node as lacking Discord DAVE E2EE support (< 4.2.0 or close code 4017)."""
    if node is None:
        return
    entry = _health_entry(node)
    entry["dave_ok"] = False
    record_node_failure(node, reason, cooldown=300.0, severe=True)


def _parse_lavalink_version(ver_str: str) -> tuple[int, int, int] | None:
    import re
    m = re.match(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?", str(ver_str or ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


async def _check_node_version(node):
    fetch_ver = getattr(node, "fetch_version", None)
    if not callable(fetch_ver):
        return
    try:
        raw = await asyncio.wait_for(fetch_ver(), timeout=6.0)
        ver_str = str(getattr(raw, "version", raw) or "").strip()
        if not ver_str:
            return
        entry = _health_entry(node)
        entry["version"] = ver_str[:40]
        parsed = _parse_lavalink_version(ver_str)
        if parsed is None:
            return
        if parsed < (4, 2, 0):
            print(f"⚠️ Lavalink node '{_node_id(node)}' is {ver_str} (< 4.2.0 — no Discord DAVE E2EE audio!). Deprioritizing.")
            mark_node_dave_unsupported(node, f"Lavalink {ver_str} lacks DAVE (<4.2.0)")
        else:
            entry["dave_ok"] = True
    except Exception:
        pass


_STATS_REFRESH_TTL = 45.0
_SUPERVISOR_INTERVAL = 25.0
_STALL_THRESHOLD_SECONDS = 25.0
_QUEUE_STALL_THRESHOLD_SECONDS = 10.0
_RECOVERY_COOLDOWN_SECONDS = 45.0
_MAX_TRACK_RECOVERIES = 3
_supervisor_task: asyncio.Task | None = None
_guild_monitor: dict[int, dict] = {}
_recovery_in_flight: set[int] = set()


async def _refresh_node_stats(node, *, force: bool = False):
    """Fetch live load/player/frame stats via Lavalink REST /v4/stats (Wavelink 3.5.x has no
    Node.stats attribute and StatsEventPayload omits .node)."""
    fetch_stats = getattr(node, "fetch_stats", None)
    if not callable(fetch_stats):
        return
    entry = _health_entry(node)
    now = time.monotonic()
    if not force and (now - float(entry.get("stats_at", 0.0) or 0.0)) < _STATS_REFRESH_TTL:
        return
    entry["stats_at"] = now
    # Prune expired per-source cooldowns so dicts stay tiny over long uptimes.
    sc = entry.get("source_cooldowns")
    if isinstance(sc, dict):
        for k, until in list(sc.items()):
            if now >= float(until or 0.0):
                sc.pop(k, None)
    try:
        st = await asyncio.wait_for(fetch_stats(), timeout=5.0)
        cpu = getattr(st, "cpu", None)
        mem = getattr(st, "memory", None)
        frames = getattr(st, "frames", None)
        entry["stats"] = {
            "players": getattr(st, "players", None),
            "playing": getattr(st, "playing", None),
            "cpu": {
                "lavalink_load": getattr(cpu, "lavalink_load", None) if cpu is not None else None,
                "system_load": getattr(cpu, "system_load", None) if cpu is not None else None,
            },
            "memory": {
                "used": getattr(mem, "used", None) if mem is not None else None,
                "allocated": getattr(mem, "allocated", None) if mem is not None else None,
                "reservable": getattr(mem, "reservable", None) if mem is not None else None,
            },
            "frames": {
                "deficit": getattr(frames, "deficit", None) if frames is not None else None,
                "nulled": getattr(frames, "nulled", None) if frames is not None else None,
            },
        }
        entry["stats_failures"] = 0
    except Exception as e:
        fails = int(entry.get("stats_failures", 0) or 0) + 1
        entry["stats_failures"] = fails
        # After 3 consecutive REST timeouts/errors, treat even a "CONNECTED" WS as unhealthy (half-open TCP).
        if fails >= 3 and getattr(node, "status", None) is wavelink.NodeStatus.CONNECTED:
            print(f"⚠️ Lavalink node '{_node_id(node)}' failed {fails} health polls ({e!r}) — cooling down.")
            record_node_failure(node, f"health poll failed x{fails}", cooldown=45.0)


def _schedule_stats_refresh(*, force: bool = False):
    now = time.monotonic()
    for node in _connected_nodes():
        entry = _health_entry(node)
        if force or (now - float(entry.get("stats_at", 0.0) or 0.0)) >= _STATS_REFRESH_TTL:
            spawn_bg_task(_refresh_node_stats(node, force=force))


def _monitor_entry(guild_id: int) -> dict:
    m = _guild_monitor.get(guild_id)
    if m is None:
        m = {
            "track_key": None,
            "last_pos": 0,
            "last_advanced_at": 0.0,
            "queue_stalled_at": 0.0,
            "last_recovery_at": 0.0,
            "recoveries": 0,
        }
        _guild_monitor[guild_id] = m
    return m


def is_guild_recovering(guild_id: int | None) -> bool:
    return guild_id is not None and int(guild_id) in _recovery_in_flight


async def advance_stalled_queue(player: LuffyPlayer, *, reason: str = "queue stalled", max_skips: int = 3) -> bool:
    """Kickstart a non-empty queue that stopped advancing after a track ended/failed/dropped.
    Tries up to ``max_skips`` queued tracks before giving up so one bad track never kills the queue."""
    from .player import _get_reconnect_lock, safe_start_playback

    guild = getattr(player, "guild", None)
    if guild is None:
        return False
    gid = guild.id
    if gid in _recovery_in_flight or _get_reconnect_lock(gid).locked():
        return False
    channel = getattr(player, "channel", None)
    if channel is None:
        return False
    _recovery_in_flight.add(gid)
    try:
        for _ in range(max_skips):
            live = getattr(guild, "voice_client", None) or player
            if getattr(live, "playing", False) or getattr(live, "paused", False):
                return True
            if live.queue.is_empty:
                return False
            next_track = None
            saved_mode = getattr(live.queue, "mode", None)
            async with live.queue_lock:
                if getattr(live, "playing", False) or getattr(live, "paused", False):
                    return True
                if live.queue.is_empty:
                    return False
                if saved_mode is wavelink.QueueMode.loop:
                    live.queue.mode = wavelink.QueueMode.normal
                next_track = live.queue.get()
            title = str(getattr(next_track, "title", None) or "Unknown track")[:80]
            print(f"[Music] Advancing stalled queue in guild {gid} ({reason}) -> '{title}'.")
            try:
                live, _ = await safe_start_playback(
                    live,
                    next_track,
                    guild=guild,
                    channel=getattr(live, "channel", None) or channel,
                    home=getattr(live, "home", None),
                )
                return True
            except Exception as e:
                print(f"[Music] Stalled queue track '{title}' failed ({e!r}) — trying next queued track.")
                if saved_mode is not None and live.queue.is_empty:
                    live.queue.mode = saved_mode
                continue
        return False
    finally:
        _recovery_in_flight.discard(gid)


async def recover_active_player(
    player: LuffyPlayer,
    reason: str,
    *,
    exclude_node=None,
    resume_position: bool = True,
    force: bool = False,
) -> bool:
    """Reconnect a broken/stalled/disconnected active player onto the healthiest live Lavalink node,
    preserving queue, history, mode, volume, filters, and resuming the active track at its timestamp."""
    from .player import _get_reconnect_lock, _track_identity, reconnect_player, resolve_track_on_node, safe_start_playback

    guild = getattr(player, "guild", None)
    if guild is None:
        return False
    gid = guild.id
    if gid in _recovery_in_flight or _get_reconnect_lock(gid).locked():
        return False
    if not has_human_listeners(player):
        return False

    mon = _monitor_entry(gid)
    now = time.monotonic()
    if not force and mon["last_recovery_at"] > 0 and (now - mon["last_recovery_at"]) < _RECOVERY_COOLDOWN_SECONDS:
        return False

    track = getattr(player, "current", None)
    track_key = _track_identity(track) if track is not None else None
    if track_key is not None and mon["track_key"] == track_key and mon["recoveries"] >= _MAX_TRACK_RECOVERIES and not force:
        return False

    channel = getattr(player, "channel", None)
    if channel is None:
        return False
    home = getattr(player, "home", None)
    was_paused = bool(getattr(player, "paused", False))
    pos = max(0, int(getattr(player, "position", 0) or 0))
    if track_key is not None and mon["track_key"] == track_key and pos == 0:
        pos = max(0, int(mon.get("last_pos", 0) or 0))
    is_stream = bool(getattr(track, "is_stream", False)) if track is not None else False
    queue_has_items = not getattr(getattr(player, "queue", None), "is_empty", True)

    if track is None and not queue_has_items:
        return False

    _recovery_in_flight.add(gid)
    mon["last_recovery_at"] = now
    if track_key is not None:
        if mon["track_key"] != track_key:
            mon["track_key"] = track_key
            mon["recoveries"] = 0
        mon["recoveries"] = int(mon.get("recoveries", 0) or 0) + 1

    try:
        print(f"[Music] Auto-recovering player in guild {gid} ({reason})...")
        await ensure_lavalink_connected(allow_fallback=True, try_more=True, force=True)
        # Re-check human listeners & voice state after awaiting node recovery.
        active = getattr(guild, "voice_client", None)
        if active is not None and active is not player:
            return False
        if not has_human_listeners(player):
            return False

        alt_nodes = ranked_connected_nodes(exclude=exclude_node, include_cooled_down=False)
        target_node = alt_nodes[0] if alt_nodes else None
        excl = exclude_node if alt_nodes else None
        new_player = await reconnect_player(
            guild,
            channel,
            home=home,
            old_player=player,
            exclude_nodes=excl,
            preferred_node=target_node,
        )
        if track is not None and not was_paused:
            start_ms = 0 if (is_stream or not resume_position) else pos
            # If the track is near its very end (< 3s left), advance instead of replaying a stub.
            dur = int(getattr(track, "length", 0) or 0)
            if not is_stream and dur > 0 and start_ms >= max(0, dur - 3000) and queue_has_items:
                _recovery_in_flight.discard(gid)
                return await advance_stalled_queue(new_player, reason="track finished during recovery")
            try:
                new_player, _ = await safe_start_playback(
                    new_player,
                    track,
                    guild=guild,
                    channel=channel,
                    home=home,
                    start_ms=start_ms,
                )
            except Exception:
                alt_track = await resolve_track_on_node(track, getattr(new_player, "node", None))
                if alt_track is None:
                    raise
                new_player, _ = await safe_start_playback(
                    new_player,
                    alt_track,
                    guild=guild,
                    channel=channel,
                    home=home,
                    start_ms=start_ms,
                )
            mon["last_pos"] = start_ms
            mon["last_advanced_at"] = time.monotonic()
            mon["queue_stalled_at"] = 0.0
            record_node_success(getattr(new_player, "node", None))
            return True
        if track is None and queue_has_items and not was_paused:
            _recovery_in_flight.discard(gid)
            return await advance_stalled_queue(new_player, reason=reason)
        return True
    except Exception as e:
        print(f"[Music] Auto-recovery failed in guild {gid} ({reason}): {e!r}")
        if track is not None and queue_has_items:
            _recovery_in_flight.discard(gid)
            return await advance_stalled_queue(getattr(guild, "voice_client", None) or player, reason="recovery fallback")
        return False
    finally:
        _recovery_in_flight.discard(gid)


def _prune_runtime_state(active_guild_ids: set[int]):
    prune_reconnect_locks(active_guild_ids)
    for gid in list(_guild_monitor.keys()):
        if gid not in active_guild_ids:
            _guild_monitor.pop(gid, None)
    try:
        from .events import _last_error_notice, ERROR_NOTICE_COOLDOWN
        now = time.monotonic()
        for gid, ts in list(_last_error_notice.items()):
            if (now - float(ts or 0.0)) > ERROR_NOTICE_COOLDOWN * 10:
                _last_error_notice.pop(gid, None)
    except Exception:
        pass
    try:
        from ..events import _blocked_notice_at, _BLOCKED_NOTICE_COOLDOWN
        now = time.monotonic()
        for uid, ts in list(_blocked_notice_at.items()):
            if (now - float(ts or 0.0)) > _BLOCKED_NOTICE_COOLDOWN * 5:
                _blocked_notice_at.pop(uid, None)
    except Exception:
        pass


async def _music_supervisor_once():
    """One tick of the long-uptime music health supervisor."""
    from .player import _is_server_voice_disconnected, _track_identity
    from ..songgame import guessing_active

    now = time.monotonic()
    # Keep retrying dead/unhealthy pools automatically even without user commands.
    if not _healthy_connected_nodes():
        await ensure_lavalink_connected(allow_fallback=True, try_more=True, force=False)
    else:
        _schedule_stats_refresh()

    guilds = getattr(bot, "guilds", ()) or ()
    active_guild_ids: set[int] = set()
    for guild in guilds:
        gid = getattr(guild, "id", None)
        if gid is None:
            continue
        player = getattr(guild, "voice_client", None)
        if player is None:
            continue
        active_guild_ids.add(gid)
        if guessing_active.get(gid) or gid in _recovery_in_flight:
            continue
        if not has_human_listeners(player):
            continue

        track = getattr(player, "current", None)
        playing = bool(getattr(player, "playing", False))
        paused = bool(getattr(player, "paused", False))
        queue = getattr(player, "queue", None)
        queue_non_empty = queue is not None and len(queue) > 0
        mon = _monitor_entry(gid)

        if paused:
            mon["last_advanced_at"] = now
            mon["queue_stalled_at"] = 0.0
            continue

        # Case 1: Active track marked stale / disconnected / Lavalink lost voice / position frozen mid-song.
        if track is not None and (playing or getattr(player, "_needs_fresh_voice", False)):
            tkey = _track_identity(track)
            pos = max(0, int(getattr(player, "position", 0) or 0))
            is_stream = bool(getattr(track, "is_stream", False))
            if mon["track_key"] != tkey:
                mon["track_key"] = tkey
                mon["last_pos"] = pos
                mon["last_advanced_at"] = now
                mon["recoveries"] = 0
            elif pos > mon["last_pos"] + 250:
                mon["last_pos"] = pos
                mon["last_advanced_at"] = now
                mon["recoveries"] = 0
            elif pos < mon["last_pos"]:
                # User seeked backwards or track restarted cleanly.
                mon["last_pos"] = pos
                mon["last_advanced_at"] = now

            node = getattr(player, "node", None)
            node_dead = node is None or getattr(node, "status", None) is not wavelink.NodeStatus.CONNECTED
            needs_fresh = bool(getattr(player, "_needs_fresh_voice", False))
            vc_dropped = not getattr(player, "connected", False)
            reason = None
            if node_dead:
                reason = "Lavalink node disconnected mid-track"
            elif vc_dropped:
                reason = "voice client dropped mid-track"
            elif needs_fresh:
                reason = getattr(player, "_last_voice_issue", None) or "voice session invalidated"
            elif await _is_server_voice_disconnected(player):
                reason = "Lavalink voice socket disconnected"
            elif not is_stream and mon["last_advanced_at"] > 0 and (now - mon["last_advanced_at"]) >= _STALL_THRESHOLD_SECONDS:
                reason = f"playback position frozen at {pos // 1000}s for {int(now - mon['last_advanced_at'])}s"

            if reason:
                spawn_bg_task(recover_active_player(player, reason, exclude_node=node))
                continue

        # Case 2: Queue has songs waiting, nothing is playing or paused, and it stays stalled >= 10s.
        if not playing and not paused and queue_non_empty:
            if not mon["queue_stalled_at"]:
                mon["queue_stalled_at"] = now
            elif (now - mon["queue_stalled_at"]) >= _QUEUE_STALL_THRESHOLD_SECONDS:
                mon["queue_stalled_at"] = now
                if getattr(player, "_needs_fresh_voice", False) or not getattr(player, "connected", False):
                    spawn_bg_task(recover_active_player(player, "stalled player with queued tracks", exclude_node=getattr(player, "node", None)))
                else:
                    spawn_bg_task(advance_stalled_queue(player, reason="supervisor detected stopped queue"))
        else:
            mon["queue_stalled_at"] = 0.0

    _prune_runtime_state(active_guild_ids)


def start_music_supervisor():
    """Start the single long-uptime background music health supervisor loop (idempotent)."""
    global _supervisor_task
    if _supervisor_task is not None and not _supervisor_task.done():
        return

    async def _loop():
        while True:
            try:
                await asyncio.sleep(_SUPERVISOR_INTERVAL)
                await _music_supervisor_once()
            except asyncio.CancelledError:
                return
            except Exception as e:
                print(f"[Music] Supervisor tick error: {e!r}")

    _supervisor_task = spawn_bg_task(_loop())


@bot.listen()
async def on_wavelink_node_ready(payload: wavelink.NodeReadyEventPayload):
    global _lavalink_connected
    _lavalink_connected = True
    resumed = getattr(payload, "resumed", False)
    clear_node_health(payload.node, preserve_flaps=True)
    if not resumed:
        _mark_node_players_stale(payload.node, "node restarted (unresumed)")
        # Automatically resume active players that lost their session during an unresumed restart.
        for guild in getattr(bot, "guilds", ()) or ():
            player = getattr(guild, "voice_client", None)
            if player is None or getattr(player, "node", None) is not payload.node:
                continue
            if getattr(player, "paused", False) or not has_human_listeners(player):
                continue
            has_work = getattr(player, "current", None) is not None or not getattr(getattr(player, "queue", None), "is_empty", True)
            if has_work:
                spawn_bg_task(recover_active_player(player, "node restarted (unresumed)", exclude_node=None, resume_position=True))
    flaps = _recent_flap_count(_health_entry(payload.node))
    flap_note = f", flaps={flaps}" if flaps >= 2 else ""
    print(f"✅ Lavalink node ready: {payload.node.identifier} (resumed: {resumed}{flap_note})")
    spawn_bg_task(_check_node_version(payload.node))
    spawn_bg_task(_refresh_node_stats(payload.node, force=True))


@bot.listen()
async def on_wavelink_node_disconnected(payload):
    global _lavalink_connected
    node = getattr(payload, "node", None)
    nid = _node_id(node)
    record_node_failure(node, "node disconnected", cooldown=30.0, severe=True, is_disconnect=True)
    _lavalink_connected = bool(_connected_nodes())
    _mark_node_players_stale(node, "node disconnected")
    print(
        f"⚠️ Lavalink node disconnected: {nid}"
        + ("" if _lavalink_connected else " - no nodes left, attempting fallback recovery.")
    )
    if not _healthy_connected_nodes():
        _schedule_bg_recovery()
    # Immediately fail over active guilds on the dropped node onto healthy backups (preserving track & queue).
    from .cmd_lyrics import stop_live
    for guild in getattr(bot, "guilds", ()) or ():
        player = getattr(guild, "voice_client", None)
        if player is None:
            continue
        pnode = getattr(player, "node", None)
        if node is not None and pnode is not None and pnode is not node and _node_id(pnode) != nid:
            continue
        stop_live(guild.id)
        if getattr(player, "paused", False) or not has_human_listeners(player):
            continue
        has_work = getattr(player, "current", None) is not None or not getattr(getattr(player, "queue", None), "is_empty", True)
        if has_work:
            spawn_bg_task(recover_active_player(player, f"node disconnected ({nid})", exclude_node=node, resume_position=True))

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
