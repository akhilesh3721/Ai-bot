import asyncio
import math
import random
import time
import discord
from discord.ext import commands
from urllib.parse import quote
from memory import clear_memory, forget_profile, get_profile, remember_fact, save_memory, set_nickname

from .ai import parse_remember_command
from .config import DEFAULT_PREFIX, EMOJI, OWNER_ID
from .core import bot
from .embeds import (
    ACCENT_BRAND,
    ACCENT_DANGER,
    ACCENT_GOLD,
    ACCENT_INFO,
    ACCENT_SUCCESS,
    ACCENT_WARN,
    format_uptime,
    meter_bar,
)
from .storage import allowed_channels, blocked_users, bot_stats, prefixes, save_allowed_channels, save_blocklist, save_prefixes
from .usage import command_usage_error
from .v2 import LuffyPanel, panel_button


# --- BASIC COMMANDS ---
@bot.command()
async def ping(ctx):
    t0 = time.monotonic()
    raw_latency = bot.latency
    gateway_ms = round(raw_latency * 1000) if isinstance(raw_latency, (int, float)) and math.isfinite(raw_latency) else 0
    loading = discord.Embed(title=f"{EMOJI['loading']} Pinging...", description="Measuring gateway & API round-trip...", color=ACCENT_INFO)
    msg = await ctx.send(embed=loading)
    api_ms = round((time.monotonic() - t0) * 1000)

    if gateway_ms < 80:
        color, health = ACCENT_SUCCESS, f"{EMOJI['dot_green']} Excellent"
    elif gateway_ms < 150:
        color, health = ACCENT_GOLD, f"{EMOJI['dot_gold']} Good"
    elif gateway_ms < 250:
        color, health = ACCENT_WARN, f"{EMOJI['dot_orange']} Fair"
    else:
        color, health = ACCENT_DANGER, f"{EMOJI['dot_red']} High latency"

    uptime = format_uptime(time.time() - getattr(bot, "started_at", time.time()))
    try:
        import wavelink
        nodes = sum(1 for n in wavelink.Pool.nodes.values() if n.status is wavelink.NodeStatus.CONNECTED)
        lavalink_text = f"`{nodes}` online"
    except Exception:
        lavalink_text = "`—`"

    embed = discord.Embed(title=f"{EMOJI['ping']} Pong!", description=f"Connection status: **{health}**", color=color)
    embed.set_author(name="SYSTEM DIAGNOSTICS")
    embed.add_field(name="Gateway", value=f"`{gateway_ms} ms`", inline=True)
    embed.add_field(name="API RTT", value=f"`{api_ms} ms`", inline=True)
    embed.add_field(name="Uptime", value=f"`{uptime}`", inline=True)
    embed.add_field(name="Servers", value=f"`{len(bot.guilds)}`", inline=True)
    embed.add_field(name="Lavalink", value=lavalink_text, inline=True)
    embed.set_footer(text=f"Signal meter: {meter_bar(max(0, 300 - gateway_ms), 300, width=8)}")
    try:
        await msg.edit(embed=embed)
    except Exception:
        pass


@bot.hybrid_command(name="setprefix")
@commands.guild_only()
@commands.has_guild_permissions(manage_guild=True)
async def setprefix(ctx, prefix: str):
    """Change this server's text-command prefix. Use 'reset' to restore ','."""
    prefix = prefix.strip()
    missing = object()
    previous = prefixes.get(ctx.guild.id, missing)
    if prefix.lower() in {"reset", "default"}:
        prefixes.pop(ctx.guild.id, None)
        try:
            save_prefixes()
        except Exception as e:
            if previous is not missing:
                prefixes[ctx.guild.id] = previous
            await ctx.send(f"{EMOJI['cross']} Couldn't save that prefix: {e}")
            return
        await ctx.send(f"{EMOJI['check']} Prefix reset to `{DEFAULT_PREFIX}`.")
        return
    if not prefix or len(prefix) > 5 or any(char.isspace() for char in prefix):
        await ctx.send(f"{EMOJI['cross']} Prefix must be 1-5 characters with no spaces.")
        return
    prefixes[ctx.guild.id] = prefix
    try:
        save_prefixes()
    except Exception as e:
        if previous is missing:
            prefixes.pop(ctx.guild.id, None)
        else:
            prefixes[ctx.guild.id] = previous
        await ctx.send(f"{EMOJI['cross']} Couldn't save that prefix: {e}")
        return
    await ctx.send(f"{EMOJI['check']} Prefix changed to `{prefix}`. Slash commands are still available.")


