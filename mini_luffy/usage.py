"""One place for every command's usage hint, instead of a *_error handler per command."""

from discord.ext import commands

from .core import bot
from .storage import get_guild_prefix
from .config import EMOJI, OWNER_ID


USAGE = {
    "timeout": "{prefix}timeout @user <10m|2h|1d> [reason]",
    "unmute": "{prefix}unmute @user [reason]",
    "warn": "{prefix}warn @user [reason]",
    "warns": "{prefix}warns [@user]",
    "cases": "{prefix}cases [@user]",
    "modlog": "{prefix}modlog [#channel|clear]",
    "kick": "{prefix}kick @user [reason]",
    "ban": "{prefix}ban @user [reason]",
    "purge": "{prefix}purge <amount 1-100>",
    "note": "{prefix}note @user <text>",
    "softban": "{prefix}softban @user [reason]",
    "lock": "{prefix}lock [#channel]",
    "unlock": "{prefix}unlock [#channel]",
    "slowmode": "{prefix}slowmode <seconds 0-21600>",
    "deletecase": "{prefix}deletecase <case_id>",
    "case": "{prefix}case <case_id>",
    "reason": "{prefix}reason <case_id> <new reason>",
    "unwarn": "{prefix}unwarn <case_id> [reason]",
    "clearwarns": "{prefix}clearwarns @user [reason]",
    "unban": "{prefix}unban <user id or @user> [reason]",
    "play": "{prefix}play <song name or URL>",
    "playnext": "{prefix}playnext <song/URL>",
    "seek": "{prefix}seek <seconds|mm:ss>",
    "playlist": "{prefix}playlist [create|delete|rename|add|remove|play] <name> ...",
    "playlist create": "{prefix}playlist create <name>",
    "playlist delete": "{prefix}playlist delete <name>",
    "playlist rename": "{prefix}playlist rename <old> <new>",
    "playlist add": "{prefix}playlist add <name> <song/URL>",
    "playlist remove": "{prefix}playlist remove <name> <position>",
    "playlist play": "{prefix}playlist play <name>",
    "ask-deep": "{prefix}ask-deep <question>",
}

_OWNER_ONLY_CMDS = {
    "aicode", "lockai", "ailist", "revokecodes", "setchannel", "removechannel",
    "block", "unblock", "blocklist", "stats", "leaveall", "reactions", "smartreact", "sync",
}


def _command_usage(ctx):
    command = ctx.command
    qualified = getattr(command, "qualified_name", None) or command.name
    prefix = ","
    try:
        prefix = get_guild_prefix(ctx)
    except Exception:
        pass
    if qualified in USAGE:
        return USAGE[qualified].format(prefix=prefix)
    if command.name in USAGE:
        return USAGE[command.name].format(prefix=prefix)
    signature = getattr(command, "signature", "") or ""
    return f"{prefix}{qualified} {signature}".strip()


async def command_usage_error(ctx, error):
    qualified = getattr(ctx.command, "qualified_name", None) or getattr(ctx.command, "name", "")
    if qualified in _OWNER_ONLY_CMDS and getattr(ctx.author, "id", None) != OWNER_ID:
        return
    usage = _command_usage(ctx)
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"{EMOJI['cross']} Missing argument. Usage: `{usage}`")
    elif isinstance(error, (commands.MemberNotFound, commands.UserNotFound)):
        await ctx.send(f"{EMOJI['cross']} Couldn't find that member. Usage: `{usage}`")
    elif isinstance(error, (commands.BadArgument, commands.RoleNotFound, commands.ChannelNotFound)):
        await ctx.send(f"{EMOJI['cross']} Invalid argument. Usage: `{usage}`")
    elif isinstance(error, commands.MissingPermissions):
        await ctx.send(f"{EMOJI['cross']} You need the required permissions to use `{qualified}`.")
    elif isinstance(error, commands.BotMissingPermissions):
        await ctx.send(f"{EMOJI['cross']} I'm missing permissions needed for `{qualified}`.")
    elif isinstance(error, commands.CheckFailure):
        await ctx.send(f"{EMOJI['cross']} You can't use `{qualified}` here.")
    elif isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"{EMOJI['loading']} Slow down - try again in {error.retry_after:.1f}s.")
    else:
        print(f"Command error in {qualified}: {error}")
        await ctx.send(f"{EMOJI['cross']} Something went wrong running that. Check logs.")


def install_usage_errors():
    """Attach the shared handler to every command/subcommand that doesn't define its own."""
    for command in bot.walk_commands():
        if getattr(command, "on_error", None) is None:
            command.error(command_usage_error)
