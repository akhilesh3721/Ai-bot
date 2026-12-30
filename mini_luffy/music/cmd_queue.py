import discord
import wavelink
from discord.ext import commands

from ..core import bot
from ..embeds import text_embed
from .card import refresh_now_playing, send_now_playing
from .node import ensure_lavalink_connected
from .player import (
    LuffyPlayer,
    apply_fairplay_order,
    cancel_empty_vc_timer,
    connect_fresh_player,
    format_duration,
    player_health_issue,
    reconnect_player,
    safe_start_playback,
    search_track,
)
from .settings import (
    autoplay_enabled,
    dj_check,
    fairplay_enabled,
)
from ..config import EMOJI


def _clip(value, limit):
    value = str(value or "")
    return value if len(value) <= limit else value[: max(0, limit - 1)] + "…"


@bot.command()
@commands.guild_only()
async def seek(ctx, time_str: str):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.current:
        await ctx.send(f"{EMOJI['cross']} Nothing is playing.")
        return
    if getattr(player.current, "is_stream", False):
        await ctx.send(f"{EMOJI['cross']} Can't seek on a live stream.")
        return
    seconds = parse_seek_time(time_str)
    if seconds is None:
        await ctx.send(f"{EMOJI['cross']} Use a format like `90` (seconds) or `1:30` (mm:ss).")
        return
    duration_ms = getattr(player.current, "length", 0) or 0
    target_ms = seconds * 1000
    if duration_ms and target_ms >= duration_ms:
        await ctx.send(f"{EMOJI['cross']} That's past the end of the track ({format_duration(duration_ms)}).")
        return
    try:
        await player.seek(target_ms)
    except Exception as e:
        await ctx.send(f"{EMOJI['cross']} Couldn't seek: {e}")
        return
    await ctx.send(f"{EMOJI['fwd']} Seeked to **{format_duration(target_ms)}**.")
    await refresh_now_playing(player)


def parse_seek_time(time_str):
    if not isinstance(time_str, str):
        return None
    text = time_str.strip()
    if not text or not all(part.isdigit() for part in text.split(":")):
        return None
    try:
        parts = [int(p) for p in text.split(":")]
    except ValueError:
        return None
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        if parts[1] >= 60:
            return None
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        if parts[1] >= 60 or parts[2] >= 60:
            return None
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return None


async def handle_song_request(message):
    """Called from on_message when someone types directly in a configured song-request channel."""
    guild = message.guild
    if guild is None:
        return
    query = message.content.strip()
    try:
        await message.delete()
    except Exception:
        pass
    if not query:
        return

    async def notice(text, seconds=8):
        try:
            await message.channel.send(embed=text_embed(_clip(text, 1900)), delete_after=seconds)
        except Exception:
            pass

    voice_state = getattr(message.author, "voice", None)
    voice_channel = getattr(voice_state, "channel", None)
    if voice_channel is None:
        await notice(f"{message.author.mention} {EMOJI['cross']} Join a voice channel first.")
        return

    if not await ensure_lavalink_connected():
        await notice(f"{message.author.mention} {EMOJI['cross']} Music system is unavailable right now (Lavalink is down).")
        return

    cancel_empty_vc_timer(guild.id)
    player: LuffyPlayer = guild.voice_client
    try:
        if player is None:
            player = await connect_fresh_player(voice_channel)
            player.autoplay = wavelink.AutoPlayMode.enabled if autoplay_enabled[guild.id] else wavelink.AutoPlayMode.partial
        else:
            issue = player_health_issue(player, guild)
            if issue is not None:
                print(f"[Music] Reconnecting unhealthy voice player in guild {guild.id} ({issue})")
                player = await reconnect_player(guild, voice_channel, home=message.channel, old_player=player)
            elif player.channel != voice_channel:
                await player.move_to(voice_channel)
    except Exception as e:
        print(f"Song request voice connect failed: {e}")
        await notice(f"{message.author.mention} {EMOJI['cross']} Couldn't join your voice channel.")
        return

    player.home = message.channel
    try:
        result = await search_track(query, preferred_node=getattr(player, "node", None))
    except Exception as e:
        print(f"Song request search failed: {e!r}")
        result = None
    if result is None:
        await notice(f"{message.author.mention} {EMOJI['cross']} Couldn't find that: {query[:200]}")
        return

    refresh = False
    snapshot = None
    try:
        async with player.queue_lock:
            snapshot = (list(player.queue), player.queue.mode)
            if isinstance(result, wavelink.Playlist):
                if not result.tracks:
                    await notice(f"{message.author.mention} {EMOJI['cross']} Couldn't find that: {query[:200]}")
                    return
                for t in result.tracks:
                    t.extras = {"requester": message.author.display_name}
                added = await player.queue.put_wait(result)
                if added <= 0:
                    await notice(f"{message.author.mention} {EMOJI['cross']} Couldn't queue that: {query[:200]}")
                    return
            else:
                result.extras = {"requester": message.author.display_name}
                added = await player.queue.put_wait(result)
                if added <= 0:
                    await notice(f"{message.author.mention} {EMOJI['cross']} Couldn't queue that: {query[:200]}")
                    return
            if fairplay_enabled[guild.id]:
                apply_fairplay_order(player)
            if player.playing or player.paused:
                refresh = True
            else:
                refresh = False
                first = player.queue.get()
        if not refresh:
            player, _ = await safe_start_playback(
                player,
                first,
                guild=guild,
                channel=voice_channel,
                home=message.channel,
            )
    except Exception as e:
        if snapshot is not None:
            saved_items, saved_mode = snapshot
            try:
                async with player.queue_lock:
                    player.queue.clear()
                    for queued in saved_items:
                        player.queue.put(queued)
                    player.queue.mode = saved_mode
            except Exception:
                pass
        print(f"Song request queueing failed: {e!r}")
        await notice(f"{message.author.mention} {EMOJI['cross']} Something went wrong queueing that.")
        return

    if refresh and player.current:
        try:
            await send_now_playing(player, player.current)
        except Exception as e:
            print(f"Song request now-playing refresh failed: {e!r}")
