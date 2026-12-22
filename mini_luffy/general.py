import asyncio
import discord
from discord.ext import commands
from urllib.parse import quote
from memory import clear_memory, forget_profile, get_profile, remember_fact, save_memory, set_nickname

from .ai import parse_remember_command
from .config import DEFAULT_PREFIX, OWNER_ID
from .core import bot
from .embeds import DEFAULT_EMBED_COLOR
from .storage import allowed_channels, blocked_users, bot_stats, prefixes, save_allowed_channels, save_blocklist, save_prefixes
from .usage import command_usage_error


# --- BASIC COMMANDS ---
@bot.command()
async def ping(ctx):
    # Gateway latency (discord websocket heartbeat, in ms)
    gateway_latency = round(bot.latency * 1000)
    embed = discord.Embed(title="🏓 Pong!")
    embed.add_field(name="Gateway Latency", value=f"{gateway_latency} ms", inline=True)
    # Display a friendly interpretation
    if gateway_latency < 50:
        interpretation = "🟢 Excellent connection"
    elif gateway_latency < 100:
        interpretation = "🟡 Good connection"
    elif gateway_latency < 200:
        interpretation = "🟠 Fair connection"
    else:
        interpretation = "🔴 High latency"
    embed.set_footer(text=interpretation)
    await ctx.send(embed=embed)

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
            await ctx.send(f"❌ Couldn't save that prefix: {e}")
            return
        await ctx.send(f"✅ Prefix reset to `{DEFAULT_PREFIX}`.")
        return
    if not prefix or len(prefix) > 5 or any(char.isspace() for char in prefix):
        await ctx.send("❌ Prefix must be 1-5 characters with no spaces.")
        return
    prefixes[ctx.guild.id] = prefix
    try:
        save_prefixes()
    except Exception as e:
        if previous is missing:
            prefixes.pop(ctx.guild.id, None)
        else:
            prefixes[ctx.guild.id] = previous
        await ctx.send(f"❌ Couldn't save that prefix: {e}")
        return
    await ctx.send(f"✅ Prefix changed to `{prefix}`. Slash commands are still available.")

@bot.command()
async def clearmemory(ctx):
    await asyncio.to_thread(clear_memory, ctx.author.id)
    await ctx.send("🧠 Memory cleared.")

@bot.command()
async def forget(ctx):
    """Clears the nickname + explicitly-remembered facts (,remember / 'call me X')."""
    await asyncio.to_thread(forget_profile, ctx.author.id)
    await ctx.send("🗑️ Forgot your nickname and anything you asked me to remember about you.")

@bot.command()
async def profile(ctx):
    """Shows what the bot currently remembers about you."""
    data = await asyncio.to_thread(get_profile, ctx.author.id)
    if not isinstance(data, dict):
        data = {}
    embed = discord.Embed(title="🧠 What I remember about you", color=DEFAULT_EMBED_COLOR)
    embed.add_field(name="Call you", value=str(data.get("nickname") or ctx.author.display_name)[:1024], inline=False)
    facts = data.get("facts") if isinstance(data.get("facts"), list) else []
    if facts:
        facts_text = "\n".join(f"- {f}" for f in facts)
        if len(facts_text) > 1024:
            facts_text = facts_text[:990].rstrip() + "\n… (list trimmed)"
        embed.add_field(name="Remembered facts", value=facts_text, inline=False)
    else:
        embed.add_field(name="Remembered facts", value="Nothing yet - say \"remember that ...\" to add some.", inline=False)
    embed.set_footer(text=f"Interactions: {data.get('interactions', 0)}")
    await ctx.send(embed=embed)

@bot.command()
async def setchannel(ctx):
    if ctx.author.id != OWNER_ID:
        return
    if ctx.guild is None:
        await ctx.send("❌ This command must be used in a server.")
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
        await ctx.send(f"❌ Couldn't save that channel: {e}")
        return
    await ctx.send(f"✅ AI channel set to <#{ctx.channel.id}> for this server.")

@bot.command()
async def removechannel(ctx):
    if ctx.author.id != OWNER_ID:
        return
    if ctx.guild is None:
        await ctx.send("❌ This command must be used in a server.")
        return
    missing = object()
    previous = allowed_channels.pop(ctx.guild.id, missing)
    try:
        save_allowed_channels()
    except Exception as e:
        if previous is not missing:
            allowed_channels[ctx.guild.id] = previous
        await ctx.send(f"❌ Couldn't save that change: {e}")
        return
    await ctx.send("✅ Channel restriction removed for this server.")

@bot.command()
async def block(ctx, user: discord.User):
    if ctx.author.id != OWNER_ID:
        return
    if user.id == OWNER_ID:
        await ctx.send("❌ Can't block the owner.")
        return
    already = user.id in blocked_users
    blocked_users.add(user.id)
    try:
        save_blocklist()
    except Exception as e:
        if not already:
            blocked_users.discard(user.id)
        await ctx.send(f"❌ Couldn't save the blocklist: {e}")
        return
    await ctx.send(f"🚫 Blocked user `{user}` (`{user.id}`).")

