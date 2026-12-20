import discord
import wavelink
from collections import defaultdict, deque

from ..config import EMOJI
from .card import cancel_now_playing_updates, disable_now_playing, refresh_now_playing, schedule_now_playing_updates
from .player import LuffyPlayer
from .playlists import MAX_TRACKS_PER_PLAYLIST, _mutable_user_playlists, get_user_playlists, save_playlists
from .settings import autoplay_enabled, has_dj_permission, now_playing_views, save_music_settings
from ..v2 import LuffyPanel, panel_button


recent_tracks = defaultdict(lambda: deque(maxlen=10))  # guild_id -> deque of "title - requester" strings


def _clip(value, limit):
    value = str(value or "")
    return value if len(value) <= limit else value[: max(0, limit - 1)] + "…"


def like_current_track(user_id, track):
    """Adds the currently playing track to the user's 'Favourite' playlist (auto-created)."""
    uri = getattr(track, "uri", None)
    if not isinstance(uri, str) or not uri.strip():
        return False  # playlists need a real, re-searchable URL
    uri = uri.strip()
    title = _clip(getattr(track, "title", "Unknown") or "Unknown", 200)
    try:
        length = max(0, int(getattr(track, "length", 0) or 0))
    except (TypeError, ValueError):
        length = 0
    user_playlists = get_user_playlists(user_id)
    fav = user_playlists.get("Favourite")
    if isinstance(fav, list):
        if any(isinstance(t, dict) and t.get("uri") == uri for t in fav):
            return False  # already liked
        if len(fav) >= MAX_TRACKS_PER_PLAYLIST:
            return False
    mutable = _mutable_user_playlists(user_id)
    fav = mutable.get("Favourite")
    if not isinstance(fav, list):
        fav = []
        mutable["Favourite"] = fav
    if len(fav) >= MAX_TRACKS_PER_PLAYLIST:
        return False
    fav.append({"title": title, "uri": uri, "length": length})
    save_playlists()
    return True

async def _refresh_after_action(interaction, player, fallback="✅ Done."):
    ok = await refresh_now_playing(player, interaction=interaction)
    if not ok:
        try:
            await interaction.edit_original_response(content=fallback, view=None)
        except Exception:
            try:
                await interaction.followup.send(fallback, ephemeral=True)
            except Exception:
                pass

async def _action_failed(interaction, text):
    try:
        await interaction.edit_original_response(content=text, view=None)
    except Exception:
        try:
            await interaction.followup.send(text, ephemeral=True)
        except Exception:
            pass

