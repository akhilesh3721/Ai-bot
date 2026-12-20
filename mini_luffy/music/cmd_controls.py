import discord
import wavelink
from discord.ext import commands

from ..config import EMOJI
from ..core import bot
from .card import cancel_now_playing_updates, disable_now_playing, schedule_now_playing_updates, send_now_playing
from .player import LuffyPlayer, VOICE_STATUS_IDLE, cancel_idle_disconnect, format_duration, track_requester, update_voice_status
from .settings import autoplay_enabled, dj_check, dj_roles, fairplay_enabled, guild_effect, guild_pitch, guild_speed, persistent_247, save_music_settings


def _clip(value, limit):
    value = str(value or "")
    return value if len(value) <= limit else value[: max(0, limit - 1)] + "…"


@bot.command()
@commands.guild_only()
async def skip(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.playing:
        await ctx.send("❌ Nothing is playing.")
        return
    try:
        await player.skip()
    except Exception as e:
        await ctx.send(f"❌ Couldn't skip: {e}")
        return
    await ctx.send("⏭️ Skipped.")

@bot.command()
@commands.guild_only()
async def pause(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.playing or player.paused:
        await ctx.send("❌ Nothing is playing.")
        return
    try:
        await player.pause(True)
    except Exception as e:
        await ctx.send(f"❌ Couldn't pause: {e}")
        return
    cancel_now_playing_updates(ctx.guild.id)
    await ctx.send("⏸️ Paused.")

@bot.command()
@commands.guild_only()
async def resume(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.paused:
        await ctx.send("❌ Nothing is paused.")
        return
    try:
        await player.pause(False)
    except Exception as e:
        await ctx.send(f"❌ Couldn't resume: {e}")
        return
    if player.current:
        schedule_now_playing_updates(player)
    await ctx.send("▶️ Resumed.")

@bot.command(aliases=["disconnect", "dc"])
@commands.guild_only()
async def leave(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send("❌ I'm not in a voice channel.")
        return
    async with player.queue_lock:
        saved_items = list(player.queue)
        saved_mode = player.queue.mode
        player.queue.reset()
    previous_247 = persistent_247[ctx.guild.id]
    try:
        await update_voice_status(player, None)
        await player.disconnect()
    except Exception as e:
        async with player.queue_lock:
            player.queue.clear()
            for queued in saved_items:
                player.queue.put(queued)
            player.queue.mode = saved_mode
        persistent_247[ctx.guild.id] = previous_247
        await update_voice_status(player, VOICE_STATUS_IDLE)
        await ctx.send(f"❌ Couldn't disconnect: {e}")
        return
    cancel_idle_disconnect(ctx.guild.id)
    persistent_247[ctx.guild.id] = False
    save_music_settings()
    cancel_now_playing_updates(ctx.guild.id)
    await disable_now_playing(ctx.guild.id)
    await ctx.send(f"{EMOJI['openeddooraperture']} Left the voice channel.")

@bot.command(aliases=["np"])
@commands.guild_only()
async def nowplaying(ctx):
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.current:
        await ctx.send("❌ Nothing is playing.")
        return
    player.home = ctx.channel
    await send_now_playing(player, player.current)

@bot.command()
@commands.guild_only()
async def loop(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send("❌ Not connected to voice.")
        return
    if player.queue.mode == wavelink.QueueMode.loop:
        player.queue.mode = wavelink.QueueMode.normal
        state = "OFF"
    else:
        player.queue.mode = wavelink.QueueMode.loop
        state = "ON"
    await ctx.send(f"🔁 Loop turned **{state}**.")

@bot.command()
@commands.guild_only()
async def shuffle(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send("❌ Not connected to voice.")
        return
    async with player.queue_lock:
        if len(player.queue) < 2:
            await ctx.send("❌ Not enough songs queued to shuffle.")
            return
        player.queue.shuffle()
    await ctx.send("🔀 Queue shuffled.")

@bot.command(name="queue", aliases=["q"])
@commands.guild_only()
async def queue_cmd(ctx, page: int = 1):
    player: LuffyPlayer = ctx.voice_client
    if player is None or (not player.current and player.queue.is_empty):
        await ctx.send("❌ Queue is empty.")
        return
    if page < 1:
        await ctx.send("❌ Queue page must be 1 or higher.")
        return

    upcoming = list(player.queue)
    page_size = 10
    total_pages = max(1, (len(upcoming) + page_size - 1) // page_size)
    if page > total_pages:
        await ctx.send(f"❌ There are only {total_pages} queue page(s).")
        return

    embed = discord.Embed(
        title=f"🎶 Music Queue • Page {page}/{total_pages}",
        color=discord.Color.blue(),
    )
    if player.current:
        embed.add_field(
            name="Now Playing",
            value=_clip(
                f"**{player.current.title}** ({format_duration(player.current.length)}) - requested by {track_requester(player.current)}",
                1024,
            ),
            inline=False,
        )
    page_items = upcoming[(page - 1) * page_size : page * page_size]
    if page_items:
        lines = [
            _clip(f"{i + 1}. **{t.title}** ({format_duration(t.length)}) - {track_requester(t)}", 250)
            for i, t in enumerate(page_items, start=(page - 1) * page_size)
        ]
        embed.add_field(name="Up Next", value=_clip("\n".join(lines), 1024), inline=False)
    total_queue_ms = sum((t.length or 0) for t in upcoming)
    embed.add_field(
        name="Queue Summary",
        value=f"{len(upcoming)} upcoming • {format_duration(total_queue_ms)} total",
        inline=False,
    )
    if total_pages > 1:
        embed.set_footer(text=f"Use /queue page:{page + 1 if page < total_pages else 1} for another page")
    await ctx.send(embed=embed)


@bot.command(name="clearupcoming", aliases=["clearup"])
@commands.guild_only()
async def clearupcoming(ctx):
    """Clear upcoming tracks while leaving the current track playing."""
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send("❌ Not connected to voice.")
        return
    async with player.queue_lock:
        cleared = len(player.queue)
        player.queue.clear()
    save_music_settings()
    if cleared:
        await ctx.send(f"🧹 Cleared **{cleared}** upcoming track(s). The current track is still playing.")
    else:
        await ctx.send("🧹 The upcoming queue was already empty.")


@bot.command()
@commands.guild_only()
async def volume(ctx, level: int = None):
    player: LuffyPlayer = ctx.voice_client
    if level is None:
        current = player.volume if player else 100
        await ctx.send(f"🔊 Current volume: **{current}%**")
        return
    if not await dj_check(ctx):
        return
    if not 0 <= level <= 100:
        await ctx.send("❌ Volume must be between 0 and 100.")
        return
    if player is None:
        await ctx.send("❌ Not connected to voice.")
        return
    try:
        await player.set_volume(level)
    except Exception as e:
        await ctx.send(f"❌ Couldn't set volume: {e}")
        return
    await ctx.send(f"🔊 Volume set to **{level}%**.")

@bot.command(aliases=["clearqueue"])
@commands.guild_only()
async def stop(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send("❌ I'm not in a voice channel.")
        return
    async with player.queue_lock:
        saved_items = list(player.queue)
        saved_mode = player.queue.mode
        player.queue.reset()
    try:
        await player.stop()
    except Exception as e:
        async with player.queue_lock:
            player.queue.clear()
            for queued in saved_items:
                player.queue.put(queued)
            player.queue.mode = saved_mode
        await ctx.send(f"❌ Couldn't stop playback: {e}")
        return
    cancel_now_playing_updates(ctx.guild.id)
    await disable_now_playing(ctx.guild.id)
    await ctx.send("⏹️ Stopped and cleared the queue.")

@bot.command()
@commands.guild_only()
async def autoplay(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send("❌ Not connected to voice.")
        return
    if player.autoplay == wavelink.AutoPlayMode.enabled:
        player.autoplay = wavelink.AutoPlayMode.partial
        autoplay_enabled[ctx.guild.id] = False
        state = "OFF"
    else:
        player.autoplay = wavelink.AutoPlayMode.enabled
        autoplay_enabled[ctx.guild.id] = True
        state = "ON"
    save_music_settings()
    await ctx.send(f"🔁 Autoplay turned **{state}** - uses Lavalink's own recommendations now, no extra setup needed.")


@bot.command()
@commands.guild_only()
async def musicstatus(ctx):
    player: LuffyPlayer = ctx.voice_client
    embed = discord.Embed(title="🎚️ Music Session", color=discord.Color.blurple())

    if player is None or not player.connected:
        embed.description = "Not connected to a voice channel."
        embed.add_field(name="Queue", value="0 upcoming", inline=True)
    else:
        channel_name = getattr(player.channel, "mention", "voice channel")
        current = player.current.title if player.current else "Nothing playing"
        embed.description = f"Connected to {channel_name}\n**{current}**"
        embed.add_field(name="Queue", value=f"{len(player.queue)} upcoming", inline=True)
        embed.add_field(
            name="Playback",
            value=f"Volume {player.volume}%\nLoop {'On' if player.queue.mode == wavelink.QueueMode.loop else 'Off'}",
            inline=True,
        )

    effect = guild_effect[ctx.guild.id] or "Off"
    dj_role_id = dj_roles.get(ctx.guild.id)
    dj_role = ctx.guild.get_role(dj_role_id) if dj_role_id else None
    embed.add_field(
        name="Modes",
        value=(
            f"Autoplay {'On' if autoplay_enabled[ctx.guild.id] else 'Off'}\n"
            f"Fair-play {'On' if fairplay_enabled[ctx.guild.id] else 'Off'}\n"
            f"24/7 {'On' if persistent_247[ctx.guild.id] else 'Off'}"
        ),
        inline=True,
    )
    embed.add_field(
        name="Effects",
        value=f"{effect}\nSpeed {guild_speed[ctx.guild.id]}x\nPitch {guild_pitch[ctx.guild.id]:+.1f}",
        inline=True,
    )
    embed.add_field(name="DJ access", value=dj_role.mention if dj_role else "Everyone", inline=True)
    await ctx.send(embed=embed)
