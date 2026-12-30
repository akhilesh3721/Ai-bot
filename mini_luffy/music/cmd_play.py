import re
import discord
import wavelink
from discord.ext import commands

from ..config import EMOJI
from ..core import bot
from ..embeds import ACCENT_INFO, ACCENT_MUSIC, ACCENT_WARN, safe_md_link
from .card import clean_author, refresh_now_playing
from .node import ensure_lavalink_connected
from .player import (
    LuffyPlayer,
    VOICE_STATUS_IDLE,
    apply_fairplay_order,
    cancel_empty_vc_timer,
    cancel_idle_disconnect,
    connect_fresh_player,
    format_duration,
    player_health_issue,
    queue_duration_ms,
    reconnect_player,
    render_voice_status,
    safe_start_playback,
    schedule_idle_disconnect,
    search_track,
    search_tracks,
    source_label,
    update_voice_status,
)
from .settings import autoplay_enabled, fairplay_enabled, persistent_247, save_music_settings
from ..v2 import LuffyPanel


async def ensure_voice(ctx, *, notify=None) -> LuffyPlayer | None:
    """Ensures the author is in a voice channel, Lavalink is reachable, and the bot has a healthy
    player there (transparently reconnecting stale/zombie 24/7 sessions). Accepts a Context,
    Interaction, or Message; `notify(text)` overrides how errors are sent."""
    async def send(text):
        if notify is not None:
            await notify(text)
        else:
            await ctx.send(text)

    author = getattr(ctx, "author", None) or getattr(ctx, "user", None)
    guild = getattr(ctx, "guild", None)
    if author is None or guild is None:
        await send(f"{EMOJI['cross']} This can only be used in a server.")
        return None
    voice_state = getattr(author, "voice", None)
    channel = getattr(voice_state, "channel", None)
    if channel is None:
        await send(f"{EMOJI['cross']} Join a voice channel first.")
        return None

    if not await ensure_lavalink_connected():
        await send(f"{EMOJI['cross']} Music system is unavailable right now (Lavalink is down). Try again shortly.")
        return None

    cancel_empty_vc_timer(guild.id)
    home = getattr(ctx, "channel", None) or channel
    player: LuffyPlayer = getattr(guild, "voice_client", None)
    if player is None:
        try:
            player = await connect_fresh_player(channel)
        except Exception as e:
            await send(f"{EMOJI['cross']} Couldn't join voice: {e}")
            return None
        player.autoplay = wavelink.AutoPlayMode.enabled if autoplay_enabled[guild.id] else wavelink.AutoPlayMode.partial
        await update_voice_status(player, render_voice_status(player, idle=True))
    else:
        issue = player_health_issue(player, guild)
        if issue is not None:
            print(f"[Music] Reconnecting unhealthy voice player in guild {guild.id} ({issue})")
            try:
                player = await reconnect_player(guild, channel, home=home, old_player=player)
            except Exception as e:
                await send(f"{EMOJI['cross']} Couldn't reconnect voice: {e}")
                return None
        elif getattr(player, "channel", None) != channel:
            try:
                await player.move_to(channel)
            except Exception as e:
                await send(f"{EMOJI['cross']} Couldn't move to your channel: {e}")
                return None
    player.home = home
    return player


def _upper_preserve_emojis(text: str) -> str:
    """Uppercase plain text while keeping case-sensitive Discord custom emoji tags intact."""
    return re.sub(
        r"(<a?:[A-Za-z0-9_]+:\d+>)|([^<]+|<)",
        lambda m: m.group(1) if m.group(1) else m.group(2).upper(),
        str(text or ""),
    )


