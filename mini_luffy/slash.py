
from discord import app_commands

from .core import bot


SLASH_DESCRIPTIONS = {
    "aicode": "Owner-only: generate a server AI unlock code.",
    "unlockai": "Unlock AI on this server with an owner code, or directly as owner.",
    "lockai": "Owner-only: lock AI again on this or another server.",
    "ailist": "Owner-only: list unlocked servers and unused AI codes.",
    "aistatus": "Check whether AI is unlocked on this server.",
    "revokecodes": "Owner-only: delete every unused AI unlock code.",
    "forget": "Clear your saved nickname and remembered facts.",
    "profile": "Show your nickname, remembered facts, and interaction count.",
    "ping": "Check whether Mini Luffy is online.",
    "setprefix": "Change this server's text prefix; use reset to restore the default comma.",
    "help": "Browse commands by category or look up one command.",
    "clearmemory": "Delete your saved AI memory.",
    "setchannel": "Limit AI replies to the current channel.",
    "removechannel": "Remove the AI reply channel restriction.",
    "block": "Block a member from using Mini Luffy.",
    "unblock": "Allow a previously blocked member to use Mini Luffy.",
    "blocklist": "View users blocked from using Mini Luffy.",
    "remember": "Save a useful fact to your AI memory.",
    "image": "Generate an image from a text prompt.",
    "stats": "View Mini Luffy usage and model statistics.",
    "reactions": "Enable or disable automatic situational reactions.",
    "smartreact": "Enable or disable AI-powered reaction classification.",
    "8ball": "Ask the magic 8-ball a question.",
    "roast": "Give yourself or another member a playful roast.",
    "cook": "Switch the AI to roast + chaos mode.",
    "chill": "Switch the AI to ultra-relaxed chill mode.",
    "normal": "Switch the AI back to its normal personality.",
    "mode": "Show the AI's current mode.",
    "ship": "Calculate compatibility between two members.",
    "tictactoe": "Challenge another member to a multiplayer Tic-Tac-Toe match.",
    "timeout": "Temporarily timeout a member.",
    "unmute": "Remove a member's timeout.",
    "warn": "Warn a member and record a moderation case.",
    "warns": "View warnings for a member.",
    "cases": "View moderation cases for a member.",
    "modlog": "Set or view the moderation-log channel.",
    "kick": "Kick a member from the server.",
    "ban": "Ban a user from the server.",
    "purge": "Delete a batch of recent messages.",
    "note": "Add a private moderation note about a member.",
    "softban": "Ban and immediately unban a member to remove messages.",
    "lock": "Lock a text channel for regular members.",
    "unlock": "Unlock a text channel for regular members.",
    "slowmode": "Set the slowmode delay for a channel.",
    "deletecase": "Delete a moderation case by its ID.",
    "case": "Show full details of one moderation case.",
    "reason": "Edit the reason on a moderation case.",
    "unwarn": "Remove one warning (kept in history, struck through).",
    "clearwarns": "Clear all of a member's active warnings.",
    "unban": "Unban a user and record a case.",
    "modpanel": "Open a button-based moderation panel for a member.",
    "247": "Toggle staying connected to voice when the queue is empty.",
    "search": "Search for a track and choose one of the top results.",
    "play": "Play or queue a song, URL, or playlist.",
    "playnext": "Put a song at the front of the queue.",
    "ambience": "Play a looping rain, cafe, fire, or other ambience preset.",
    "skip": "Skip the currently playing track.",
    "pause": "Pause the current track.",
    "resume": "Resume the paused track.",
    "leave": "Disconnect from voice and clear the music session.",
    "nowplaying": "Show the current track with artwork and playback controls.",
    "lyrics": "Live synced lyrics for the current song, or search by artist - song.",
    "loop": "Toggle looping the current track.",
    "shuffle": "Shuffle the upcoming queue.",
    "queue": "View the current track and upcoming queue page.",
    "volume": "View or set playback volume from 0 to 100.",
    "stop": "Stop playback and clear the queue.",
    "autoplay": "Toggle Lavalink recommendations after the queue ends.",
    "bassboost": "Toggle a bass boost audio effect.",
    "nightcore": "Toggle the nightcore speed and pitch preset.",
    "vaporwave": "Toggle the vaporwave speed and pitch preset.",
    "8d": "Toggle the 8D rotation audio effect.",
    "treble": "Toggle a treble boost audio effect.",
    "karaoke": "Toggle vocal reduction for karaoke.",
    "tremolo": "Toggle the tremolo audio effect.",
    "vibrato": "Toggle the vibrato audio effect.",
    "rotation": "Toggle a stronger left-right rotation effect.",
    "effectsoff": "Clear audio effects, speed, and pitch settings.",
    "speed": "View or set playback speed from 0.5x to 2.0x.",
    "pitch": "View or set pitch shift from -12 to +12 semitones.",
    "seek": "Jump to a timestamp using seconds or mm:ss.",
    "rewind": "Move playback backward by a number of seconds.",
    "forward": "Move playback forward by a number of seconds.",
    "replay": "Restart the current track from the beginning.",
    "grab": "Show the current track's link and details.",
    "trackinfo": "Show detailed information about the current track.",
    "fairplay": "Toggle round-robin queueing by requester.",
    "clearupcoming": "Clear upcoming tracks without stopping the current track.",
    "musicstatus": "View the music session, queue, effects, and DJ settings.",
    "move": "Move an upcoming track to another queue position.",
    "removesong": "Remove one upcoming track from the queue.",
    "skipto": "Skip ahead to a specific upcoming queue position.",
    "setdj": "Set or clear the role allowed to control music.",
    "musicsetup": "Configure a channel where members can submit song requests.",
    "playlist": "View your personal playlists or one playlist's tracks.",
    "playlist create": "Create a personal playlist.",
    "playlist delete": "Delete one of your personal playlists.",
    "playlist rename": "Rename one of your personal playlists.",
    "playlist add": "Add a song or URL to a personal playlist.",
    "playlist remove": "Remove a track from a personal playlist.",
    "playlist play": "Queue every track from a personal playlist.",
    "guessthesong": "Start a music guessing round.",
    "guessthesongleaderboard": "View the music guessing leaderboard.",
    "remindme": "Set a reminder for a future time.",
    "summarize": "Summarize recent messages in this channel.",
    "ask-deep": "Deep web research with Kimi K3.1 Pro (slower; best for hard/current questions).",
}


def apply_slash_descriptions():
    """Apply human-readable picker text to root commands and nested commands."""
    for command in bot.tree.walk_commands():
        description = SLASH_DESCRIPTIONS.get(command.qualified_name)
        if description is None:
            description = SLASH_DESCRIPTIONS.get(command.name)
        if description is None:
            description = f"Run the {command.name} command."
        command.description = description[:100]
        try:
            command.guild_only = True
            contexts = command.allowed_contexts or app_commands.AppCommandContext()
            contexts.guild = True
            contexts.dm_channel = False
            contexts.private_channel = False
            command.allowed_contexts = contexts
        except Exception:
            pass
