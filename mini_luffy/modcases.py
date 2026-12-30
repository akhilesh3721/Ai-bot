import discord
from datetime import datetime, timezone

from .config import EMOJI, OWNER_ID
from .embeds import style_embed
from .store import load_int_keys, save_json
from .v2 import LuffyPanel, panel_button


# --- MODERATION CASES ---
MOD_CASES_FILE = "mod_cases.json"
MAX_TIMEOUT_SECONDS = 28 * 86400  # Discord's hard limit
MAX_REASON_LENGTH = 900           # embed field values cap at 1024; leave room for formatting
CASES_PER_PAGE = 5
MOD_PERMS = ["manage_messages", "moderate_members", "kick_members", "ban_members"]

# type -> (emoji, title, colour). One table so cards, logs and history all agree.
CASE_STYLES = {
    "warn":    (EMOJI["warn_anim"], "Warn", discord.Color.gold()),
    "timeout": (EMOJI["timeout"], "Timeout", discord.Color.orange()),
    "unmute":  (EMOJI["volumeup"], "Timeout Removed", discord.Color.green()),
    "kick":    (EMOJI["kick"], "Kick", discord.Color.red()),
    "ban":     (EMOJI["banuser"], "Ban", discord.Color.dark_red()),
    "unban":   (EMOJI["unlock"], "Unban", discord.Color.green()),
    "softban": (EMOJI["trash"], "Softban", discord.Color.dark_orange()),
    "note":    (EMOJI["note"], "Note", discord.Color.light_grey()),
    "unwarn":  (EMOJI["check"], "Warning Removed", discord.Color.green()),
}

def case_style(case_type):
    return CASE_STYLES.get(case_type, (EMOJI["adminpanel"], str(case_type).capitalize(), discord.Color.blurple()))

def _normalize_guild_data(data):
    if not isinstance(data, dict):
        return {"next_case": 1, "cases": []}
    cases = data.get("cases")
    clean_cases = [c for c in cases if isinstance(c, dict)] if isinstance(cases, list) else []
    next_case = data.get("next_case")
    try:
        next_case = int(next_case)
    except (TypeError, ValueError):
        next_case = 1
    max_id = 0
    for c in clean_cases:
        try:
            cid = int(c.get("id", 0))
        except (TypeError, ValueError):
            cid = 0
        if cid > max_id:
            max_id = cid
    if next_case < 1 or next_case <= max_id:
        next_case = max_id + 1
    return {"next_case": next_case, "cases": clean_cases}

def load_mod_cases():
    raw = load_int_keys(MOD_CASES_FILE)
    return {gid: _normalize_guild_data(data) for gid, data in raw.items()}

def save_mod_cases():
    save_json(MOD_CASES_FILE, mod_cases)

mod_cases = load_mod_cases()  # guild_id -> {"next_case": int, "cases": [ {...} ]}

def _guild_data(guild_id):
    data = mod_cases.get(guild_id)
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        data = _normalize_guild_data(data)
        mod_cases[guild_id] = data
    return data

