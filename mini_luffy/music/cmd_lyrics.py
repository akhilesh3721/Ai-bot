"""Lyrics for the current song: a live-syncing card plus a paged "Full Lyrics" view.

Source: LRCLIB (https://lrclib.net - free, no key, has time-synced lyrics), with lyrics.ovh as a
plain-text fallback. Cards are Components V2 (LuffyPanel) like the rest of the bot.
"""

import asyncio
import re
from urllib.parse import quote

import aiohttp
import discord
from discord.ext import commands

from ..core import bot
from ..embeds import style_embed
from ..v2 import LuffyPanel, panel_button
from .player import LuffyPlayer, format_duration
from .romanize import SCRIPT_LABEL, detect_script, has_indic, romanize_lines

LRCLIB = "https://lrclib.net/api"
LYRICS_OVH = "https://api.lyrics.ovh/v1"
HEADERS = {"User-Agent": "MiniLuffy Discord bot (lyrics)"}
LRC_LINE = re.compile(r"^\[(\d+):(\d+(?:\.\d+)?)\]\s?(.*)$")
LIVE_INTERVAL = 4  # seconds between card edits; well inside Discord's edit rate limit
PAGE_CHARS = 1800  # Full Lyrics page size (a V2 message may hold ~4000 chars of text in total)

