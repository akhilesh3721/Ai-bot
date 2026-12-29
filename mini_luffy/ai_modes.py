import discord

from .aigate import ai_allowed_ctx, locked_text
from .config import EMOJI, MODE_ADMIN_ONLY
from .core import bot
from .embeds import ACCENT_BRAND, ACCENT_CHILL, ACCENT_COOK
from .modcases import has_mod_permission
from .storage import ai_modes, get_guild_prefix, mode_key, save_ai_modes


# --- AI MODES COMMANDS ---
MODE_META = {
    "cook": (
        f"{EMOJI['fire_anim']} Cook Mode: ON",
        "Roasting + total chaos engaged. Mention or reply to me and I will cook you.\n"
        "Switch back with `{p}mode normal`, or cool off with `{p}mode chill`.",
        ACCENT_COOK,
        "PERSONALITY  •  HIGH CHAOS",
    ),
    "chill": (
        f"{EMOJI['leaf']} Chill Mode: ON",
        "no stress, no rush, everything's fine. mention me or reply whenever.\n"
        "`{p}mode cook` for spice again, `{p}mode normal` to reset.",
        ACCENT_CHILL,
        "PERSONALITY  •  RELAXED",
    ),
    "normal": (
        f"{EMOJI['robot']} Normal Mode",
        "Back to classic friendly Mini Luffy — warm, helpful, and natural.",
        ACCENT_BRAND,
        "PERSONALITY  •  DEFAULT",
    ),
}


def _ctx_prefix(ctx):
    try:
        return get_guild_prefix(ctx)
    except Exception:
        return ","


async def _set_ai_mode(ctx, mode):
    if not ai_allowed_ctx(ctx):
        await ctx.send(locked_text(_ctx_prefix(ctx)))
        return
    if ctx.guild and MODE_ADMIN_ONLY and not has_mod_permission(ctx.author, ["manage_guild"]):
        await ctx.send(f"{EMOJI['cross']} You need **Manage Server** to change the AI mode here.")
        return
    key = mode_key(ctx.guild, ctx.author)
    missing = object()
    previous = ai_modes.get(key, missing)
    if mode == "normal":
        ai_modes.pop(key, None)
    else:
        ai_modes[key] = mode
    try:
        save_ai_modes()
    except Exception as e:
        if previous is missing:
            ai_modes.pop(key, None)
        else:
            ai_modes[key] = previous
        await ctx.send(f"{EMOJI['cross']} Couldn't save that AI mode: {e}")
        return
    title, body, color, eyebrow = MODE_META[mode]
    embed = discord.Embed(title=title, description=body.format(p=_ctx_prefix(ctx)), color=color)
    embed.set_author(name=eyebrow)
    if mode != "normal":
        embed.set_footer(text="Applies to AI replies in this server")
    await ctx.send(embed=embed)


@bot.command(name="mode")
async def mode_cmd(ctx, choice: str = None):
    if choice is not None:
        normalized = choice.strip().lower()
        if normalized not in MODE_META:
            p = _ctx_prefix(ctx)
            await ctx.send(f"{EMOJI['cross']} Unknown mode. Use `{p}mode cook`, `{p}mode chill`, or `{p}mode normal`.")
            return
        await _set_ai_mode(ctx, normalized)
        return
    current = ai_modes.get(mode_key(ctx.guild, ctx.author), "normal")
    p = _ctx_prefix(ctx)
    _, _, color, eyebrow = MODE_META.get(current, MODE_META["normal"])
    embed = discord.Embed(
        title=f"{EMOJI['settings']} AI Mode: {current.title()}",
        description=f"Switch personalities with `{p}mode cook`, `{p}mode chill`, or `{p}mode normal`.",
        color=color,
    )
    embed.set_author(name=eyebrow)
    await ctx.send(embed=embed)
