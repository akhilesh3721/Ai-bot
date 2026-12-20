import discord
import wavelink
from discord.ext import commands

from ..core import bot
from .node import ensure_lavalink_connected
from .player import LuffyPlayer, VOICE_STATUS_IDLE, apply_fairplay_order, format_duration, search_track, search_tracks, update_voice_status
from .settings import autoplay_enabled, fairplay_enabled, persistent_247, save_music_settings
from ..v2 import LuffyPanel


async def ensure_voice(ctx, *, notify=None) -> LuffyPlayer | None:
    """Ensures the author is in a voice channel, Lavalink is reachable, and the bot is connected there.
    Accepts either a command Context or an Interaction; `notify(text)` overrides how errors are sent."""
    async def send(text):
        if notify is not None:
            await notify(text)
        else:
            await ctx.send(text)

    author = getattr(ctx, "author", None) or getattr(ctx, "user", None)
    guild = getattr(ctx, "guild", None)
    if author is None or guild is None:
        await send("❌ This can only be used in a server.")
        return None
    voice_state = getattr(author, "voice", None)
    channel = getattr(voice_state, "channel", None)
    if channel is None:
        await send("❌ Join a voice channel first.")
        return None

    if not await ensure_lavalink_connected():
        await send("❌ Music system is unavailable right now (Lavalink is down). Try again shortly.")
        return None

    player: LuffyPlayer = getattr(guild, "voice_client", None)
    if player is None:
        try:
            player = await channel.connect(cls=LuffyPlayer)
        except Exception as e:
            await send(f"❌ Couldn't join voice: {e}")
            return None
        player.autoplay = wavelink.AutoPlayMode.enabled if autoplay_enabled[guild.id] else wavelink.AutoPlayMode.partial
        await update_voice_status(player, VOICE_STATUS_IDLE)
    elif getattr(player, "channel", None) != channel:
        try:
            await player.move_to(channel)
        except Exception as e:
            await send(f"❌ Couldn't move to your channel: {e}")
            return None
    player.home = getattr(ctx, "channel", None) or channel
    return player

@bot.command(name="247", aliases=["24/7"])
@commands.guild_only()
async def stay247(ctx):
    persistent_247[ctx.guild.id] = not persistent_247[ctx.guild.id]
    save_music_settings()
    state = "ON" if persistent_247[ctx.guild.id] else "OFF"
    extra = " - I'll stay connected even with an empty queue." if persistent_247[ctx.guild.id] else ""
    await ctx.send(f"📻 24/7 mode turned **{state}**.{extra}")

@bot.command(aliases=["s"])
@commands.guild_only()
async def search(ctx, *, query: str):
    """Shows a dropdown of results; pick one or several to queue."""
    async with ctx.typing():
        entries = await search_tracks(query, limit=10)

    if not entries:
        await ctx.send(f"❌ No results for **{query[:60]}**. Try `,play` for links/playlists.")
        return

    options = [
        discord.SelectOption(
            label=t.title[:100],
            value=str(i),
            description=f"{(t.author or 'Unknown')[:60]} • {format_duration(t.length)}"[:100],
        )
        for i, t in enumerate(entries)
    ]

    class SearchSelect(discord.ui.Select):
        def __init__(self, owner_view):
            super().__init__(placeholder="Pick song(s) to queue...", options=options, min_values=1, max_values=min(5, len(options)))
            self.owner_view = owner_view

        async def callback(self, interaction: discord.Interaction):
            if interaction.user.id != ctx.author.id:
                await interaction.response.send_message("This search isn't for you.", ephemeral=True)
                return
            owner_view = self.owner_view
            await interaction.response.defer()

            async def notify(text):
                try:
                    await interaction.edit_original_response(content=text, view=owner_view)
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
                await notify("❌ That search result is no longer valid.")
                return

            started = False
            first = None
            try:
                async with player.queue_lock:
                    for track in picked:
                        track.extras = {"requester": ctx.author.display_name}
                        await player.queue.put_wait(track)
                    if fairplay_enabled[interaction.guild.id]:
                        apply_fairplay_order(player)
                    started = not player.playing
                    if started:
                        first = player.queue.get()
                        await player.play(first)
                        first = None
                    save_music_settings()
            except Exception as e:
                if first is not None:
                    try:
                        player.queue.put_at(0, first)
                    except Exception:
                        pass
                print(f"[Music] SearchSelect queueing failed: {e!r}")
                await notify(f"❌ Something went wrong queueing that: {e}")
                return

            owner_view.stop()
            names = ", ".join(f"**{t.title[:40]}**" for t in picked[:2]) + (f" +{len(picked) - 2} more" if len(picked) > 2 else "")
            text = f"{'▶️ Playing' if started else '➕ Queued'}: {names}"
            try:
                await interaction.edit_original_response(content=text, view=None)
            except Exception:
                try:
                    await interaction.followup.send(text, ephemeral=True)
                except Exception:
                    pass

    class SearchView(LuffyPanel):
        def __init__(self):
            super().__init__(timeout=30)
            self.message = None
            self.add_item(SearchSelect(self))

        async def on_timeout(self):
            if self.message:
                try:
                    await self.message.edit(content="⌛ Search expired.", view=None)
                except Exception:
                    pass

    view = SearchView()
    view.message = await ctx.send(f"🔎 **{query[:60]}**", view=view)