# Things uploaders add to titles that break lyric lookups: "(Official Video)", "[HD]", "ft. X", etc.
_NOISE = re.compile(
    r"\s*[\(\[][^\)\]]*(official|lyric|video|audio|visuali[sz]er|\bhd\b|\bhq\b|4k|remaster|\bmv\b|m/v|live|"
    r"ft\.?|feat\.?)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
_FEAT_TAIL = re.compile(r"\s+(ft\.?|feat\.?|featuring)\s+.*$", re.IGNORECASE)


def clean_title(title: str) -> str:
    return _NOISE.sub("", title or "").strip(" -|")


def clean_artist(author: str | None) -> str:
    return re.sub(r"\s*-\s*Topic$|VEVO$", "", author or "", flags=re.IGNORECASE).strip()


def lookup_candidates(track) -> list[tuple[str, str]]:
    """(artist, title) guesses, best first. YouTube titles are usually 'Artist - Song', but the
    uploader channel is a decent artist guess for 'Song' titles, so try several."""
    title = clean_title(track.title)
    artist = clean_artist(getattr(track, "author", None))
    out = []
    if " - " in title:
        left, right = (p.strip() for p in title.split(" - ", 1))
        out += [(left, right), (right, left)]
    out.append((artist, title))
    out.append(("", title))
    seen, uniq = set(), []
    for a, t in out:
        a, t = _FEAT_TAIL.sub("", a).strip(), _FEAT_TAIL.sub("", t).strip()
        if t and (a.lower(), t.lower()) not in seen:
            seen.add((a.lower(), t.lower()))
            uniq.append((a, t))
    return uniq


def parse_lrc(text: str) -> list[tuple[int, str]]:
    out = []
    for raw in text.splitlines():
        m = LRC_LINE.match(raw.strip())
        if m:
            out.append((int((int(m.group(1)) * 60 + float(m.group(2))) * 1000), m.group(3).strip()))
    return out


async def _get_json(session, url, **params):
    try:
        async with session.get(url, params=params or None, headers=HEADERS) as resp:
            if resp.status != 200:
                return None
            return await resp.json(content_type=None)
    except Exception as e:
        print(f"[Music] lyrics lookup failed ({url}): {e!r}")
        return None


def _pack(data):
    if not isinstance(data, dict) or data.get("instrumental"):
        return None
    synced_text = data.get("syncedLyrics")
    synced = parse_lrc(synced_text) if isinstance(synced_text, str) else []
    plain = data.get("plainLyrics")
    if not isinstance(plain, str) or not plain.strip():
        plain = "\n".join(line for _, line in synced)
    if not isinstance(plain, str) or not plain.strip():
        return None
    return {"plain": plain.strip(), "synced": synced}


async def fetch_lyrics(candidates: list[tuple[str, str]], duration_s: int | None):
    """First hit across all (artist, title) guesses. Returns {'plain', 'synced'} or None. Never raises."""
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for artist, title in candidates:  # exact match endpoint first
                if not artist or not title:
                    continue
                params = {"artist_name": artist, "track_name": title}
                if duration_s:
                    params["duration"] = duration_s
                found = _pack(await _get_json(session, f"{LRCLIB}/get", **params))
                if found:
                    return found
            for artist, title in candidates:  # then fuzzy search, closest duration wins
                query = f"{artist} {title}".strip()
                if not query:
                    continue
                results = await _get_json(session, f"{LRCLIB}/search", q=query)
                if isinstance(results, list):
                    if duration_s:
                        results.sort(key=lambda r: abs(((r.get("duration") if isinstance(r, dict) else 0) or 0) - duration_s))
                    for r in results:
                        found = _pack(r)
                        if found:
                            return found
            for artist, title in candidates:  # last resort: plain text only
                if artist and title:
                    url = f"{LYRICS_OVH}/{quote(artist, safe='')}/{quote(title, safe='')}"
                    data = await _get_json(session, url)
                    if isinstance(data, dict) and isinstance(data.get("lyrics"), str) and data["lyrics"].strip():
                        return {"plain": data["lyrics"].strip(), "synced": []}
    except Exception as e:
        print(f"[Music] fetch_lyrics failed: {e!r}")
    return None


async def add_romanized(found: dict):
    """Songs written in Malayalam/Tamil/Hindi script get a romanized copy (Manglish/Tanglish/Hinglish)
    and default to showing it. Songs already in Latin letters are left alone."""
    found["mode"] = "orig"
    if not has_indic(found["plain"]):
        return
    plain_lines = found["plain"].splitlines()
    uniq = list(dict.fromkeys(l for l in plain_lines + [l for _, l in found["synced"]] if l.strip()))
    rom = dict(zip(uniq, await romanize_lines(uniq)))
    found["roman"] = {
        "plain": "\n".join(rom.get(l, l) for l in plain_lines),
        "synced": [(t, rom.get(l, l)) for t, l in found["synced"]],
    }
    found["label"] = SCRIPT_LABEL.get(detect_script(found["plain"]), "Romanized")
    found["mode"] = "roman"


def active(found: dict) -> dict:
    """The {'plain', 'synced'} variant currently being shown (romanized or original)."""
    return found["roman"] if found.get("mode") == "roman" and found.get("roman") else found


def build_snippet(lyrics: dict, position_ms: int) -> str:
    """Lines around the playback position: dim line before, **current**, then what's coming.
    Unsynced lyrics fall back to the opening lines."""
    synced = [(t, l) for t, l in lyrics["synced"] if l]
    if not synced:
        return "\n".join([l for l in lyrics["plain"].splitlines() if l.strip()][:6])
    idx = 0
    for i, (t, _) in enumerate(synced):
        if t <= position_ms:
            idx = i
        else:
            break
    out = []
    if idx > 0:
        out.append(f"-# {synced[idx - 1][1]}")
    out.append(f"## {synced[idx][1]}" if position_ms >= synced[0][0] else f"**{synced[idx][1]}**")
    out += [l for _, l in synced[idx + 1 : idx + 4]]
    if idx + 4 < len(synced):
        out.append(f"-# {synced[idx + 4][1]}")
    return "\n".join(out)


def paginate(text: str, limit: int = PAGE_CHARS) -> list[str]:
    pages, cur = [], ""
    for block in text.replace("\r\n", "\n").split("\n\n"):
        while len(block) > limit:  # a stanza with no blank lines and a huge size
            if cur:
                pages.append(cur.strip())
                cur = ""
            pages.append(block[:limit])
            block = block[limit:]
        if len(cur) + len(block) + 2 > limit and cur:
            pages.append(cur.strip())
            cur = ""
        cur += block + "\n\n"
    if cur.strip():
        pages.append(cur.strip())
    return pages or ["*(empty)*"]


class LyricsPager(LuffyPanel):
    """Ephemeral Prev/Next pager for the full lyrics (only the clicker sees it)."""

    def __init__(self, title: str, pages: list[str]):
        super().__init__(timeout=600)
        self.title, self.pages, self.i = title, pages, 0
        self._sync()

    def _sync(self):
        prev_btn, next_btn = self.controls[0], self.controls[1]
        prev_btn.disabled = self.i == 0
        next_btn.disabled = self.i >= len(self.pages) - 1

    def embed(self):
        e = discord.Embed(title=self.title[:200], description=self.pages[self.i], color=discord.Color.blurple())
        e.set_footer(text=f"Page {self.i + 1}/{len(self.pages)}")
        return style_embed(e)

    async def _turn(self, interaction, step):
        self.i = max(0, min(len(self.pages) - 1, self.i + step))
        self._sync()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @panel_button(label="Prev", emoji="⬅️", style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._turn(interaction, -1)

    @panel_button(label="Next", emoji="➡️", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._turn(interaction, 1)

    async def on_timeout(self):
        for child in self.controls:
            child.disabled = True
        if getattr(self, "message", None):
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


class FullLyricsView(LuffyPanel):
    """Controls under the lyric card: Full Lyrics (private pager) and, for Indic-script songs, a
    Romanized/Original toggle that also switches the live card."""

    def __init__(self, title, found, embed, player=None, track=None, live=False):
        super().__init__(timeout=3600)
        self.title, self.found, self.embed = title, found, embed
        self.player, self.track, self.live = player, track, live
        if not found.get("roman"):
            self.controls.pop()  # nothing to toggle: drop the button
        else:
            self._relabel()

    def _relabel(self):
        toggle = self.controls[1]
        toggle.label = f"Show {self.found['label']}" if self.found["mode"] == "orig" else "Show original"

    def footer(self):
        bits = []
        if self.found.get("mode") == "roman":
            bits.append(f"{self.found['label']} (romanized)")
        if self.live:
            bits.append("🔴 Live")
        elif not self.found["synced"]:
            bits.append("Unsynced lyrics")
        return " • ".join(bits)

    @panel_button(label="Full Lyrics", emoji="📜", style=discord.ButtonStyle.secondary)
    async def full(self, interaction: discord.Interaction, button: discord.ui.Button):
        pager = LyricsPager(self.title, paginate(active(self.found)["plain"]))
        try:
            await interaction.response.send_message(embed=pager.embed(), view=pager, ephemeral=True)
        except Exception as e:
            print(f"[Music] Failed to send lyrics pager: {e!r}")
            try:
                await interaction.followup.send("❌ Couldn't open the full lyrics right now.", ephemeral=True)
            except Exception:
                pass
            return
        try:
            pager.message = await interaction.original_response()
        except Exception:
            pass

    @panel_button(label="Show original", emoji="🔤", style=discord.ButtonStyle.secondary)
    async def toggle(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.found.get("roman"):
            await interaction.response.send_message("This song has no romanized version.", ephemeral=True)
            return
        self.found["mode"] = "orig" if self.found.get("mode") == "roman" else "roman"
        self._relabel()
        playing = self.player is not None and self.track is not None and self.player.current is self.track
        self.embed.description = build_snippet(active(self.found), self.player.position if playing else 0)[:3000]
        self.embed.set_footer(text=self.footer() or " ")
        try:
            await interaction.response.edit_message(embed=self.embed, view=self)
        except Exception:
            try:
                await interaction.response.send_message("❌ Couldn't update the lyrics card.", ephemeral=True)
            except Exception:
                pass

    async def on_timeout(self):
        for child in self.controls:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


live_tasks: dict[int, asyncio.Task] = {}  # guild_id -> running live-lyrics updater


def stop_live(guild_id: int):
    task = live_tasks.pop(guild_id, None)
    if task:
        task.cancel()


def start_live(guild_id, player, track, message, embed, lyrics_data, view):
    """Re-renders the snippet as the song plays. Ends when the track changes, the bot leaves voice,
    the message is deleted, or edits keep failing. Skips edits while paused or when nothing moved."""
    stop_live(guild_id)

    async def _run():
        last, failures = None, 0
        try:
            while True:
                await asyncio.sleep(LIVE_INTERVAL)
                if player.current is not track or not player.connected:
                    break
                if player.paused:
                    continue
                text = build_snippet(active(lyrics_data), player.position)[:3000]
                if text == last:
                    continue
                embed.description = text
                try:
                    await message.edit(embed=embed, view=view)
                    last, failures = text, 0
                except discord.NotFound:
                    return
                except Exception as e:
                    failures += 1
                    print(f"[Music] live lyrics edit failed ({failures}/3): {e!r}")
                    if failures >= 3:
                        return
        finally:
            # Called on track end, stop, or cancellation. Always disable the old controls so
            # a stale live view can't be clicked after the lyrics session is over.
            for child in getattr(view, "controls", []):
                child.disabled = True
            try:
                view.stop()
            except Exception:
                pass
            try:  # song over: freeze the card
                embed.set_footer(text="Lyrics ended")
                await message.edit(embed=embed, view=view)
            except Exception:
                pass

    task = asyncio.create_task(_run())
    live_tasks[guild_id] = task

    def _done(_task):
        if live_tasks.get(guild_id) is _task:
            live_tasks.pop(guild_id, None)

    task.add_done_callback(_done)


@bot.command(aliases=["ly", "lyric"])
@commands.guild_only()
async def lyrics(ctx, *, query: str = None):
    player: LuffyPlayer = ctx.voice_client
    track = player.current if player else None
    query = query.strip() if isinstance(query, str) else None

    if query:
        artist, sep, title = query.partition(" - ")
        if not sep:
            artist, title = "", query
        if not title.strip():
            await ctx.send("❌ Give me a song name: `,lyrics <song>` or `,lyrics <artist - song>`.")
            return
        candidates = [(artist.strip(), title.strip())]
        if artist and sep:
            candidates.append((title.strip(), artist.strip()))
        duration_s, position_ms, art, shown_duration = None, 0, None, None
        heading, shown_artist = title.strip().title(), artist.strip().title() or None
        live_track = None
    elif track:
        candidates = lookup_candidates(track)
        duration_s = track.length // 1000 if track.length else None
        position_ms, art = player.position, getattr(track, "artwork", None)
        heading = clean_title(track.title) or track.title or "Unknown track"
        shown_artist = clean_artist(getattr(track, "author", None))
        shown_duration = track.length
        live_track = track
    else:
        await ctx.send("❌ Nothing is playing. Use `,lyrics <artist - song>` to look one up.")
        return

    async with ctx.typing():
        found = await fetch_lyrics(candidates, duration_s)
        if found:
            try:
                await add_romanized(found)
            except Exception as e:
                print(f"[Music] lyric romanization failed: {e!r}")
                found["mode"] = "orig"
    if not found:
        await ctx.send(f"❌ Couldn't find lyrics for **{heading[:80]}**. Try `,lyrics <artist - song>`.")
        return

    # The song may have moved on while we were fetching - re-read the position and make sure it's still current.
    if live_track is not None:
        if player.current is not live_track:
            await ctx.send("⏭️ The song changed while I was looking that up - run `,lyrics` again.")
            return
        position_ms = player.position

    embed = discord.Embed(title=heading[:200], color=discord.Color.blurple())
    if shown_artist:
        embed.add_field(name="Artist", value=shown_artist[:200], inline=True)
    if shown_duration:
        embed.add_field(name="Duration", value=format_duration(shown_duration), inline=True)
    embed.description = build_snippet(active(found), position_ms)[:3000]
    if art:
        embed.set_thumbnail(url=art)
    is_live = live_track is not None and bool(found["synced"])
    view = FullLyricsView(heading, found, embed, player if live_track else None, live_track, is_live)
    footer = view.footer()
    if footer:
        embed.set_footer(text=footer)
    view.message = await ctx.send(embed=embed, view=view)
    if is_live:
        start_live(ctx.guild.id, player, live_track, view.message, embed, found, view)
