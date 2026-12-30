import discord
from datetime import timedelta
from discord.ext import commands

from .config import EMOJI
from .core import bot
from .embeds import style_embed
from .modcases import (
    CasesPager, add_case, build_case_result_embed, has_mod_permission, member_cases,
    post_mod_log_to_guild, resolve_member,
)
from .v2 import LuffyPanel, panel_button


class ModerationReasonModal(discord.ui.Modal):
    def __init__(self, panel, action):
        super().__init__(title=f"{action} member")
        self.panel = panel
        self.action = action
        self.reason = discord.ui.TextInput(
            label="Reason",
            placeholder="Optional reason shown in the case record",
            required=False,
            max_length=400,
            style=discord.TextStyle.paragraph,
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)

        async def fail(text):
            try:
                await interaction.edit_original_response(content=text, embed=None)
            except Exception:
                try:
                    await interaction.followup.send(text, ephemeral=True)
                except Exception:
                    pass

        reason = (self.reason.value or "").strip() or "No reason provided."
        guild = interaction.guild
        if guild is None:
            await fail(f"{EMOJI['cross']} This can only be used in a server.")
            return
        target = await resolve_member(guild, self.panel.target_id)
        if target is None:
            await fail(f"{EMOJI['cross']} That member is no longer in this server.")
            return

        if self.action == "Warn":
            if not has_mod_permission(interaction.user, ["manage_messages"]):
                await fail(f"{EMOJI['cross']} You need Manage Messages to warn members.")
                return
            if target.id == interaction.user.id:
                await fail(f"{EMOJI['cross']} You can't warn yourself.")
                return
            if target.id == guild.owner_id:
                await fail(f"{EMOJI['cross']} You can't warn the server owner.")
                return
            if getattr(bot.user, "id", None) == target.id:
                await fail(f"{EMOJI['cross']} Nice try.")
                return
            try:
                case = add_case(guild.id, "warn", interaction.user.id, target.id, reason)
            except Exception as exc:
                await fail(f"{EMOJI['cross']} Couldn't save warning case: {exc}")
                return
            result = build_case_result_embed(case, "Warn", interaction.user, target)
            await post_mod_log_to_guild(guild, interaction.user, case, "Warn")
            try:
                await interaction.edit_original_response(embed=result)
            except Exception:
                try:
                    await interaction.followup.send(embed=result, ephemeral=True)
                except Exception:
                    pass
            return

        if self.action == "Note":
            if not has_mod_permission(interaction.user, ["manage_messages"]):
                await fail(f"{EMOJI['cross']} You need Manage Messages to add notes.")
                return
            try:
                case = add_case(guild.id, "note", interaction.user.id, target.id, reason)
            except Exception as exc:
                await fail(f"{EMOJI['cross']} Couldn't save note case: {exc}")
                return
            result = build_case_result_embed(case, "Note", interaction.user, target)
            await post_mod_log_to_guild(guild, interaction.user, case, "Note")
            try:
                await interaction.edit_original_response(embed=result)
            except Exception:
                try:
                    await interaction.followup.send(embed=result, ephemeral=True)
                except Exception:
                    pass
            return

        if not has_mod_permission(interaction.user, ["moderate_members"]):
            await fail(f"{EMOJI['cross']} You need Timeout Members to timeout members.")
            return
        bot_perms = getattr(getattr(guild, "me", None), "guild_permissions", None)
        if bot_perms is None or not bot_perms.moderate_members:
            await fail(f"{EMOJI['cross']} I don't have the Timeout Members permission.")
            return
        bot_id = getattr(getattr(bot, "user", None), "id", None)
        if target.id == interaction.user.id or target.id == guild.owner_id or (bot_id is not None and target.id == bot_id):
            await fail(f"{EMOJI['cross']} You can't timeout that member.")
            return
        author_top = getattr(interaction.user, "top_role", None)
        target_top = getattr(target, "top_role", None)
        if (
            author_top is not None and target_top is not None
            and target_top >= author_top and interaction.user.id != guild.owner_id
        ):
            await fail(f"{EMOJI['cross']} Your role is not high enough to timeout that member.")
            return
        me = getattr(guild, "me", None)
        me_top = getattr(me, "top_role", None) if me else None
        if target_top is not None and me_top is not None and target_top >= me_top:
            await fail(f"{EMOJI['cross']} My role is not high enough to timeout that member.")
            return

        duration = "10m"
        try:
            await target.timeout(
                discord.utils.utcnow() + timedelta(minutes=10),
                reason=f"By {interaction.user} ({interaction.user.id}): {reason}"[:512],
            )
        except discord.Forbidden:
            await fail(f"{EMOJI['cross']} I don't have permission to timeout that member.")
            return
        except Exception as exc:
            await fail(f"{EMOJI['cross']} Timeout failed: {exc}")
            return

        try:
            case = add_case(guild.id, "timeout", interaction.user.id, target.id, reason, duration)
        except Exception as exc:
            await fail(f"{EMOJI['warn_anim']} Member timed out, but failed to save case: {exc}")
            return
        result = build_case_result_embed(case, "Timeout", interaction.user, target)
        await post_mod_log_to_guild(guild, interaction.user, case, "Timeout")
        try:
            await interaction.edit_original_response(embed=result)
        except Exception:
            try:
                await interaction.followup.send(embed=result, ephemeral=True)
            except Exception:
                pass


