from collections import defaultdict, deque
from discord.ext import commands

from .config import AI_MODES_FILE, BLOCKLIST_FILE, CHANNELS_FILE, CHANNEL_HISTORY_LIMIT, DEFAULT_PREFIX, MODE_PROMPTS, PREFIXES_FILE
from .store import load_int_keys, load_json, save_json


# --- STATE (in-memory; resets on restart) ---
channel_history = defaultdict(lambda: deque(maxlen=CHANNEL_HISTORY_LIMIT))
last_ai_use = {}  # user_id -> timestamp
STATS_FILE = "bot_stats.json"
STAT_KEYS = ("messages", "prompt_tokens", "completion_tokens", "fallback_uses", "vision_uses", "smart_react_uses", "deep_uses")

def load_stats():
    data = load_json(STATS_FILE)
    if not isinstance(data, dict):
        data = {}
    stats = {}
    for key in STAT_KEYS:
        value = data.get(key, 0)
        if isinstance(value, bool):
            stats[key] = 0
            continue
        try:
            stats[key] = max(0, int(value or 0))
        except (TypeError, ValueError):
            stats[key] = 0
    return stats

def save_stats():
    save_json(STATS_FILE, bot_stats)

bot_stats = load_stats()

def load_blocklist():
    data = load_json(BLOCKLIST_FILE, [])
    if not isinstance(data, list):
        return set()
    blocked = set()
    for value in data:
        if isinstance(value, bool):
            continue
        try:
            blocked.add(int(value))
        except (TypeError, ValueError):
            continue
    return blocked

def save_blocklist():
    save_json(BLOCKLIST_FILE, list(blocked_users))

blocked_users = load_blocklist()  # set of user_id ints

def load_allowed_channels():
    result = {}
    for guild_id, channel_id in load_int_keys(CHANNELS_FILE).items():
        if isinstance(channel_id, bool):
            continue
        try:
            result[guild_id] = int(channel_id)
        except (TypeError, ValueError):
            continue
    return result

def save_allowed_channels():
    save_json(CHANNELS_FILE, allowed_channels)

allowed_channels = load_allowed_channels()  # dict of guild_id -> channel_id

def load_prefixes():
    prefixes_loaded = {}
    for guild_id, value in load_int_keys(PREFIXES_FILE).items():
        if isinstance(value, str) and value.strip():
            prefixes_loaded[guild_id] = value.strip()
    return prefixes_loaded

def save_prefixes():
    save_json(PREFIXES_FILE, prefixes)

prefixes = load_prefixes()  # guild_id -> custom prefix

def load_ai_modes():
    data = load_json(AI_MODES_FILE)
    if not isinstance(data, dict):
        return {}
    return {
        str(k): v
        for k, v in data.items()
        if isinstance(v, str) and v in MODE_PROMPTS
    }

def save_ai_modes():
    save_json(AI_MODES_FILE, ai_modes)

ai_modes = load_ai_modes()  # "g<guild_id>" -> "cook" | "chill"

def mode_key(guild, user=None):
    return f"g{guild.id}" if guild is not None else None

def get_ai_mode(message):
    key = mode_key(message.guild, message.author)
    return ai_modes.get(key, "normal") if key else "normal"

def get_guild_prefix(message):
    return prefixes.get(message.guild.id, DEFAULT_PREFIX) if message.guild else DEFAULT_PREFIX

def get_prefix(bot_instance, message):
    if bot_instance.user is None:
        return [get_guild_prefix(message)]
    return commands.when_mentioned_or(get_guild_prefix(message))(bot_instance, message)
