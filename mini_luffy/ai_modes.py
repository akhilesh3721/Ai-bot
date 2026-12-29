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
        "Switch back with `{p}normal`, or cool off with `{p}chill`.",
        ACCENT_COOK,
        "PERSONALITY  •  HIGH CHAOS",
    ),
    "chill": (
        "🌿 Chill Mode: ON",
        "no stress, no rush, everything's fine. mention me or reply whenever.\n"
        "`{p}cook` for spice again, `{p}normal` to reset.",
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
        await ctx.send("❌ You need **Manage Server** to change the AI mode here.")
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
        await ctx.send(f"❌ Couldn't save that AI mode: {e}")
        return
    title, body, color, eyebrow = MODE_META[mode]
    embed = discord.Embed(title=title, description=body.format(p=_ctx_prefix(ctx)), color=color)
    embed.set_author(name=eyebrow)
    if mode != "normal":
        embed.set_footer(text="Applies to AI replies in this server")
    await ctx.send(embed=embed)


@bot.command(name="cook")
async def cook_cmd(ctx):
    await _set_ai_mode(ctx, "cook")


@bot.command(name="chill")
async def chill_cmd(ctx):
    await _set_ai_mode(ctx, "chill")


@bot.command(name="normal")
async def normal_cmd(ctx):
    await _set_ai_mode(ctx, "normal")


@bot.command(name="mode")
async def mode_cmd(ctx):
    current = ai_modes.get(mode_key(ctx.guild, ctx.author), "normal")
    p = _ctx_prefix(ctx)
    title, _, color, eyebrow = MODE_META.get(current, MODE_META["normal"])
    embed = discord.Embed(
        title=f"{EMOJI['settings']} AI Mode: {current.title()}",
        description=f"Switch personalities with `{p}cook`, `{p}chill`, or `{p}normal`.",
        color=color,
    )
    embed.set_author(name=eyebrow)
    await ctx.send(embed=embed)