class ModerationPanelView(LuffyPanel):
    def __init__(self, target_id, timeout=180):
        super().__init__(timeout=timeout)
        self.target_id = target_id
        self.message = None

    async def target(self, guild):
        return await resolve_member(guild, self.target_id) if guild else None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not has_mod_permission(
            interaction.user,
            ["manage_messages", "moderate_members", "kick_members", "ban_members"],
        ):
            await interaction.response.send_message(
                f"{EMOJI['cross']} You need a moderation permission to use this panel.",
                ephemeral=True,
            )
            return False
        return True

    @panel_button(label="Warn", emoji=EMOJI["warn_anim"], style=discord.ButtonStyle.secondary, row=0)
    async def warn_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not has_mod_permission(interaction.user, ["manage_messages"]):
            await interaction.response.send_message(f"{EMOJI['cross']} You need Manage Messages to warn members.", ephemeral=True)
            return
        await interaction.response.send_modal(ModerationReasonModal(self, "Warn"))

    @panel_button(label="Note", emoji=EMOJI["note"], style=discord.ButtonStyle.secondary, row=0)
    async def note_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not has_mod_permission(interaction.user, ["manage_messages"]):
            await interaction.response.send_message(f"{EMOJI['cross']} You need Manage Messages to add notes.", ephemeral=True)
            return
        await interaction.response.send_modal(ModerationReasonModal(self, "Note"))

    @panel_button(label="Timeout 10m", emoji=EMOJI["timeout"], style=discord.ButtonStyle.primary, row=0)
    async def timeout_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not has_mod_permission(interaction.user, ["moderate_members"]):
            await interaction.response.send_message(f"{EMOJI['cross']} You need Timeout Members to use this action.", ephemeral=True)
            return
        await interaction.response.send_modal(ModerationReasonModal(self, "Timeout"))

    @panel_button(label="Cases", emoji=EMOJI["openfolder"], style=discord.ButtonStyle.secondary, row=0)
    async def cases_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not has_mod_permission(interaction.user, ["manage_messages", "moderate_members"]):
            await interaction.response.send_message(f"{EMOJI['cross']} You need Manage Messages or Timeout Members to view cases.", ephemeral=True)
            return
        target = await self.target(interaction.guild)
        if target is None:
            await interaction.response.send_message(f"{EMOJI['cross']} That member is no longer in this server.", ephemeral=True)
            return
        pager = CasesPager(interaction.guild, target, interaction.user.id)
        await interaction.response.send_message(embed=pager.embed(), view=pager, ephemeral=True)
        try:
            pager.message = await interaction.original_response()
        except Exception:
            pass

    @panel_button(label="Refresh", emoji=EMOJI["refresh_anim"], style=discord.ButtonStyle.secondary, row=1)
    async def refresh_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        target = await self.target(interaction.guild)
        if target is None:
            await interaction.response.send_message(f"{EMOJI['cross']} That member is no longer in this server.", ephemeral=True)
            return
        await interaction.response.edit_message(embed=build_moderation_panel_embed(interaction.guild, target), view=self)

    @panel_button(label="Close", emoji=EMOJI["cross"], style=discord.ButtonStyle.danger, row=1)
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.controls:
            child.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()

    async def on_timeout(self):
        for child in self.controls:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


def build_moderation_panel_embed(guild, member):
    from .embeds import ACCENT_DANGER, ACCENT_SUCCESS, ACCENT_WARN
    cases = member_cases(guild.id, member.id)
    warnings = [case for case in cases if case.get("type") == "warn" and not case.get("removed")]
    timed_out = False
    timeout_text = "None"
    if getattr(member, "timed_out_until", None):
        remaining = member.timed_out_until - discord.utils.utcnow()
        if remaining.total_seconds() > 0:
            timed_out = True
            timeout_text = f"Until <t:{int(member.timed_out_until.timestamp())}:R>"

    if timed_out or len(warnings) >= 3:
        status_label, color = "● HIGH RISK / ACTIONED", ACCENT_DANGER
    elif len(warnings) >= 1:
        status_label, color = "● WATCHLIST", ACCENT_WARN
    else:
        status_label, color = "● CLEAN RECORD", ACCENT_SUCCESS

    created_at = getattr(member, "created_at", None)
    new_account = False
    if created_at is not None:
        new_account = (discord.utils.utcnow() - created_at).days < 14
    joined_at = getattr(member, "joined_at", None)

    desc_lines = [f"{member.mention}  •  `{member.id}`"]
    if new_account:
        desc_lines.append("🆕 *Account is less than 14 days old*")

    embed = discord.Embed(
        title=f"{EMOJI['adminpanel']} {member.display_name}"[:256],
        description="\n".join(desc_lines)[:4096],
        color=color,
    )
    embed.set_author(name=f"MODERATION PANEL  •  {status_label}")
    avatar = getattr(member, "display_avatar", None)
    if avatar:
        embed.set_thumbnail(url=avatar.url)
    embed.add_field(name="Active Warns", value=f"`{len(warnings)}`", inline=True)
    embed.add_field(name="Total Cases", value=f"`{len(cases)}`", inline=True)
    embed.add_field(name="Timeout", value=timeout_text, inline=True)
    embed.add_field(name="Joined", value=discord.utils.format_dt(joined_at, "R") if joined_at else "Unknown", inline=True)
    embed.add_field(name="Created", value=discord.utils.format_dt(created_at, "R") if created_at else "Unknown", inline=True)
    embed.set_footer(text="Permission-checked quick actions • Logged automatically")
    return style_embed(embed)


@bot.command()
@commands.guild_only()
async def modpanel(ctx, member: discord.Member):
    if not has_mod_permission(
        ctx.author,
        ["manage_messages", "moderate_members", "kick_members", "ban_members"],
    ):
        await ctx.send(f"{EMOJI['cross']} You need a moderation permission to use this panel.")
        return
    view = ModerationPanelView(member.id)
    try:
        msg = await ctx.send(embed=build_moderation_panel_embed(ctx.guild, member), view=view)
    except Exception as e:
        view.stop()
        print(f"[ModPanel] Failed to send panel: {e!r}")
        raise
    view.message = msg