@bot.command()
async def clearmemory(ctx):
    if getattr(ctx, "interaction", None) is not None and not ctx.interaction.response.is_done():
        await ctx.defer()
    ok = await asyncio.to_thread(clear_memory, ctx.author.id)
    if ok:
        await ctx.send(f"{EMOJI['brain']} Memory cleared.")
    else:
        await ctx.send(f"{EMOJI['cross']} Memory storage isn't available right now (or couldn't clear).")


@bot.command()
async def forget(ctx):
    """Clears the nickname + explicitly-remembered facts (,remember / 'call me X')."""
    await asyncio.to_thread(forget_profile, ctx.author.id)
    await ctx.send(f"{EMOJI['trash']} Forgot your nickname and anything you asked me to remember about you.")


@bot.command()
async def profile(ctx):
    """Shows what the bot currently remembers about you."""
    data = await asyncio.to_thread(get_profile, ctx.author.id)
    if not isinstance(data, dict):
        data = {}
    nickname = str(data.get("nickname") or ctx.author.display_name)
    interactions = int(data.get("interactions", 0) or 0)
    facts = data.get("facts") if isinstance(data.get("facts"), list) else []

    embed = discord.Embed(title=f"{EMOJI['robot']} {ctx.author.display_name}'s Memory", color=ACCENT_BRAND)
    embed.set_author(name="PERSONAL AI PROFILE")
    avatar = getattr(ctx.author, "display_avatar", None)
    if avatar:
        embed.set_thumbnail(url=avatar.url)
    embed.add_field(name="Calls you", value=f"**{nickname[:100]}**", inline=True)
    embed.add_field(name="Interactions", value=f"`{interactions:,}`", inline=True)
    embed.add_field(name="Saved facts", value=f"`{len(facts)}`", inline=True)
    if facts:
        facts_text = "\n".join(f"`{i:02d}`  {f}" for i, f in enumerate(facts, 1))
        if len(facts_text) > 1024:
            facts_text = facts_text[:990].rstrip() + "\n… (list trimmed)"
        embed.add_field(name="Remembered Facts", value=facts_text, inline=False)
    else:
        embed.add_field(
            name="Remembered Facts",
            value="-# Nothing saved yet — use `,remember <fact>` or tell me \"remember that ...\"",
            inline=False,
        )
    embed.set_footer(text="Use ,forget to wipe your nickname & saved facts")
    await ctx.send(embed=embed)


@bot.command(with_app_command=False)
async def setchannel(ctx):
    if ctx.author.id != OWNER_ID:
        return
    if ctx.guild is None:
        await ctx.send(f"{EMOJI['cross']} This command must be used in a server.")
        return
    previous = allowed_channels.get(ctx.guild.id)
    had_previous = ctx.guild.id in allowed_channels
    allowed_channels[ctx.guild.id] = ctx.channel.id
    try:
        save_allowed_channels()
    except Exception as e:
        if had_previous:
            allowed_channels[ctx.guild.id] = previous
        else:
            allowed_channels.pop(ctx.guild.id, None)
        await ctx.send(f"{EMOJI['cross']} Couldn't save that channel: {e}")
        return
    await ctx.send(f"{EMOJI['check']} AI channel set to <#{ctx.channel.id}> for this server.")


@bot.command(with_app_command=False)
async def removechannel(ctx):
    if ctx.author.id != OWNER_ID:
        return
    if ctx.guild is None:
        await ctx.send(f"{EMOJI['cross']} This command must be used in a server.")
        return
    missing = object()
    previous = allowed_channels.pop(ctx.guild.id, missing)
    try:
        save_allowed_channels()
    except Exception as e:
        if previous is not missing:
            allowed_channels[ctx.guild.id] = previous
        await ctx.send(f"{EMOJI['cross']} Couldn't save that change: {e}")
        return
    await ctx.send(f"{EMOJI['check']} Channel restriction removed for this server.")


@bot.command(with_app_command=False)
async def block(ctx, user: discord.User):
    if ctx.author.id != OWNER_ID:
        return
    if user.id == OWNER_ID:
        await ctx.send(f"{EMOJI['cross']} Can't block the owner.")
        return
    already = user.id in blocked_users
    blocked_users.add(user.id)
    try:
        save_blocklist()
    except Exception as e:
        if not already:
            blocked_users.discard(user.id)
        await ctx.send(f"{EMOJI['cross']} Couldn't save the blocklist: {e}")
        return
    await ctx.send(f"{EMOJI['disabled']} Blocked user `{user}` (`{user.id}`).")


