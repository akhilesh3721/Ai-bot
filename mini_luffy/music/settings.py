import math
import os
from collections import defaultdict

from ..config import OWNER_ID
from ..core import bot
from ..store import load_int_keys, load_json, save_json
from ..config import EMOJI


# --- MUSIC (Wavelink / Lavalink) ---
# Needs a running Lavalink node (see LAVALINK_* below). Audio is decoded by Lavalink, so no ffmpeg is needed here.

def _env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")

LAVALINK_HOST = os.getenv("LAVALINK_HOST", "lavalink.aeroxdevs.in")
LAVALINK_PORT = os.getenv("LAVALINK_PORT", "25665")
LAVALINK_PASSWORD = os.getenv("LAVALINK_PASSWORD", "aeroxdevs")
# Older deployments used LAVALINK_SECURE; accept either spelling.
LAVALINK_SSL = _env_bool("LAVALINK_SSL", _env_bool("LAVALINK_SECURE", False))

# Public nodes come and go, so the bot connects to ALL of these and uses whichever is alive (wavelink picks
# the least-loaded connected node for each new player). Override with LAVALINK_NODES in .env:
#   LAVALINK_NODES=host:port:password:ssl,host2:port:password:ssl
# Bracketed IPv6 hosts such as [::1]:2333:pass:true are supported as well.
# If LAVALINK_HOST or LAVALINK_NODES is set, ONLY your nodes are used (the public list is just a last-resort default).
DEFAULT_LAVALINK_NODES = [
    # Verified live DAVE-capable (Lavalink >= 4.2.0) public nodes (tested 2026-12-30):
    ("lavalink.serenetia.com", 443, "BatuManaBisa", True),       # v4.4.51 — YouTube + SoundCloud
    ("freelavalinkvinster.in", 443, "youshallnotpass", True),    # v4.3.0 — YouTube + SoundCloud
    ("lavalink-free.cratehost.in", 443, "https://cratehost.in", True),  # v4.3.0 — YouTube
    ("lavalink.naig.me", 443, "naig1229", True),                 # v4.2.2 — YouTube
]

def _split_node_entry(chunk):
    """Parse host:port:password[:ssl] while tolerating IPv6 hosts and colons in passwords."""
    if chunk.startswith("["):
        end = chunk.find("]")
        if end == -1 or len(chunk) < end + 2 or chunk[end + 1] != ":":
            return None
        host = chunk[1:end]
        rest = chunk[end + 2:]
    else:
        host, sep, rest = chunk.partition(":")
        if not sep:
            return None
    port_str, sep, remainder = rest.partition(":")
    if not sep:
        return None
    try:
        port = int(port_str)
        if not 1 <= port <= 65535:
            return None
    except ValueError:
        return None
    # Optional trailing :ssl flag. Password itself may contain colons, so only peel a
    # trailing boolean-looking token when there is still a non-empty password before it.
    password = remainder
    ssl = port == 443
    if ":" in remainder:
        head, _, tail = remainder.rpartition(":")
        if head and tail.strip().lower() in ("1", "0", "true", "false", "yes", "no"):
            password = head
            ssl = tail.strip().lower() in ("1", "true", "yes")
    if not host or not password:
        return None
    return host, port, password, ssl

LAVALINK_USE_PUBLIC_FALLBACK = _env_bool("LAVALINK_USE_PUBLIC_FALLBACK", True)


def parse_lavalink_nodes():
    nodes = []
    raw = os.getenv("LAVALINK_NODES", "").strip()
    for chunk in filter(None, (c.strip() for c in raw.split(","))):
        parsed = _split_node_entry(chunk)
        if parsed is None:
            print(f"[Music] Ignoring bad LAVALINK_NODES entry: {chunk!r} (want host:port:password[:ssl])")
            continue
        nodes.append(parsed)
    if os.getenv("LAVALINK_HOST"):
        try:
            port = int(LAVALINK_PORT)
        except (TypeError, ValueError):
            port = 25665
        nodes.insert(0, (LAVALINK_HOST, port, LAVALINK_PASSWORD, LAVALINK_SSL))
    if not nodes:  # nothing configured at all: fall back to the (often dead) public list
        nodes = list(DEFAULT_LAVALINK_NODES)
    seen, out = set(), []
    for n in nodes:
        if (n[0], n[1]) not in seen:
            seen.add((n[0], n[1]))
            out.append(n)
    return out


