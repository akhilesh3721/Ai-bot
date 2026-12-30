import asyncio

import discord
import wavelink
from discord.ext import commands

from ..config import EMOJI
from ..core import bot
from ..embeds import ACCENT_GOLD, ACCENT_MUSIC, safe_md_link
from .cmd_play import _defer_if_slash, ensure_voice
from .player import apply_fairplay_order, format_duration, safe_start_playback, search_track
from .settings import fairplay_enabled, save_music_settings
from ..store import load_json, save_json
from ..v2 import LuffyPanel, panel_button


# --- Personal playlists ---

PLAYLISTS_FILE = "playlists.json"
MAX_PLAYLISTS = 5
MAX_TRACKS_PER_PLAYLIST = 500
MAX_PLAYLIST_NAME_LENGTH = 80
PLAYLIST_PAGE_SIZE = 12


def load_playlists():
    data = load_json(PLAYLISTS_FILE)
    if not isinstance(data, dict):
        return {}
    clean = {}
    for user_id, user_playlists in data.items():
        if not isinstance(user_playlists, dict):
            continue
        cleaned_user = {}
        for name, tracks in user_playlists.items():
            if not isinstance(name, str) or not isinstance(tracks, list):
                continue
            cleaned_tracks = []
            for track in tracks:
                if not isinstance(track, dict):
                    continue
                if not track.get("uri"):
                    continue
                try:
                    length = max(0, int(track.get("length") or 0))
                except (TypeError, ValueError):
                    length = 0
                cleaned_tracks.append({
                    "title": str(track.get("title") or "Unknown")[:200],
                    "uri": str(track.get("uri"))[:2000],
                    "length": length,
                })
            cleaned_user[name] = cleaned_tracks
        clean[str(user_id)] = cleaned_user
    return clean


def save_playlists():
    save_json(PLAYLISTS_FILE, playlists)


playlists = load_playlists()  # user_id (str) -> {playlist_name: [{"title":, "uri":, "length":}]}


def get_user_playlists(user_id):
    """Read-only view of a user's playlists (never creates an empty entry in the store)."""
    value = playlists.get(str(user_id))
    return value if isinstance(value, dict) else {}


def _mutable_user_playlists(user_id):
    key = str(user_id)
    value = playlists.get(key)
    if not isinstance(value, dict):
        value = {}
        playlists[key] = value
    return value


def _clean_name(name):
    if not isinstance(name, str):
        return None
    name = name.strip()
    if not name or len(name) > MAX_PLAYLIST_NAME_LENGTH:
        return None
    return name


def _name_error(name):
    if not isinstance(name, str) or not name.strip():
        return f"{EMOJI['cross']} Playlist names can't be empty."
    if len(name.strip()) > MAX_PLAYLIST_NAME_LENGTH:
        return f"{EMOJI['cross']} Playlist names can be at most {MAX_PLAYLIST_NAME_LENGTH} characters."
    return None


def _playlist_total_ms(tracks):
    return sum(max(0, int(t.get("length") or 0)) for t in tracks if isinstance(t, dict))


def _build_playlist_overview_embed(user, user_playlists):
    total_songs = sum(len(t) for t in user_playlists.values())
    total_ms = sum(_playlist_total_ms(t) for t in user_playlists.values())
    lines = []
    for pname, tracks in user_playlists.items():
        dur = format_duration(_playlist_total_ms(tracks)) if tracks else "0:00"
        icon = EMOJI["heart"] if pname == "Favourite" else EMOJI["openfolder"]
        lines.append(f"{icon} **{pname}** — `{len(tracks)}` track(s)  ·  `{dur}`")
    embed = discord.Embed(
        title=f"{user.display_name}'s Library",
        description="\n".join(lines)[:3500],
        color=ACCENT_GOLD,
    )
    embed.set_author(name=f"PERSONAL PLAYLISTS  •  {len(user_playlists)}/{MAX_PLAYLISTS}")
    embed.set_footer(text=f"{total_songs} total song(s) • {format_duration(total_ms) if total_ms else '0:00'} • Pick one below")
    avatar = getattr(user, "display_avatar", None)
    if avatar:
        embed.set_thumbnail(url=avatar.url)
    return embed