@block.error
async def block_error(ctx, error):
    if ctx.author.id != OWNER_ID:
        return
    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
        await ctx.send(f"{EMOJI['cross']} Usage: `,block @user` or `,block <user_id>`")
    else:
        await command_usage_error(ctx, error)


@bot.command(with_app_command=False)
async def unblock(ctx, user: discord.User):
    if ctx.author.id != OWNER_ID:
        return
    was_blocked = user.id in blocked_users
    blocked_users.discard(user.id)
    try:
        save_blocklist()
    except Exception as e:
        if was_blocked:
            blocked_users.add(user.id)
        await ctx.send(f"{EMOJI['cross']} Couldn't save the blocklist: {e}")
        return
    await ctx.send(f"{EMOJI['check']} Unblocked user `{user}` (`{user.id}`).")


@unblock.error
async def unblock_error(ctx, error):
    if ctx.author.id != OWNER_ID:
        return
    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
        await ctx.send(f"{EMOJI['cross']} Usage: `,unblock @user` or `,unblock <user_id>`")
    else:
        await command_usage_error(ctx, error)


@bot.command(with_app_command=False)
async def blocklist(ctx):
    if ctx.author.id != OWNER_ID:
        return
    if not blocked_users:
        await ctx.send("Blocklist is empty.")
        return
    lines = "\n".join(f"• `{uid}`" for uid in sorted(blocked_users)[:100])
    if len(blocked_users) > 100:
        lines += f"\n… and {len(blocked_users) - 100} more"
    embed = discord.Embed(title=f"{EMOJI['disabled']} Blocked Users ({len(blocked_users)})", description=lines[:3500], color=ACCENT_DANGER)
    await ctx.send(embed=embed)


@bot.command()
async def remember(ctx, *, text):
    text = text.strip()
    if not text:
        await ctx.send(f"{EMOJI['cross']} Tell me what to remember: `,remember <text>`")
        return
    action = parse_remember_command(text) or {"type": "fact", "value": text}
    if action["type"] == "nickname":
        nick = action["value"][:50]
        await asyncio.to_thread(set_nickname, ctx.author.id, ctx.author.name, nick)
        await ctx.send(f"Got it, I'll call you **{nick}** from now on {EMOJI['thumbsup']}")
    else:
        fact = action["value"][:200]
        await asyncio.to_thread(remember_fact, ctx.author.id, ctx.author.name, fact)
        await ctx.send(f"Saved! I'll remember: *{fact}*")
    await asyncio.to_thread(save_memory, ctx.author.id, ctx.author.name, text)


def _build_image_embed(prompt, seed, author_name):
    prefix = "https://image.pollinations.ai/prompt/"
    suffix = f"?model=flux&width=1024&height=1024&nologo=true&seed={seed}"
    max_encoded = 2048 - len(prefix) - len(suffix)
    raw = prompt[:900]
    encoded_prompt = quote(raw, safe="")
    while len(encoded_prompt) > max_encoded and raw:
        raw = raw[:-1]
        encoded_prompt = quote(raw, safe="")
    image_url = f"{prefix}{encoded_prompt}{suffix}"
    embed = discord.Embed(title=f"{EMOJI['sparkles']} AI Studio Render", description=f"> {prompt[:1200]}", color=ACCENT_BRAND)
    embed.set_author(name=f"FLUX  •  SEED {seed}")
    embed.set_image(url=image_url)
    embed.set_footer(text=f"Requested by {author_name} • Click Regenerate for a new variation")
    return embed


class ImageResultView(LuffyPanel):
    def __init__(self, author_id, author_name, prompt, seed):
        self.author_id = author_id
        self.author_name = author_name
        self.prompt = prompt
        self.seed = seed
        super().__init__(timeout=180, embed=_build_image_embed(prompt, seed, author_name))

    @panel_button(label="Regenerate", emoji=EMOJI["dice"], style=discord.ButtonStyle.primary)
    async def regen_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Run `,image` with your own prompt to generate variations!", ephemeral=True)
            return
        self.seed = random.randint(1, 9_999_999)
        embed = _build_image_embed(self.prompt, self.seed, self.author_name)
        self.set_embed(embed)
        await interaction.response.edit_message(embed=embed, view=self)

    async def on_timeout(self):
        for child in self.controls:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


