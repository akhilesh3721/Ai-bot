import asyncio
import wavelink

from ..core import bot
from .player import LuffyPlayer
from .settings import LAVALINK_NODES, _saved_settings, autoplay_enabled, persistent_247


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
            await asyncio.wait_for(wavelink.Pool.connect(nodes=[node], client=bot, cache_capacity=None), timeout=12)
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
                await asyncio.wait_for(wavelink.Pool.reconnect(), timeout=45)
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
    print(f"✅ Lavalink node ready: {payload.node.identifier} (resumed: {payload.resumed})")


@bot.listen()
async def on_wavelink_node_disconnected(payload):
    global _lavalink_connected
    _lavalink_connected = bool(_connected_nodes())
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
            player = await voice_channel.connect(cls=LuffyPlayer)
            player.autoplay = (
                wavelink.AutoPlayMode.enabled if autoplay_enabled[guild_id] else wavelink.AutoPlayMode.partial
            )
            print(f"🔁 Restored 24/7 voice connection for guild {guild_id} (queue was not restored - re-play as needed)")
        except Exception as e:
            print(f"Failed to reconnect for 24/7 restore in guild {guild_id}: {e}")
