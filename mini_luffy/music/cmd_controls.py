import time
import discord
import wavelink
from discord.ext import commands

from ..config import EMOJI, OWNER_ID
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
    VC_STATUS_VARIABLES,
    VOICE_STATUS_IDLE,
    cancel_empty_vc_timer,
    cancel_idle_disconnect,
    has_human_listeners,
    render_voice_status,
    schedule_empty_vc_autoplay_stop,
    schedule_idle_disconnect,
    update_voice_status,
)
from .settings import (
    DEFAULT_VC_STATUS_IDLE,
    DEFAULT_VC_STATUS_PLAYING,
    autoplay_enabled,
    dj_check,
    persistent_247,
    save_music_settings,
    vc_status_enabled,
    vc_status_idle,
    vc_status_playing,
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
    if player is None or (not player.playing and not player.paused and not player.current):
        await ctx.send(f"{EMOJI['cross']} Nothing is playing.")
        return
    try:
        await player.skip()
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Couldn't skip: {e}")
        return
    await ctx.send(f"{EMOJI['arrowright']} Skipped.")


@bot.command()
@commands.guild_only()
async def pause(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.current or player.paused:
        await ctx.send(f"{EMOJI['cross']} Nothing is playing.")
        return
    try:
        await player.pause(True)
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Couldn't pause: {e}")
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
        await ctx.send(f"{EMOJI['cross']} Nothing is paused.")
        return
    try:
        await player.pause(False)
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Couldn't resume: {e}")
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
        await ctx.send(f"{EMOJI['cross']} I'm not in a voice channel.")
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
        restore_status = (
            render_voice_status(player, track=player.current)
            if getattr(player, "current", None)
            else render_voice_status(player, idle=True)
        )
        await update_voice_status(player, restore_status)
        await ctx.send(f"{EMOJI['cross']} Couldn't disconnect: {e}")
        return
    cancel_idle_disconnect(ctx.guild.id)
    cancel_empty_vc_timer(ctx.guild.id)
    persistent_247[ctx.guild.id] = False
    save_music_settings()
    cancel_now_playing_updates(ctx.guild.id)
    from .cmd_lyrics import stop_live
    stop_live(ctx.guild.id)
    await disable_now_playing(ctx.guild.id, ended_label="DISCONNECTED", player=player)
    await ctx.send(f"{EMOJI['openeddooraperture']} Left the voice channel.")


@bot.command(aliases=["np"])
@commands.guild_only()
async def nowplaying(ctx):
    from ..songgame import guessing_active
    if guessing_active.get(ctx.guild.id):
        await ctx.send(f"{EMOJI['cross']} No peeking during Guess the Song!")
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.current:
        await ctx.send(f"{EMOJI['cross']} Nothing is playing.")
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
        await ctx.send(f"{EMOJI['cross']} Not connected to voice.")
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
    await ctx.send(f"{EMOJI['loop']} Loop mode set to **{state}**.")
    if player.current:
        await refresh_now_playing(player)


@bot.command()
@commands.guild_only()
async def shuffle(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send(f"{EMOJI['cross']} Not connected to voice.")
        return
    async with player.queue_lock:
        if len(player.queue) < 2:
            await ctx.send(f"{EMOJI['cross']} Not enough songs queued to shuffle.")
            return
        player.queue.shuffle()
    await ctx.send(f"{EMOJI['shuffle']} Queue shuffled.")
    if player.current:
        await refresh_now_playing(player)


@bot.command(name="queue", aliases=["q"])
@commands.guild_only()
async def queue_cmd(ctx, page: int = 1):
    player: LuffyPlayer = ctx.voice_client
    if player is None or (not getattr(player, "current", None) and player.queue.is_empty):
        await ctx.send(f"{EMOJI['cross']} Queue is empty.")
        return
    if page < 1:
        await ctx.send(f"{EMOJI['cross']} Queue page must be 1 or higher.")
        return

    from .views import QUEUE_PAGE_SIZE, QueueView
    upcoming = list(player.queue)
    total_pages = max(1, (len(upcoming) + QUEUE_PAGE_SIZE - 1) // QUEUE_PAGE_SIZE)
    if page > total_pages:
        await ctx.send(f"{EMOJI['cross']} There are only {total_pages} queue page(s).")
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
        await ctx.send(f"{EMOJI['cross']} Volume must be between 0 and 100.")
        return
    if player is None:
        await ctx.send(f"{EMOJI['cross']} Not connected to voice.")
        return
    try:
        await player.set_volume(level)
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Couldn't set volume: {e}")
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
        await ctx.send(f"{EMOJI['cross']} I'm not in a voice channel.")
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
        await ctx.send(f"{EMOJI['cross']} Couldn't stop playback: {e}")
        return
    cancel_now_playing_updates(ctx.guild.id)
    from .cmd_lyrics import stop_live
    stop_live(ctx.guild.id)
    cancel_empty_vc_timer(ctx.guild.id)
    player._last_idle_at = time.monotonic()
    await update_voice_status(player, render_voice_status(player, idle=True))
    await disable_now_playing(ctx.guild.id, ended_label="STOPPED", player=player)
    if not persistent_247[ctx.guild.id]:
        schedule_idle_disconnect(player)
    await ctx.send(f"{EMOJI['disabled']} Stopped and cleared the queue.")


@bot.command()
@commands.guild_only()
async def autoplay(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send(f"{EMOJI['cross']} Not connected to voice.")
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
    await ctx.send(f"{EMOJI['autoplay']} Autoplay turned **{state}** — uses Lavalink's own recommendations (auto-stops after 10 min alone in VC).")
    if player.current:
        await refresh_now_playing(player)


@bot.command(name="vcstatus", aliases=["voicestatus", "vcs"])
@commands.guild_only()
async def vcstatus(ctx, action: str = None, *, template: str = None):
    """Customize voice chat status with emojis and live variables."""
    gid = ctx.guild.id
    player: LuffyPlayer = ctx.voice_client

    def _can_edit():
        if getattr(ctx.author, "id", None) == OWNER_ID:
            return True
        perms = getattr(ctx.author, "guild_permissions", None)
        return bool(getattr(perms, "manage_guild", False) or getattr(perms, "manage_channels", False))

    act = (action or "").strip().lower()
    if not act or act in ("show", "view", "preview", "vars", "help"):
        cur_play = vc_status_playing[gid] or DEFAULT_VC_STATUS_PLAYING
        cur_idle = vc_status_idle[gid] or DEFAULT_VC_STATUS_IDLE
        enabled = bool(vc_status_enabled[gid])
        preview_play = render_voice_status(player, template=cur_play, guild=ctx.guild, ignore_enabled=True) or "*(empty)*"
        preview_idle = render_voice_status(player, template=cur_idle, idle=True, guild=ctx.guild, ignore_enabled=True) or "*(empty)*"
        var_lines = "\n".join(f"`{k}` — {v}" for k, v in VC_STATUS_VARIABLES)
        embed = discord.Embed(
            description=(
                f"Status Updates: `{'ON' if enabled else 'OFF'}`\n\n"
                f"**Playing Template**\n`{cur_play}`\n-# Preview: {preview_play}\n\n"
                f"**Idle Template**\n`{cur_idle}`\n-# Preview: {preview_idle}\n\n"
                f"**Usage**\n"
                f"`,vcstatus playing <template>`\n"
                f"`,vcstatus idle <template>`\n"
                f"`,vcstatus on`  •  `,vcstatus off`  •  `,vcstatus reset`"
            ),
        )
        embed.set_author(name=f"{EMOJI['musicplayer']} Voice Chat Status")
        embed.add_field(name="Supported Variables (emojis work too!)", value=var_lines, inline=False)
        embed.set_footer(text="Supports Unicode & custom emojis • Max 500 chars • Needs Manage Server or Channels")
        await ctx.send(embed=embed)
        return

    if not _can_edit():
        await ctx.send(f"{EMOJI['cross']} You need **Manage Server** or **Manage Channels** to change voice status templates.")
        return

    if act in ("playing", "play", "np"):
        if not template or not template.strip():
            await ctx.send(f"{EMOJI['cross']} Give a template! Example: `,vcstatus playing 🎵 {{title}} — {{requester}}`")
            return
        cleaned = template.strip()[:400]
        vc_status_playing[gid] = cleaned
        vc_status_enabled[gid] = True
        save_music_settings()
        preview = render_voice_status(player, track=getattr(player, "current", None), guild=ctx.guild)
        if player and getattr(player, "current", None):
            await update_voice_status(player, preview)
        await ctx.send(f"{EMOJI['check']} Playing VC status updated!\n-# Preview: {preview}")
        return

    if act in ("idle", "empty", "wait"):
        if not template or not template.strip():
            await ctx.send(f"{EMOJI['cross']} Give a template! Example: `,vcstatus idle 📻 Waiting • {{listeners}} vibing`")
            return
        cleaned = template.strip()[:400]
        vc_status_idle[gid] = cleaned
        vc_status_enabled[gid] = True
        save_music_settings()
        preview = render_voice_status(player, idle=True, guild=ctx.guild)
        if player and not getattr(player, "current", None):
            await update_voice_status(player, preview)
        await ctx.send(f"{EMOJI['check']} Idle VC status updated!\n-# Preview: {preview}")
        return

    if act == "off":
        vc_status_enabled[gid] = False
        save_music_settings()
        if player:
            await update_voice_status(player, None)
        await ctx.send(f"{EMOJI['check']} Auto voice chat status turned **OFF** and cleared.")
        return

    if act == "on":
        vc_status_enabled[gid] = True
        save_music_settings()
        if player:
            if getattr(player, "current", None):
                await update_voice_status(player, render_voice_status(player, track=player.current))
            else:
                await update_voice_status(player, render_voice_status(player, idle=True))
        await ctx.send(f"{EMOJI['check']} Auto voice chat status turned **ON**.")
        return

    if act == "reset":
        vc_status_playing[gid] = None
        vc_status_idle[gid] = None
        vc_status_enabled[gid] = True
        save_music_settings()
        if player:
            if getattr(player, "current", None):
                await update_voice_status(player, render_voice_status(player, track=player.current))
            else:
                await update_voice_status(player, render_voice_status(player, idle=True))
        await ctx.send(f"{EMOJI['check']} Voice chat status templates reset to defaults.")
        return

    await ctx.send(f"{EMOJI['cross']} Unknown option `{act}`. Use `playing`, `idle`, `on`, `off`, `reset`, or no args to view variables.")