@bot.command()
async def image(ctx, *, prompt):
    prompt = prompt.strip()
    if not prompt:
        await ctx.send(f"{EMOJI['cross']} Give me a prompt to generate an image: `,image <prompt>`")
        return
    try:
        loading = discord.Embed(title=f"{EMOJI['loading']} Rendering...", description=f"> {prompt[:500]}", color=ACCENT_INFO)
        loading.set_author(name="FLUX IMAGE STUDIO")
        msg = await ctx.send(embed=loading)
        seed = random.randint(1, 9_999_999)
        view = ImageResultView(ctx.author.id, ctx.author.display_name, prompt, seed)
        view.message = msg
        await msg.edit(embed=_build_image_embed(prompt, seed, ctx.author.display_name), view=view)
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Image generation failed: {e}")


# --- OWNER: STATS ---
@bot.command(with_app_command=False)
async def stats(ctx):
    if ctx.author.id != OWNER_ID:
        return
    msgs = int(bot_stats.get("messages", 0) or 0)
    p_tok = int(bot_stats.get("prompt_tokens", 0) or 0)
    c_tok = int(bot_stats.get("completion_tokens", 0) or 0)
    total_tokens = p_tok + c_tok
    avg_tok = round(total_tokens / msgs) if msgs > 0 else 0
    uptime = format_uptime(time.time() - getattr(bot, "started_at", time.time()))

    embed = discord.Embed(title=f"{EMOJI['crown']} Mini Luffy Telemetry", color=ACCENT_INFO)
    embed.set_author(name=f"UPTIME {uptime.upper()}  •  {len(bot.guilds)} SERVERS")
    embed.add_field(name="AI Replies", value=f"`{msgs:,}`", inline=True)
    embed.add_field(name="Vision", value=f"`{bot_stats.get('vision_uses', 0):,}`", inline=True)
    embed.add_field(name="Deep Research", value=f"`{bot_stats.get('deep_uses', 0):,}`", inline=True)
    embed.add_field(name="Smart-React", value=f"`{bot_stats.get('smart_react_uses', 0):,}`", inline=True)
    embed.add_field(name="Fallbacks", value=f"`{bot_stats.get('fallback_uses', 0):,}`", inline=True)
    embed.add_field(name="Avg Tokens/Reply", value=f"`{avg_tok:,}`", inline=True)
    embed.add_field(
        name="Token Usage",
        value=f"Prompt: `{p_tok:,}`  •  Completion: `{c_tok:,}`  •  Total: **`{total_tokens:,}`**",
        inline=False,
    )
    embed.set_footer(text="Stats persist across restarts")
    await ctx.send(embed=embed)


@bot.command(with_app_command=False)
async def leaveall(ctx, confirm: str = None):
    """Owner-only: leave every server the bot is in (except this one). Requires confirmation."""
    if ctx.author.id != OWNER_ID:
        return

    print(f"leaveall triggered by {ctx.author.id} in guild {ctx.guild.id if ctx.guild else 'none'}")

    current_guild_id = ctx.guild.id if ctx.guild else None
    targets = [g for g in bot.guilds if g.id != current_guild_id]

    if not targets:
        await ctx.send("I'm not in any other servers.")
        return

    if confirm != "confirm":
        names = "\n".join(f"- {g.name} (`{g.id}`)" for g in targets)
        if len(names) > 1500:
            names = names[:1500].rstrip() + "\n…"
        stay = f"I'll stay in **{ctx.guild.name}**." if ctx.guild else "This will leave every server I'm in."
        await ctx.send(
            f"{EMOJI['warn_anim']} This will make me **leave {len(targets)} server(s)**:\n{names}\n\n"
            f"{stay} This just leaves - re-invite me anytime later, nothing is deleted.\n"
            f"Run `,leaveall confirm` to proceed."
        )
        return

    left, failed = 0, 0
    for g in targets:
        try:
            await g.leave()
            left += 1
            await asyncio.sleep(0.5)
        except Exception as e:
            failed += 1
            print(f"Failed to leave {g.name} ({g.id}): {e}")

    msg = f"{EMOJI['check']} Left {left} server(s)."
    if failed:
        msg += f" {EMOJI['warn_anim']} Failed to leave {failed} (check logs)."
    await ctx.send(msg)


@leaveall.error
async def leaveall_error(ctx, error):
    if ctx.author.id == OWNER_ID:
        await command_usage_error(ctx, error)