def _queued_track_embed(track, *, heading, position=None, eta_ms=None, requester=None):
    is_stream = bool(getattr(track, "is_stream", False))
    dur = "Live" if is_stream else format_duration(getattr(track, "length", 0) or 0)
    author = clean_author(getattr(track, "author", None))
    src = source_label(track)
    embed = discord.Embed(
        description=f"### {safe_md_link(getattr(track, 'title', 'Unknown'), getattr(track, 'uri', None), 80)}\n-# {author}  •  `{dur}`  •  {src}",
        color=ACCENT_MUSIC,
    )
    embed.set_author(name=_upper_preserve_emojis(heading))
    if position is not None:
        embed.add_field(name="Position", value=f"`#{position}`", inline=True)
    if eta_ms is not None and eta_ms > 0:
        embed.add_field(name="Plays in", value=f"`~{format_duration(eta_ms)}`", inline=True)
    if requester:
        embed.add_field(name="Requested by", value=str(requester)[:64], inline=True)
    if getattr(track, "artwork", None):
        embed.set_thumbnail(url=track.artwork)
    return embed


def _eta_for_new_track(player):
    current = getattr(player, "current", None)
    rem = 0
    if current is not None and not getattr(current, "is_stream", False):
        rem = max(0, int(getattr(current, "length", 0) or 0) - int(getattr(player, "position", 0) or 0))
    return rem + queue_duration_ms(player)


@bot.command(name="247", aliases=["24/7"])
@commands.guild_only()
async def stay247(ctx):
    persistent_247[ctx.guild.id] = not persistent_247[ctx.guild.id]
    save_music_settings()
    on = persistent_247[ctx.guild.id]
    extra = (
        " I'll stay connected even with an empty queue (autoplay still pauses after 10 min alone)."
        if on
        else " Normal idle auto-leave resumed."
    )
    await ctx.send(f"{EMOJI['radio']} 24/7 mode turned **{'ON' if on else 'OFF'}**.{extra}")
    player: LuffyPlayer = ctx.voice_client
    if player:
        if on:
            cancel_idle_disconnect(ctx.guild.id)
        elif not player.playing and not player.paused:
            schedule_idle_disconnect(player)
        if player.current:
            await refresh_now_playing(player)


