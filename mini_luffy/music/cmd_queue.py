import discord
import wavelink
from discord.ext import commands

from ..config import EMOJI, OWNER_ID
from ..core import bot
from ..embeds import ACCENT_BRAND, text_embed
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
    dj_roles,
    fairplay_enabled,
    save_dj_roles,
    save_music_settings,
    save_songrequest_channels,
    songrequest_channels,
)
from .views import _build_track_info_embed


def _clip(value, limit):
    value = str(value or "")
    return value if len(value) <= limit else value[: max(0, limit - 1)] + "…"


def _track_title(track, limit=200):
    return _clip(getattr(track, "title", None) or "Unknown", limit)


@bot.command()
@commands.guild_only()
async def seek(ctx, time_str: str):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.current:
        await ctx.send("❌ Nothing is playing.")
        return
    if getattr(player.current, "is_stream", False):
        await ctx.send("❌ Can't seek on a live stream.")
        return
    seconds = parse_seek_time(time_str)
    if seconds is None:
        await ctx.send("❌ Use a format like `90` (seconds) or `1:30` (mm:ss).")
        return
    duration_ms = getattr(player.current, "length", 0) or 0
    target_ms = seconds * 1000
    if duration_ms and target_ms >= duration_ms:
        await ctx.send(f"❌ That's past the end of the track ({format_duration(duration_ms)}).")
        return
    try:
        await player.seek(target_ms)
    except Exception as e:
        await ctx.send(f"❌ Couldn't seek: {e}")
        return
    await ctx.send(f"⏩ Seeked to **{format_duration(target_ms)}**.")
    await refresh_now_playing(player)


async def _seek_relative(ctx, seconds, direction):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.current:
        await ctx.send("❌ Nothing is playing.")
        return
    if getattr(player.current, "is_stream", False):
        await ctx.send("❌ Can't seek on a live stream.")
        return
    if seconds <= 0 or seconds > 3600:
        await ctx.send("❌ Seconds must be between 1 and 3600.")
        return

    delta_ms = seconds * 1000 * direction
    target_ms = max(0, player.position + delta_ms)
    duration_ms = getattr(player.current, "length", 0) or 0
    if direction > 0 and duration_ms:
        target_ms = min(target_ms, max(0, duration_ms - 250))
    try:
        await player.seek(target_ms)
    except Exception as e:
        await ctx.send(f"❌ Couldn't seek: {e}")
        return
    action = "Rewound" if direction < 0 else "Forwarded"
    await ctx.send(f"{'⏪' if direction < 0 else '⏩'} {action} **{seconds}s** to **{format_duration(target_ms)}**.")
    await refresh_now_playing(player)


@bot.command(aliases=["back"])
@commands.guild_only()
async def rewind(ctx, seconds: int = 10):
    await _seek_relative(ctx, seconds, -1)


@bot.command(aliases=["ff"])
@commands.guild_only()
async def forward(ctx, seconds: int = 10):
    await _seek_relative(ctx, seconds, 1)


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


@bot.command()
@commands.guild_only()
async def replay(ctx):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.current:
        await ctx.send("❌ Nothing is playing.")
        return
    try:
        await player.seek(0)
    except Exception as e:
        await ctx.send(f"❌ Couldn't replay: {e}")
        return
    await ctx.send("🔁 Replaying from `0:00`.")
    await refresh_now_playing(player)


@bot.command()
@commands.guild_only()
async def grab(ctx):
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.current:
        await ctx.send("❌ Nothing is playing.")
        return
    embed = _build_track_info_embed(player, player.current, heading="📌 Grabbed Track")
    embed.set_author(name="SAVED LINK & DETAILS")
    await ctx.send(embed=embed)


@bot.command()
@commands.guild_only()
async def trackinfo(ctx):
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.current:
        await ctx.send("❌ Nothing is playing.")
        return
    embed = _build_track_info_embed(player, player.current, heading=f"{EMOJI['vinyl']} Current Track")
    embed.set_author(name="TRACK INSPECTOR")
    await ctx.send(embed=embed)


@bot.command()
@commands.guild_only()
async def fairplay(ctx):
    if not await dj_check(ctx):
        return
    previous = fairplay_enabled[ctx.guild.id]
    fairplay_enabled[ctx.guild.id] = not previous
    player: LuffyPlayer = ctx.voice_client
    if fairplay_enabled[ctx.guild.id] and player and hasattr(player, "queue_lock"):
        try:
            async with player.queue_lock:
                apply_fairplay_order(player)
        except Exception as e:
            fairplay_enabled[ctx.guild.id] = previous
            await ctx.send(f"❌ Couldn't reorder the queue: {e}")
            return
    save_music_settings()
    state = "ON" if fairplay_enabled[ctx.guild.id] else "OFF"
    await ctx.send(f"⚖️ Fair-queue mode turned **{state}** — queue rotates evenly by requester.")
    if player and player.current:
        await refresh_now_playing(player)


@bot.command()
@commands.guild_only()
async def move(ctx, from_pos: int, to_pos: int):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send("❌ Not connected to voice.")
        return
    async with player.queue_lock:
        items = list(player.queue)
        if not items or not (1 <= from_pos <= len(items)) or not (1 <= to_pos <= len(items)):
            await ctx.send(f"❌ Positions must be between 1 and {len(items)}.")
            return
        track = items.pop(from_pos - 1)
        items.insert(to_pos - 1, track)
        player.queue.clear()
        for t in items:
            player.queue.put(t)
    await ctx.send(f"🔀 Moved **{track.title}** to position `#{to_pos}`.")
    if player.current:
        await refresh_now_playing(player)