class FullMusicControlsView(LuffyPanel):
    """The expanded control panel, opened via the main card's 'Open Music Controls' button."""
    def __init__(self, guild_id):
        super().__init__(
            timeout=60,
            embed=discord.Embed(
                title="🎛️ Music Controls",
                description="Pick an action below.",
                color=discord.Color.green(),
            ),
        )
        self.guild_id = guild_id

    def _player(self, interaction) -> LuffyPlayer | None:
        guild = getattr(interaction, "guild", None)
        return getattr(guild, "voice_client", None) if guild else None

    async def _dj_ok(self, interaction):
        if has_dj_permission(interaction.user):
            return True
        await interaction.response.send_message("❌ You need the DJ role (or Manage Server) to control music.", ephemeral=True)
        return False

    # Row 0: Playback
    @panel_button(label="Play/Pause", emoji="⏯️", style=discord.ButtonStyle.secondary, row=0)
    async def playback_pause(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message("❌ Nothing is playing.", ephemeral=True)
            return
        try:
            await player.pause(not player.paused)
        except Exception as e:
            await interaction.response.send_message(f"❌ Couldn't toggle pause: {e}", ephemeral=True)
            return
        if player.paused:
            cancel_now_playing_updates(self.guild_id)
        else:
            schedule_now_playing_updates(player)
        await interaction.response.send_message("⏯️ Toggled.", ephemeral=True)
        await refresh_now_playing(player)

    @panel_button(label="Skip", emoji=EMOJI["arrowright"], style=discord.ButtonStyle.secondary, row=0)
    async def playback_skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None or not player.playing:
            await interaction.response.send_message("❌ Nothing to skip.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await player.skip()
        except Exception as e:
            await _action_failed(interaction, f"❌ Couldn't skip: {e}")
            return
        try:
            await interaction.edit_original_response(content="⏭️ Skipped.")
        except Exception:
            try:
                await interaction.followup.send("⏭️ Skipped.", ephemeral=True)
            except Exception:
                pass

    @panel_button(label="Stop", emoji="⏹️", style=discord.ButtonStyle.danger, row=0)
    async def playback_stop(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None:
            await interaction.response.send_message("❌ Not connected to voice.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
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
            await _action_failed(interaction, f"❌ Couldn't stop playback: {e}")
            return
        cancel_now_playing_updates(self.guild_id)
        await disable_now_playing(self.guild_id)
        try:
            await interaction.edit_original_response(content="⏹️ Stopped.")
        except Exception:
            try:
                await interaction.followup.send("⏹️ Stopped.", ephemeral=True)
            except Exception:
                pass

    # Row 1: Music
    @panel_button(label="Shuffle", emoji="🔀", style=discord.ButtonStyle.secondary, row=1)
    async def music_shuffle(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None:
            await interaction.response.send_message("❌ Not connected to voice.", ephemeral=True)
            return
        if len(player.queue) < 2:
            await interaction.response.send_message("❌ Not enough songs queued to shuffle.", ephemeral=True)
            return
        async with player.queue_lock:
            player.queue.shuffle()
        await interaction.response.send_message("🔀 Queue shuffled.", ephemeral=True)

    @panel_button(label="Loop", emoji="🔁", style=discord.ButtonStyle.secondary, row=1)
    async def music_loop(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None:
            await interaction.response.send_message("❌ Not connected to voice.", ephemeral=True)
            return
        if player.queue.mode == wavelink.QueueMode.loop:
            player.queue.mode = wavelink.QueueMode.normal
            state = "OFF"
        else:
            player.queue.mode = wavelink.QueueMode.loop
            state = "ON"
        await interaction.response.send_message(f"🔁 Loop turned **{state}**.", ephemeral=True)
        await refresh_now_playing(player)

    @panel_button(label="Queue", emoji="📋", style=discord.ButtonStyle.secondary, row=1)
    async def music_queue(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._player(interaction)
        if player is None or (not player.current and player.queue.is_empty):
            await interaction.response.send_message("❌ Queue is empty.", ephemeral=True)
            return
        embed = discord.Embed(title="🎶 Music Queue", color=discord.Color.blue())
        if player.current:
            embed.add_field(name="Now Playing", value=_clip(f"**{player.current.title}**", 1024), inline=False)
        upcoming = list(player.queue)[:10]
        if upcoming:
            lines = [f"{i + 1}. {_clip(getattr(t, 'title', 'Unknown'), 180)}" for i, t in enumerate(upcoming)]
            embed.add_field(name="Up Next", value=_clip("\n".join(lines), 1024), inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @panel_button(label="Search", emoji="🔍", style=discord.ButtonStyle.secondary, row=1)
    async def music_search_hint(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🔍 Use `,search <song name>` to pick from a dropdown.", ephemeral=True)

    # Row 2: Controls
    @panel_button(label="Vol -", emoji="🔉", style=discord.ButtonStyle.secondary, row=2)
    async def controls_vol_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None:
            await interaction.response.send_message("❌ Not connected to voice.", ephemeral=True)
            return
        new_vol = max(0, int(player.volume or 0) - 10)
        try:
            await player.set_volume(new_vol)
        except Exception as e:
            await interaction.response.send_message(f"❌ Couldn't change volume: {e}", ephemeral=True)
            return
        await interaction.response.send_message(f"🔉 Volume: {new_vol}%", ephemeral=True)
        await refresh_now_playing(player)

    @panel_button(label="Vol +", emoji=EMOJI["volumeup"], style=discord.ButtonStyle.secondary, row=2)
    async def controls_vol_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None:
            await interaction.response.send_message("❌ Not connected to voice.", ephemeral=True)
            return
        new_vol = min(100, int(player.volume or 0) + 10)
        try:
            await player.set_volume(new_vol)
        except Exception as e:
            await interaction.response.send_message(f"❌ Couldn't change volume: {e}", ephemeral=True)
            return
        await interaction.response.send_message(f"🔊 Volume: {new_vol}%", ephemeral=True)
        await refresh_now_playing(player)

    # Row 3: Library
    @panel_button(label="Like", emoji=EMOJI["heart"], style=discord.ButtonStyle.secondary, row=3)
    async def library_like(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message("❌ Nothing is playing.", ephemeral=True)
            return
        track_uri = getattr(player.current, "uri", None)
        if not isinstance(track_uri, str) or not track_uri.strip():
            await interaction.response.send_message("❌ This track has no shareable URL, so it can't be saved.", ephemeral=True)
            return
        added = like_current_track(interaction.user.id, player.current)
        title = _clip(getattr(player.current, "title", None) or "Unknown", 200)
        msg = f"❤️ Added **{title}** to your Favourite playlist." if added else "Already in your Favourite playlist (or it's full)."
        await interaction.response.send_message(msg, ephemeral=True)

    @panel_button(label="Recently Played", emoji=EMOJI["clock"], style=discord.ButtonStyle.secondary, row=3)
    async def library_recent(self, interaction: discord.Interaction, button: discord.ui.Button):
        recent = recent_tracks.get(self.guild_id)
        if not recent:
            await interaction.response.send_message("❌ Nothing played yet this session.", ephemeral=True)
            return
        lines = [f"{i + 1}. {_clip(t, 180)}" for i, t in enumerate(reversed(recent))]
        embed = discord.Embed(
            title="🕐 Recently Played",
            description=_clip("\n".join(lines), 4000),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

class MusicControlView(LuffyPanel):
    """Controls attached to the Now Playing message (the second card). Open to everyone unless a DJ
    role is configured (see ,setdj), in which case Pause/Skip/Stop/Loop/Autoplay need DJs -
    Like and Open Controls stay open to everyone."""
    split_containers = True  # Now Playing card and Controls card are two separate containers

    def __init__(self, guild_id):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self.message = None
        # Buttons are created by LuffyPanel in declaration order; keep handles for state syncing.
        self._by_name = {}
        for (name, _), button in zip(type(self).__panel_buttons__, self.controls):
            self._by_name[name] = button

    def sync(self, player):
        """Makes button looks match the live player (loop/autoplay lit green, pause label)."""
        on, off = discord.ButtonStyle.success, discord.ButtonStyle.secondary
        self._by_name["loop_btn"].style = on if player.queue.mode == wavelink.QueueMode.loop else off
        self._by_name["autoplay_btn"].style = on if player.autoplay == wavelink.AutoPlayMode.enabled else off
        pause = self._by_name["pause_btn"]
        pause.emoji = "▶️" if player.paused else "⏸️"
        pause.label = "Resume" if player.paused else "Pause"

    def _get_player(self, interaction) -> LuffyPlayer | None:
        guild = getattr(interaction, "guild", None)
        return getattr(guild, "voice_client", None) if guild else None

    async def _dj_ok(self, interaction):
        if has_dj_permission(interaction.user):
            return True
        await interaction.response.send_message("❌ You need the DJ role (or Manage Server) to control music.", ephemeral=True)
        return False

    # Row 0: playback
    @panel_button(label="Pause", emoji="⏸️", style=discord.ButtonStyle.secondary, row=0)
    async def pause_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message("❌ Nothing is playing.", ephemeral=True)
            return
        await interaction.response.defer()
        try:
            await player.pause(not player.paused)
            if player.paused:
                cancel_now_playing_updates(self.guild_id)
            elif player.current:
                schedule_now_playing_updates(player)
        except Exception as e:
            print(f"[Music] pause toggle failed: {e!r}")
            await _action_failed(interaction, f"❌ Couldn't toggle pause: {e}")
            return
        await _refresh_after_action(interaction, player, "⏯️ Toggled.")

    @panel_button(label="Skip", emoji=EMOJI["arrowright"], style=discord.ButtonStyle.secondary, row=0)
    async def skip_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None or not player.playing:
            await interaction.response.send_message("❌ Nothing to skip.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await player.skip()
        except Exception as e:
            await _action_failed(interaction, f"❌ Couldn't skip: {e}")
            return
        try:
            await interaction.edit_original_response(content="⏭️ Skipped.")
        except Exception:
            try:
                await interaction.followup.send("⏭️ Skipped.", ephemeral=True)
            except Exception:
                pass

    @panel_button(label="Stop", emoji=EMOJI["disabled"], style=discord.ButtonStyle.danger, row=0)
    async def stop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None:
            await interaction.response.send_message("❌ Not connected to voice.", ephemeral=True)
            return
        await interaction.response.defer()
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
            await _action_failed(interaction, f"❌ Couldn't stop playback: {e}")
            return
        cancel_now_playing_updates(self.guild_id)
        now_playing_views.pop(self.guild_id, None)
        for child in self.controls:
            child.disabled = True
        try:
            await interaction.edit_original_response(view=self)
        except Exception:
            if getattr(self, "message", None):
                try:
                    await self.message.edit(view=self)
                except Exception:
                    pass
        self.stop()

    # Row 1: modes + extras
    @panel_button(label="Loop", emoji="🔁", style=discord.ButtonStyle.secondary, row=1)
    async def loop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None:
            await interaction.response.send_message("❌ Not connected to voice.", ephemeral=True)
            return
        player.queue.mode = (
            wavelink.QueueMode.normal if player.queue.mode == wavelink.QueueMode.loop else wavelink.QueueMode.loop
        )
        await interaction.response.defer()
        await _refresh_after_action(interaction, player, "🔁 Loop toggled.")

    @panel_button(label="Autoplay", emoji="♾️", style=discord.ButtonStyle.secondary, row=1)
    async def autoplay_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None:
            await interaction.response.send_message("❌ Not connected to voice.", ephemeral=True)
            return
        if player.autoplay == wavelink.AutoPlayMode.enabled:
            player.autoplay = wavelink.AutoPlayMode.partial
            autoplay_enabled[self.guild_id] = False
        else:
            player.autoplay = wavelink.AutoPlayMode.enabled
            autoplay_enabled[self.guild_id] = True
        save_music_settings()
        await interaction.response.defer()
        await _refresh_after_action(interaction, player, "♾️ Autoplay toggled.")

    @panel_button(emoji=EMOJI["heart"], style=discord.ButtonStyle.success, row=1)
    async def like_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message("❌ Nothing is playing.", ephemeral=True)
            return
        track_uri = getattr(player.current, "uri", None)
        if not isinstance(track_uri, str) or not track_uri.strip():
            await interaction.response.send_message("❌ This track has no shareable URL, so it can't be saved.", ephemeral=True)
            return
        added = like_current_track(interaction.user.id, player.current)
        title = _clip(getattr(player.current, "title", None) or "Unknown", 200)
        msg = f"❤️ Added **{title}** to your Favourite playlist." if added else "Already in your Favourite playlist (or it's full)."
        await interaction.response.send_message(msg, ephemeral=True)

    @panel_button(label="More", emoji=EMOJI["settings"], style=discord.ButtonStyle.secondary, row=1)
    async def open_controls_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        panel = FullMusicControlsView(self.guild_id)
        await interaction.response.send_message(view=panel, ephemeral=True)
