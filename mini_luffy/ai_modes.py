
from .aigate import ai_allowed_ctx, locked_text
from .config import MODE_ADMIN_ONLY
from .core import bot
from .modcases import has_mod_permission
from .storage import ai_modes, get_guild_prefix, mode_key, save_ai_modes


# --- AI MODES COMMANDS ---
MODE_ANNOUNCE = {
    "cook": (
        "🔥 **COOK MODE: ON**\n"
        "Roasting + full chaos. Mention me or reply to me and I will cook you.\n"
        "Say `{p}normal` if you can't handle the heat, or `{p}chill` to cool off."
    ),
    "chill": (
        "🌿 **CHILL MODE: ON**\n"
        "no stress, no rush, everything's fine. mention me or reply whenever.\n"
        "`{p}cook` if you want it spicy again, `{p}normal` to reset."
    ),
    "normal": "✅ Back to **normal mode**. Same old Mini Luffy.",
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
    scope = "this server" if ctx.guild else "your DMs"
    text = MODE_ANNOUNCE[mode].format(p=_ctx_prefix(ctx))
    if mode != "normal":
        text += f"\n-# Applies to AI replies in {scope}."
    await ctx.send(text)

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
    await ctx.send(f"🎚️ AI mode: **{current}**\nSwitch with `{p}cook`, `{p}chill` or `{p}normal`.")