async def run_search_panel(target, query: str, *, ephemeral: bool = False):
    """Shared interactive search card used by both `,search` and Studio Deck's Search Modal.
    `target` may be a commands.Context or an already-deferred discord.Interaction."""
    is_inter = isinstance(target, discord.Interaction)
    user = target.user if is_inter else target.author

    async def send_msg(content=None, *, embed=None, view=None):
        if is_inter:
            if target.response.is_done():
                return await target.followup.send(content=content, embed=embed, view=view, ephemeral=ephemeral)
            return await target.response.send_message(content=content, embed=embed, view=view, ephemeral=ephemeral)
        return await target.send(content=content, embed=embed, view=view)

    guild = getattr(target, "guild", None)
    pref_node = getattr(getattr(guild, "voice_client", None), "node", None) if guild is not None else None
    entries = await search_tracks(query, limit=10, preferred_node=pref_node)
    if not entries:
        await send_msg(f"{EMOJI['cross']} No results for **{query[:60]}**. Try `,play` for direct links or playlists.")
        return

    preview_lines = []
    options = []
    for i, t in enumerate(entries):
        t_dur = "Live" if getattr(t, "is_stream", False) else format_duration(getattr(t, "length", 0) or 0)
        t_art = clean_author(getattr(t, "author", None))
        src = source_label(t)
        src_tag = {"YouTube": "YT", "SoundCloud": "SC", "Spotify": "SP", "Live Stream": "LIVE"}.get(src, src[:3].upper())
        preview_lines.append(
            f"`{i + 1:02d}`  {safe_md_link(t.title, getattr(t, 'uri', None), 56)}  —  `{t_dur}`  ·  `{src_tag}`"
        )
        options.append(
            discord.SelectOption(
                label=f"{i + 1}. {t.title}"[:100],
                value=str(i),
                description=f"{t_art[:55]} • {t_dur} • {src}"[:100],
            )
        )

    search_embed = discord.Embed(
        title=f"{EMOJI['search']} Results for \"{query[:60]}\"",
        description="\n".join(preview_lines)[:3500],
        color=ACCENT_INFO,
    )
    search_embed.set_author(name=f"PICK 1–{min(5, len(options))} TRACKS")
    search_embed.set_footer(text="Expires in 45 seconds • Multi-select supported")

    class SearchSelect(discord.ui.Select):
        def __init__(self, owner_view):
            super().__init__(
                placeholder="Select track(s) to queue...",
                options=options,
                min_values=1,
                max_values=min(5, len(options)),
                row=0,
            )
            self.owner_view = owner_view

        async def callback(self, interaction: discord.Interaction):
            if interaction.user.id != user.id:
                await interaction.response.send_message("This search isn't for you.", ephemeral=True)
                return
            owner_view = self.owner_view
            await interaction.response.defer()

            async def notify(text):
                try:
                    await interaction.edit_original_response(content=text, embed=None, view=owner_view)
                except Exception:
                    try:
                        await interaction.followup.send(text, ephemeral=True)
                    except Exception:
                        pass

            player = await ensure_voice(interaction, notify=notify)
            if player is None:
                return

            picked = []
            for value in self.values:
                try:
                    picked.append(entries[int(value)])
                except (ValueError, IndexError):
                    continue
            if not picked:
                await notify(f"{EMOJI['cross']} That search result is no longer valid.")
                return

            started = False
            first = None
            eta_before = _eta_for_new_track(player)
            try:
                async with player.queue_lock:
                    for track in picked:
                        track.extras = {"requester": user.display_name}
                        await player.queue.put_wait(track)
                    if fairplay_enabled[interaction.guild.id]:
                        apply_fairplay_order(player)
                    started = not (player.playing or player.paused)
                    if started:
                        first = player.queue.get()
                    pos_after = len(player.queue)
                if started and first is not None:
                    player, _ = await safe_start_playback(
                        player,
                        first,
                        guild=interaction.guild,
                        channel=getattr(player, "channel", None) or getattr(getattr(interaction.user, "voice", None), "channel", None),
                        home=getattr(player, "home", None),
                    )
                    first = None
                save_music_settings()
            except Exception as e:
                if first is not None:
                    try:
                        async with player.queue_lock:
                            player.queue.put_at(0, first)
                    except Exception:
                        pass
                print(f"[Music] SearchSelect queueing failed: {e!r}")
                await notify(f"{EMOJI['cross']} Something went wrong queueing that: {e}")
                return

            owner_view.stop()
            if len(picked) == 1:
                result_embed = _queued_track_embed(
                    picked[0],
                    heading="Now Playing" if started else "Added to Queue",
                    position=None if started else pos_after,
                    eta_ms=None if started else eta_before,
                    requester=user.display_name,
                )
            else:
                lines = [
                    f"`{i + 1}`  {safe_md_link(t.title, getattr(t, 'uri', None), 60)}  —  `{format_duration(getattr(t, 'length', 0) or 0)}`"
                    for i, t in enumerate(picked)
                ]
                result_embed = discord.Embed(
                    title=f"{EMOJI['playbuttton'] + ' Started Playback' if started else EMOJI['plus'] + ' Queued'} • {len(picked)} Track(s)",
                    description="\n".join(lines)[:3500],
                    color=ACCENT_MUSIC,
                )
                result_embed.set_author(name="QUEUE UPDATED")
            try:
                await interaction.edit_original_response(embed=result_embed, view=None)
            except Exception:
                try:
                    await interaction.followup.send(embed=result_embed, ephemeral=True)
                except Exception:
                    pass
            if not started and player.current:
                await refresh_now_playing(player)

    class SearchView(LuffyPanel):
        def __init__(self):
            super().__init__(timeout=45, embed=search_embed)
            self.message = None
            self.add_item(SearchSelect(self))

        async def on_timeout(self):
            if self.message:
                try:
                    await self.message.edit(
                        embed=discord.Embed(description=f"{EMOJI['loading']} Search expired — run `,search` again.", color=ACCENT_WARN),
                        view=None,
                    )
                except Exception:
                    pass

    view = SearchView()
    msg = await send_msg(embed=search_embed, view=view)
    view.message = msg