def _build_playlist_detail_embed(name, tracks, page=1, page_size=PLAYLIST_PAGE_SIZE):
    total_pages = max(1, (len(tracks) + page_size - 1) // page_size)
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    chunk = tracks[start : start + page_size]
    icon = EMOJI["heart"] if name == "Favourite" else EMOJI["openfolder"]
    embed = discord.Embed(title=f"{icon} {name}"[:200], color=ACCENT_GOLD)
    embed.set_author(name=f"PLAYLIST  •  PAGE {page}/{total_pages}  •  {len(tracks)} TRACK(S)")
    if chunk:
        lines = []
        for i, t in enumerate(chunk, start=start + 1):
            label = safe_md_link(t.get("title") or "Unknown", t.get("uri"), limit=64)
            dur = format_duration(t.get("length") or 0) if t.get("length") else "—"
            lines.append(f"`{i:02d}`  {label}  —  `{dur}`")
        embed.description = "\n".join(lines)[:3500]
    else:
        embed.description = "This playlist is empty. Add songs with `,playlist add <name> <song>`."
    total_ms = _playlist_total_ms(tracks)
    embed.set_footer(text=f"Total duration: {format_duration(total_ms) if total_ms else '0:00'} • ,playlist play {name[:30]}")
    return embed, page, total_pages


class PlaylistPager(LuffyPanel):
    """Paginated track viewer for a personal playlist with one-click Play button."""

    def __init__(self, owner_id, name, tracks, page=1):
        self.owner_id = owner_id
        self.name = name
        self.tracks = list(tracks)
        embed, self.page, self.total_pages = _build_playlist_detail_embed(name, self.tracks, page)
        super().__init__(timeout=180, embed=embed)
        self._sync()

    def _sync(self):
        prev_btn = self.control_by_name("prev_btn")
        next_btn = self.control_by_name("next_btn")
        play_btn = self.control_by_name("play_btn")
        if prev_btn is not None:
            prev_btn.disabled = self.page <= 1
        if next_btn is not None:
            next_btn.disabled = self.page >= self.total_pages
        if play_btn is not None:
            play_btn.disabled = len(self.tracks) == 0

    async def _goto(self, interaction, page):
        embed, self.page, self.total_pages = _build_playlist_detail_embed(self.name, self.tracks, page)
        self.set_embed(embed)
        self._sync()
        await interaction.response.edit_message(embed=embed, view=self)

    @panel_button(label="Prev", emoji=EMOJI["arrow_left"], style=discord.ButtonStyle.secondary, row=0)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._goto(interaction, max(1, self.page - 1))

    @panel_button(label="Next", emoji=EMOJI["arrow_right"], style=discord.ButtonStyle.secondary, row=0)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._goto(interaction, min(self.total_pages, self.page + 1))

    @panel_button(label="Play All", emoji=EMOJI["playbuttton"], style=discord.ButtonStyle.success, row=0)
    async def play_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the playlist owner can trigger this button.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await _queue_playlist_tracks(interaction, self.name, self.tracks, reply_ephemeral=True)

    async def on_timeout(self):
        for child in self.controls:
            child.disabled = True
        if getattr(self, "message", None):
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


class PlaylistBrowserView(LuffyPanel):
    """Overview card with dropdown to inspect any personal playlist."""

    def __init__(self, user, user_playlists):
        embed = _build_playlist_overview_embed(user, user_playlists)
        super().__init__(timeout=180, embed=embed)
        self.user_id = user.id
        self.user_playlists = user_playlists

        options = [
            discord.SelectOption(
                label=pname[:100],
                value=pname[:100],
                description=f"{len(tracks)} song(s) • {format_duration(_playlist_total_ms(tracks)) if tracks else '0:00'}"[:100],
                emoji=EMOJI["heart"] if pname == "Favourite" else EMOJI["openfolder"],
            )
            for pname, tracks in list(user_playlists.items())[:25]
        ]

        class _Select(discord.ui.Select):
            def __init__(self, parent):
                super().__init__(placeholder="Browse a playlist...", options=options, row=0)
                self.parent = parent

            async def callback(self, interaction: discord.Interaction):
                if interaction.user.id != self.parent.user_id:
                    await interaction.response.send_message("Run `,playlist` to view your own library.", ephemeral=True)
                    return
                chosen = self.values[0]
                tracks = list(get_user_playlists(self.parent.user_id).get(chosen) or [])
                pager = PlaylistPager(self.parent.user_id, chosen, tracks, page=1)
                await interaction.response.send_message(view=pager, ephemeral=True)
                try:
                    pager.message = await interaction.original_response()
                except Exception:
                    pass

        self.add_item(_Select(self))

    async def on_timeout(self):
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if getattr(self, "message", None):
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


async def _queue_playlist_tracks(ctx_or_inter, name, tracks, *, reply_ephemeral=False):
    is_inter = isinstance(ctx_or_inter, discord.Interaction)
    user = ctx_or_inter.user if is_inter else ctx_or_inter.author
    guild = ctx_or_inter.guild

    async def send_msg(content=None, *, embed=None):
        if is_inter:
            return await ctx_or_inter.followup.send(content=content, embed=embed, ephemeral=reply_ephemeral)
        return await ctx_or_inter.send(content=content, embed=embed)

    player = await ensure_voice(ctx_or_inter, notify=lambda text: send_msg(text))
    if player is None:
        return

    preferred_node = getattr(player, "node", None)
    deadline = asyncio.get_running_loop().time() + 45.0
    semaphore = asyncio.Semaphore(5)

    async def _load(track_entry):
        uri = track_entry.get("uri") if isinstance(track_entry, dict) else None
        if not isinstance(uri, str) or not uri.strip():
            return None
        async with semaphore:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return None
            try:
                track = await asyncio.wait_for(
                    search_track(uri.strip(), preferred_node=preferred_node),
                    timeout=min(12.0, remaining),
                )
            except Exception:
                return None
        if track is None or isinstance(track, wavelink.Playlist):
            return None
        track.extras = {"requester": user.display_name}
        return track

    results = await asyncio.gather(
        *(_load(t) for t in tracks[:MAX_TRACKS_PER_PLAYLIST]),
        return_exceptions=True,
    )
    loaded = [track for track in results if track is not None and not isinstance(track, BaseException)]

    if not loaded:
        await send_msg(f"{EMOJI['cross']} Couldn't load any songs from that playlist (links may have expired).")
        return

    added = 0
    was_playing = False
    first = None
    saved_items, saved_mode = [], None
    try:
        async with player.queue_lock:
            was_playing = bool(player.playing or player.paused)
            saved_items = list(player.queue)
            saved_mode = player.queue.mode
            added = await player.queue.put_wait(loaded)
            if fairplay_enabled[guild.id]:
                apply_fairplay_order(player)
            if not was_playing:
                first = player.queue.get()
        if first is not None:
            player, _ = await safe_start_playback(
                player,
                first,
                guild=guild,
                channel=getattr(player, "channel", None) or getattr(getattr(user, "voice", None), "channel", None),
                home=getattr(player, "home", None),
            )
            first = None
        save_music_settings()
    except Exception as e:
        if added:
            live_player = getattr(guild, "voice_client", None) or player
            try:
                async with live_player.queue_lock:
                    live_player.queue.clear()
                    for queued in saved_items:
                        live_player.queue.put(queued)
                    live_player.queue.mode = saved_mode
            except Exception:
                pass
        print(f"[Music] playlist_play() failed: {e!r}")
        await send_msg(f"{EMOJI['cross']} Something went wrong queueing that playlist: {e}")
        return

    embed = discord.Embed(
        title=f"{EMOJI['openfolder']} {name[:MAX_PLAYLIST_NAME_LENGTH]}",
        description=f"Queued **{added}** song(s) into the playback deck!",
        color=ACCENT_MUSIC,
    )
    embed.set_author(name="PLAYLIST QUEUED")
    await send_msg(embed=embed)
    if was_playing and player.current:
        from .card import refresh_now_playing
        await refresh_now_playing(player)


@bot.group(name="playlist", invoke_without_command=True)
async def playlist_group(ctx, *, name: str = None):
    user_playlists = get_user_playlists(ctx.author.id)
    if name is None:
        if not user_playlists:
            await ctx.send(f"{EMOJI['cross']} You don't have any playlists yet. Use `,playlist create <name>`.")
            return
        view = PlaylistBrowserView(ctx.author, user_playlists)
        view.message = await ctx.send(view=view)
        return
    name = name.strip()
    tracks = user_playlists.get(name)
    if tracks is None:
        await ctx.send(f"{EMOJI['cross']} You don't have a playlist named **{name[:MAX_PLAYLIST_NAME_LENGTH]}**.")
        return
    pager = PlaylistPager(ctx.author.id, name, tracks, page=1)
    pager.message = await ctx.send(view=pager)


@playlist_group.command(name="create")
async def playlist_create(ctx, *, name: str):
    err = _name_error(name)
    if err:
        await ctx.send(err)
        return
    name = name.strip()
    user_playlists = _mutable_user_playlists(ctx.author.id)
    if name in user_playlists:
        await ctx.send(f"{EMOJI['cross']} You already have a playlist named **{name}**.")
        return
    if len(user_playlists) >= MAX_PLAYLISTS:
        await ctx.send(f"{EMOJI['cross']} You can only have {MAX_PLAYLISTS} playlists. Delete one first.")
        return
    user_playlists[name] = []
    save_playlists()
    await ctx.send(f"{EMOJI['check']} Created playlist **{name}**.")


@playlist_group.command(name="delete")
async def playlist_delete(ctx, *, name: str):
    name = (name or "").strip()
    user_playlists = get_user_playlists(ctx.author.id)
    if name not in user_playlists:
        await ctx.send(f"{EMOJI['cross']} You don't have a playlist named **{name[:MAX_PLAYLIST_NAME_LENGTH]}**.")
        return
    user_playlists = _mutable_user_playlists(ctx.author.id)
    user_playlists.pop(name, None)
    save_playlists()
    await ctx.send(f"{EMOJI['trash']} Deleted playlist **{name}**.")


@playlist_group.command(name="rename")
async def playlist_rename(ctx, old_name: str, *, new_name: str):
    old_name = (old_name or "").strip()
    err = _name_error(new_name)
    if err:
        await ctx.send(err)
        return
    new_name = new_name.strip()
    user_playlists = get_user_playlists(ctx.author.id)
    if old_name not in user_playlists:
        await ctx.send(f"{EMOJI['cross']} You don't have a playlist named **{old_name[:MAX_PLAYLIST_NAME_LENGTH]}**.")
        return
    if new_name in user_playlists:
        await ctx.send(f"{EMOJI['cross']} You already have a playlist named **{new_name}**.")
        return
    user_playlists = _mutable_user_playlists(ctx.author.id)
    user_playlists[new_name] = user_playlists.pop(old_name)
    save_playlists()
    await ctx.send(f"{EMOJI['check']} Renamed **{old_name}** to **{new_name}**.")


@playlist_group.command(name="add")
async def playlist_add(ctx, name: str, *, query: str):
    await _defer_if_slash(ctx)
    name = (name or "").strip()
    if not query.strip():
        await ctx.send(f"{EMOJI['cross']} Give me a song name or URL to add.")
        return
    user_playlists = get_user_playlists(ctx.author.id)
    if name not in user_playlists:
        await ctx.send(
            f"{EMOJI['cross']} You don't have a playlist named **{name[:MAX_PLAYLIST_NAME_LENGTH]}**. "
            f"Create it with `,playlist create {name[:MAX_PLAYLIST_NAME_LENGTH]}`."
        )
        return
    if len(user_playlists[name]) >= MAX_TRACKS_PER_PLAYLIST:
        await ctx.send(f"{EMOJI['cross']} That playlist is full ({MAX_TRACKS_PER_PLAYLIST} songs max).")
        return
    preferred_node = getattr(getattr(ctx, "voice_client", None), "node", None)
    async with ctx.typing():
        result = await search_track(query, preferred_node=preferred_node)
    if result is None or isinstance(result, wavelink.Playlist):
        await ctx.send(f"{EMOJI['cross']} Couldn't find that: {query[:200]}")
        return
    uri = getattr(result, "uri", None)
    title = str(getattr(result, "title", "") or "").strip()
    if not isinstance(uri, str) or not uri.strip() or not title:
        await ctx.send(f"{EMOJI['cross']} Couldn't save that result (missing title or URL): {query[:200]}")
        return
    try:
        length = max(0, int(getattr(result, "length", 0) or 0))
    except (TypeError, ValueError):
        length = 0
    user_playlists = _mutable_user_playlists(ctx.author.id)
    tracks = user_playlists.get(name)
    if tracks is None:
        await ctx.send(f"{EMOJI['cross']} You don't have a playlist named **{name}** anymore.")
        return
    if len(tracks) >= MAX_TRACKS_PER_PLAYLIST:
        await ctx.send(f"{EMOJI['cross']} That playlist is full ({MAX_TRACKS_PER_PLAYLIST} songs max).")
        return
    tracks.append({"title": title[:200], "uri": uri.strip()[:2000], "length": length})
    save_playlists()
    await ctx.send(f"{EMOJI['plus']} Added **{title[:200]}** to **{name}**.")


@playlist_group.command(name="remove")
async def playlist_remove(ctx, name: str, position: int):
    name = (name or "").strip()
    user_playlists = get_user_playlists(ctx.author.id)
    tracks = user_playlists.get(name)
    if tracks is None:
        await ctx.send(f"{EMOJI['cross']} You don't have a playlist named **{name}**.")
        return
    if not (1 <= position <= len(tracks)):
        await ctx.send(f"{EMOJI['cross']} Position must be between 1 and {len(tracks)}.")
        return
    user_playlists = _mutable_user_playlists(ctx.author.id)
    removed = user_playlists[name].pop(position - 1)
    save_playlists()
    await ctx.send(f"{EMOJI['trash']} Removed **{removed['title']}** from **{name}**.")


@playlist_group.command(name="play")
@commands.guild_only()
async def playlist_play(ctx, *, name: str):
    await _defer_if_slash(ctx)
    name = (name or "").strip()
    user_playlists = get_user_playlists(ctx.author.id)
    tracks = list(user_playlists.get(name) or [])
    if not tracks:
        await ctx.send(f"{EMOJI['cross']} You don't have a playlist named **{name[:MAX_PLAYLIST_NAME_LENGTH]}**, or it's empty.")
        return
    async with ctx.typing():
        await _queue_playlist_tracks(ctx, name, tracks)
