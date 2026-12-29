"""One place for every command's usage hint, instead of a *_error handler per command."""

from discord.ext import commands

from .core import bot
from .storage import get_guild_prefix
from .config import EMOJI


USAGE = {
    "timeout": ",timeout @user <10m|2h|1d> [reason]",
    "unmute": ",unmute @user [reason]",
    "warn": ",warn @user [reason]",
    "warns": ",warns [@user]",
    "cases": ",cases [@user]",
    "modlog": ",modlog #channel (or ,modlog to clear)",
    "kick": ",kick @user [reason]",
    "ban": ",ban @user [reason]",
    "purge": ",purge <amount 1-100>",
    "note": ",note @user <text>",
    "softban": ",softban @user [reason]",
    "lock": ",lock [#channel]",
    "unlock": ",unlock [#channel]",
    "slowmode": ",slowmode <seconds 0-21600>",
    "deletecase": ",deletecase <case_id>",
    "case": ",case <case_id>",
    "reason": ",reason <case_id> <new reason>",
    "unwarn": ",unwarn <case_id> [reason]",
    "clearwarns": ",clearwarns @user [reason]",
    "unban": ",unban <user id or @user> [reason]",
    "play": ",play <song name or URL>",
    "playnext": ",playnext <song/URL>",
    "seek": ",seek <seconds|mm:ss>",
    "move": ",move <from position> <to position>",
    "removesong": ",remove <position>",
    "skipto": ",skipto <position>",
    "setdj": ",setdj @role (or ,setdj to clear)",
    "musicsetup": ",musicsetup #channel (or ,musicsetup to clear)",
    "playlist": ",playlist [create|delete|rename|add|remove|play] <name> ...",
    "playlist create": ",playlist create <name>",
    "playlist delete": ",playlist delete <name>",
    "playlist rename": ",playlist rename <old> <new>",
    "playlist add": ",playlist add <name> <song/URL>",
    "playlist remove": ",playlist remove <name> <position>",
    "playlist play": ",playlist play <name>",
    "ask-deep": ",ask-deep <question>",
}


def _command_usage(ctx):
    command = ctx.command
    qualified = getattr(command, "qualified_name", None) or command.name
    if qualified in USAGE:
        return USAGE[qualified]
    if command.name in USAGE:
        return USAGE[command.name]
    prefix = ","
    try:
        if getattr(ctx, "message", None) is not None:
            prefix = get_guild_prefix(ctx.message)
    except Exception:
        pass
    signature = getattr(command, "signature", "") or ""
    return f"{prefix}{qualified} {signature}".strip()


async def command_usage_error(ctx, error):
    usage = _command_usage(ctx)
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"{EMOJI['cross']} Missing argument. Usage: `{usage}`")
    elif isinstance(error, (commands.MemberNotFound, commands.UserNotFound)):
        await ctx.send(f"{EMOJI['cross']} Couldn't find that member. Usage: `{usage}`")
    elif isinstance(error, (commands.BadArgument, commands.RoleNotFound, commands.ChannelNotFound)):
        await ctx.send(f"{EMOJI['cross']} Invalid argument. Usage: `{usage}`")
    elif isinstance(error, commands.MissingPermissions):
        await ctx.send(f"{EMOJI['cross']} You need the required permissions to use `{ctx.command.qualified_name}`.")
    elif isinstance(error, commands.BotMissingPermissions):
        await ctx.send(f"{EMOJI['cross']} I'm missing permissions needed for `{ctx.command.qualified_name}`.")
    elif isinstance(error, commands.CheckFailure):
        await ctx.send(f"{EMOJI['cross']} You can't use `{ctx.command.qualified_name}` here.")
    elif isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"{EMOJI['loading']} Slow down - try again in {error.retry_after:.1f}s.")
    else:
        print(f"Command error in {ctx.command.qualified_name}: {error}")
        await ctx.send(f"{EMOJI['cross']} Something went wrong running that. Check logs.")


def install_usage_errors():
    """Attach the shared handler to every command/subcommand that doesn't define its own."""
    for command in bot.walk_commands():
        if getattr(command, "on_error", None) is None:
            command.error(command_usage_error)