async def _defer_if_slash(ctx):
    """Acknowledge slash/hybrid commands right away so voice reconnect + Lavalink search never
    exceed Discord's 3-second interaction deadline."""
    inter = getattr(ctx, "interaction", None)
    if inter is None:
        return
    try:
        if not inter.response.is_done():
            await ctx.defer()
    except Exception:
        pass


def _queue_position_of(player, track) -> int:
    try:
        items = list(player.queue)
        for idx, item in enumerate(items, start=1):
            if item is track:
                return idx
        return len(items)
    except Exception:
        return len(getattr(player, "queue", ()) or ())


@bot.command(aliases=["s"])
@commands.guild_only()
async def search(ctx, *, query: str):
    """Shows a numbered results card + multi-select dropdown to queue songs."""
    await _defer_if_slash(ctx)
    async with ctx.typing():
        await run_search_panel(ctx, query)


@bot.command(aliases=["p"])
@commands.guild_only()
async def play(ctx, *, query: str):
    if not query.strip():
        await ctx.send(f"{EMOJI['cross']} Give me a song name or URL to play.")
        return
    await _defer_if_slash(ctx)
    player = await ensure_voice(ctx)
    if player is None:
        return

    async with ctx.typing():
        result = await search_track(query, preferred_node=getattr(player, "node", None))

    if result is None or (isinstance(result, wavelink.Playlist) and not result.tracks):
        await ctx.send(f"{EMOJI['cross']} Couldn't find that: {query}")
        return

    reply_embed = None
    first = None
    was_playing = False
    try:
        eta_before = _eta_for_new_track(player)
        async with player.queue_lock:
            was_playing = bool(player.playing or player.paused)
            if isinstance(result, wavelink.Playlist):
                for track in result.tracks:
                    track.extras = {"requester": ctx.author.display_name}
                added = await player.queue.put_wait(result)
                if added <= 0:
                    raise ValueError("the playlist contained no playable tracks")
                if fairplay_enabled[ctx.guild.id]:
                    apply_fairplay_order(player)
                total_ms = sum(int(getattr(t, "length", 0) or 0) for t in result.tracks if not getattr(t, "is_stream", False))
                reply_embed = discord.Embed(
                    title=f"{EMOJI['openfolder']} {result.name[:100]}",
                    description=f"Queued **{added}** song(s)  •  `{format_duration(total_ms)}` total length",
                    color=ACCENT_MUSIC,
                )
                reply_embed.set_author(name="PLAYLIST QUEUED")
                reply_embed.add_field(name="Requested by", value=ctx.author.display_name, inline=True)
                reply_embed.add_field(name="Queue size", value=f"`{len(player.queue)}`", inline=True)
                first_art = getattr(result.tracks[0], "artwork", None) if result.tracks else None
                if first_art:
                    reply_embed.set_thumbnail(url=first_art)
            else:
                result.extras = {"requester": ctx.author.display_name}
                await player.queue.put_wait(result)
                if fairplay_enabled[ctx.guild.id]:
                    apply_fairplay_order(player)
                if was_playing:
                    reply_embed = _queued_track_embed(
                        result,
                        heading=f"{EMOJI['queue']} Added to Queue",
                        position=_queue_position_of(player, result),
                        eta_ms=eta_before,
                        requester=ctx.author.display_name,
                    )
                else:
                    reply_embed = _queued_track_embed(
                        result,
                        heading=f"{EMOJI['playbuttton']} Added to Queue — Playing Now",
                        position=None,
                        eta_ms=None,
                        requester=ctx.author.display_name,
                    )

            if not player.playing and not player.paused:
                first = player.queue.get()
        if first is not None:
            player, _ = await safe_start_playback(
                player,
                first,
                guild=ctx.guild,
                channel=getattr(player, "channel", None) or getattr(getattr(ctx.author, "voice", None), "channel", None),
                home=ctx.channel,
            )
            first = None
        save_music_settings()
    except Exception as e:
        if first is not None:
            try:
                async with player.queue_lock:
                    player.queue.put_at(0, first)
            except Exception:
                pass
        print(f"[Music] play() failed: {e}")
        await ctx.send(f"{EMOJI['cross']} Something went wrong queueing that: {e}")
        return
    if reply_embed is not None:
        await ctx.send(embed=reply_embed)
    if was_playing and player.current:
        await refresh_now_playing(player)


