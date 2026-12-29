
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
    "mode": "View or switch AI personality mode (cook, chill, normal).",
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
    "vcstatus": "Customize voice chat status with emojis and live variables.",
    "session": "Open interactive music session menu (artist, genre, language, QoL).",
    "container": "Build and send a Components V2 container with all features.",
    "seek": "Jump to a timestamp using seconds or mm:ss.",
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


@bot.command(name="sync", with_app_command=False)
async def sync_cmd(ctx, mode: str = "global"):
    """Owner-only: force-sync slash commands (global, here, or clear)."""
    from .config import EMOJI, OWNER_ID
    if getattr(ctx.author, "id", None) != OWNER_ID:
        await ctx.send(f"{EMOJI['cross']} Owner only.")
        return
    act = (mode or "global").strip().lower()
    try:
        apply_slash_descriptions()
        local_cmds = bot.tree.get_commands()
        if act in ("here", "guild", "local"):
            if ctx.guild is None:
                await ctx.send(f"{EMOJI['cross']} Use `,sync here` inside a server.")
                return
            bot.tree.copy_global_to(guild=ctx.guild)
            synced = await bot.tree.sync(guild=ctx.guild)
            await ctx.send(
                f"{EMOJI['check']} Synced **{len(synced)}** slash command(s) **instantly** to **{ctx.guild.name}**!\n"
                f"-# Tip: run `,sync clear` later once global commands finish propagating so there are no duplicates."
            )
            return
        if act in ("clear", "clean", "unguild"):
            if ctx.guild is None:
                await ctx.send(f"{EMOJI['cross']} Use `,sync clear` inside a server.")
                return
            bot.tree.clear_commands(guild=ctx.guild)
            await bot.tree.sync(guild=ctx.guild)
            synced = await bot.tree.sync()
            await ctx.send(
                f"{EMOJI['check']} Cleared guild overrides in **{ctx.guild.name}** and re-synced **{len(synced)}** global slash command(s)."
            )
            return
        synced = await bot.tree.sync()
        bot._slash_commands_synced = True
        names = ", ".join(f"`/{c.name}`" for c in sorted(synced, key=lambda x: x.name)[:20])
        more = f" +{len(synced) - 20} more" if len(synced) > 20 else ""
        await ctx.send(
            f"{EMOJI['check']} Synced **{len(synced)}/{len(local_cmds)}** global slash command(s).\n"
            f"-# Force-restart Discord (or wait a few mins) if mobile still caches old ones. Try `,sync here` for instant sync in this server.\n"
            f"-# Sample: {names}{more}"
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        await ctx.send(f"{EMOJI['cross']} Slash sync failed: `{type(e).__name__}: {str(e)[:400]}`")