@bot.command(aliases=["p"])
@commands.guild_only()
async def play(ctx, *, query: str):
    if not query.strip():
        await ctx.send("❌ Give me a song name or URL to play.")
        return
    player = await ensure_voice(ctx)
    if player is None:
        return

    async with ctx.typing():
        result = await search_track(query)

    if result is None:
        await ctx.send(f"❌ Couldn't find that: {query}")
        return
    if isinstance(result, wavelink.Playlist) and not result.tracks:
        await ctx.send(f"❌ Couldn't find that: {query}")
        return

    reply = None
    first = None
    try:
        async with player.queue_lock:
            if isinstance(result, wavelink.Playlist):
                for track in result.tracks:
                    track.extras = {"requester": ctx.author.display_name}
                added = await player.queue.put_wait(result)
                if added <= 0:
                    raise ValueError("the playlist contained no playable tracks")
                if fairplay_enabled[ctx.guild.id]:
                    apply_fairplay_order(player)
                reply = f"➕ Queued playlist **{result.name}** ({added} songs)."
            else:
                result.extras = {"requester": ctx.author.display_name}
                await player.queue.put_wait(result)
                if fairplay_enabled[ctx.guild.id]:
                    apply_fairplay_order(player)
                if player.playing:
                    reply = f"➕ Queued: **{result.title}** ({format_duration(result.length)})"

            if not player.playing:
                first = player.queue.get()
                await player.play(first)
                first = None
            save_music_settings()
    except Exception as e:
        if first is not None:
            try:
                player.queue.put_at(0, first)
            except Exception:
                pass
        print(f"[Music] play() failed: {e}")
        await ctx.send(f"❌ Something went wrong queueing that: {e}")
        return
    if reply:
        await ctx.send(reply)

@bot.command(aliases=["pnext"])
@commands.guild_only()
async def playnext(ctx, *, query: str):
    if not query.strip():
        await ctx.send("❌ Give me a song name or URL to play next.")
        return
    player = await ensure_voice(ctx)
    if player is None:
        return

    async with ctx.typing():
        result = await search_track(query)
    if result is None or isinstance(result, wavelink.Playlist):
        await ctx.send(f"❌ Couldn't find that: {query}")
        return

    reply = None
    first = None
    try:
        async with player.queue_lock:
            result.extras = {"requester": ctx.author.display_name}
            player.queue.put_at(0, result)
            if player.playing:
                reply = f"⏫ Queued next: **{result.title}** ({format_duration(result.length)})"
            else:
                first = player.queue.get()
                await player.play(first)
                first = None
            save_music_settings()
    except Exception as e:
        if first is not None:
            try:
                player.queue.put_at(0, first)
            except Exception:
                pass
        print(f"[Music] playnext() failed: {e}")
        await ctx.send(f"❌ Something went wrong queueing that: {e}")
        return
    if reply:
        await ctx.send(reply)

AMBIENCE_PRESETS = {
    "rain": "heavy rain sounds ambience 1 hour",
    "thunder": "thunderstorm sounds ambience",
    "fire": "crackling fireplace sounds ambience",
    "wind": "wind sounds ambience",
    "crickets": "crickets night sounds ambience",
    "birds": "birds chirping forest ambience",
    "cafe": "coffee shop ambience chatter sounds",
    "study": "lofi study beats ambience",
}

@bot.command()
@commands.guild_only()
async def ambience(ctx, preset: str = None):
    if preset is None or preset.lower() not in AMBIENCE_PRESETS:
        options = ", ".join(AMBIENCE_PRESETS.keys())
        await ctx.send(f"🎧 Available presets: **{options}**\nUsage: `,ambience <preset>`")
        return

    player = await ensure_voice(ctx)
    if player is None:
        return

    query = AMBIENCE_PRESETS[preset.lower()]
    async with ctx.typing():
        result = await search_track(query)
    if result is None or isinstance(result, wavelink.Playlist):
        await ctx.send(f"❌ Couldn't find ambience for **{preset}**.")
        return

    result.extras = {"requester": f"{ctx.author.display_name} (ambience)"}
    try:
        async with player.queue_lock:
            saved_items = list(player.queue)
            saved_mode = player.queue.mode
            player.queue.reset()
            await player.queue.put_wait(result)
            player.queue.mode = wavelink.QueueMode.loop  # keeps this one track looping until ,stop
            if player.playing:
                await player.stop()  # ends current track, queue auto-advances to the ambience track
            else:
                first = player.queue.get()
                await player.play(first)
    except Exception as e:
        try:
            async with player.queue_lock:
                player.queue.clear()
                for queued in saved_items:
                    player.queue.put(queued)
                player.queue.mode = saved_mode
        except Exception:
            pass
        print(f"[Music] ambience() failed: {e!r}")
        await ctx.send(f"❌ Something went wrong starting ambience: {e}")
        return

    await ctx.send(f"🎧 Playing **{preset}** ambience on loop. Use `,stop` to end, or `,ambience <other>` to switch.")