@bot.command(aliases=["pnext"])
@commands.guild_only()
async def playnext(ctx, *, query: str):
    if not query.strip():
        await ctx.send(f"{EMOJI['cross']} Give me a song name or URL to play next.")
        return
    await _defer_if_slash(ctx)
    player = await ensure_voice(ctx)
    if player is None:
        return

    async with ctx.typing():
        result = await search_track(query, preferred_node=getattr(player, "node", None))
    if result is None or isinstance(result, wavelink.Playlist):
        await ctx.send(f"{EMOJI['cross']} Couldn't find that: {query}")
        return

    reply_embed = None
    first = None
    was_playing = False
    try:
        async with player.queue_lock:
            was_playing = bool(player.playing or player.paused)
            result.extras = {"requester": ctx.author.display_name}
            player.queue.put_at(0, result)
            if was_playing:
                current = getattr(player, "current", None)
                rem = 0
                if current is not None and not getattr(current, "is_stream", False):
                    rem = max(0, int(getattr(current, "length", 0) or 0) - int(getattr(player, "position", 0) or 0))
                reply_embed = _queued_track_embed(
                    result,
                    heading=f"{EMOJI['queue']} Queued Up Next",
                    position=1,
                    eta_ms=rem,
                    requester=ctx.author.display_name,
                )
            else:
                first = player.queue.get()
                reply_embed = _queued_track_embed(
                    result,
                    heading=f"{EMOJI['playbuttton']} Added to Queue — Playing Now",
                    position=None,
                    eta_ms=None,
                    requester=ctx.author.display_name,
                )
        if first is not None:
            player, _ = await safe_start_playback(
                player,
                first,
                guild=ctx.guild,
                channel=getattr(player, "channel", None) or getattr(getattr(ctx.author, "voice", None), "channel", None),
                home=ctx.channel,
            )
            first = None
        save_music_settings()
    except Exception as e:
        if first is not None:
            try:
                async with player.queue_lock:
                    player.queue.put_at(0, first)
            except Exception:
                pass
        print(f"[Music] playnext() failed: {e}")
        await ctx.send(f"{EMOJI['cross']} Something went wrong queueing that: {e}")
        return
    if reply_embed is not None:
        await ctx.send(embed=reply_embed)
    if was_playing and player.current:
        await refresh_now_playing(player)


AMBIENCE_PRESETS = {
    "rain": ("heavy rain sounds ambience 1 hour", EMOJI["rain"], "Heavy rain for focus or sleep"),
    "thunder": ("thunderstorm sounds ambience", EMOJI["thunder"], "Rolling thunder & storm ambience"),
    "fire": ("crackling fireplace sounds ambience", EMOJI["fire_anim"], "Warm cozy fireplace crackle"),
    "wind": ("wind sounds ambience", EMOJI["wind"], "Calm breeze & drifting wind"),
    "crickets": ("crickets night sounds ambience", EMOJI["crickets"], "Quiet summer night crickets"),
    "birds": ("birds chirping forest ambience", EMOJI["bird"], "Morning forest birdsong"),
    "cafe": ("coffee shop ambience chatter sounds", EMOJI["cafe"], "Cozy café murmur & espresso"),
    "study": ("lofi study beats ambience", EMOJI["book"], "Chill lo-fi beats for deep focus"),
}


