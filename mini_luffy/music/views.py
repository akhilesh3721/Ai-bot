import time
import discord
import wavelink
from collections import defaultdict, deque

from ..config import EMOJI
from ..embeds import ACCENT_GOLD, ACCENT_INFO, ACCENT_MUTED, ACCENT_MUSIC, meter_bar
from .card import (
    cancel_now_playing_updates,
    clean_author,
    disable_now_playing,
    get_track_accent_rgb,
    progress_bar,
    refresh_now_playing,
    schedule_now_playing_updates,
    track_link,
)
from .player import (
    LuffyPlayer,
    apply_filters,
    cancel_empty_vc_timer,
    cancel_idle_disconnect,
    format_duration,
    has_previous_track,
    play_previous,
    queue_duration_ms,
    render_voice_status,
    schedule_idle_disconnect,
    source_label,
    track_requester,
    update_voice_status,
)
from .playlists import MAX_PLAYLISTS, MAX_TRACKS_PER_PLAYLIST, _mutable_user_playlists, get_user_playlists, save_playlists
from .settings import (
    auto_lyrics_enabled,
    autoplay_enabled,
    controls_visible,
    fairplay_enabled,
    guild_effect,
    guild_pitch,
    guild_speed,
    has_dj_permission,
    persistent_247,
    save_music_settings,
)
from ..v2 import LuffyPanel, panel_button


recent_tracks = defaultdict(lambda: deque(maxlen=15))  # guild_id -> deque of dicts or legacy strings

EFFECT_CHOICES = [
    ("off", "Flat (Off)", "Clear active audio filter preset", EMOJI["volume_mute"]),
    ("bassboost", "Bassboost", "Punchy low-end boost", EMOJI["volumeup"]),
    ("nightcore", "Nightcore", "Faster tempo + higher pitch", EMOJI["bolt"]),
    ("vaporwave", "Vaporwave", "Slowed + dreamy pitch down", EMOJI["wave"]),
    ("8d", "8D Audio", "Smooth rotating surround pan", EMOJI["musicplayer"]),
    ("rotation", "Rotation", "Stronger left-right pan sweep", EMOJI["galaxy"]),
    ("treble", "Treble Boost", "Crisp vocal and hi-hat sparkle", EMOJI["sparkle_anim"]),
    ("karaoke", "Karaoke", "Vocal reduction filter", EMOJI["mic"]),
    ("tremolo", "Tremolo", "Rhythmic volume pulse", EMOJI["wave"]),
    ("vibrato", "Vibrato", "Wobbly pitch modulation", EMOJI["note_float"]),
]


def _clip(value, limit):
    value = str(value or "")
    return value if len(value) <= limit else value[: max(0, limit - 1)] + "…"


def add_favorite_track(user_id, track):
    """Adds track to user's 'Favourite' playlist. Returns 'added', 'exists', 'full', 'playlists_full', or 'no_uri'."""
    uri = getattr(track, "uri", None)
    if not isinstance(uri, str) or not uri.strip():
        return "no_uri"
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
            return "exists"
        if len(fav) >= MAX_TRACKS_PER_PLAYLIST:
            return "full"
    mutable = _mutable_user_playlists(user_id)
    fav = mutable.get("Favourite")
    if not isinstance(fav, list):
        if "Favourite" not in mutable and len(mutable) >= MAX_PLAYLISTS:
            return "playlists_full"
        fav = []
        mutable["Favourite"] = fav
    if len(fav) >= MAX_TRACKS_PER_PLAYLIST:
        return "full"
    fav.append({"title": title, "uri": uri, "length": length})
    save_playlists()
    return "added"


def like_current_track(user_id, track):
    """Backwards-compatible boolean wrapper around add_favorite_track()."""
    return add_favorite_track(user_id, track) == "added"


async def _refresh_after_action(interaction, player, fallback=f"{EMOJI['check']} Done."):
    ok = await refresh_now_playing(player, interaction=interaction)
    if not ok:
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


def _cycle_loop_mode(player):
    """Cycle Off -> Track Loop -> Queue Loop -> Off. Returns human label."""
    mode = getattr(player.queue, "mode", wavelink.QueueMode.normal)
    if mode == wavelink.QueueMode.normal:
        player.queue.mode = wavelink.QueueMode.loop
        return "Track"
    if mode == wavelink.QueueMode.loop:
        player.queue.mode = wavelink.QueueMode.loop_all
        return "Queue"
    player.queue.mode = wavelink.QueueMode.normal
    return "Off"


def _loop_mode_label(player):
    mode = getattr(getattr(player, "queue", None), "mode", None)
    if mode == wavelink.QueueMode.loop:
        return "Track"
    if mode == wavelink.QueueMode.loop_all:
        return "Queue"
    return "Off"


def _format_recent_entry(index, entry):
    if isinstance(entry, dict):
        title = _clip(entry.get("title") or "Unknown", 68)
        uri = entry.get("uri")
        label = f"[{title.replace('[', '(').replace(']', ')')}]({uri})" if isinstance(uri, str) and uri.startswith(("http://", "https://")) else f"**{title}**"
        dur = entry.get("duration") or ""
        dur_bit = f"  ·  `{dur}`" if dur else ""
        req = _clip(entry.get("requester") or "Autoplay", 32)
        return f"`{index}`  {label}{dur_bit}  ·  *{req}*"
    return f"`{index}`  {_clip(entry, 140)}"


