import asyncio

import discord
import wavelink
from discord.ext import commands

from ..core import bot
from .cmd_play import ensure_voice
from .player import apply_fairplay_order, search_track
from .settings import fairplay_enabled, save_music_settings
from ..store import load_json, save_json


# --- Personal playlists ---

PLAYLISTS_FILE = "playlists.json"
MAX_PLAYLISTS = 5
MAX_TRACKS_PER_PLAYLIST = 500
MAX_PLAYLIST_NAME_LENGTH = 80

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
        return "❌ Playlist names can't be empty."
    if len(name.strip()) > MAX_PLAYLIST_NAME_LENGTH:
        return f"❌ Playlist names can be at most {MAX_PLAYLIST_NAME_LENGTH} characters."
    return None

@bot.group(name="playlist", invoke_without_command=True)
async def playlist_group(ctx, *, name: str = None):
    user_playlists = get_user_playlists(ctx.author.id)
    if name is None:
        if not user_playlists:
            await ctx.send("❌ You don't have any playlists yet. Use `,playlist create <name>`.")
            return
        embed = discord.Embed(title=f"📁 {ctx.author.display_name}'s Playlists", color=discord.Color.blurple())
        for pname, tracks in user_playlists.items():
            embed.add_field(name=pname[:256], value=f"{len(tracks)} song(s)", inline=True)
        await ctx.send(embed=embed)
        return
    name = name.strip()
    tracks = user_playlists.get(name)
    if tracks is None:
        await ctx.send(f"❌ You don't have a playlist named **{name[:MAX_PLAYLIST_NAME_LENGTH]}**.")
        return
    embed = discord.Embed(title=f"📁 {name}"[:200], color=discord.Color.blurple())
    lines = [f"{i + 1}. {str(t.get('title') or 'Unknown')[:120]}" for i, t in enumerate(tracks[:20])]
    embed.description = ("\n".join(lines) or "Empty.")[:4000]
    if len(tracks) > 20:
        embed.set_footer(text=f"+{len(tracks) - 20} more")
    await ctx.send(embed=embed)

@playlist_group.command(name="create")
async def playlist_create(ctx, *, name: str):
    err = _name_error(name)
    if err:
        await ctx.send(err)
        return
    name = name.strip()
    user_playlists = _mutable_user_playlists(ctx.author.id)
    if name in user_playlists:
        await ctx.send(f"❌ You already have a playlist named **{name}**.")
        return
    if len(user_playlists) >= MAX_PLAYLISTS:
        await ctx.send(f"❌ You can only have {MAX_PLAYLISTS} playlists. Delete one first.")
        return
    user_playlists[name] = []
    save_playlists()
    await ctx.send(f"✅ Created playlist **{name}**.")

@playlist_group.command(name="delete")
async def playlist_delete(ctx, *, name: str):
    name = (name or "").strip()
    user_playlists = get_user_playlists(ctx.author.id)
    if name not in user_playlists:
        await ctx.send(f"❌ You don't have a playlist named **{name[:MAX_PLAYLIST_NAME_LENGTH]}**.")
        return
    user_playlists = _mutable_user_playlists(ctx.author.id)
    user_playlists.pop(name, None)
    save_playlists()
    await ctx.send(f"🗑️ Deleted playlist **{name}**.")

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
        await ctx.send(f"❌ You don't have a playlist named **{old_name[:MAX_PLAYLIST_NAME_LENGTH]}**.")
        return
    if new_name in user_playlists:
        await ctx.send(f"❌ You already have a playlist named **{new_name}**.")
        return
    user_playlists = _mutable_user_playlists(ctx.author.id)
    user_playlists[new_name] = user_playlists.pop(old_name)
    save_playlists()
    await ctx.send(f"✅ Renamed **{old_name}** to **{new_name}**.")

