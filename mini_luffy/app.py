


"""Entry point. Importing a feature module registers its commands/events on `bot`.

To debug one feature, comment out its line in FEATURES - the rest of the bot still runs.
"""

import importlib

from .config import DISCORD_TOKEN
from .core import bot
from .usage import install_usage_errors

FEATURES = [
    "ui_patch",        # Components V2 send/edit patches (must load first)
    "aigate",          # AI lock: ,aicode ,unlockai ,lockai ,ailist (owner unlocks AI per server)
    "general",         # ping, setprefix, memory, block list, stats, leaveall...
    "help",
    "ai_modes",        # ,mode [cook|chill|normal]
    "games",           # 8ball, roast, ship, tictactoe
    "moderation",      # ,timeout ,warn ,kick ,ban ,purge ,lock ... (cases/log in modcases, panel in modpanel)
    "modpanel",
    "music.events",    # lavalink listeners (also pulls in every music module)
    "music.cmd_play",
    "music.cmd_controls",
    "music.cmd_queue",
    "music.cmd_lyrics",  # ,lyrics - live-synced lyrics card
    "music.cmd_session", # /session - interactive vibe, artist, language & QoL menu
    "music.playlists",
    "songgame",        # guess-the-song
    "utility",         # remindme, summarize
    "container_cmd",   # /container interactive Components V2 builder
    "reactions",       # emoji/gif reactions + toggles
    "events",          # on_ready, on_voice_state_update, on_message
]


def run():
    from .emoji_sync import sync_application_emojis
    sync_application_emojis()  # before FEATURES so decorators & constants get live IDs
    for name in FEATURES:
        importlib.import_module(f"{__package__}.{name}")
    install_usage_errors()
    bot.run(DISCORD_TOKEN)
