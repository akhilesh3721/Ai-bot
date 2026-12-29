import discord
import wavelink
from discord.ext import commands

from ..config import EMOJI
from ..core import bot
from ..embeds import ACCENT_INFO, ACCENT_MUTED, meter_bar
from .card import (
    cancel_now_playing_updates,
    clean_author,
    disable_now_playing,
    get_track_accent_rgb,
    progress_bar,
    refresh_now_playing,
    schedule_now_playing_updates,
    send_now_playing,
    track_link,
)
from .player import (
    LuffyPlayer,
    VOICE_STATUS_IDLE,
    cancel_empty_vc_timer,
    cancel_idle_disconnect,
    format_duration,
    has_human_listeners,
    queue_duration_ms,
    schedule_empty_vc_autoplay_stop,
    source_label,
    update_voice_status,
)
from .settings import (
    autoplay_enabled,
    dj_check,
    dj_roles,
    fairplay_enabled,
    guild_effect,
    guild_pitch,
    guild_speed,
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
        if player.current:
            await refresh_now_playing(player)
    else:
        await ctx.send("🧹 The upcoming queue was already empty.")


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


@bot.command()
@commands.guild_only()
async def musicstatus(ctx):
    player: LuffyPlayer = ctx.voice_client
    connected = player is not None and getattr(player, "connected", False)
    current = getattr(player, "current", None) if connected else None
    accent = discord.Color.from_rgb(*get_track_accent_rgb(current)) if current else (ACCENT_INFO if connected else ACCENT_MUTED)

    embed = discord.Embed(title=f"{EMOJI['musicplayer']} Music Studio Status", color=accent)
    embed.set_author(name="LIVE SESSION TELEMETRY")

    try:
        from .node import node_health_snapshot
        nodes = [n for n in wavelink.Pool.nodes.values() if n.status is wavelink.NodeStatus.CONNECTED]
        node_text = f"`{len(nodes)}` online"
    except Exception:
        node_health_snapshot = None
        nodes = []
        node_text = "`Unknown`"

    if not connected:
        embed.description = "Not connected to a voice channel."
        embed.add_field(name="Queue", value="`0` upcoming", inline=True)
        embed.add_field(name="Lavalink", value=node_text, inline=True)
    else:
        vc = getattr(player, "channel", None)
        listeners = len([m for m in getattr(vc, "members", ()) if not m.bot]) if vc else 0
        channel_name = getattr(vc, "mention", "voice channel")
        if current:
            is_stream = bool(getattr(current, "is_stream", False))
            dur = int(getattr(current, "length", 0) or 0)
            pos = int(getattr(player, "position", 0) or 0)
            embed.description = (
                f"Connected to {channel_name}  •  `{listeners}` listener(s)\n"
                f"### {track_link(current, 72)}\n"
                f"-# {clean_author(getattr(current, 'author', None))}  •  {source_label(current)}\n"
                f"`{progress_bar(pos, dur, size=14, is_stream=is_stream)}`  "
                f"`{format_duration(pos) if pos else '0:00'} / {'LIVE' if is_stream else format_duration(dur)}`"
            )
            if getattr(current, "artwork", None):
                embed.set_thumbnail(url=current.artwork)
        else:
            embed.description = f"Connected to {channel_name}  •  `{listeners}` listener(s)\n*Idle — waiting for requests.*"

        vol = int(player.volume or 0)
        mode = getattr(player.queue, "mode", wavelink.QueueMode.normal)
        loop_text = "Track" if mode == wavelink.QueueMode.loop else ("Queue" if mode == wavelink.QueueMode.loop_all else "Off")
        total_ms = queue_duration_ms(player)
        embed.add_field(name="Volume", value=f"`{meter_bar(vol, 100, width=8)}` **{vol}%**", inline=False)
        embed.add_field(name="Queue", value=f"`{len(player.queue)}` ({format_duration(total_ms) if total_ms else '0:00'})", inline=True)
        embed.add_field(name="Loop", value=f"`{loop_text}`", inline=True)
        embed.add_field(name="Lavalink", value=node_text, inline=True)

        # Active node health telemetry (helps spot stuttering public nodes immediately)
        active_node = getattr(player, "node", None)
        if active_node is not None and node_health_snapshot is not None:
            snap = node_health_snapshot(active_node)
            ping_ms = getattr(player, "ping", None)
            parts = [f"`{snap['id']}`"]
            if isinstance(ping_ms, (int, float)) and ping_ms >= 0:
                parts.append(f"Ping `{int(ping_ms)}ms`")
            if snap["cpu_pct"] is not None:
                warn = f" {EMOJI['warn_anim']}" if snap["cpu_pct"] >= 75 else ""
                parts.append(f"CPU `{snap['cpu_pct']}%`{warn}")
            if snap["playing"] is not None:
                parts.append(f"Playing `{snap['playing']}`")
            if snap["frame_deficit"]:
                parts.append(f"Deficit `{snap['frame_deficit']}` {EMOJI['warn_anim']}")
            embed.add_field(name="Active Audio Node", value="  •  ".join(parts), inline=False)

    effect = guild_effect[ctx.guild.id] or "Off"
    dj_role_id = dj_roles.get(ctx.guild.id)
    dj_role = ctx.guild.get_role(dj_role_id) if dj_role_id else None
    embed.add_field(
        name="Modes",
        value=(
            f"Autoplay `{'On' if autoplay_enabled[ctx.guild.id] else 'Off'}`  •  "
            f"Fairplay `{'On' if fairplay_enabled[ctx.guild.id] else 'Off'}`  •  "
            f"24/7 `{'On' if persistent_247[ctx.guild.id] else 'Off'}`"
        ),
        inline=False,
    )
    embed.add_field(name="Effect", value=f"`{effect.title()}`", inline=True)
    embed.add_field(name="Speed", value=f"`{guild_speed[ctx.guild.id]:g}x`", inline=True)
    embed.add_field(name="Pitch", value=f"`{guild_pitch[ctx.guild.id]:+.1f}st`", inline=True)
    embed.add_field(name="DJ Access", value=dj_role.mention if dj_role else "`Everyone`", inline=False)
    embed.set_footer(text="Stuttering? Run ,fixaudio to switch to a healthier Lavalink node")
    await ctx.send(embed=embed)


@bot.command(name="fixaudio", aliases=["switchnode"])
@commands.guild_only()
async def fixaudio(ctx):
    """Switch this server's playback to the healthiest available Lavalink node if audio stutters."""
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not getattr(player, "connected", False):
        await ctx.send("❌ Not connected to voice.")
        return
    from .node import switch_player_node
    async with ctx.typing():
        ok, message = await switch_player_node(player)
    if ok:
        await ctx.send(f"{EMOJI['settings']} {message}")
        active = getattr(ctx.guild, "voice_client", None)
        if active and getattr(active, "current", None):
            await refresh_now_playing(active)
    else:
        await ctx.send(f"⚠️ {message}")