async def _start_ambience(ctx_or_inter, preset_key: str):
    is_inter = isinstance(ctx_or_inter, discord.Interaction)
    user = ctx_or_inter.user if is_inter else ctx_or_inter.author

    async def notify(text):
        if is_inter:
            if ctx_or_inter.response.is_done():
                await ctx_or_inter.followup.send(text, ephemeral=True)
            else:
                await ctx_or_inter.response.send_message(text, ephemeral=True)
        else:
            await ctx_or_inter.send(text)

    player = await ensure_voice(ctx_or_inter, notify=notify)
    if player is None:
        return
    query, emoji, _desc = AMBIENCE_PRESETS[preset_key]
    result = await search_track(query, preferred_node=getattr(player, "node", None))
    if result is None or isinstance(result, wavelink.Playlist):
        await notify(f"{EMOJI['cross']} Couldn't find ambience for **{preset_key}**.")
        return
    result.extras = {"requester": f"{user.display_name} (ambience)"}
    saved_items, saved_mode = [], None
    try:
        async with player.queue_lock:
            saved_items = list(player.queue)
            saved_mode = player.queue.mode
            player.queue.reset()
            player.queue.mode = wavelink.QueueMode.loop
        # Start the ambience track immediately whether the player was playing, paused, or idle.
        player, _ = await safe_start_playback(
            player,
            result,
            guild=getattr(ctx_or_inter, "guild", None),
            channel=getattr(player, "channel", None) or getattr(getattr(user, "voice", None), "channel", None),
            home=getattr(player, "home", None),
        )
        save_music_settings()
    except Exception as e:
        try:
            async with player.queue_lock:
                player.queue.clear()
                for queued in saved_items:
                    player.queue.put(queued)
                if saved_mode is not None:
                    player.queue.mode = saved_mode
        except Exception:
            pass
        print(f"[Music] ambience() failed: {e!r}")
        await notify(f"{EMOJI['cross']} Something went wrong starting ambience: {e}")
        return
    embed = discord.Embed(
        title=f"{emoji} {preset_key.title()} Ambience",
        description="Now looping smoothly in voice. Use `,stop` to end or `,ambience` to switch vibes.",
        color=ACCENT_MUSIC,
    )
    embed.set_author(name="AMBIENCE RADIO")
    if is_inter:
        await ctx_or_inter.followup.send(embed=embed)
    else:
        await ctx_or_inter.send(embed=embed)


@bot.command()
@commands.guild_only()
async def ambience(ctx, preset: str = None):
    if preset is None or preset.lower() not in AMBIENCE_PRESETS:
        embed = discord.Embed(
            title=f"{EMOJI['vinyl']} Ambience Radio",
            description="\n".join(f"{emoji} **{key.title()}** — {desc}" for key, (_, emoji, desc) in AMBIENCE_PRESETS.items()),
            color=ACCENT_INFO,
        )
        embed.set_author(name="PICK A SOUNDSCAPE")
        embed.set_footer(text="Select a preset below or run ,ambience <name>")

        class AmbienceSelect(discord.ui.Select):
            def __init__(self, view):
                self.owner_view = view
                options = [
                    discord.SelectOption(label=key.title(), value=key, description=desc, emoji=emoji)
                    for key, (_, emoji, desc) in AMBIENCE_PRESETS.items()
                ]
                super().__init__(placeholder="Pick a looping ambience sound...", options=options, row=0)

            async def callback(self, interaction: discord.Interaction):
                if interaction.user.id != ctx.author.id:
                    await interaction.response.send_message("Run `,ambience` yourself to pick a soundscape.", ephemeral=True)
                    return
                await interaction.response.defer()
                self.owner_view.stop()
                await _start_ambience(interaction, self.values[0])

        class AmbienceView(LuffyPanel):
            def __init__(self):
                super().__init__(timeout=60, embed=embed)
                self.add_item(AmbienceSelect(self))

        await ctx.send(embed=embed, view=AmbienceView())
        return

    await _defer_if_slash(ctx)
    async with ctx.typing():
        await _start_ambience(ctx, preset.lower())
