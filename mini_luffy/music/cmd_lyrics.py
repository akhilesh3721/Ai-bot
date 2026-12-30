"""Lyrics for the current song: a live-syncing Studio card plus a paged "Full Lyrics" view.

Source: LRCLIB (https://lrclib.net - free, no key, has time-synced lyrics), with lyrics.ovh as a
plain-text fallback. Cards are Components V2 (LuffyPanel) like the rest of the bot.
"""

import asyncio
import re
from urllib.parse import quote

import aiohttp
import discord
from discord.ext import commands

from ..config import EMOJI
from ..core import bot
from ..embeds import ACCENT_LYRICS, ACCENT_MUTED, style_embed
from ..v2 import LuffyPanel, panel_button
from .card import get_track_accent_rgb, progress_bar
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
    """(artist, title) guesses, best first."""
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
    deadline = asyncio.get_running_loop().time() + 16.0

    def _time_left():
        return deadline - asyncio.get_running_loop().time()

    try:
        timeout = aiohttp.ClientTimeout(total=6)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for artist, title in candidates:
                if _time_left() <= 0:
                    return None
                if not artist or not title:
                    continue
                params = {"artist_name": artist, "track_name": title}
                if duration_s:
                    params["duration"] = duration_s
                found = _pack(await _get_json(session, f"{LRCLIB}/get", **params))
                if found:
                    return found
            for artist, title in candidates:
                if _time_left() <= 0:
                    return None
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
            for artist, title in candidates:
                if _time_left() <= 0:
                    return None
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


def _norm_lyric_line(line: str) -> str:
    return re.sub(r"\s+", " ", line.lower()).strip().rstrip(".,!?…;:")


