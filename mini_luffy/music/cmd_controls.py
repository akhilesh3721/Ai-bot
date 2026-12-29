import discord
import wavelink
from discord.ext import commands

from ..config import EMOJI
from ..core import bot
from ..embeds import meter_bar
from .card import (
    cancel_now_playing_updates,
    disable_now_playing,
    refresh_now_playing,
    schedule_now_playing_updates,
    send_now_playing,
)
from .player import (
    LuffyPlayer,
    VOICE_STATUS_IDLE,
    cancel_empty_vc_timer,
    cancel_idle_disconnect,
    has_human_listeners,
    schedule_empty_vc_autoplay_stop,
    update_voice_status,
)
from .settings import (
    autoplay_enabled,
    dj_check,
    persistent_247,
    save_music_settings,
)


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
    await ctx.send(f"{EMOJI['pause']} Paused.")
    if player.current:
        await refresh_now_playing(player)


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
        await refresh_now_playing(player)
    await ctx.send(f"{EMOJI['playbuttton']} Resumed.")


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
    cancel_empty_vc_timer(ctx.guild.id)
    persistent_247[ctx.guild.id] = False
    save_music_settings()
    cancel_now_playing_updates(ctx.guild.id)
    await disable_now_playing(ctx.guild.id, ended_label="DISCONNECTED", player=player)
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
    if player.queue.mode == wavelink.QueueMode.normal:
        player.queue.mode = wavelink.QueueMode.loop
        state = "Track Loop"
    elif player.queue.mode == wavelink.QueueMode.loop:
        player.queue.mode = wavelink.QueueMode.loop_all
        state = "Queue Loop"
    else:
        player.queue.mode = wavelink.QueueMode.normal
        state = "OFF"
    await ctx.send(f"🔁 Loop mode set to **{state}**.")
    if player.current:
        await refresh_now_playing(player)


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
    if player.current:
        await refresh_now_playing(player)


@bot.command(name="queue", aliases=["q"])
@commands.guild_only()
async def queue_cmd(ctx, page: int = 1):
    player: LuffyPlayer = ctx.voice_client
    if player is None or (not getattr(player, "current", None) and player.queue.is_empty):
        await ctx.send("❌ Queue is empty.")
        return
    if page < 1:
        await ctx.send("❌ Queue page must be 1 or higher.")
        return

    from .views import QUEUE_PAGE_SIZE, QueueView
    upcoming = list(player.queue)
    total_pages = max(1, (len(upcoming) + QUEUE_PAGE_SIZE - 1) // QUEUE_PAGE_SIZE)
    if page > total_pages:
        await ctx.send(f"❌ There are only {total_pages} queue page(s).")
        return
    view = QueueView(player, page=page)
    await ctx.send(view=view)


@bot.command()
@commands.guild_only()
async def volume(ctx, level: int = None):
    player: LuffyPlayer = ctx.voice_client
    if level is None:
        current = int(player.volume) if player else 100
        bar = meter_bar(current, 100, width=12, filled="▰", empty="▱")
        await ctx.send(f"{EMOJI['volumeup']} Volume: `{bar}` **{current}%**")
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
    bar = meter_bar(level, 100, width=12, filled="▰", empty="▱")
    await ctx.send(f"{EMOJI['volumeup']} Volume set to `{bar}` **{level}%**")
    if player.current:
        await refresh_now_playing(player)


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
    cancel_empty_vc_timer(ctx.guild.id)
    await disable_now_playing(ctx.guild.id, ended_label="STOPPED", player=player)
    await ctx.send(f"{EMOJI['disabled']} Stopped and cleared the queue.")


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
        cancel_empty_vc_timer(ctx.guild.id)
        state = "OFF"
    else:
        player.autoplay = wavelink.AutoPlayMode.enabled
        autoplay_enabled[ctx.guild.id] = True
        if not has_human_listeners(player):
            schedule_empty_vc_autoplay_stop(player, reset=True)
        state = "ON"
    save_music_settings()
    await ctx.send(f"♾️ Autoplay turned **{state}** — uses Lavalink's own recommendations (auto-stops after 10 min alone in VC).")
    if player.current:
        await refresh_now_playing(player)