def _build_fallback_nodes(primary_nodes):
    seen = {(n[0], n[1]) for n in primary_nodes}
    out = []
    for n in DEFAULT_LAVALINK_NODES:
        if (n[0], n[1]) not in seen:
            seen.add((n[0], n[1]))
            out.append(n)
    return out


LAVALINK_NODES = parse_lavalink_nodes()
FALLBACK_LAVALINK_NODES = _build_fallback_nodes(LAVALINK_NODES)
# ^ Defaults point at a PUBLIC/shared node found in a community server - this is a temporary
# bridge for testing only. Swap to your own self-hosted node via env vars as soon as it's ready;
# the password above is public knowledge to anyone in that server.
# When custom primary nodes are configured and ALL of them go down/fail, FALLBACK_LAVALINK_NODES
# are activated automatically unless LAVALINK_USE_PUBLIC_FALLBACK=false.

MUSIC_IDLE_TIMEOUT = 300  # auto-leave after 5 min of nothing playing
EMPTY_VC_AUTOPLAY_TIMEOUT = 600  # stop autoplay after 10 min with no human in voice
STALE_IDLE_RECONNECT_SECONDS = 300  # legacy constant; idle 24/7 sessions only reconnect on actual issues/failures
LAVALINK_RECONNECT_COOLDOWN = 15  # seconds between full dead-pool retry sweeps

DJ_ROLE_FILE = "dj_roles.json"

def load_dj_roles():
    roles = {}
    for guild_id, role_id in load_int_keys(DJ_ROLE_FILE).items():
        if isinstance(role_id, bool):
            continue
        try:
            roles[guild_id] = int(role_id)
        except (TypeError, ValueError):
            continue
    return roles

def save_dj_roles():
    save_json(DJ_ROLE_FILE, dj_roles)

dj_roles = load_dj_roles()  # guild_id -> role_id

def has_dj_permission(member):
    if getattr(member, "id", None) == OWNER_ID:
        return True
    perms = getattr(member, "guild_permissions", None)
    if getattr(perms, "manage_guild", False):
        return True
    guild = getattr(member, "guild", None)
    if guild is None:
        return False
    role_id = dj_roles.get(guild.id)
    if role_id is None:
        return True  # no DJ role configured for this server - controls are open to everyone
    return any(getattr(r, "id", None) == role_id for r in (getattr(member, "roles", None) or ()))

async def dj_check(ctx):
    if has_dj_permission(ctx.author):
        return True
    role_id = dj_roles.get(ctx.guild.id) if getattr(ctx, "guild", None) else None
    role = ctx.guild.get_role(role_id) if role_id and ctx.guild else None
    role_name = role.mention if role else "the DJ role"
    await ctx.send(f"{EMOJI['cross']} You need {role_name} (or Manage Server) to control music.")
    return False

SONGREQUEST_FILE = "songrequest_channels.json"

def load_songrequest_channels():
    channels = {}
    for guild_id, data in load_int_keys(SONGREQUEST_FILE).items():
        if not isinstance(data, dict):
            continue
        try:
            channel_id = int(data.get("channel_id"))
        except (TypeError, ValueError):
            continue
        try:
            message_id = int(data.get("message_id"))
        except (TypeError, ValueError):
            message_id = None
        cleaned = {"channel_id": channel_id}
        if message_id is not None:
            cleaned["message_id"] = message_id
        channels[guild_id] = cleaned
    return channels

def save_songrequest_channels():
    save_json(SONGREQUEST_FILE, songrequest_channels)

songrequest_channels = load_songrequest_channels()  # guild_id -> {"channel_id": int, "message_id": int}

MUSIC_SETTINGS_FILE = "music_settings.json"

VALID_EFFECTS = {"bassboost", "treble", "karaoke", "tremolo", "vibrato", "8d", "rotation", "nightcore", "vaporwave"}