@block.error
async def block_error(ctx, error):
    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
        await ctx.send("❌ Usage: `,block @user` or `,block <user_id>`")
    else:
        await command_usage_error(ctx, error)

@bot.command()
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
        await ctx.send(f"❌ Couldn't save the blocklist: {e}")
        return
    await ctx.send(f"✅ Unblocked user `{user}` (`{user.id}`).")

@unblock.error
async def unblock_error(ctx, error):
    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
        await ctx.send("❌ Usage: `,unblock @user` or `,unblock <user_id>`")
    else:
        await command_usage_error(ctx, error)

@bot.command()
async def blocklist(ctx):
    if ctx.author.id != OWNER_ID:
        return
    if not blocked_users:
        await ctx.send("Blocklist is empty.")
        return
    lines = "\n".join(str(uid) for uid in sorted(blocked_users)[:100])
    if len(blocked_users) > 100:
        lines += f"\n… and {len(blocked_users) - 100} more"
    await ctx.send(f"🚫 **Blocked users:**\n{lines[:1900]}")

@bot.command()
async def remember(ctx, *, text):
    text = text.strip()
    if not text:
        await ctx.send("❌ Tell me what to remember: `,remember <text>`")
        return
    action = parse_remember_command(text) or {"type": "fact", "value": text}
    if action["type"] == "nickname":
        await asyncio.to_thread(set_nickname, ctx.author.id, ctx.author.name, action["value"])
        await ctx.send(f"Got it, I'll call you **{action['value']}** from now on 👍")
    else:
        await asyncio.to_thread(remember_fact, ctx.author.id, ctx.author.name, action["value"])
        await ctx.send(f"Saved! I'll remember: *{action['value']}*")
    await asyncio.to_thread(save_memory, ctx.author.id, ctx.author.name, text)

@bot.command()
async def image(ctx, *, prompt):
    prompt = prompt.strip()
    if not prompt:
        await ctx.send("❌ Give me a prompt to generate an image: `,image <prompt>`")
        return
    try:
        await ctx.send("🎨 Generating image...")
        encoded_prompt = quote(prompt[:900], safe="")
        image_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?model=flux&width=1024&height=1024&nologo=true"
        embed = discord.Embed(title="🎨 Generated Image", description=f"Prompt: {prompt[:1900]}")
        embed.set_image(url=image_url)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Image generation failed: {e}")

# --- OWNER: STATS ---
@bot.command()
async def stats(ctx):
    if ctx.author.id != OWNER_ID:
        return
    total_tokens = bot_stats.get("prompt_tokens", 0) + bot_stats.get("completion_tokens", 0)
    embed = discord.Embed(title="📊 Bot Stats", color=discord.Color.blue())
    embed.add_field(name="AI text replies", value=str(bot_stats.get("messages", 0)), inline=True)
    embed.add_field(name="Vision (image) replies", value=str(bot_stats.get("vision_uses", 0)), inline=True)
    embed.add_field(name="Smart-react calls", value=str(bot_stats.get("smart_react_uses", 0)), inline=True)
    embed.add_field(name="Deep research calls", value=str(bot_stats.get("deep_uses", 0)), inline=True)
    embed.add_field(name="Fallback model uses", value=str(bot_stats.get("fallback_uses", 0)), inline=True)
    embed.add_field(name="Prompt tokens", value=f"{bot_stats.get('prompt_tokens', 0):,}", inline=True)
    embed.add_field(name="Completion tokens", value=f"{bot_stats.get('completion_tokens', 0):,}", inline=True)
    embed.add_field(name="Total tokens", value=f"{total_tokens:,}", inline=True)
    embed.set_footer(text="Stats persist across restarts")
    await ctx.send(embed=embed)

@bot.command(with_app_command=False)
async def leaveall(ctx, confirm: str = None):
    """Owner-only: leave every server the bot is in (except this one). Requires confirmation."""
    if ctx.author.id != OWNER_ID:
        await ctx.send(f"❌ Owner-only command. (Your ID: `{ctx.author.id}`, expected: `{OWNER_ID}`)")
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
            f"⚠️ This will make me **leave {len(targets)} server(s)**:\n{names}\n\n"
            f"{stay} This just leaves - re-invite me anytime later, nothing is deleted.\n"
            f"Run `,leaveall confirm` to proceed."
        )
        return

    left, failed = 0, 0
    for g in targets:
        try:
            await g.leave()
            left += 1
            await asyncio.sleep(0.5)  # be gentle on the gateway
        except Exception as e:
            failed += 1
            print(f"Failed to leave {g.name} ({g.id}): {e}")

    msg = f"✅ Left {left} server(s)."
    if failed:
        msg += f" ⚠️ Failed to leave {failed} (check logs)."
    await ctx.send(msg)

@leaveall.error
async def leaveall_error(ctx, error):
    if ctx.author.id == OWNER_ID:
        await command_usage_error(ctx, error)