def _build_studio_embed(guild_id, player: LuffyPlayer | None):
    if player is None or not getattr(player, "connected", False):
        e = discord.Embed(
            title=f"{EMOJI['settings']} Studio Deck",
            description="Not currently connected to a voice channel.\nUse `,play <song>` or the **Search** button below to start a session.",
            color=ACCENT_MUTED,
        )
        e.set_author(name="MINI LUFFY AUDIO ENGINE")
        return e

    track = getattr(player, "current", None)
    vol = int(player.volume or 0)
    vol_bar = meter_bar(vol, 100, width=10, filled="▰", empty="▱")
    effect = guild_effect.get(guild_id) or "Flat (Off)"
    speed = guild_speed.get(guild_id, 1.0)
    pitch = guild_pitch.get(guild_id, 0.0)
    accent = discord.Color.from_rgb(*get_track_accent_rgb(track)) if track else ACCENT_MUSIC

    if track is not None:
        is_stream = bool(getattr(track, "is_stream", False))
        dur = int(getattr(track, "length", 0) or 0)
        pos = int(getattr(player, "position", 0) or 0)
        bar = progress_bar(pos, dur, size=14, is_stream=is_stream)
        dur_lbl = "LIVE" if is_stream else (format_duration(dur) if dur > 0 else "Unknown")
        clock = f"{format_duration(pos) if pos else '0:00'} / {dur_lbl}"
        desc = f"### {track_link(track, 72)}\n-# {clean_author(getattr(track, 'author', None))}  •  {source_label(track)}\n`{bar}`  `{clock}`"
    else:
        desc = "Connected and idle — queue a track to get started."

    e = discord.Embed(title=f"{EMOJI['settings']} Studio Deck", description=desc, color=accent)
    e.set_author(name="MINI LUFFY AUDIO ENGINE")
    e.add_field(name="Volume", value=f"`{vol_bar}` **{vol}%**", inline=False)
    e.add_field(name="Filter", value=f"`{effect.title()}`", inline=True)
    e.add_field(name="Speed", value=f"`{speed:g}x`", inline=True)
    e.add_field(name="Pitch", value=f"`{pitch:+.1f}st`", inline=True)
    e.add_field(name="Loop", value=f"`{_loop_mode_label(player)}`", inline=True)
    e.add_field(name="24/7", value=f"`{'On' if persistent_247.get(guild_id) else 'Off'}`", inline=True)
    e.add_field(name="Fairplay", value=f"`{'On' if fairplay_enabled.get(guild_id) else 'Off'}`", inline=True)
    e.add_field(name="Auto Lyrics", value=f"`{'On' if auto_lyrics_enabled.get(guild_id) else 'Off'}`", inline=True)
    qlen = len(getattr(player, "queue", ()) or ())
    qms = queue_duration_ms(player)
    qdur = format_duration(qms) if (qlen and qms > 0) else "0:00"
    e.add_field(name="Queue", value=f"`{qlen}` track(s)  •  `{qdur}` total", inline=False)
    if effect.lower() in ("nightcore", "vaporwave"):
        e.set_footer(text=f"{effect.title()} overrides custom speed/pitch while active")
    else:
        e.set_footer(text="Instant audio controls • Pick an FX preset from the dropdown")
    return e


def _build_track_info_embed(player, track, heading=f"{EMOJI['vinyl']} Track Info"):
    is_stream = bool(getattr(track, "is_stream", False))
    dur = int(getattr(track, "length", 0) or 0)
    pos = int(getattr(player, "position", 0) or 0)
    dur_lbl = "LIVE" if is_stream else (format_duration(dur) if dur > 0 else "Unknown")
    accent = discord.Color.from_rgb(*get_track_accent_rgb(track))
    embed = discord.Embed(
        title=heading,
        description=(
            f"### {track_link(track, 90)}\n"
            f"`{progress_bar(pos, dur, size=14, is_stream=is_stream)}`  "
            f"`{format_duration(pos) if pos else '0:00'} / {dur_lbl}`"
        ),
        color=accent,
    )
    embed.add_field(name="Artist", value=_clip(clean_author(getattr(track, "author", None)), 200), inline=True)
    embed.add_field(name="Source", value=source_label(track), inline=True)
    embed.add_field(name="Requested by", value=_clip(track_requester(track), 200), inline=True)
    if getattr(track, "artwork", None):
        embed.set_thumbnail(url=track.artwork)
    return embed