@bot.command(aliases=["remove"])
@commands.guild_only()
async def removesong(ctx, position: int):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None:
        await ctx.send("❌ Not connected to voice.")
        return
    async with player.queue_lock:
        items = list(player.queue)
        if not items or not (1 <= position <= len(items)):
            await ctx.send(f"❌ Position must be between 1 and {len(items)}.")
            return
        track = items.pop(position - 1)
        player.queue.clear()
        for t in items:
            player.queue.put(t)
    await ctx.send(f"🗑️ Removed **{track.title}** from the queue.")
    if player.current:
        await refresh_now_playing(player)


@bot.command()
@commands.guild_only()
async def skipto(ctx, position: int):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not player.playing:
        await ctx.send("❌ Nothing is playing.")
        return
    async with player.queue_lock:
        original = list(player.queue)
        if not original or not (1 <= position <= len(original)):
            await ctx.send(f"❌ Position must be between 1 and {len(original)}.")
            return
        items = original[position - 1 :]
        target = items[0]
        player.queue.clear()
        for t in items:
            player.queue.put(t)
        try:
            await player.skip()
        except Exception as e:
            player.queue.clear()
            for t in original:
                player.queue.put(t)
            await ctx.send(f"❌ Couldn't skip to that song: {e}")
            return
    await ctx.send(f"⏭️ Skipped to **{_track_title(target)}**.")


@bot.command(name="setdj")
@commands.guild_only()
async def setdj_cmd(ctx, role: discord.Role = None):
    if not ctx.author.guild_permissions.manage_guild and ctx.author.id != OWNER_ID:
        await ctx.send("❌ You need the **Manage Server** permission to set this.")
        return
    if role is None:
        dj_roles.pop(ctx.guild.id, None)
        save_dj_roles()
        await ctx.send("✅ DJ role cleared — music controls are open to everyone again.")
        return
    dj_roles[ctx.guild.id] = role.id
    save_dj_roles()
    await ctx.send(f"{EMOJI['permission']} DJ role set to {role.mention}. Only DJs (and Manage Server) can control music now.")


@bot.command(name="musicsetup", aliases=["songrequest"])
@commands.guild_only()
async def musicsetup_cmd(ctx, channel: discord.TextChannel = None):
    if not ctx.author.guild_permissions.manage_guild and ctx.author.id != OWNER_ID:
        await ctx.send("❌ You need the **Manage Server** permission to use this.")
        return
    if channel is None:
        songrequest_channels.pop(ctx.guild.id, None)
        save_songrequest_channels()
        await ctx.send("✅ Song-request channel cleared.")
        return

    embed = discord.Embed(
        title=f"{EMOJI['musicplayer']} Mini Luffy Jukebox",
        description=(
            "Welcome to this server's dedicated song-request studio!\n"
            "Just **type a song name or paste a link** below — your message cleans itself up "
            "automatically and this single card transforms into a live **Studio Glass Vinyl** player."
        ),
        color=ACCENT_BRAND,
    )
    embed.set_author(name="IDLE • WAITING FOR REQUESTS")
    embed.add_field(
        name="How to use",
        value=(
            "• Join any voice channel first\n"
            "• Type a title, artist, or YouTube / SoundCloud / Spotify link\n"
            "• Use the live deck buttons for Pause, Skip, Loop, Lyrics & Studio FX"
        ),
        inline=False,
    )
    embed.set_footer(text="Run ,musicsetup with no channel to disable")
    try:
        msg = await channel.send(embed=embed)
    except discord.Forbidden:
        await ctx.send("❌ I don't have permission to send messages in that channel.")
        return
    except Exception as e:
        await ctx.send(f"❌ Couldn't set up song requests in that channel: {e}")
        return

    songrequest_channels[ctx.guild.id] = {"channel_id": channel.id, "message_id": msg.id}
    save_songrequest_channels()
    await ctx.send(f"✅ Jukebox channel set to {channel.mention}.")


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
        await notice(f"{message.author.mention} ❌ Join a voice channel first.")
        return

    if not await ensure_lavalink_connected():
        await notice(f"{message.author.mention} ❌ Music system is unavailable right now (Lavalink is down).")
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
        await notice(f"{message.author.mention} ❌ Couldn't join your voice channel.")
        return

    player.home = message.channel
    try:
        result = await search_track(query)
    except Exception as e:
        print(f"Song request search failed: {e!r}")
        result = None
    if result is None:
        await notice(f"{message.author.mention} ❌ Couldn't find that: {query[:200]}")
        return

    refresh = False
    snapshot = None
    try:
        async with player.queue_lock:
            snapshot = (list(player.queue), player.queue.mode)
            if isinstance(result, wavelink.Playlist):
                if not result.tracks:
                    await notice(f"{message.author.mention} ❌ Couldn't find that: {query[:200]}")
                    return
                for t in result.tracks:
                    t.extras = {"requester": message.author.display_name}
                added = await player.queue.put_wait(result)
                if added <= 0:
                    await notice(f"{message.author.mention} ❌ Couldn't queue that: {query[:200]}")
                    return
            else:
                result.extras = {"requester": message.author.display_name}
                added = await player.queue.put_wait(result)
                if added <= 0:
                    await notice(f"{message.author.mention} ❌ Couldn't queue that: {query[:200]}")
                    return
            if fairplay_enabled[guild.id]:
                apply_fairplay_order(player)
            if player.playing:
                refresh = True
            else:
                refresh = False
                first = player.queue.get()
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
        await notice(f"{message.author.mention} ❌ Something went wrong queueing that.")
        return

    if refresh and player.current:
        try:
            await send_now_playing(player, player.current)
        except Exception as e:
            print(f"Song request now-playing refresh failed: {e!r}")
