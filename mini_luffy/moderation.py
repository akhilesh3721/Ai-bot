import discord
from datetime import timedelta
from discord.ext import commands

from .config import EMOJI, TIME_PATTERN, TIME_UNITS
from .core import bot
from .modcases import (
    MAX_REASON_LENGTH, MAX_TIMEOUT_SECONDS, MOD_PERMS, CasesPager, active_warning_count, add_case, ask_confirmation,
    build_case_detail_embed, build_case_result_embed, get_case, has_mod_permission, hierarchy_error,
    is_active_warn, member_cases, mod_cases, mod_log_channels, post_mod_log,
    resolve_member, save_mod_cases, save_mod_log_channels,
)
from .storage import get_guild_prefix


async def _safe_edit(message, **kwargs):
    if message is None:
        return False
    try:
        await message.edit(**kwargs)
        return True
    except Exception:
        return False


def _bot_user_id():
    return getattr(bot.user, "id", None)


def _bot_permissions(ctx):
    me = getattr(ctx.guild, "me", None)
    return getattr(me, "guild_permissions", None)


def _audit_reason(author, reason):
    return f"By {author} ({author.id}): {reason or 'No reason provided.'}"[:512]


def _record_case(guild_id, case_type, moderator_id, target_id, reason, duration=None):
    try:
        return add_case(guild_id, case_type, moderator_id, target_id, reason, duration=duration), None
    except Exception as exc:
        print(f"[Mod] add_case failed ({case_type}): {exc!r}")
        return None, str(exc)


async def _defer_if_slash(ctx):
    inter = getattr(ctx, "interaction", None)
    if inter is not None and not inter.response.is_done():
        try:
            await ctx.defer()
        except Exception:
            pass