class QuickSearchModal(discord.ui.Modal, title="Search & Queue a Song"):
    query = discord.ui.TextInput(
        label="Song name or URL",
        placeholder="e.g. Blinding Lights, lofi beats, or paste a link...",
        max_length=180,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        from .cmd_play import run_search_panel
        await interaction.response.defer(ephemeral=True, thinking=True)
        await run_search_panel(interaction, str(self.query.value).strip(), ephemeral=True)


class EffectSelect(discord.ui.Select):
    def __init__(self, panel):
        self.panel = panel
        active = guild_effect.get(panel.guild_id) or "off"
        options = [
            discord.SelectOption(
                label=label,
                value=val,
                description=desc,
                emoji=emoji,
                default=(val == active),
            )
            for val, label, desc, emoji in EFFECT_CHOICES
        ]
        super().__init__(placeholder="Choose an Audio FX / Filter preset...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        if not await self.panel._dj_ok(interaction):
            return
        player = self.panel._player(interaction)
        if player is None or not getattr(player, "connected", False):
            await interaction.response.send_message(f"{EMOJI['cross']} Not connected to voice.", ephemeral=True)
            return
        await interaction.response.defer()
        choice = self.values[0]
        previous = guild_effect.get(self.panel.guild_id)
        guild_effect[self.panel.guild_id] = None if choice == "off" else choice
        try:
            await apply_filters(player)
        except Exception as e:
            guild_effect[self.panel.guild_id] = previous
            await interaction.followup.send(f"{EMOJI['cross']} Couldn't apply FX preset: {e}", ephemeral=True)
            return
        save_music_settings()
        # Update default markers so dropdown reflects active effect
        for opt in self.options:
            opt.default = opt.value == choice
        await interaction.edit_original_response(
            embed=_build_studio_embed(self.panel.guild_id, player),
            view=self.panel,
        )
        await refresh_now_playing(player)


class FullMusicControlsView(LuffyPanel):
    """Expanded ephemeral Studio Deck opened via the main card's 'Studio Deck' button."""
    def __init__(self, guild_id, player: LuffyPlayer | None = None):
        super().__init__(timeout=120, embed=_build_studio_embed(guild_id, player))
        self.guild_id = guild_id
        self.add_item(EffectSelect(self))
        self._sync_toggles()

    async def on_timeout(self):
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if getattr(self, "message", None):
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

    def _sync_toggles(self):
        on, off = discord.ButtonStyle.success, discord.ButtonStyle.secondary
        mapping = (
            ("toggle_fairplay", bool(fairplay_enabled.get(self.guild_id))),
            ("toggle_247", bool(persistent_247.get(self.guild_id))),
            ("auto_lyrics_btn", bool(auto_lyrics_enabled.get(self.guild_id))),
        )
        for name, enabled in mapping:
            btn = self.control_by_name(name)
            if btn is not None:
                btn.style = on if enabled else off

    def _player(self, interaction) -> LuffyPlayer | None:
        guild = getattr(interaction, "guild", None)
        return getattr(guild, "voice_client", None) if guild else None

    async def _dj_ok(self, interaction):
        if has_dj_permission(interaction.user):
            return True
        await interaction.response.send_message(f"{EMOJI['cross']} You need the DJ role (or Manage Server) to control music.", ephemeral=True)
        return False

    async def _set_vol(self, interaction, new_vol):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None or not getattr(player, "connected", False):
            await interaction.response.send_message(f"{EMOJI['cross']} Not connected to voice.", ephemeral=True)
            return
        await interaction.response.defer()
        new_vol = max(0, min(100, int(new_vol)))
        try:
            await player.set_volume(new_vol)
        except Exception as e:
            await interaction.followup.send(f"{EMOJI['cross']} Couldn't change volume: {e}", ephemeral=True)
            return
        await interaction.edit_original_response(embed=_build_studio_embed(self.guild_id, player), view=self)
        await refresh_now_playing(player)

    # Row 1: Volume & Replay
    @panel_button(label="Mute", emoji=EMOJI["volume_mute"], style=discord.ButtonStyle.secondary, row=1)
    async def vol_mute(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set_vol(interaction, 0)

    @panel_button(label="-10%", emoji=EMOJI["volume_down"], style=discord.ButtonStyle.secondary, row=1)
    async def vol_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._player(interaction)
        await self._set_vol(interaction, (int(player.volume or 0) - 10) if player else 50)

    @panel_button(label="+10%", emoji=EMOJI["volumeup"], style=discord.ButtonStyle.secondary, row=1)
    async def vol_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._player(interaction)
        await self._set_vol(interaction, (int(player.volume or 0) + 10) if player else 50)

    @panel_button(label="100%", emoji=EMOJI["volumeup"], style=discord.ButtonStyle.secondary, row=1)
    async def vol_max(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set_vol(interaction, 100)

    @panel_button(label="Replay", emoji=EMOJI["loop"], style=discord.ButtonStyle.primary, row=1)
    async def replay_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message(f"{EMOJI['cross']} Nothing is playing.", ephemeral=True)
            return
        if getattr(player.current, "is_stream", False):
            await interaction.response.send_message(f"{EMOJI['cross']} Can't replay a live stream.", ephemeral=True)
            return
        await interaction.response.defer()
        try:
            await player.seek(0)
        except Exception as e:
            await interaction.followup.send(f"{EMOJI['cross']} Couldn't replay: {e}", ephemeral=True)
            return
        await interaction.edit_original_response(embed=_build_studio_embed(self.guild_id, player), view=self)
        await refresh_now_playing(player)

    # Row 2: Modes & Queue
    @panel_button(label="Fairplay", emoji=EMOJI["fairplay"], style=discord.ButtonStyle.secondary, row=2)
    async def toggle_fairplay(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        fairplay_enabled[self.guild_id] = not fairplay_enabled[self.guild_id]
        player = self._player(interaction)
        if fairplay_enabled[self.guild_id] and player and hasattr(player, "queue_lock"):
            from .player import apply_fairplay_order
            async with player.queue_lock:
                apply_fairplay_order(player)
        save_music_settings()
        self._sync_toggles()
        await interaction.response.edit_message(embed=_build_studio_embed(self.guild_id, player), view=self)
        if player and player.current:
            await refresh_now_playing(player)

    @panel_button(label="24/7", emoji=EMOJI["recordbutton"], style=discord.ButtonStyle.secondary, row=2)
    async def toggle_247(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        persistent_247[self.guild_id] = not persistent_247[self.guild_id]
        save_music_settings()
        self._sync_toggles()
        player = self._player(interaction)
        if player:
            if persistent_247[self.guild_id]:
                cancel_idle_disconnect(self.guild_id)
            elif not player.playing and not player.paused:
                schedule_idle_disconnect(player)
        await interaction.response.edit_message(embed=_build_studio_embed(self.guild_id, player), view=self)
        if player and player.current:
            await refresh_now_playing(player)

    @panel_button(label="Clear Up", emoji=EMOJI["trash"], style=discord.ButtonStyle.secondary, row=2)
    async def clear_upcoming_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._player(interaction)
        if player is None:
            await interaction.response.send_message(f"{EMOJI['cross']} Not connected to voice.", ephemeral=True)
            return
        async with player.queue_lock:
            cleared = len(player.queue)
            player.queue.clear()
        await interaction.response.edit_message(embed=_build_studio_embed(self.guild_id, player), view=self)
        if cleared and player.current:
            await refresh_now_playing(player)

    @panel_button(label="Search", emoji=EMOJI["search"], style=discord.ButtonStyle.primary, row=2)
    async def search_modal_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(QuickSearchModal())

    @panel_button(label="Recent", emoji=EMOJI["clock"], style=discord.ButtonStyle.secondary, row=2)
    async def library_recent(self, interaction: discord.Interaction, button: discord.ui.Button):
        recent = recent_tracks.get(self.guild_id)
        if not recent:
            await interaction.response.send_message(f"{EMOJI['cross']} Nothing played yet this session.", ephemeral=True)
            return
        lines = [_format_recent_entry(i + 1, entry) for i, entry in enumerate(reversed(recent))]
        embed = discord.Embed(
            title=f"{EMOJI['clock']} Recently Played",
            description=_clip("\n".join(lines), 4000),
            color=ACCENT_INFO,
        )
        embed.set_author(name="SESSION HISTORY")
        embed.set_footer(text=f"Showing last {len(recent)} track(s)")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # Row 3: Track Tools
    @panel_button(label="Track Info", emoji=EMOJI["vinyl"], style=discord.ButtonStyle.secondary, row=3)
    async def info_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message(f"{EMOJI['cross']} Nothing is playing.", ephemeral=True)
            return
        await interaction.response.send_message(embed=_build_track_info_embed(player, player.current), ephemeral=True)

    @panel_button(label="Save Fav", emoji=EMOJI["heart"], style=discord.ButtonStyle.success, row=3)
    async def save_fav_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message(f"{EMOJI['cross']} Nothing is playing.", ephemeral=True)
            return
        status = add_favorite_track(interaction.user.id, player.current)
        title = _clip(getattr(player.current, "title", None) or "Unknown", 120)
        messages = {
            "added": f"{EMOJI['heart']} Saved **{title}** to your **Favourite** playlist.",
            "exists": f"{EMOJI['heart']} **{title}** is already in your **Favourite** playlist.",
            "full": f"{EMOJI['cross']} Your **Favourite** playlist is full ({MAX_TRACKS_PER_PLAYLIST} songs max).",
            "playlists_full": f"{EMOJI['cross']} You already have {MAX_PLAYLISTS} playlists. Delete one before creating **Favourite**.",
            "no_uri": f"{EMOJI['cross']} This track has no shareable URL, so it can't be saved.",
        }
        await interaction.response.send_message(messages[status], ephemeral=True)

    @panel_button(label="Auto Lyrics", emoji=EMOJI["mic"], style=discord.ButtonStyle.secondary, row=3)
    async def auto_lyrics_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        auto_lyrics_enabled[self.guild_id] = not auto_lyrics_enabled[self.guild_id]
        save_music_settings()
        self._sync_toggles()
        player = self._player(interaction)
        await interaction.response.edit_message(embed=_build_studio_embed(self.guild_id, player), view=self)
        if player and player.current:
            await refresh_now_playing(player)

    @panel_button(label="Refresh", emoji=EMOJI["refresh_anim"], style=discord.ButtonStyle.secondary, row=3)
    async def refresh_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._player(interaction)
        await interaction.response.edit_message(embed=_build_studio_embed(self.guild_id, player), view=self)


class MusicControlView(LuffyPanel):
    """Studio Glass Now Playing controls with a compact Show/Hide Controls toggle.
    Open to everyone unless a DJ role is set."""
    split_containers = False

    def __init__(self, guild_id):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self.message = None
        self._last_track = None
        self._all_controls = list(self.controls)
        self._apply_controls_visibility()

    def _apply_controls_visibility(self):
        show = bool(controls_visible.get(self.guild_id))
        toggle_btn = self.control_by_name("toggle_controls_btn")
        self.split_containers = show
        if show:
            self.controls = list(self._all_controls)
            if toggle_btn is not None:
                toggle_btn.label = "Hide Controls"
                toggle_btn.style = discord.ButtonStyle.secondary
                toggle_btn.row = 2
        else:
            self.controls = [toggle_btn] if toggle_btn is not None else []
            if toggle_btn is not None:
                toggle_btn.label = "Show Controls"
                toggle_btn.style = discord.ButtonStyle.primary
                toggle_btn.row = 0

    def sync(self, player):
        """Synchronize button labels, emojis, colors, visibility, and disabled states with live playback."""
        self._apply_controls_visibility()
        on, off = discord.ButtonStyle.success, discord.ButtonStyle.secondary
        mode = getattr(getattr(player, "queue", None), "mode", wavelink.QueueMode.normal)
        loop_btn = self.control_by_name("loop_btn")
        if loop_btn is not None:
            if mode == wavelink.QueueMode.loop:
                loop_btn.label = "Loop: 1"
                loop_btn.style = on
            elif mode == wavelink.QueueMode.loop_all:
                loop_btn.label = "Loop: All"
                loop_btn.style = discord.ButtonStyle.primary
            else:
                loop_btn.label = "Loop"
                loop_btn.style = off

        auto_btn = self.control_by_name("autoplay_btn")
        if auto_btn is not None:
            auto_btn.style = on if player.autoplay == wavelink.AutoPlayMode.enabled else off

        pause_btn = self.control_by_name("pause_btn")
        if pause_btn is not None:
            pause_btn.emoji = EMOJI["playbuttton"] if player.paused else EMOJI["pause"]
            pause_btn.style = discord.ButtonStyle.success if player.paused else discord.ButtonStyle.primary

        prev_btn = self.control_by_name("previous_btn")
        if prev_btn is not None:
            prev_btn.disabled = not has_previous_track(player)

        is_stream = bool(getattr(getattr(player, "current", None), "is_stream", False))
        for name in ("rewind_btn", "forward_btn"):
            btn = self.control_by_name(name)
            if btn is not None:
                btn.disabled = is_stream

        shuf_btn = self.control_by_name("shuffle_btn")
        if shuf_btn is not None:
            shuf_btn.disabled = len(getattr(player, "queue", ()) or ()) < 2

    def _get_player(self, interaction) -> LuffyPlayer | None:
        guild = getattr(interaction, "guild", None)
        return getattr(guild, "voice_client", None) if guild else None

    async def _dj_ok(self, interaction):
        if has_dj_permission(interaction.user):
            return True
        await interaction.response.send_message(f"{EMOJI['cross']} You need the DJ role (or Manage Server) to control music.", ephemeral=True)
        return False

    async def _seek_delta(self, interaction, delta_ms):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message(f"{EMOJI['cross']} Nothing is playing.", ephemeral=True)
            return
        if getattr(player.current, "is_stream", False):
            await interaction.response.send_message(f"{EMOJI['cross']} Can't seek on a live stream.", ephemeral=True)
            return
        dur = int(getattr(player.current, "length", 0) or 0)
        target = max(0, int(player.position or 0) + delta_ms)
        if dur and delta_ms > 0:
            target = min(target, max(0, dur - 250))
        await interaction.response.defer()
        try:
            await player.seek(target)
        except Exception as e:
            await _action_failed(interaction, f"{EMOJI['cross']} Couldn't seek: {e}")
            return
        await _refresh_after_action(interaction, player, f"{EMOJI['fwd']} Seeked to {format_duration(target)}.")

    # Row 0: Hardware-style Transport Bar
    @panel_button(emoji=EMOJI["prev"], style=discord.ButtonStyle.secondary, row=0)
    async def previous_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None:
            await interaction.response.send_message(f"{EMOJI['cross']} Not connected to voice.", ephemeral=True)
            return
        if not has_previous_track(player):
            await interaction.response.send_message(f"{EMOJI['cross']} No previous track found in history.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        ok, message = await play_previous(player)
        text = (f"{EMOJI['prev']} " if ok else f"{EMOJI['cross']} ") + message
        try:
            await interaction.edit_original_response(content=text)
        except Exception:
            try:
                await interaction.followup.send(text, ephemeral=True)
            except Exception:
                pass

    @panel_button(emoji=EMOJI["rew"], label="10s", style=discord.ButtonStyle.secondary, row=0)
    async def rewind_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._seek_delta(interaction, -10_000)

    @panel_button(emoji=EMOJI["pause"], style=discord.ButtonStyle.primary, row=0)
    async def pause_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message(f"{EMOJI['cross']} Nothing is playing.", ephemeral=True)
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
            await _action_failed(interaction, f"{EMOJI['cross']} Couldn't toggle pause: {e}")
            return
        await _refresh_after_action(interaction, player, f"{EMOJI['pause']} Toggled.")

    @panel_button(emoji=EMOJI["fwd"], label="10s", style=discord.ButtonStyle.secondary, row=0)
    async def forward_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._seek_delta(interaction, 10_000)

    @panel_button(emoji=EMOJI["arrowright"], style=discord.ButtonStyle.secondary, row=0)
    async def skip_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None or (not player.playing and not player.paused and not player.current):
            await interaction.response.send_message(f"{EMOJI['cross']} Nothing to skip.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await player.skip()
        except Exception as e:
            await _action_failed(interaction, f"{EMOJI['cross']} Couldn't skip: {e}")
            return
        try:
            await interaction.edit_original_response(content=f"{EMOJI['arrowright']} Skipped.")
        except Exception:
            try:
                await interaction.followup.send(f"{EMOJI['arrowright']} Skipped.", ephemeral=True)
            except Exception:
                pass

    # Row 1: Modes, Queue & Lyrics
    @panel_button(label="Loop", emoji=EMOJI["loop"], style=discord.ButtonStyle.secondary, row=1)
    async def loop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None:
            await interaction.response.send_message(f"{EMOJI['cross']} Not connected to voice.", ephemeral=True)
            return
        state = _cycle_loop_mode(player)
        await interaction.response.defer()
        await _refresh_after_action(interaction, player, f"{EMOJI['loop']} Loop: **{state}**.")

    @panel_button(label="Autoplay", emoji=EMOJI["autoplay"], style=discord.ButtonStyle.secondary, row=1)
    async def autoplay_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None:
            await interaction.response.send_message(f"{EMOJI['cross']} Not connected to voice.", ephemeral=True)
            return
        if player.autoplay == wavelink.AutoPlayMode.enabled:
            player.autoplay = wavelink.AutoPlayMode.partial
            autoplay_enabled[self.guild_id] = False
            from .player import cancel_empty_vc_timer
            cancel_empty_vc_timer(self.guild_id)
        else:
            player.autoplay = wavelink.AutoPlayMode.enabled
            autoplay_enabled[self.guild_id] = True
            from .player import has_human_listeners, schedule_empty_vc_autoplay_stop
            if not has_human_listeners(player):
                schedule_empty_vc_autoplay_stop(player, reset=True)
        save_music_settings()
        await interaction.response.defer()
        await _refresh_after_action(interaction, player, f"{EMOJI['autoplay']} Autoplay toggled.")

    @panel_button(label="Shuffle", emoji=EMOJI["shuffle"], style=discord.ButtonStyle.secondary, row=1)
    async def shuffle_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None or len(player.queue) < 2:
            await interaction.response.send_message(f"{EMOJI['cross']} Need at least 2 queued songs to shuffle.", ephemeral=True)
            return
        async with player.queue_lock:
            player.queue.shuffle()
        await interaction.response.defer()
        await _refresh_after_action(interaction, player, f"{EMOJI['shuffle']} Shuffled queue.")

    @panel_button(label="Queue", emoji=EMOJI["queue"], style=discord.ButtonStyle.secondary, row=1)
    async def queue_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player(interaction)
        if player is None or (not getattr(player, "current", None) and player.queue.is_empty):
            await interaction.response.send_message(f"{EMOJI['cross']} Queue is empty.", ephemeral=True)
            return
        view = QueueView(player, page=1)
        await interaction.response.send_message(view=view, ephemeral=True)

    @panel_button(label="Lyrics", emoji=EMOJI["lyrics"], style=discord.ButtonStyle.secondary, row=1)
    async def lyrics_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        from .cmd_lyrics import send_lyrics_for_interaction
        await send_lyrics_for_interaction(interaction)

    # Row 2: Library, Stop & Studio Deck
    @panel_button(label="Like", emoji=EMOJI["heart"], style=discord.ButtonStyle.success, row=2)
    async def like_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player(interaction)
        if player is None or not player.current:
            await interaction.response.send_message(f"{EMOJI['cross']} Nothing is playing.", ephemeral=True)
            return
        status = add_favorite_track(interaction.user.id, player.current)
        title = _clip(getattr(player.current, "title", None) or "Unknown", 120)
        messages = {
            "added": f"{EMOJI['heart']} Saved **{title}** to your **Favourite** playlist.",
            "exists": f"{EMOJI['heart']} **{title}** is already in your **Favourite** playlist.",
            "full": f"{EMOJI['cross']} Your **Favourite** playlist is full ({MAX_TRACKS_PER_PLAYLIST} songs max).",
            "playlists_full": f"{EMOJI['cross']} You already have {MAX_PLAYLISTS} playlists. Delete one before creating **Favourite**.",
            "no_uri": f"{EMOJI['cross']} This track has no shareable URL, so it can't be saved.",
        }
        await interaction.response.send_message(messages[status], ephemeral=True)

    @panel_button(label="Stop", emoji=EMOJI["disabled"], style=discord.ButtonStyle.danger, row=2)
    async def stop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        player = self._get_player(interaction)
        if player is None:
            await interaction.response.send_message(f"{EMOJI['cross']} Not connected to voice.", ephemeral=True)
            return
        await interaction.response.defer()
        last_track = getattr(player, "current", None) or self._last_track
        self._now_playing_disabled = True
        async with player.queue_lock:
            saved_items = list(player.queue)
            saved_mode = player.queue.mode
            player.queue.reset()
        try:
            await player.stop()
        except Exception as e:
            self._now_playing_disabled = False
            async with player.queue_lock:
                player.queue.clear()
                for queued in saved_items:
                    player.queue.put(queued)
                player.queue.mode = saved_mode
            await _action_failed(interaction, f"{EMOJI['cross']} Couldn't stop playback: {e}")
            return
        cancel_now_playing_updates(self.guild_id)
        from .cmd_lyrics import stop_live
        stop_live(self.guild_id)
        cancel_empty_vc_timer(self.guild_id)
        player._last_idle_at = time.monotonic()
        await update_voice_status(player, render_voice_status(player, idle=True))
        if not persistent_247.get(self.guild_id):
            schedule_idle_disconnect(player)
        self._last_track = last_track
        for child in self.controls:
            child.disabled = True
        try:
            if last_track is not None:
                from .card import build_now_playing_embeds, generate_now_playing_card
                from io import BytesIO
                buf = await generate_now_playing_card(
                    last_track, getattr(last_track, "length", 0) or 0, track_requester(last_track), player,
                    ended=True, ended_label="STOPPED",
                )
                embeds = build_now_playing_embeds(player, last_track, ended=True, ended_label="Stopped")
                await interaction.edit_original_response(
                    embeds=embeds, view=self, attachments=[discord.File(BytesIO(buf.getvalue()), filename="now_playing.png")],
                )
            else:
                await interaction.edit_original_response(view=self)
        except Exception:
            if getattr(self, "message", None):
                try:
                    await self.message.edit(view=self)
                except Exception:
                    pass
        self.stop()

    @panel_button(label="Studio Deck", emoji=EMOJI["settings"], style=discord.ButtonStyle.primary, row=2)
    async def open_controls_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player(interaction)
        panel = FullMusicControlsView(self.guild_id, player=player)
        await interaction.response.send_message(view=panel, ephemeral=True)
        try:
            panel.message = await interaction.original_response()
        except Exception:
            pass

    @panel_button(label="Show Controls", emoji=EMOJI["settings"], style=discord.ButtonStyle.primary, row=2)
    async def toggle_controls_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._dj_ok(interaction):
            return
        controls_visible[self.guild_id] = not controls_visible.get(self.guild_id)
        save_music_settings()
        player = self._get_player(interaction)
        await interaction.response.defer()
        if player is None or not player.current:
            self._apply_controls_visibility()
            await interaction.edit_original_response(view=self)
            return
        state_lbl = "shown" if controls_visible[self.guild_id] else "hidden"
        await _refresh_after_action(interaction, player, f"{EMOJI['settings']} Controls {state_lbl}.")


QUEUE_PAGE_SIZE = 10


def _track_duration(track):
    if bool(getattr(track, "is_stream", False)):
        return "Live"
    length = int(getattr(track, "length", 0) or 0)
    return format_duration(length) if length > 0 else "Unknown"


def build_queue_embed(player, page=1, page_size=QUEUE_PAGE_SIZE):
    """Studio-styled Queue Dashboard card with live progress, ETA per track, and mode chips."""
    upcoming = list(player.queue)
    total_pages = max(1, (len(upcoming) + page_size - 1) // page_size)
    page = max(1, min(int(page or 1), total_pages))

    current = getattr(player, "current", None)
    accent = discord.Color.from_rgb(*get_track_accent_rgb(current)) if current else ACCENT_INFO
    embed = discord.Embed(title=f"{EMOJI['musicplayer']} Music Queue", color=accent)
    embed.set_author(name=f"PAGE {page} OF {total_pages}  •  {len(upcoming)} UPCOMING")

    if current is not None:
        is_stream = bool(getattr(current, "is_stream", False))
        dur = int(getattr(current, "length", 0) or 0)
        pos = int(getattr(player, "position", 0) or 0)
        embed.add_field(
            name="Now Playing",
            value=_clip(
                f"{track_link(current, 70)}  —  `{_track_duration(current)}`  ·  *{track_requester(current)}*\n"
                f"`{progress_bar(pos, dur, size=14, is_stream=is_stream)}`  "
                f"`{format_duration(pos) if pos else '0:00'} / {_track_duration(current)}`",
                1024,
            ),
            inline=False,
        )

    start = (page - 1) * page_size
    page_items = upcoming[start : start + page_size]

    # Compute running ETA until each queued track starts
    remaining_current = 0
    if current is not None and not getattr(current, "is_stream", False):
        remaining_current = max(0, int(getattr(current, "length", 0) or 0) - int(getattr(player, "position", 0) or 0))
    prefix_ms = remaining_current + sum(
        int(getattr(t, "length", 0) or 0)
        for t in upcoming[:start]
        if not getattr(t, "is_stream", False)
    )

    if page_items:
        lines = []
        eta_ms = prefix_ms
        for i, t in enumerate(page_items, start=start + 1):
            t_req = str(track_requester(t) or "Autoplay")
            eta_label = f"in {format_duration(eta_ms)}" if eta_ms > 0 else "next"
            lines.append(f"`{i:02d}`  {track_link(t, 58)}  —  `{_track_duration(t)}`  ·  *{t_req}*  ·  `{eta_label}`")
            if not getattr(t, "is_stream", False):
                eta_ms += int(getattr(t, "length", 0) or 0)
        embed.add_field(name="Up Next", value=_clip("\n".join(lines), 1024), inline=False)
    else:
        embed.add_field(name="Up Next", value="-# Queue is empty — add songs with `,play`.", inline=False)

    total_ms = queue_duration_ms(player)
    gid = getattr(getattr(player, "guild", None), "id", None)
    bits = [
        f"Loop: `{_loop_mode_label(player)}`",
        f"Autoplay: `{'On' if getattr(player, 'autoplay', None) == wavelink.AutoPlayMode.enabled else 'Off'}`",
    ]
    if gid is not None and fairplay_enabled.get(gid):
        bits.append("Fairplay: `On`")
    if total_ms:
        bits.append(f"Total: `{format_duration(total_ms)}`")
    embed.set_footer(text="  •  ".join(bits))
    return embed, page, total_pages


class QueueView(LuffyPanel):
    """Paginated Queue Dashboard with Home / Prev / Next / Last / Close + Shuffle / Clear / Refresh."""
    def __init__(self, player, page=1, page_size=QUEUE_PAGE_SIZE):
        self.player = player
        self.guild_id = getattr(getattr(player, "guild", None), "id", None)
        self.page_size = page_size
        embed, self.page, self.total_pages = build_queue_embed(player, page, page_size)
        super().__init__(timeout=180, embed=embed)
        self._sync_nav(player)

    def _live_player(self, interaction=None):
        guild = getattr(interaction, "guild", None) if interaction is not None else getattr(self.player, "guild", None)
        if guild is not None:
            vc = getattr(guild, "voice_client", None)
            if vc is not None:
                return vc
            return None
        return self.player

    def _sync_nav(self, player=None):
        target = player if player is not None else self.player
        qlen = len(getattr(target, "queue", ()) or ()) if target is not None else 0
        for name, cond in (
            ("home_btn", self.page <= 1),
            ("prev_page_btn", self.page <= 1),
            ("next_page_btn", self.page >= self.total_pages),
            ("last_page_btn", self.page >= self.total_pages),
            ("shuffle_q_btn", target is None or qlen < 2),
            ("clear_q_btn", target is None or qlen == 0),
        ):
            btn = self.control_by_name(name)
            if btn is not None:
                btn.disabled = cond

    async def on_timeout(self):
        for child in self.controls:
            child.disabled = True
        if getattr(self, "message", None):
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

    async def _goto(self, interaction, page):
        player = self._live_player(interaction)
        if player is None:
            embed = discord.Embed(
                title=f"{EMOJI['musicplayer']} Music Queue",
                description="Not connected to voice right now.",
                color=ACCENT_MUTED,
            )
            self.page = 1
            self.total_pages = 1
            self.set_embed(embed)
            self._sync_nav(None)
            await interaction.response.edit_message(embed=embed, view=self)
            return
        self.player = player
        embed, self.page, self.total_pages = build_queue_embed(player, page, self.page_size)
        self.set_embed(embed)
        self._sync_nav(player)
        await interaction.response.edit_message(embed=embed, view=self)

    @panel_button(emoji=EMOJI["home"], style=discord.ButtonStyle.secondary, row=0)
    async def home_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._goto(interaction, 1)

    @panel_button(emoji=EMOJI["arrow_left"], style=discord.ButtonStyle.secondary, row=0)
    async def prev_page_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._goto(interaction, max(1, self.page - 1))

    @panel_button(emoji=EMOJI["arrow_right"], style=discord.ButtonStyle.secondary, row=0)
    async def next_page_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._goto(interaction, min(self.total_pages, self.page + 1))

    @panel_button(emoji=EMOJI["arrowright"], style=discord.ButtonStyle.secondary, row=0)
    async def last_page_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._goto(interaction, self.total_pages)

    @panel_button(emoji=EMOJI["cross"], style=discord.ButtonStyle.danger, row=0)
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        msg = getattr(interaction, "message", None) or getattr(self, "message", None)
        is_ephemeral = bool(getattr(getattr(msg, "flags", None), "ephemeral", False))
        try:
            await interaction.response.defer()
        except Exception:
            pass
        try:
            if is_ephemeral:
                await interaction.delete_original_response()
            elif msg is not None:
                await msg.delete()
        except Exception:
            pass
        self.stop()

    @panel_button(label="Shuffle", emoji=EMOJI["shuffle"], style=discord.ButtonStyle.secondary, row=1)
    async def shuffle_q_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not has_dj_permission(interaction.user):
            await interaction.response.send_message(f"{EMOJI['cross']} You need the DJ role (or Manage Server) to shuffle.", ephemeral=True)
            return
        player = self._live_player(interaction)
        if player is None or len(player.queue) < 2:
            await interaction.response.send_message(f"{EMOJI['cross']} Need at least 2 tracks to shuffle.", ephemeral=True)
            return
        async with player.queue_lock:
            player.queue.shuffle()
        await self._goto(interaction, 1)
        await refresh_now_playing(player)

    @panel_button(label="Clear Up", emoji=EMOJI["trash"], style=discord.ButtonStyle.secondary, row=1)
    async def clear_q_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not has_dj_permission(interaction.user):
            await interaction.response.send_message(f"{EMOJI['cross']} You need the DJ role (or Manage Server) to clear the queue.", ephemeral=True)
            return
        player = self._live_player(interaction)
        if player is None:
            await interaction.response.send_message(f"{EMOJI['cross']} Not connected to voice.", ephemeral=True)
            return
        async with player.queue_lock:
            player.queue.clear()
        await self._goto(interaction, 1)
        await refresh_now_playing(player)

    @panel_button(label="Refresh", emoji=EMOJI["refresh_anim"], style=discord.ButtonStyle.secondary, row=1)
    async def refresh_q_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._goto(interaction, self.page)