def _finite_float(value, default, low=None, high=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    if low is not None and number < low:
        number = low
    if high is not None and number > high:
        number = high
    return number


def load_music_settings():
    data = load_json(MUSIC_SETTINGS_FILE)
    return data if isinstance(data, dict) else {}

_saved_settings = {}
now_playing_views = {}              # guild_id -> active MusicControlView
idle_disconnect_tasks = {}          # guild_id -> asyncio.Task
empty_vc_tasks = {}                 # guild_id -> asyncio.Task (10 min empty-VC autoplay cutoff)

DEFAULT_VC_STATUS_PLAYING = "** Now Playing: {title} **"
DEFAULT_VC_STATUS_IDLE = "** 🎶 Waiting for song requests **"

guild_effect = defaultdict(lambda: None)  # guild_id -> active filter preset name or None
guild_speed = defaultdict(lambda: 1.0)
guild_pitch = defaultdict(float)
fairplay_enabled = defaultdict(bool)
persistent_247 = defaultdict(bool)
autoplay_enabled = defaultdict(bool)  # guild_id -> whether autoplay should be re-enabled on next connect
vc_status_playing = defaultdict(lambda: None)  # guild_id -> custom template string or None
vc_status_idle = defaultdict(lambda: None)     # guild_id -> custom template string or None
vc_status_enabled = defaultdict(lambda: True)  # guild_id -> whether auto VC status updates are enabled
auto_lyrics_enabled = defaultdict(bool)        # guild_id -> auto-send live synced lyrics on track start
controls_visible = defaultdict(bool)           # guild_id -> show expanded transport controls on Now Playing card

def save_music_settings():
    state = {}
    all_guild_ids = set(
        list(guild_effect.keys()) + list(guild_speed.keys()) + list(guild_pitch.keys())
        + list(fairplay_enabled.keys()) + list(persistent_247.keys()) + list(autoplay_enabled.keys())
        + list(vc_status_playing.keys()) + list(vc_status_idle.keys()) + list(vc_status_enabled.keys())
        + list(auto_lyrics_enabled.keys()) + list(controls_visible.keys())
    )
    try:
        all_guild_ids.update(g.id for g in bot.guilds if g.voice_client is not None)
    except Exception:
        pass
    for guild_id in all_guild_ids:
        guild_obj = bot.get_guild(guild_id)
        vc = getattr(guild_obj, "voice_client", None) if guild_obj else None
        channel_id = vc.channel.id if vc and getattr(vc, "channel", None) else None
        state[str(guild_id)] = {
            "effect": guild_effect[guild_id],
            "speed": guild_speed[guild_id],
            "pitch": guild_pitch[guild_id],
            "fairplay": bool(fairplay_enabled[guild_id]),
            "247": bool(persistent_247[guild_id]),
            "autoplay": bool(autoplay_enabled[guild_id]),
            "voice_channel_id": channel_id,
            "vc_status_playing": vc_status_playing[guild_id],
            "vc_status_idle": vc_status_idle[guild_id],
            "vc_status_enabled": bool(vc_status_enabled[guild_id]),
            "auto_lyrics": bool(auto_lyrics_enabled[guild_id]),
            "controls_visible": bool(controls_visible[guild_id]),
        }
    _saved_settings.clear()
    _saved_settings.update(state)
    try:
        save_json(MUSIC_SETTINGS_FILE, state)
    except Exception as e:
        print(f"Failed to save music settings: {e}")

_saved_settings = load_music_settings()
if not isinstance(_saved_settings, dict):
    _saved_settings = {}
for _gid, _data in list(_saved_settings.items()):
    try:
        _gid = int(_gid)
    except (TypeError, ValueError):
        continue
    if not isinstance(_data, dict):
        continue
    effect = _data.get("effect")
    guild_effect[_gid] = effect if isinstance(effect, str) and effect in VALID_EFFECTS else None
    guild_speed[_gid] = _finite_float(_data.get("speed", 1.0), 1.0, 0.5, 2.0)
    guild_pitch[_gid] = _finite_float(_data.get("pitch", 0), 0.0, -12.0, 12.0)
    fairplay_enabled[_gid] = _data.get("fairplay") is True
    persistent_247[_gid] = _data.get("247") is True
    autoplay_enabled[_gid] = _data.get("autoplay") is True
    _vp = _data.get("vc_status_playing")
    vc_status_playing[_gid] = _vp[:400] if isinstance(_vp, str) and _vp.strip() else None
    _vi = _data.get("vc_status_idle")
    vc_status_idle[_gid] = _vi[:400] if isinstance(_vi, str) and _vi.strip() else None
    vc_status_enabled[_gid] = _data.get("vc_status_enabled") is not False
    auto_lyrics_enabled[_gid] = _data.get("auto_lyrics") is True
    controls_visible[_gid] = _data.get("controls_visible") is True