@playlist_group.command(name="add")
async def playlist_add(ctx, name: str, *, query: str):
    name = (name or "").strip()
    if not query.strip():
        await ctx.send("❌ Give me a song name or URL to add.")
        return
    user_playlists = get_user_playlists(ctx.author.id)
    if name not in user_playlists:
        await ctx.send(
            f"❌ You don't have a playlist named **{name[:MAX_PLAYLIST_NAME_LENGTH]}**. "
            f"Create it with `,playlist create {name[:MAX_PLAYLIST_NAME_LENGTH]}`."
        )
        return
    if len(user_playlists[name]) >= MAX_TRACKS_PER_PLAYLIST:
        await ctx.send(f"❌ That playlist is full ({MAX_TRACKS_PER_PLAYLIST} songs max).")
        return
    async with ctx.typing():
        result = await search_track(query)
    if result is None or isinstance(result, wavelink.Playlist):
        await ctx.send(f"❌ Couldn't find that: {query[:200]}")
        return
    uri = getattr(result, "uri", None)
    title = str(getattr(result, "title", "") or "").strip()
    if not isinstance(uri, str) or not uri.strip() or not title:
        await ctx.send(f"❌ Couldn't save that result (missing title or URL): {query[:200]}")
        return
    try:
        length = max(0, int(getattr(result, "length", 0) or 0))
    except (TypeError, ValueError):
        length = 0
    user_playlists = _mutable_user_playlists(ctx.author.id)
    tracks = user_playlists.get(name)
    if tracks is None:
        await ctx.send(f"❌ You don't have a playlist named **{name}** anymore.")
        return
    if len(tracks) >= MAX_TRACKS_PER_PLAYLIST:
        await ctx.send(f"❌ That playlist is full ({MAX_TRACKS_PER_PLAYLIST} songs max).")
        return
    tracks.append({"title": title[:200], "uri": uri.strip()[:2000], "length": length})
    save_playlists()
    await ctx.send(f"➕ Added **{title[:200]}** to **{name}**.")

@playlist_group.command(name="remove")
async def playlist_remove(ctx, name: str, position: int):
    name = (name or "").strip()
    user_playlists = get_user_playlists(ctx.author.id)
    tracks = user_playlists.get(name)
    if tracks is None:
        await ctx.send(f"❌ You don't have a playlist named **{name}**.")
        return
    if not (1 <= position <= len(tracks)):
        await ctx.send(f"❌ Position must be between 1 and {len(tracks)}.")
        return
    user_playlists = _mutable_user_playlists(ctx.author.id)
    removed = user_playlists[name].pop(position - 1)
    save_playlists()
    await ctx.send(f"🗑️ Removed **{removed['title']}** from **{name}**.")

@playlist_group.command(name="play")
@commands.guild_only()
async def playlist_play(ctx, *, name: str):
    name = (name or "").strip()
    user_playlists = get_user_playlists(ctx.author.id)
    tracks = list(user_playlists.get(name) or [])
    if not tracks:
        await ctx.send(f"❌ You don't have a playlist named **{name[:MAX_PLAYLIST_NAME_LENGTH]}**, or it's empty.")
        return
    player = await ensure_voice(ctx)
    if player is None:
        return

    semaphore = asyncio.Semaphore(5)

    async def _load(track_entry):
        uri = track_entry.get("uri") if isinstance(track_entry, dict) else None
        if not isinstance(uri, str) or not uri.strip():
            return None
        async with semaphore:
            try:
                result = await asyncio.wait_for(wavelink.Playable.search(uri.strip()), timeout=15)
            except Exception:
                return None
        if not result or isinstance(result, wavelink.Playlist):
            return None
        try:
            track = result[0] if isinstance(result, (list, tuple)) else result
        except Exception:
            return None
        if track is None or isinstance(track, wavelink.Playlist):
            return None
        track.extras = {"requester": ctx.author.display_name}
        return track

    async with ctx.typing():
        results = await asyncio.gather(
            *(_load(t) for t in tracks[:MAX_TRACKS_PER_PLAYLIST]),
            return_exceptions=True,
        )
    loaded = [track for track in results if track is not None and not isinstance(track, BaseException)]

    if not loaded:
        await ctx.send("❌ Couldn't load any songs from that playlist (links may have expired).")
        return

    added = 0
    try:
        async with player.queue_lock:
            saved_items = list(player.queue)
            saved_mode = player.queue.mode
            added = await player.queue.put_wait(loaded)
            if fairplay_enabled[ctx.guild.id]:
                apply_fairplay_order(player)
            if not player.playing:
                first = player.queue.get()
                await player.play(first)
            save_music_settings()
    except Exception as e:
        if added:
            try:
                async with player.queue_lock:
                    player.queue.clear()
                    for queued in saved_items:
                        player.queue.put(queued)
                    player.queue.mode = saved_mode
            except Exception:
                pass
        print(f"[Music] playlist_play() failed: {e!r}")
        await ctx.send(f"❌ Something went wrong queueing that playlist: {e}")
        return

    await ctx.send(f"➕ Queued **{added}** song(s) from **{name[:MAX_PLAYLIST_NAME_LENGTH]}**.")