async def resolve_member(guild, user_id):
    """Fetch a guild member from cache, falling back to HTTP when intents.members is disabled."""
    if guild is None or user_id is None:
        return None
    member = guild.get_member(user_id)
    if member is not None:
        return member
    fetcher = getattr(guild, "fetch_member", None)
    if not callable(fetcher):
        return None
    try:
        return await fetcher(user_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        return None
    except Exception:
        return None


def _parse_iso_utc(raw):
    when = datetime.fromisoformat(str(raw))
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when


def add_case(guild_id, case_type, moderator_id, target_id, reason, duration=None):
    guild_data = _guild_data(guild_id)
    prev_next = guild_data.get("next_case", 1)
    try:
        case_id = int(prev_next)
    except (TypeError, ValueError):
        case_id = 1
    if case_id < 1:
        case_id = 1
    guild_data["next_case"] = case_id + 1
    reason = (reason or "").strip() or "No reason provided."
    if len(reason) > MAX_REASON_LENGTH:
        reason = reason[: MAX_REASON_LENGTH - 1] + "…"
    case = {
        "id": case_id,
        "type": case_type,
        "moderator_id": moderator_id,
        "target_id": target_id,
        "reason": reason,
        "duration": duration,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    guild_data["cases"].append(case)
    try:
        save_mod_cases()
    except Exception:
        guild_data["next_case"] = prev_next
        if guild_data["cases"] and guild_data["cases"][-1] is case:
            guild_data["cases"].pop()
        raise
    return case

def get_case(guild_id, case_id):
    data = mod_cases.get(guild_id)
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        return None
    for case in data["cases"]:
        if isinstance(case, dict) and case.get("id") == case_id:
            return case
    return None

def is_active_warn(case):
    return case.get("type") == "warn" and not case.get("removed")

def member_cases(guild_id, user_id, warnings_only=False):
    """A user's cases, oldest first. warnings_only keeps every warn (including removed ones, so history stays honest)."""
    data = mod_cases.get(guild_id)
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        return []
    return [
        c for c in data["cases"]
        if isinstance(c, dict) and c.get("target_id") == user_id
        and (not warnings_only or c.get("type") == "warn")
    ]

def active_warning_count(guild_id, user_id):
    return sum(1 for c in member_cases(guild_id, user_id) if is_active_warn(c))

# --- CARDS ---
def _case_card(case, action_title, moderator_mention, target_display, avatar_url, color, timestamp=False):
    """The single card layout shared by the command reply, the mod-log post and the message views."""
    embed = discord.Embed(
        title=f"Case #{case.get('id', '?')} • {action_title}",
        description=f"{str(target_display)[:1000]} was processed by {str(moderator_mention)[:1000]}.",
        color=color,
    )
    embed.add_field(name="Action", value=str(action_title)[:1024], inline=True)
    embed.add_field(name="Moderator", value=str(moderator_mention)[:1024], inline=True)
    embed.add_field(name="Target", value=str(target_display)[:1024], inline=False)
    reason_text = str(case.get("reason") or "No reason provided.")
    if len(reason_text) > 1024:
        reason_text = reason_text[:1023] + "…"
    embed.add_field(name="Reason", value=reason_text, inline=False)
    if case.get("duration"):
        embed.add_field(name="Duration", value=str(case["duration"])[:1024], inline=True)
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    if timestamp:
        embed.timestamp = datetime.now(timezone.utc)
    return style_embed(embed)

def build_case_result_embed(case, action_title, moderator, target, color=None):
    """Compact moderation card shown right after an action."""
    avatar = getattr(target, "display_avatar", None)
    target_display = f"{target} (`{target.id}`)"
    return _case_card(
        case, action_title, moderator.mention, target_display,
        avatar.url if avatar else None,
        color or case_style(case.get("type"))[2],
    )

async def post_mod_log_to_guild(guild, moderator, case, action_title, color=None):
    channel_id = mod_log_channels.get(guild.id)
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel:
        return
    target = await resolve_member(guild, case["target_id"])
    target_display = target.mention if target else f"<@{case['target_id']}>"
    avatar = getattr(target, "display_avatar", None) if target else None
    embed = _case_card(
        case, action_title, moderator.mention, target_display,
        avatar.url if avatar else None,
        color or case_style(case.get("type"))[2],
        timestamp=True,
    )
    try:
        await channel.send(embed=embed)
    except Exception as e:
        print(f"Failed to post mod log: {e}")

async def post_mod_log(ctx, case, action_title, color=None):
    await post_mod_log_to_guild(ctx.guild, ctx.author, case, action_title, color)

MOD_LOG_FILE = "mod_log_channels.json"

def load_mod_log_channels():
    return load_int_keys(MOD_LOG_FILE)

def save_mod_log_channels():
    save_json(MOD_LOG_FILE, mod_log_channels)

mod_log_channels = load_mod_log_channels()  # guild_id -> channel_id


def build_case_detail_embed(guild, case):
    """Everything about one case (used by ,case <id>)."""
    emoji, title, color = case_style(case.get("type"))
    embed = discord.Embed(title=f"{emoji} Case #{case.get('id')} • {title}"[:256], color=color)
    target_id = case.get("target_id")
    embed.add_field(name="Target", value=f"<@{target_id}> (`{target_id}`)"[:1024], inline=False)
    embed.add_field(name="Moderator", value=f"<@{case.get('moderator_id')}>"[:1024], inline=True)
    if case.get("duration"):
        embed.add_field(name="Duration", value=str(case["duration"])[:1024], inline=True)
    try:
        when = _parse_iso_utc(case["timestamp"])
        embed.add_field(name="When", value=f"<t:{int(when.timestamp())}:F> (<t:{int(when.timestamp())}:R>)", inline=False)
    except (KeyError, ValueError, TypeError):
        pass
    base_reason = str(case.get("reason") or "No reason provided.")
    if case.get("removed"):
        max_base = max(1, 1020 - 4)
        base_reason = base_reason[:max_base]
        reason = f"~~{base_reason}~~"
    else:
        reason = base_reason[:1024]
    if len(reason) > 1024:
        reason = reason[:1023] + "…"
    embed.add_field(name="Reason", value=reason, inline=False)
    if case.get("removed"):
        embed.add_field(name="Status", value="Removed (no longer counts as an active warning)", inline=False)
    if case.get("edited_by"):
        embed.set_footer(text=f"Reason last edited by user {case['edited_by']}")
    member = guild.get_member(target_id) if guild and target_id is not None else None
    avatar = getattr(member, "display_avatar", None) if member else None
    if avatar:
        embed.set_thumbnail(url=avatar.url)
    return style_embed(embed)


class CasesPager(LuffyPanel):
    """Paginated history for one member, newest first. Warnings-only toggle, Prev/Next, Close.
    Only the person who opened it can press the buttons."""

    def __init__(self, guild, member, author_id, warnings_only=False):
        super().__init__(timeout=120)
        self.guild, self.member, self.author_id = guild, member, author_id
        self.warnings_only = warnings_only
        self.page = 0
        self._sync()

    def _records(self):
        return list(reversed(member_cases(self.guild.id, self.member.id, self.warnings_only)))

    def _pages(self):
        return max(1, -(-len(self._records()) // CASES_PER_PAGE))

    def _sync(self):
        self.page = max(0, min(self.page, self._pages() - 1))
        prev_btn = self.control_by_name("prev")
        next_btn = self.control_by_name("next")
        toggle = self.control_by_name("toggle")
        if prev_btn is not None:
            prev_btn.disabled = self.page == 0
        if next_btn is not None:
            next_btn.disabled = self.page >= self._pages() - 1
        if toggle is not None:
            toggle.label = "Show all" if self.warnings_only else "Warnings only"

    def embed(self):
        records = self._records()
        title = f"{EMOJI['warn_anim']} Warning History" if self.warnings_only else f"{EMOJI['adminpanel']} Moderation History"
        active = active_warning_count(self.guild.id, self.member.id)
        embed = discord.Embed(
            title=f"{title} • {self.member.display_name}"[:256],
            description=f"{self.member.mention}  •  `{len(records)}` record(s)  •  `{active}` active warning(s)"[:4096],
            color=discord.Color.orange() if self.warnings_only else discord.Color.blurple(),
        )
        embed.set_author(name=f"CASE LOG  •  PAGE {self.page + 1}/{self._pages()}")
        avatar = getattr(self.member, "display_avatar", None)
        if avatar:
            embed.set_thumbnail(url=avatar.url)
        if not records:
            embed.description += "\n\nNo records found."
            return style_embed(embed)
        start = self.page * CASES_PER_PAGE
        for case in records[start : start + CASES_PER_PAGE]:
            emoji, label, _ = case_style(case.get("type"))
            duration = f" • {case['duration']}" if case.get("duration") else ""
            raw_reason = str(case.get("reason") or "No reason provided.")
            if len(raw_reason) > 360:
                raw_reason = raw_reason[:359] + "…"
            reason = f"~~{raw_reason}~~ *(removed)*" if case.get("removed") else raw_reason
            try:
                when = _parse_iso_utc(case.get("timestamp") or "")
                when_text = f"<t:{int(when.timestamp())}:R>"
            except (ValueError, TypeError):
                when_text = str(case.get("timestamp") or "")[:10]
            embed.add_field(
                name=f"{emoji} #{case.get('id')} • {label}{duration}"[:256],
                value=f"By <@{case.get('moderator_id')}>  •  {when_text}\n{reason}"[:1024],
                inline=False,
            )
        embed.set_footer(text="Newest first • ,case <id> for full details")
        return style_embed(embed)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("This isn't your history view - run `,cases` yourself.", ephemeral=True)
            return False
        return True

    async def _refresh(self, interaction):
        self._sync()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @panel_button(label="Prev", emoji=EMOJI["arrow_left"], style=discord.ButtonStyle.secondary, row=0)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        await self._refresh(interaction)

    @panel_button(label="Next", emoji=EMOJI["arrow_right"], style=discord.ButtonStyle.secondary, row=0)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await self._refresh(interaction)

    @panel_button(label="Warnings only", emoji=EMOJI["warn_anim"], style=discord.ButtonStyle.primary, row=0)
    async def toggle(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.warnings_only = not self.warnings_only
        self.page = 0
        await self._refresh(interaction)

    @panel_button(label="Close", emoji=EMOJI["cross"], style=discord.ButtonStyle.danger, row=0)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.controls:
            child.disabled = True
        try:
            await interaction.response.edit_message(view=self)
        finally:
            self.stop()

    async def on_timeout(self):
        for child in self.controls:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


def build_member_cases_embed(guild, member, warnings_only=False):
    """First page of a member's history (kept for callers that just want an embed)."""
    pager = CasesPager(guild, member, 0, warnings_only)
    try:
        return pager.embed()
    finally:
        pager.stop()


def has_mod_permission(member, perms):
    """True if member is the bot owner or has any of the named guild permission attrs."""
    if getattr(member, "id", None) == OWNER_ID:
        return True
    author_perms = getattr(member, "guild_permissions", None)
    if author_perms is None:
        return False
    return any(getattr(author_perms, p, False) for p in perms)


def hierarchy_error(ctx, member, verb, bot_user_id=None):
    """Reason a member can't be moderated by ctx.author / the bot, or None if it's fine.
    Covers self, the bot, the server owner and role-order checks in one place."""
    if member.id == ctx.author.id:
        return f"{EMOJI['cross']} You can't {verb} yourself."
    if bot_user_id is not None and member.id == bot_user_id:
        return f"{EMOJI['cross']} Nice try."
    if member.id == ctx.guild.owner_id:
        return f"{EMOJI['cross']} You can't {verb} the server owner."
    author_top = getattr(ctx.author, "top_role", None)
    member_top = getattr(member, "top_role", None)
    if member_top is not None and author_top is not None and member_top >= author_top and ctx.author.id != ctx.guild.owner_id:
        return f"{EMOJI['cross']} You can't {verb} someone with an equal or higher role than you."
    bot_member = getattr(ctx.guild, "me", None)
    bot_top = getattr(bot_member, "top_role", None) if bot_member else None
    if member_top is not None and bot_top is not None and member_top >= bot_top:
        return f"{EMOJI['cross']} I can't {verb} someone with an equal or higher role than me."
    return None


class ConfirmView(LuffyPanel):
    """Yes/No confirmation, Wick-style. Only the original command author can respond."""
    def __init__(self, author_id, timeout=15):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.value = None
        self.message = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("This confirmation isn't for you.", ephemeral=True)
            return False
        return True

    async def _disable_and_stop(self, interaction, value):
        self.value = value
        for child in self.controls:
            child.disabled = True
        try:
            await interaction.response.edit_message(view=self)
        finally:
            self.stop()

    async def on_timeout(self):
        for child in self.controls:
            child.disabled = True

    @panel_button(label="Yes", style=discord.ButtonStyle.success)
    async def confirm_yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._disable_and_stop(interaction, True)

    @panel_button(label="No", style=discord.ButtonStyle.danger)
    async def confirm_no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._disable_and_stop(interaction, False)

async def ask_confirmation(ctx, action, target, extra_fields=None, reason=None):
    """Shows the Yes/No confirm card. Returns (value, message) - value is True/False/None (None = timed out).
    The caller edits `message` into the result instead of sending a new one, Wick-style.
    On timeout the card is replaced with a short 'timed out' notice so no dead buttons are left behind."""
    embed = discord.Embed(title="Do you want to proceed?", color=discord.Color.orange())
    embed.add_field(name="Action", value=str(action)[:1024], inline=False)
    embed.add_field(name="Target", value=f"{target} (`{target.id}`)"[:1024], inline=False)
    for name, value in (extra_fields or {}).items():
        embed.add_field(name=str(name)[:256], value=str(value)[:1024], inline=False)
    embed.add_field(name="Reason", value=str(reason or "No reason provided.")[:MAX_REASON_LENGTH], inline=False)
    embed.set_footer(text="Click Yes or No to confirm! You have 15 seconds.")

    view = ConfirmView(ctx.author.id)
    msg = await ctx.send(embed=embed, view=view)
    view.message = msg
    await view.wait()
    if view.value is None:
        try:
            await msg.edit(content=f"{EMOJI['loading']} Timed out - no action was taken.", embed=None, view=None)
        except Exception:
            pass
    return view.value, msg