@bot.command(aliases=["mute"])
@commands.guild_only()
async def timeout(ctx, member: discord.Member, time_str: str, *, reason: str = None):
    if not has_mod_permission(ctx.author, ["moderate_members"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Timeout Members** permission to use this.")
        return
    bot_perms = _bot_permissions(ctx)
    if bot_perms is None or not bot_perms.moderate_members:
        await ctx.send(f"{EMOJI['cross']} I don't have the **Timeout Members** permission.")
        return
    error = hierarchy_error(ctx, member, "timeout", _bot_user_id())
    if error:
        await ctx.send(error)
        return

    match = TIME_PATTERN.match((time_str or "").lower())
    if not match:
        await ctx.send(f"{EMOJI['timeout']} Use a duration like `10m`, `2h`, `30s`, or `1d` (max 28 days).")
        return
    amount, unit = match.groups()
    seconds = int(amount) * TIME_UNITS[unit]
    if seconds <= 0:
        await ctx.send(f"{EMOJI['timeout']} Duration must be greater than zero.")
        return
    if seconds > MAX_TIMEOUT_SECONDS:
        await ctx.send(f"{EMOJI['timeout']} Discord's max timeout duration is 28 days.")
        return

    confirmed, confirm_msg = await ask_confirmation(ctx, "Timeout", member, {"Duration": time_str}, reason)
    if confirmed is None:
        return
    if not confirmed:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Cancelled.", embed=None, view=None)
        return

    try:
        until = discord.utils.utcnow() + timedelta(seconds=seconds)
        await member.timeout(until, reason=_audit_reason(ctx.author, reason))
    except discord.Forbidden:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} I don't have permission to timeout that member.", embed=None, view=None)
        return
    except Exception as e:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Failed to timeout: {e}", embed=None, view=None)
        return

    case, err = _record_case(ctx.guild.id, "timeout", ctx.author.id, member.id, reason, duration=time_str)
    if case is None:
        await _safe_edit(confirm_msg, content=f"{EMOJI['warn_anim']} Timed out {member}, but couldn't save the case ({err}).", embed=None, view=None)
        return
    result = build_case_result_embed(case, "Timeout", ctx.author, member)
    await _safe_edit(confirm_msg, content=None, embed=result, view=None)
    await post_mod_log(ctx, case, "Timeout")


@bot.command(aliases=["untimeout"])
@commands.guild_only()
async def unmute(ctx, member: discord.Member, *, reason: str = None):
    if not has_mod_permission(ctx.author, ["moderate_members"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Timeout Members** permission to use this.")
        return
    bot_perms = _bot_permissions(ctx)
    if bot_perms is None or not bot_perms.moderate_members:
        await ctx.send(f"{EMOJI['cross']} I don't have the **Timeout Members** permission.")
        return
    error = hierarchy_error(ctx, member, "unmute", _bot_user_id())
    if error:
        await ctx.send(error)
        return
    if member.timed_out_until is None:
        await ctx.send(f"{member.mention} isn't timed out.")
        return

    confirmed, confirm_msg = await ask_confirmation(ctx, "Remove Timeout", member, reason=reason)
    if confirmed is None:
        return
    if not confirmed:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Cancelled.", embed=None, view=None)
        return

    try:
        await member.timeout(None, reason=_audit_reason(ctx.author, reason))
    except discord.Forbidden:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} I don't have permission to remove that timeout.", embed=None, view=None)
        return
    except Exception as e:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Failed to remove timeout: {e}", embed=None, view=None)
        return

    case, err = _record_case(ctx.guild.id, "unmute", ctx.author.id, member.id, reason)
    if case is None:
        await _safe_edit(confirm_msg, content=f"{EMOJI['warn_anim']} Timeout removed for {member}, but couldn't save the case ({err}).", embed=None, view=None)
        return
    result = build_case_result_embed(case, "Timeout Removed", ctx.author, member)
    await _safe_edit(confirm_msg, content=None, embed=result, view=None)
    await post_mod_log(ctx, case, "Timeout Removed")


@bot.command()
@commands.guild_only()
async def warn(ctx, member: discord.Member, *, reason: str = None):
    if not has_mod_permission(ctx.author, ["manage_messages"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Messages** permission to use this.")
        return
    error = hierarchy_error(ctx, member, "warn", _bot_user_id())
    if error:
        await ctx.send(error)
        return

    confirmed, confirm_msg = await ask_confirmation(ctx, "Warn", member, reason=reason)
    if confirmed is None:
        return
    if not confirmed:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Cancelled.", embed=None, view=None)
        return

    case, err = _record_case(ctx.guild.id, "warn", ctx.author.id, member.id, reason)
    if case is None:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Couldn't save warning case: {err}", embed=None, view=None)
        return
    result = build_case_result_embed(case, "Warn", ctx.author, member)
    await _safe_edit(confirm_msg, content=None, embed=result, view=None)
    await post_mod_log(ctx, case, "Warn")



async def _send_history(ctx, member, warnings_only):
    member = member or ctx.author
    if member.id != ctx.author.id and not has_mod_permission(ctx.author, ["manage_messages", "moderate_members"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Messages** or **Timeout Members** permission to view others' records.")
        return
    if not member_cases(ctx.guild.id, member.id, warnings_only):
        await ctx.send(f"{member.mention} has no {'warnings' if warnings_only else 'mod cases'}.")
        return
    pager = CasesPager(ctx.guild, member, ctx.author.id, warnings_only)
    pager.message = await ctx.send(embed=pager.embed(), view=pager)


@bot.command()
@commands.guild_only()
async def warns(ctx, member: discord.Member = None):
    await _send_history(ctx, member, warnings_only=True)


@bot.command()
@commands.guild_only()
async def cases(ctx, member: discord.Member = None):
    await _send_history(ctx, member, warnings_only=False)


@bot.command(name="case")
@commands.guild_only()
async def case_cmd(ctx, case_id: int):
    if not has_mod_permission(ctx.author, MOD_PERMS):
        await ctx.send(f"{EMOJI['cross']} You need a moderation permission to look up cases.")
        return
    case = get_case(ctx.guild.id, case_id)
    if case is None:
        await ctx.send(f"{EMOJI['cross']} Case #{case_id} not found.")
        return
    await ctx.send(embed=build_case_detail_embed(ctx.guild, case))


@bot.command(name="reason", aliases=["editcase"])
@commands.guild_only()
async def reason_cmd(ctx, case_id: int, *, new_reason: str):
    if not has_mod_permission(ctx.author, MOD_PERMS):
        await ctx.send(f"{EMOJI['cross']} You need a moderation permission to edit cases.")
        return
    case = get_case(ctx.guild.id, case_id)
    if case is None:
        await ctx.send(f"{EMOJI['cross']} Case #{case_id} not found.")
        return
    text = (new_reason or "").strip()
    if not text:
        await ctx.send(f"{EMOJI['cross']} New reason can't be empty.")
        return
    previous_reason = case.get("reason")
    previous_editor = case.get("edited_by")
    case["reason"] = text[:MAX_REASON_LENGTH]
    case["edited_by"] = ctx.author.id
    try:
        save_mod_cases()
    except Exception as e:
        case["reason"] = previous_reason
        if previous_editor is None:
            case.pop("edited_by", None)
        else:
            case["edited_by"] = previous_editor
        await ctx.send(f"{EMOJI['cross']} Couldn't save that case edit: {e}")
        return
    await ctx.send(embed=build_case_detail_embed(ctx.guild, case))


async def _log_unwarn(ctx, member, reason):
    case, err = _record_case(ctx.guild.id, "unwarn", ctx.author.id, member.id, reason)
    if case is None:
        raise RuntimeError(err or "save failed")
    await post_mod_log(ctx, case, "Warning Removed")
    return case


@bot.command()
@commands.guild_only()
async def unwarn(ctx, case_id: int, *, reason: str = None):
    if not has_mod_permission(ctx.author, ["manage_messages"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Messages** permission to use this.")
        return
    case = get_case(ctx.guild.id, case_id)
    if case is None or case.get("type") != "warn":
        await ctx.send(f"{EMOJI['cross']} Case #{case_id} isn't a warning.")
        return
    if case.get("removed"):
        await ctx.send(f"{EMOJI['cross']} Warning #{case_id} was already removed.")
        return
    target_id = case.get("target_id")
    if not isinstance(target_id, int) or isinstance(target_id, bool):
        await ctx.send(f"{EMOJI['cross']} Case #{case_id} has no valid target.")
        return
    if target_id == ctx.author.id:
        await ctx.send(f"{EMOJI['cross']} You can't remove your own warning.")
        return
    member = await resolve_member(ctx.guild, target_id)
    if member is not None:
        error = hierarchy_error(ctx, member, "unwarn", _bot_user_id())
        if error:
            await ctx.send(error)
            return
    case["removed"] = True
    try:
        save_mod_cases()
    except Exception as e:
        case["removed"] = False
        await ctx.send(f"{EMOJI['cross']} Couldn't save that warning change: {e}")
        return
    try:
        await _log_unwarn(ctx, member or discord.Object(id=target_id), reason or f"Removed warning #{case_id}")
    except Exception as e:
        print(f"[Mod] unwarn follow-up failed: {e!r}")
    left = active_warning_count(ctx.guild.id, target_id)
    await ctx.send(f"{EMOJI['check']} Warning #{case_id} removed (kept in history, struck through). <@{target_id}> now has **{left}** active warning(s).")


@bot.command()
@commands.guild_only()
async def clearwarns(ctx, member: discord.Member, *, reason: str = None):
    if not has_mod_permission(ctx.author, ["manage_messages"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Messages** permission to use this.")
        return
    error = hierarchy_error(ctx, member, "clear warnings for", _bot_user_id())
    if error:
        await ctx.send(error)
        return
    active = [c for c in member_cases(ctx.guild.id, member.id) if is_active_warn(c)]
    if not active:
        await ctx.send(f"{member.mention} has no active warnings.")
        return
    confirmed, confirm_msg = await ask_confirmation(ctx, f"Clear {len(active)} warning(s)", member, reason=reason)
    if confirmed is None:
        return
    if not confirmed:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Cancelled.", embed=None, view=None)
        return
    already_removed = [c.get("removed") for c in active]
    for c in active:
        c["removed"] = True
    try:
        save_mod_cases()
    except Exception as e:
        for c, old in zip(active, already_removed):
            c["removed"] = old
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Couldn't clear warnings right now: {e}", embed=None, view=None)
        return
    case, err = _record_case(ctx.guild.id, "unwarn", ctx.author.id, member.id, reason or f"Cleared {len(active)} warning(s)")
    if case is None:
        await _safe_edit(confirm_msg, content=f"{EMOJI['warn_anim']} Cleared {len(active)} warning(s) for {member}, but couldn't log the unwarn case ({err}).", embed=None, view=None)
        return
    result = build_case_result_embed(case, f"Cleared {len(active)} Warning(s)", ctx.author, member)
    await _safe_edit(confirm_msg, content=None, embed=result, view=None)
    await post_mod_log(ctx, case, f"Cleared {len(active)} Warning(s)")


async def _clear_modlog(ctx):
    missing = object()
    previous = mod_log_channels.pop(ctx.guild.id, missing)
    try:
        save_mod_log_channels()
    except Exception as e:
        if previous is not missing:
            mod_log_channels[ctx.guild.id] = previous
        await ctx.send(f"{EMOJI['cross']} Couldn't save the mod-log setting: {e}")
        return
    await ctx.send(f"{EMOJI['check']} Mod-log channel cleared. Cases will no longer be auto-posted.")


@bot.command(name="modlog")
@commands.guild_only()
async def modlog_cmd(ctx, channel: discord.TextChannel = None, clear: bool = False):
    if not has_mod_permission(ctx.author, ["manage_guild"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Server** permission to set this.")
        return
    if clear:
        await _clear_modlog(ctx)
        return
    if channel is None:
        current_id = mod_log_channels.get(ctx.guild.id)
        prefix = get_guild_prefix(ctx)
        if current_id:
            await ctx.send(f"{EMOJI['adminpanel']} Current mod-log channel: <#{current_id}>. Use `{prefix}modlog #channel` to change it or `{prefix}modlog clear` to disable it.")
        else:
            await ctx.send(f"{EMOJI['adminpanel']} No mod-log channel is set. Use `{prefix}modlog #channel` to enable case logging.")
        return
    me = getattr(ctx.guild, "me", None)
    ch_perms = channel.permissions_for(me) if (me is not None and hasattr(channel, "permissions_for")) else None
    if ch_perms is not None and not (ch_perms.view_channel and ch_perms.send_messages and ch_perms.embed_links):
        await ctx.send(f"{EMOJI['cross']} I need **View Channel**, **Send Messages**, and **Embed Links** in {channel.mention}.")
        return
    missing = object()
    previous = mod_log_channels.get(ctx.guild.id, missing)
    mod_log_channels[ctx.guild.id] = channel.id
    try:
        save_mod_log_channels()
    except Exception as e:
        if previous is missing:
            mod_log_channels.pop(ctx.guild.id, None)
        else:
            mod_log_channels[ctx.guild.id] = previous
        await ctx.send(f"{EMOJI['cross']} Couldn't save the mod-log setting: {e}")
        return
    await ctx.send(f"{EMOJI['check']} Mod-log channel set to {channel.mention}. All cases will be posted there from now on.")


@modlog_cmd.error
async def modlog_error(ctx, error):
    if isinstance(error, commands.ChannelNotFound) and str(getattr(error, "argument", "")).strip().lower() in ("clear", "off", "reset", "none"):
        if not has_mod_permission(ctx.author, ["manage_guild"]):
            await ctx.send(f"{EMOJI['cross']} You need the **Manage Server** permission to set this.")
            return
        await _clear_modlog(ctx)
        return
    from .usage import command_usage_error
    await command_usage_error(ctx, error)


@bot.command()
@commands.guild_only()
async def kick(ctx, member: discord.Member, *, reason: str = None):
    if not has_mod_permission(ctx.author, ["kick_members"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Kick Members** permission to use this.")
        return
    bot_perms = _bot_permissions(ctx)
    if bot_perms is None or not bot_perms.kick_members:
        await ctx.send(f"{EMOJI['cross']} I don't have the **Kick Members** permission.")
        return
    error = hierarchy_error(ctx, member, "kick", _bot_user_id())
    if error:
        await ctx.send(error)
        return

    confirmed, confirm_msg = await ask_confirmation(ctx, "Kick", member, reason=reason)
    if confirmed is None:
        return
    if not confirmed:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Cancelled.", embed=None, view=None)
        return

    try:
        await member.kick(reason=_audit_reason(ctx.author, reason))
    except discord.Forbidden:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} I don't have permission to kick that member.", embed=None, view=None)
        return
    except Exception as e:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Failed to kick: {e}", embed=None, view=None)
        return

    case, err = _record_case(ctx.guild.id, "kick", ctx.author.id, member.id, reason)
    if case is None:
        await _safe_edit(confirm_msg, content=f"{EMOJI['warn_anim']} Kicked {member}, but couldn't save the case ({err}).", embed=None, view=None)
        return
    result = build_case_result_embed(case, f"{EMOJI['kick']} Kick", ctx.author, member)
    await _safe_edit(confirm_msg, content=None, embed=result, view=None)
    await post_mod_log(ctx, case, f"{EMOJI['kick']} Kick")


@bot.command()
@commands.guild_only()
async def ban(ctx, user: discord.User, *, reason: str = None):
    if not has_mod_permission(ctx.author, ["ban_members"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Ban Members** permission to use this.")
        return
    bot_perms = _bot_permissions(ctx)
    if bot_perms is None or not bot_perms.ban_members:
        await ctx.send(f"{EMOJI['cross']} I don't have the **Ban Members** permission.")
        return
    member = await resolve_member(ctx.guild, user.id)
    bot_id = _bot_user_id()
    if member:
        error = hierarchy_error(ctx, member, "ban", bot_id)
    elif user.id == ctx.author.id:
        error = f"{EMOJI['cross']} You can't ban yourself."
    elif user.id == ctx.guild.owner_id:
        error = f"{EMOJI['cross']} You can't ban the server owner."
    elif bot_id is not None and user.id == bot_id:
        error = f"{EMOJI['cross']} Nice try."
    else:
        error = None  # not in the server - nothing to rank against
    if error:
        await ctx.send(error)
        return

    confirmed, confirm_msg = await ask_confirmation(ctx, "Ban", user, reason=reason)
    if confirmed is None:
        return
    if not confirmed:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Cancelled.", embed=None, view=None)
        return

    try:
        await ctx.guild.ban(user, reason=_audit_reason(ctx.author, reason), delete_message_seconds=0)
    except discord.Forbidden:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} I don't have permission to ban that user.", embed=None, view=None)
        return
    except Exception as e:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Failed to ban: {e}", embed=None, view=None)
        return

    case, err = _record_case(ctx.guild.id, "ban", ctx.author.id, user.id, reason)
    if case is None:
        await _safe_edit(confirm_msg, content=f"{EMOJI['warn_anim']} Banned {user}, but couldn't save the case ({err}).", embed=None, view=None)
        return
    result = build_case_result_embed(case, f"{EMOJI['banuser']} Ban", ctx.author, user)
    await _safe_edit(confirm_msg, content=None, embed=result, view=None)
    await post_mod_log(ctx, case, f"{EMOJI['banuser']} Ban")


@bot.command()
@commands.guild_only()
async def unban(ctx, user: discord.User, *, reason: str = None):
    if not has_mod_permission(ctx.author, ["ban_members"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Ban Members** permission to use this.")
        return
    bot_perms = _bot_permissions(ctx)
    if bot_perms is None or not bot_perms.ban_members:
        await ctx.send(f"{EMOJI['cross']} I don't have the **Ban Members** permission.")
        return
    await _defer_if_slash(ctx)
    try:
        await ctx.guild.fetch_ban(user)
    except discord.NotFound:
        await ctx.send(f"{EMOJI['cross']} **{user}** isn't banned here.")
        return
    except discord.Forbidden:
        await ctx.send(f"{EMOJI['cross']} I can't read this server's ban list.")
        return
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Couldn't check the ban list: {e}")
        return

    confirmed, confirm_msg = await ask_confirmation(ctx, "Unban", user, reason=reason)
    if confirmed is None:
        return
    if not confirmed:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Cancelled.", embed=None, view=None)
        return
    try:
        await ctx.guild.unban(user, reason=_audit_reason(ctx.author, reason))
    except discord.Forbidden:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} I don't have permission to unban that user.", embed=None, view=None)
        return
    except Exception as e:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Failed to unban: {e}", embed=None, view=None)
        return
    case, err = _record_case(ctx.guild.id, "unban", ctx.author.id, user.id, reason)
    if case is None:
        await _safe_edit(confirm_msg, content=f"{EMOJI['warn_anim']} Unbanned {user}, but couldn't save the case ({err}).", embed=None, view=None)
        return
    result = build_case_result_embed(case, "Unban", ctx.author, user)
    await _safe_edit(confirm_msg, content=None, embed=result, view=None)
    await post_mod_log(ctx, case, "Unban")


@bot.command(aliases=["clear"])
@commands.guild_only()
async def purge(ctx, amount: int):
    if not has_mod_permission(ctx.author, ["manage_messages"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Messages** permission to use this.")
        return
    bot_perms = _bot_permissions(ctx)
    if bot_perms is None or not bot_perms.manage_messages:
        await ctx.send(f"{EMOJI['cross']} I don't have the **Manage Messages** permission.")
        return
    if not 1 <= amount <= 100:
        await ctx.send(f"{EMOJI['cross']} Amount must be between 1 and 100.")
        return
    await _defer_if_slash(ctx)
    if getattr(ctx, "interaction", None) is None:
        try:
            await ctx.message.delete()
        except Exception:
            pass
    try:
        deleted = await ctx.channel.purge(limit=amount)
    except discord.Forbidden:
        await ctx.send(f"{EMOJI['cross']} I don't have permission to delete messages here.")
        return
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Failed to purge messages: {e}")
        return
    await ctx.send(f"{EMOJI['broom']} Deleted {len(deleted)} message(s).", delete_after=3)


@bot.command()
@commands.guild_only()
async def note(ctx, member: discord.Member, *, text: str):
    if not has_mod_permission(ctx.author, ["manage_messages"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Messages** permission to use this.")
        return
    if not (text or "").strip():
        await ctx.send(f"{EMOJI['cross']} Give me some note text to save.")
        return
    case, err = _record_case(ctx.guild.id, "note", ctx.author.id, member.id, text)
    if case is None:
        await ctx.send(f"{EMOJI['cross']} Couldn't save note case: {err}")
        return
    result = build_case_result_embed(case, "Note", ctx.author, member)
    await ctx.send(embed=result)
    await post_mod_log(ctx, case, "Note")


@bot.command()
@commands.guild_only()
async def softban(ctx, member: discord.Member, *, reason: str = None):
    if not has_mod_permission(ctx.author, ["ban_members"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Ban Members** permission to use this.")
        return
    bot_perms = _bot_permissions(ctx)
    if bot_perms is None or not bot_perms.ban_members:
        await ctx.send(f"{EMOJI['cross']} I don't have the **Ban Members** permission.")
        return
    error = hierarchy_error(ctx, member, "softban", _bot_user_id())
    if error:
        await ctx.send(error)
        return

    confirmed, confirm_msg = await ask_confirmation(ctx, "Softban (kick + clear their recent messages)", member, reason=reason)
    if confirmed is None:
        return
    if not confirmed:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Cancelled.", embed=None, view=None)
        return

    prefix = get_guild_prefix(ctx)
    banned = False
    try:
        await ctx.guild.ban(member, reason=_audit_reason(ctx.author, f"Softban - {reason or 'No reason provided.'}"), delete_message_seconds=604800)
        banned = True
        try:
            await ctx.guild.unban(member, reason="Softban cleanup - not a real ban")
        except Exception as unban_error:
            try:
                await ctx.guild.unban(member, reason="Softban cleanup retry - not a real ban")
            except Exception:
                ban_case, _ = _record_case(ctx.guild.id, "ban", ctx.author.id, member.id, f"Softban unban failed: {reason or 'No reason provided.'}")
                if ban_case is not None:
                    await post_mod_log(ctx, ban_case, f"{EMOJI['banuser']} Ban (Softban Cleanup Failed)")
                await _safe_edit(
                    confirm_msg,
                    content=(
                        f"{EMOJI['warn_anim']} {member} was banned but I couldn't remove the ban ({unban_error}). "
                        f"Use `{prefix}unban {member.id}` or unban them manually."
                    ),
                    embed=None, view=None,
                )
                return
    except discord.Forbidden:
        await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} I don't have permission to do that.", embed=None, view=None)
        return
    except Exception as e:
        if banned:
            ban_case, _ = _record_case(ctx.guild.id, "ban", ctx.author.id, member.id, f"Softban interrupted: {reason or 'No reason provided.'}")
            if ban_case is not None:
                await post_mod_log(ctx, ban_case, f"{EMOJI['banuser']} Ban (Softban Cleanup Failed)")
            await _safe_edit(
                confirm_msg,
                content=f"{EMOJI['warn_anim']} {member} was banned but something failed afterwards ({e}). Check the ban list.",
                embed=None, view=None,
            )
        else:
            await _safe_edit(confirm_msg, content=f"{EMOJI['cross']} Failed to softban: {e}", embed=None, view=None)
        return

    case, err = _record_case(ctx.guild.id, "softban", ctx.author.id, member.id, reason)
    if case is None:
        await _safe_edit(confirm_msg, content=f"{EMOJI['warn_anim']} Softbanned {member}, but couldn't save the case ({err}).", embed=None, view=None)
        return
    result = build_case_result_embed(case, "Softban", ctx.author, member)
    await _safe_edit(confirm_msg, content=None, embed=result, view=None)
    await post_mod_log(ctx, case, "Softban")


@bot.command()
@commands.guild_only()
async def lock(ctx, channel: discord.TextChannel = None):
    if not has_mod_permission(ctx.author, ["manage_channels"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Channels** permission to use this.")
        return
    channel = channel or ctx.channel
    if isinstance(channel, discord.Thread) or not hasattr(channel, "set_permissions"):
        await ctx.send(f"{EMOJI['cross']} Can't lock a thread — specify a text channel.")
        return
    me = getattr(ctx.guild, "me", None)
    ch_perms = channel.permissions_for(me) if (me is not None and hasattr(channel, "permissions_for")) else None
    if ch_perms is not None and not ch_perms.manage_channels:
        await ctx.send(f"{EMOJI['cross']} I need the **Manage Channels** permission in {channel.mention}.")
        return
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.send_messages = False
    try:
        await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"Locked by {ctx.author}"[:512])
    except discord.Forbidden:
        await ctx.send(f"{EMOJI['cross']} I don't have permission to edit that channel's permissions.")
        return
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Couldn't lock that channel: {e}")
        return
    await ctx.send(f"{EMOJI['lockx']} {channel.mention} locked.")


@bot.command()
@commands.guild_only()
async def unlock(ctx, channel: discord.TextChannel = None):
    if not has_mod_permission(ctx.author, ["manage_channels"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Channels** permission to use this.")
        return
    channel = channel or ctx.channel
    if isinstance(channel, discord.Thread) or not hasattr(channel, "set_permissions"):
        await ctx.send(f"{EMOJI['cross']} Can't unlock a thread — specify a text channel.")
        return
    me = getattr(ctx.guild, "me", None)
    ch_perms = channel.permissions_for(me) if (me is not None and hasattr(channel, "permissions_for")) else None
    if ch_perms is not None and not ch_perms.manage_channels:
        await ctx.send(f"{EMOJI['cross']} I need the **Manage Channels** permission in {channel.mention}.")
        return
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.send_messages = None
    try:
        await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"Unlocked by {ctx.author}"[:512])
    except discord.Forbidden:
        await ctx.send(f"{EMOJI['cross']} I don't have permission to edit that channel's permissions.")
        return
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Couldn't unlock that channel: {e}")
        return
    await ctx.send(f"{EMOJI['unlock']} {channel.mention} unlocked.")


@bot.command()
@commands.guild_only()
async def slowmode(ctx, seconds: int):
    if not has_mod_permission(ctx.author, ["manage_channels"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Channels** permission to use this.")
        return
    me = getattr(ctx.guild, "me", None)
    ch_perms = ctx.channel.permissions_for(me) if (me is not None and hasattr(ctx.channel, "permissions_for")) else None
    if ch_perms is not None and not ch_perms.manage_channels:
        await ctx.send(f"{EMOJI['cross']} I need the **Manage Channels** permission in this channel.")
        return
    if not 0 <= seconds <= 21600:
        await ctx.send(f"{EMOJI['cross']} Must be between 0 and 21600 seconds (6 hours). Use 0 to disable.")
        return
    try:
        await ctx.channel.edit(slowmode_delay=seconds)
    except discord.Forbidden:
        await ctx.send(f"{EMOJI['cross']} I don't have permission to edit this channel.")
        return
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Couldn't set slowmode: {e}")
        return
    await ctx.send(f"{EMOJI['snail']} Slowmode set to **{seconds}s**." if seconds else f"{EMOJI['snail']} Slowmode disabled.")


@bot.command(name="deletecase", aliases=["delcase"])
@commands.guild_only()
async def deletecase_cmd(ctx, case_id: int):
    if not has_mod_permission(ctx.author, ["manage_guild"]):
        await ctx.send(f"{EMOJI['cross']} You need the **Manage Server** permission to use this.")
        return
    guild_data = mod_cases.get(ctx.guild.id)
    cases = guild_data.get("cases") if isinstance(guild_data, dict) else None
    if not isinstance(cases, list) or not cases:
        await ctx.send(f"{EMOJI['cross']} No cases found for this server.")
        return
    remaining = [c for c in cases if not (isinstance(c, dict) and c.get("id") == case_id)]
    if len(remaining) == len(cases):
        await ctx.send(f"{EMOJI['cross']} Case #{case_id} not found.")
        return
    guild_data["cases"] = remaining
    try:
        save_mod_cases()
    except Exception as e:
        guild_data["cases"] = cases
        await ctx.send(f"{EMOJI['cross']} Couldn't delete that case: {e}")
        return
    await ctx.send(f"{EMOJI['check']} Case #{case_id} deleted.")