def _dedupe_synced_lines(synced: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Collapse back-to-back identical lines (common duplicate LRCLIB timestamps/chorus spam)."""
    out = []
    prev_norm = None
    for t, raw in synced:
        line = (raw or "").strip()
        if not line:
            continue
        norm = _norm_lyric_line(line)
        if norm and norm == prev_norm:
            continue
        out.append((t, line))
        prev_norm = norm
    return out


def _dedupe_plain_text(text: str) -> str:
    """Collapse redundant back-to-back duplicate lines in plain lyrics while preserving stanzas."""
    out, prev_norm = [], None
    for raw in text.replace("\r\n", "\n").splitlines():
        line = raw.strip()
        if not line:
            if out and out[-1] != "":
                out.append("")
            prev_norm = None
            continue
        norm = _norm_lyric_line(line)
        if norm and norm == prev_norm:
            continue
        out.append(line)
        prev_norm = norm
    return "\n".join(out).strip()


def build_snippet(lyrics: dict, position_ms: int) -> str:
    """Clean Apple-Music focus depth around the active line (no duplicate consecutive lines):
    faded past (-#), immediate prev (**), active spotlight (### <pulse>),
    optional smart couplet (###), upcoming (**), faded future (-#)."""
    synced = _dedupe_synced_lines(lyrics["synced"])
    if not synced:
        plain_clean = _dedupe_plain_text(lyrics["plain"])
        lines = [l for l in plain_clean.splitlines() if l][:8]
        if not lines:
            return "*(No lyrics text available.)*"
        out = [f"**{lines[0]}**"]
        out.extend(lines[1:-1])
        if len(lines) > 1:
            out.append(f"-# {lines[-1]}")
        return "\n".join(out)

    # Before the first sung line starts
    if position_ms < synced[0][0]:
        out = [f"### {EMOJI['note_float']} *Intro…*", f"**{synced[0][1]}**"]
        if len(synced) > 1:
            out.append(f"-# {synced[1][1]}")
        return "\n".join(out)

    idx = 0
    for i, (t, _) in enumerate(synced):
        if t <= position_ms:
            idx = i
        else:
            break

    # Smart couplet: highlight next line only when it hits within 4s and is distinct.
    couplet = idx + 1 < len(synced) and (synced[idx + 1][0] - synced[idx][0]) <= 4000

    out = []
    if idx >= 2:
        out.append(f"-# {synced[idx - 2][1]}")
    if idx >= 1:
        out.append(f"**{synced[idx - 1][1]}**")
    out.append(f"### {EMOJI['lyric_pulse']} {synced[idx][1]}")

    next_i = idx + 1
    if couplet:
        out.append(f"### {synced[idx + 1][1]}")
        next_i = idx + 2

    if next_i < len(synced):
        out.append(f"**{synced[next_i][1]}**")
    if next_i + 1 < len(synced):
        out.append(f"-# {synced[next_i + 1][1]}")
    return "\n".join(out)


def paginate(text: str, limit: int = PAGE_CHARS) -> list[str]:
    text = _dedupe_plain_text(text)
    pages, cur = [], ""
    for block in text.split("\n\n"):
        while len(block) > limit:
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


def _lyrics_header_meta(shown_artist, duration_ms, position_ms, live):
    """Single compact metadata strip — no repetitive 'Artist:'/'Duration:'/'Progress:' labels."""
    parts = []
    if shown_artist:
        parts.append(shown_artist[:60])
    if live and duration_ms:
        pos_str = format_duration(position_ms) if position_ms else "0:00"
        bar = progress_bar(position_ms, duration_ms, size=10)
        parts.append(f"`{bar}` `{pos_str} / {format_duration(duration_ms)}`")
    elif duration_ms:
        parts.append(f"`{format_duration(duration_ms)}`")
    return f"-# {'  •  '.join(parts)}" if parts else ""


def _compose_lyrics_body(lyrics: dict, shown_artist, duration_ms, position_ms, live) -> str:
    meta = _lyrics_header_meta(shown_artist, duration_ms, position_ms, live)
    snippet = build_snippet(lyrics, position_ms)
    return (f"{snippet}\n\n{meta}" if meta else snippet)[:3000]


class LyricsPager(LuffyPanel):
    """Ephemeral Prev/Next pager for the full lyrics (only the clicker sees it)."""

    def __init__(self, title: str, pages: list[str], color=None):
        super().__init__(timeout=600)
        self.title, self.pages, self.i = title, pages, 0
        self.color = color or ACCENT_LYRICS
        self._sync()

    def _sync(self):
        prev_btn = self.control_by_name("prev")
        next_btn = self.control_by_name("next")
        if prev_btn is not None:
            prev_btn.disabled = self.i == 0
        if next_btn is not None:
            next_btn.disabled = self.i >= len(self.pages) - 1

    def embed(self):
        e = discord.Embed(
            description=self.pages[self.i],
            color=self.color,
        )
        e.set_author(name=f"{EMOJI['lyrics']} {self.title[:70]}  •  Page {self.i + 1}/{len(self.pages)}")
        return style_embed(e)

    async def _turn(self, interaction, step):
        self.i = max(0, min(len(self.pages) - 1, self.i + step))
        self._sync()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @panel_button(label="Prev", emoji=EMOJI["arrow_left"], style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._turn(interaction, -1)

    @panel_button(label="Next", emoji=EMOJI["arrow_right"], style=discord.ButtonStyle.secondary)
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
    """Controls under the lyric card: Full Lyrics pager and optional Romanized/Original toggle."""

    def __init__(self, title, found, embed, player=None, track=None, live=False, shown_artist=None, duration_ms=None):
        super().__init__(timeout=900)
        self.title, self.found, self.embed = title, found, embed
        self.player, self.track, self.live = player, track, live
        self.shown_artist, self.duration_ms = shown_artist, duration_ms
        self.ended = False
        toggle_btn = self.control_by_name("toggle")
        if not found.get("roman") and toggle_btn is not None:
            self.controls.remove(toggle_btn)
        else:
            self._relabel()

    def _relabel(self):
        toggle_btn = self.control_by_name("toggle")
        if toggle_btn is not None and toggle_btn in self.controls:
            toggle_btn.label = f"Show {self.found['label']}" if self.found.get("mode") == "orig" else "Show original"

    def footer(self):
        # Avoid repeating "Live synced" / "Lyrics ended" that are already in the header bar.
        bits = []
        if self.found.get("mode") == "roman":
            bits.append(f"{self.found['label']}")
        if not self.found["synced"] and not self.ended:
            bits.append("Unsynced")
        return "  •  ".join(bits)

    def _apply_footer(self):
        text = self.footer()
        if text:
            self.embed.set_footer(text=text)
        else:
            self.embed.remove_footer()

    @panel_button(label="Full Lyrics", emoji=EMOJI["lyrics"], style=discord.ButtonStyle.primary)
    async def full(self, interaction: discord.Interaction, button: discord.ui.Button):
        pager = LyricsPager(self.title, paginate(active(self.found)["plain"]), color=self.embed.color)
        try:
            await interaction.response.send_message(embed=pager.embed(), view=pager, ephemeral=True)
        except Exception as e:
            print(f"[Music] Failed to send lyrics pager: {e!r}")
            try:
                if interaction.response.is_done():
                    await interaction.followup.send(f"{EMOJI['cross']} Couldn't open the full lyrics right now.", ephemeral=True)
                else:
                    await interaction.response.send_message(f"{EMOJI['cross']} Couldn't open the full lyrics right now.", ephemeral=True)
            except Exception:
                pass
            return
        try:
            pager.message = await interaction.original_response()
        except Exception:
            pass

    @panel_button(label="Show original", emoji=EMOJI["globe"], style=discord.ButtonStyle.secondary)
    async def toggle(self, interaction: discord.Interaction, button: discord.ui.Button):
        from .player import _same_track
        if not self.found.get("roman"):
            await interaction.response.send_message("This song has no romanized version.", ephemeral=True)
            return
        self.found["mode"] = "orig" if self.found.get("mode") == "roman" else "roman"
        self._relabel()
        guild = getattr(interaction, "guild", None)
        live_player = getattr(guild, "voice_client", None) if guild is not None else self.player
        playing = (
            live_player is not None
            and self.track is not None
            and _same_track(getattr(live_player, "current", None), self.track)
        )
        pos = int(getattr(live_player, "position", 0) or 0) if playing else 0
        self.embed.description = _compose_lyrics_body(
            active(self.found), self.shown_artist, self.duration_ms, pos, self.live and not self.ended
        )
        self._apply_footer()
        try:
            await interaction.response.edit_message(embed=self.embed, view=self)
        except Exception:
            try:
                if interaction.response.is_done():
                    await interaction.followup.send(f"{EMOJI['cross']} Couldn't update the lyrics card.", ephemeral=True)
                else:
                    await interaction.response.send_message(f"{EMOJI['cross']} Couldn't update the lyrics card.", ephemeral=True)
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


live_tasks: dict[int, asyncio.Task] = {}


def stop_live(guild_id: int):
    task = live_tasks.pop(guild_id, None)
    if task:
        task.cancel()


def start_live(guild_id, player, track, message, embed, lyrics_data, view):
    """Re-renders the focus snippet + compact progress strip as the song plays."""
    stop_live(guild_id)
    from .player import _same_track

    async def _run():
        last, failures, msg_deleted = None, 0, False
        try:
            while True:
                await asyncio.sleep(LIVE_INTERVAL)
                if not _same_track(getattr(player, "current", None), track) or not getattr(player, "connected", False):
                    break
                if getattr(player, "paused", False):
                    continue
                pos = int(getattr(player, "position", 0) or 0)
                body = _compose_lyrics_body(
                    active(lyrics_data), view.shown_artist, view.duration_ms, pos, True
                )
                if body == last:
                    continue
                embed.description = body
                try:
                    await message.edit(embed=embed, view=view)
                    last, failures = body, 0
                except discord.NotFound:
                    msg_deleted = True
                    return
                except Exception as e:
                    failures += 1
                    print(f"[Music] live lyrics edit failed ({failures}/3): {e!r}")
                    if failures >= 3:
                        return
        finally:
            view.ended = True
            view.live = False
            embed.color = ACCENT_MUTED
            embed.set_author(name=f"{EMOJI['disabled']} Lyrics Ended  •  {view.title[:65]}")
            view._apply_footer()
            if not msg_deleted:
                try:
                    await message.edit(embed=embed, view=view)
                except Exception:
                    pass

    task = asyncio.create_task(_run())
    live_tasks[guild_id] = task

    def _done(_task):
        if live_tasks.get(guild_id) is _task:
            live_tasks.pop(guild_id, None)

    task.add_done_callback(_done)


async def _send_lyrics(target, query: str = None, *, ephemeral: bool = False, quiet_missing: bool = False):
    is_inter = isinstance(target, discord.Interaction)
    guild = target.guild
    player: LuffyPlayer = getattr(guild, "voice_client", None) if guild else None
    track = player.current if player else None
    query = query.strip() if isinstance(query, str) else None

    async def send_msg(content=None, *, embed=None, view=None):
        if is_inter:
            if target.response.is_done():
                return await target.followup.send(content=content, embed=embed, view=view, ephemeral=ephemeral)
            return await target.response.send_message(content=content, embed=embed, view=view, ephemeral=ephemeral)
        return await target.send(content=content, embed=embed, view=view)

    if query:
        artist, sep, title = query.partition(" - ")
        if not sep:
            artist, title = "", query
        if not title.strip():
            if not quiet_missing:
                await send_msg(f"{EMOJI['cross']} Give me a song name: `,lyrics <song>` or `,lyrics <artist - song>`.")
            return
        candidates = [(artist.strip(), title.strip())]
        if artist and sep:
            candidates.append((title.strip(), artist.strip()))
        duration_s, position_ms, art, shown_duration = None, 0, None, None
        heading, shown_artist = title.strip().title(), artist.strip().title() or None
        live_track = None
    elif track:
        candidates = lookup_candidates(track)
        is_stream = bool(getattr(track, "is_stream", False))
        raw_len = int(getattr(track, "length", 0) or 0)
        duration_s = None if (is_stream or raw_len <= 0) else raw_len // 1000
        position_ms = int(getattr(player, "position", 0) or 0)
        art = getattr(track, "artwork", None)
        heading = clean_title(track.title) or track.title or "Unknown track"
        shown_artist = clean_artist(getattr(track, "author", None))
        shown_duration = None if (is_stream or raw_len <= 0) else raw_len
        live_track = track
    else:
        if not quiet_missing:
            await send_msg(f"{EMOJI['cross']} Nothing is playing. Use `,lyrics <artist - song>` to look one up.")
        return

    found = await fetch_lyrics(candidates, duration_s)
    if found:
        try:
            await add_romanized(found)
        except Exception as e:
            print(f"[Music] lyric romanization failed: {e!r}")
            found["mode"] = "orig"
    if not found:
        if not quiet_missing:
            await send_msg(f"{EMOJI['cross']} Couldn't find lyrics for **{heading[:80]}**. Try `,lyrics <artist - song>`.")
        return

    from .player import _same_track
    if live_track is not None:
        if not _same_track(getattr(player, "current", None), live_track):
            if not quiet_missing:
                await send_msg(f"{EMOJI['arrowright']} The song changed while I was looking that up — try again.")
            return
        position_ms = int(getattr(player, "position", 0) or 0)

    is_live = live_track is not None and bool(found["synced"]) and not ephemeral
    accent = discord.Color.from_rgb(*get_track_accent_rgb(live_track)) if live_track else ACCENT_LYRICS
    header_prefix = f"{EMOJI['mic']} Live Lyrics" if is_live else f"{EMOJI['lyrics']} Lyrics"
    embed = discord.Embed(color=accent)
    embed.set_author(name=f"{header_prefix}  •  {heading[:68]}")
    embed.description = _compose_lyrics_body(
        active(found), shown_artist, shown_duration, position_ms, is_live
    )
    if art:
        embed.set_thumbnail(url=art)

    view = FullLyricsView(
        heading,
        found,
        embed,
        player if live_track else None,
        live_track,
        is_live,
        shown_artist=shown_artist,
        duration_ms=shown_duration,
    )
    view._apply_footer()
    msg = await send_msg(embed=embed, view=view)
    view.message = msg
    if is_live and msg is not None:
        start_live(guild.id, player, live_track, msg, embed, found, view)


async def send_auto_lyrics(player: LuffyPlayer, track):
    """Silently post live synced lyrics when Auto Lyrics is toggled ON in Studio Deck."""
    from .player import _same_track
    from .settings import auto_lyrics_enabled
    home = getattr(player, "home", None)
    if home is None or track is None or getattr(track, "is_stream", False) or getattr(player, "guild", None) is None:
        return
    if not _same_track(getattr(player, "current", None), track):
        return
    try:
        # Small pause so Now Playing posts cleanly right above the live lyrics card.
        await asyncio.sleep(1.0)
        if getattr(player, "guild", None) is None:
            return
        if not auto_lyrics_enabled.get(player.guild.id):
            return
        if not _same_track(getattr(player, "current", None), track):
            return
        target = type("_AutoCtx", (), {"guild": player.guild, "send": home.send})()
        await _send_lyrics(target, query=None, ephemeral=False, quiet_missing=True)
    except Exception as e:
        print(f"[Music] auto lyrics failed: {e!r}")


async def send_lyrics_for_interaction(interaction: discord.Interaction):
    """Entry point for the 'Lyrics' button on the Now Playing deck."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    await _send_lyrics(interaction, ephemeral=True)


@bot.command(aliases=["ly", "lyric"])
@commands.guild_only()
async def lyrics(ctx, *, query: str = None):
    from .cmd_play import _defer_if_slash
    await _defer_if_slash(ctx)
    async with ctx.typing():
        await _send_lyrics(ctx, query=query, ephemeral=False)
