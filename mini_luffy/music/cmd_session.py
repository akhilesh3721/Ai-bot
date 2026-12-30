"""Interactive /session command — Music Vibe & QoL Curator (Components V2).

Lets anyone build a tailored music session in seconds with dropdowns & one-tap controls:
  - Language (Malayalam, Tamil, Hindi, English, Telugu, Kannada, Punjabi, Korean, Japanese, Spanish)
  - Genre / Vibe (Lo-Fi, Pop, Melody, Hip-Hop, Phonk/Gym, Indie, Party/EDM, Sad, Retro, Peaceful, Study)
  - Era / Style (Latest, 2010s, 2000s, 90s, Acoustic, Slowed + Reverb, Nightcore)
  - Custom Artist(s) modal (comma-separated, interleaved round-robin!)
  - QoL toggles: Queue size (5/10/15/20), Autoplay, Replace vs Append, Audio FX preset, Save Default
  - Surprise Me (random curated vibe in 1 tap!)
"""

import asyncio
import random

import discord
import wavelink
from discord.ext import commands

from ..config import EMOJI
from ..core import bot
from ..store import load_json, save_json
from ..v2 import _make_separator
from .card import refresh_now_playing
from .cmd_play import _defer_if_slash, ensure_voice
from .player import (
    apply_fairplay_order,
    apply_filters,
    format_duration,
    safe_start_playback,
    search_tracks,
)
from .settings import (
    autoplay_enabled,
    fairplay_enabled,
    guild_effect,
    guild_pitch,
    guild_speed,
    has_dj_permission,
    save_music_settings,
)

SESSION_PRESETS_FILE = "session_presets.json"
MAX_MIX_TRACK_MS = 12 * 60 * 1000  # avoid 3-hour compilations hijacking a multi-song mix
SIZE_CYCLE = (5, 10, 15, 20)
FX_CYCLE = (None, "bassboost", "nightcore", "vaporwave", "8d")

LANGUAGES = [
    ("any", "Any Language", "Mix across languages", EMOJI["globe"]),
    ("malayalam", "Malayalam", "Mollywood melodies, beats & vibes", EMOJI["palm"]),
    ("tamil", "Tamil", "Kollywood hits, Yuvan, ARR & Anirudh", EMOJI["clapper"]),
    ("hindi", "Hindi", "Bollywood, indie & late-night hits", EMOJI["drama"]),
    ("english", "English", "Global pop, hip-hop, rock & chill", EMOJI["globe"]),
    ("telugu", "Telugu", "Tollywood bangers & classics", EMOJI["bolt"]),
    ("kannada", "Kannada", "Sandalwood melodies & hits", EMOJI["flower"]),
    ("punjabi", "Punjabi", "High-energy bhangra & hip-hop", EMOJI["fire_anim"]),
    ("korean", "Korean (K-Pop)", "K-Pop, K-R&B & OST vibes", EMOJI["purple_heart"]),
    ("japanese", "Japanese (J-Pop)", "Anime openings, J-Pop & city pop", EMOJI["sakura"]),
    ("spanish", "Spanish", "Latin pop, reggaeton & chill", EMOJI["dance"]),
]

GENRES = [
    ("any", "Any Vibe", "Balanced mix of popular tracks", EMOJI["note"]),
    ("lofi chill", "Lo-Fi & Chill", "Warm, calm beats to relax or code", EMOJI["moon"]),
    ("pop hits", "Pop & Hits", "Upbeat, catchy mainstream favorites", EMOJI["sparkle_anim"]),
    ("melody acoustic", "Melody & Acoustic", "Soft vocals, guitar & warm hooks", EMOJI["guitar"]),
    ("hip hop rap", "Hip-Hop & Rap", "Bars, bass & modern flow", EMOJI["mic"]),
    ("phonk workout gym", "Phonk / Gym", "Hard-hitting hype & PR energy", EMOJI["dumbbell"]),
    ("indie", "Indie & Dreamy", "Alt, bedroom pop & mellow grooves", EMOJI["cloud"]),
    ("party dance edm", "Party & EDM", "Dancefloor drops & high tempo", EMOJI["party_anim"]),
    ("sad emotional late night", "Sad & Late Night", "Heartbreak, rain & 2 AM feelings", EMOJI["broken_heart"]),
    ("retro classics", "Retro Classics", "Timeless throwback anthems", EMOJI["cassette"]),
    ("peaceful calm", "Peaceful & Calm", "Soothing ambient & gentle tracks", EMOJI["leaf"]),
    ("instrumental study", "Instrumental / Study", "Focus-friendly beats without vocals", EMOJI["book"]),
]

STYLES = [
    ("any", "Any Era / Version", "Original studio releases", EMOJI["musicplayer"]),
    ("latest 2025 2026", "Latest Hits", "Fresh & trending tracks", EMOJI["sparkle_anim"]),
    ("2010s hits", "2010s Throwbacks", "Golden era hits from 2010–2019", EMOJI["sparkle_anim"]),
    ("2000s nostalgic", "2000s Nostalgia", "Classic 2000s favorites", EMOJI["vinyl"]),
    ("90s evergreen", "90s Classics", "Evergreen 90s nostalgia", EMOJI["radio"]),
    ("acoustic unplugged", "Acoustic / Unplugged", "Stripped-back live & raw versions", EMOJI["guitar"]),
    ("slowed reverb", "Slowed + Reverb", "Dreamy slowed-down edits", EMOJI["galaxy"]),
    ("nightcore sped up", "Sped Up / Nightcore", "Fast upbeat edits", EMOJI["bolt"]),
]

_LANG_LABELS = {k: f"{em} {lbl}" for k, lbl, _, em in LANGUAGES}
_GENRE_LABELS = {k: f"{em} {lbl}" for k, lbl, _, em in GENRES}
_STYLE_LABELS = {k: f"{em} {lbl}" for k, lbl, _, em in STYLES}


def _load_presets() -> dict:
    data = load_json(SESSION_PRESETS_FILE)
    return data if isinstance(data, dict) else {}


def _normalize_languages(raw) -> list[str]:
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        items = []
    valid = [str(x).strip().lower() for x in items if str(x).strip().lower() in _LANG_LABELS]
    # Deduplicate preserving order
    seen, clean = set(), []
    for lang in valid:
        if lang not in seen:
            seen.add(lang)
            clean.append(lang)
    # Picking specific languages alongside "any" keeps only the specific ones.
    specific = [l for l in clean if l != "any"]
    if specific:
        return specific[:4]
    return ["any"]


def _save_user_preset(user_id: int, state: dict):
    presets = _load_presets()
    langs = _normalize_languages(state.get("languages", state.get("language", ["any"])))
    presets[str(user_id)] = {
        "languages": langs,
        "genre": state.get("genre", "any"),
        "style": state.get("style", "any"),
        "artists": str(state.get("artists") or "")[:200],
        "size": state.get("size", 10) if state.get("size") in SIZE_CYCLE else 10,
        "autoplay": bool(state.get("autoplay", True)),
        "replace": bool(state.get("replace", True)),
        "fx": state.get("fx") if state.get("fx") in FX_CYCLE else None,
    }
    save_json(SESSION_PRESETS_FILE, presets)


def _default_state(user_id: int) -> dict:
    saved = _load_presets().get(str(user_id))
    if isinstance(saved, dict):
        raw_langs = saved.get("languages")
        if raw_langs is None:
            raw_langs = saved.get("language", "any")
        return {
            "languages": _normalize_languages(raw_langs),
            "genre": saved.get("genre", "any") if saved.get("genre") in _GENRE_LABELS else "any",
            "style": saved.get("style", "any") if saved.get("style") in _STYLE_LABELS else "any",
            "artists": str(saved.get("artists") or "")[:200],
            "size": saved.get("size", 10) if saved.get("size") in SIZE_CYCLE else 10,
            "autoplay": bool(saved.get("autoplay", True)),
            "replace": bool(saved.get("replace", True)),
            "fx": saved.get("fx") if saved.get("fx") in FX_CYCLE else None,
        }
    return {
        "languages": ["any"],
        "genre": "any",
        "style": "any",
        "artists": "",
        "size": 10,
        "autoplay": True,
        "replace": True,
        "fx": None,
    }


def _parse_artists(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    out, seen = [], set()
    for part in raw.split(","):
        cleaned = part.strip()[:60]
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            out.append(cleaned)
        if len(out) >= 4:
            break
    return out


def _build_queries(state: dict) -> list[str]:
    langs = _normalize_languages(state.get("languages", state.get("language", ["any"])))
    specific_langs = [l for l in langs if l != "any"]
    genre = "" if state.get("genre", "any") == "any" else state["genre"]
    style = "" if state.get("style", "any") == "any" else state["style"]
    artists = _parse_artists(state.get("artists", ""))

    if artists:
        queries = []
        for artist in artists:
            q = " ".join(p for p in (artist, genre, style, "songs") if p)
            queries.append(q.strip())
        return queries

    if specific_langs:
        queries = []
        for lang in specific_langs:
            base = " ".join(p for p in (lang, genre, style) if p).strip()
            queries.append(f"{base} songs")
            if len(specific_langs) == 1 and not style:
                queries.append(f"best {base} hits")
        return queries

    base = " ".join(p for p in (genre, style) if p).strip()
    if not base:
        return ["top trending songs hits", "popular chill pop hits"]
    queries = [f"{base} songs"]
    if not style:
        queries.append(f"best {base} hits")
    return queries


def _dedupe_key(track) -> tuple[str, int]:
    title = str(getattr(track, "title", "") or "").lower().strip()
    length = int(getattr(track, "length", 0) or 0)
    return title, length // 5000


async def _curate_tracks(state: dict, preferred_node=None) -> list:
    target = int(state.get("size", 10) or 10)
    queries = _build_queries(state)
    per_query = max(8, min(20, target + 4))
    buckets = await asyncio.gather(
        *(search_tracks(q, limit=per_query, preferred_node=preferred_node) for q in queries),
        return_exceptions=True,
    )

    clean_buckets = []
    for res in buckets:
        if isinstance(res, BaseException) or not res:
            continue
        filtered = [
            t for t in res
            if not getattr(t, "is_stream", False)
            and (int(getattr(t, "length", 0) or 0) == 0 or int(getattr(t, "length", 0) or 0) <= MAX_MIX_TRACK_MS)
        ]
        if not filtered:
            filtered = list(res)
        random.shuffle(filtered)
        clean_buckets.append(filtered)

    # Interleave evenly across artist/language/query buckets and deduplicate.
    picked, seen = [], set()
    while len(picked) < target and any(clean_buckets):
        for bucket in clean_buckets:
            while bucket:
                candidate = bucket.pop(0)
                key = _dedupe_key(candidate)
                if not key[0] or key in seen:
                    continue
                seen.add(key)
                picked.append(candidate)
                break
            if len(picked) >= target:
                break
    return picked


def _session_summary(state: dict) -> str:
    artists = _parse_artists(state.get("artists", ""))
    artist_text = ", ".join(f"**{a}**" for a in artists) if artists else "*Any artist*"
    langs = _normalize_languages(state.get("languages", state.get("language", ["any"])))
    lang_text = ", ".join(_LANG_LABELS.get(l, l.title()) for l in langs)
    genre_text = _GENRE_LABELS.get(state.get("genre", "any"), f"{EMOJI['note']} Any Vibe")
    style_text = _STYLE_LABELS.get(state.get("style", "any"), f"{EMOJI['musicplayer']} Any Era / Version")
    fx_text = state["fx"].title() if state.get("fx") else "Off"
    mode_text = "Replace queue" if state.get("replace", True) else "Append to queue"
    auto_text = "On" if state.get("autoplay", True) else "Off"
    return (
        f"Languages: **{lang_text}**\n\n"
        f"Vibe: **{genre_text}**   •   Era / Style: **{style_text}**\n\n"
        f"Artist: {artist_text}\n\n"
        f"-# Mix: `{state.get('size', 10)} songs`  •  Mode: `{mode_text}`  •  Autoplay: `{auto_text}`  •  FX: `{fx_text}`"
    )


async def _launch_session(interaction: discord.Interaction, state: dict, view: "SessionView", *, update_state_on_success: bool = False):
    if getattr(view, "_launching", False):
        await interaction.response.send_message(f"{EMOJI['clock']} Already building your session…", ephemeral=True)
        return
    view._launching = True
    try:
        await interaction.response.defer()

        async def notify(text: str):
            try:
                await interaction.followup.send(text, ephemeral=True)
            except Exception:
                pass

        guild = interaction.guild
        gid = guild.id
        replace = bool(state.get("replace", True))
        want_autoplay = bool(state.get("autoplay", True))
        want_fx = state.get("fx")
        existing_player = getattr(guild, "voice_client", None)
        is_active = existing_player is not None and bool(
            getattr(existing_player, "playing", False)
            or getattr(existing_player, "paused", False)
            or getattr(existing_player, "current", None)
        )
        changing_settings = (
            (want_autoplay != bool(autoplay_enabled.get(gid)))
            or (want_fx != guild_effect.get(gid))
        )
        if (replace and is_active) or changing_settings:
            if not has_dj_permission(interaction.user):
                await notify(f"{EMOJI['cross']} You need the DJ role (or Manage Server) to replace an active queue or change autoplay/FX.")
                return

        player = await ensure_voice(interaction, notify=notify)
        if player is None:
            return

        tracks = await _curate_tracks(state, preferred_node=getattr(player, "node", None))
        if not tracks:
            await notify(f"{EMOJI['cross']} Couldn't find tracks matching that session vibe. Try broader filters!")
            return

        user_name = interaction.user.display_name
        for t in tracks:
            t.extras = {"requester": f"{user_name} (session)"}

        prev_autoplay_mode = getattr(player, "autoplay", None)
        prev_autoplay_flag = autoplay_enabled.get(gid)
        prev_effect = guild_effect.get(gid)
        prev_speed = guild_speed.get(gid)
        prev_pitch = guild_pitch.get(gid)
        fx_changed = want_fx != prev_effect

        def _restore_settings(target_player):
            if prev_autoplay_mode is not None and target_player is not None:
                target_player.autoplay = prev_autoplay_mode
            if prev_autoplay_flag is None:
                autoplay_enabled.pop(gid, None)
            else:
                autoplay_enabled[gid] = prev_autoplay_flag
            guild_effect[gid] = prev_effect
            if prev_speed is None:
                guild_speed.pop(gid, None)
            else:
                guild_speed[gid] = prev_speed
            if prev_pitch is None:
                guild_pitch.pop(gid, None)
            else:
                guild_pitch[gid] = prev_pitch

        player.autoplay = wavelink.AutoPlayMode.enabled if want_autoplay else wavelink.AutoPlayMode.partial
        autoplay_enabled[gid] = want_autoplay

        if fx_changed:
            guild_effect[gid] = want_fx
            if want_fx is None:
                guild_speed[gid] = 1.0
                guild_pitch[gid] = 0.0
            try:
                await apply_filters(player)
            except Exception as e:
                guild_effect[gid] = prev_effect
                if prev_speed is None:
                    guild_speed.pop(gid, None)
                else:
                    guild_speed[gid] = prev_speed
                if prev_pitch is None:
                    guild_pitch.pop(gid, None)
                else:
                    guild_pitch[gid] = prev_pitch
                print(f"[Session] apply_filters failed: {e!r}")

        started = False
        first = None
        saved_items, saved_mode = [], None
        try:
            async with player.queue_lock:
                saved_items = list(player.queue)
                saved_mode = player.queue.mode
                if replace:
                    player.queue.reset()
                for t in tracks:
                    await player.queue.put_wait(t)
                if not replace and fairplay_enabled[gid]:
                    apply_fairplay_order(player)

                should_start_now = replace or (not player.playing and not player.paused)
                if should_start_now:
                    first = player.queue.get()
            if first is not None:
                player, _ = await safe_start_playback(
                    player,
                    first,
                    guild=guild,
                    channel=getattr(player, "channel", None) or getattr(getattr(interaction.user, "voice", None), "channel", None),
                    home=interaction.channel,
                )
                started = True
            save_music_settings()
        except Exception as e:
            live_player = getattr(guild, "voice_client", None) or player
            try:
                async with live_player.queue_lock:
                    live_player.queue.clear()
                    for queued in saved_items:
                        live_player.queue.put(queued)
                    if saved_mode is not None:
                        live_player.queue.mode = saved_mode
            except Exception:
                pass
            _restore_settings(live_player)
            if fx_changed:
                try:
                    await apply_filters(live_player)
                except Exception:
                    pass
            print(f"[Session] launch failed: {e!r}")
            await notify(f"{EMOJI['cross']} Couldn't start session: {e}")
            return

        if update_state_on_success:
            view.state = dict(state)

        total_ms = sum(int(getattr(t, "length", 0) or 0) for t in tracks if not getattr(t, "is_stream", False))
        preview_lines = []
        for i, t in enumerate(tracks[:6]):
            dur_ms = int(getattr(t, "length", 0) or 0)
            dur_lbl = "Live" if getattr(t, "is_stream", False) else (format_duration(dur_ms) if dur_ms > 0 else "Unknown")
            preview_lines.append(f"`{i + 1:02d}`  {str(getattr(t, 'title', 'Unknown'))[:52]}  —  `{dur_lbl}`")
        if len(tracks) > 6:
            preview_lines.append(f"-# +{len(tracks) - 6} more queued in this session")

        total_lbl = f"`{format_duration(total_ms)}` total" if total_ms > 0 else "`Unknown` duration"
        done_view = discord.ui.LayoutView(timeout=None)
        dc = discord.ui.Container(accent_colour=None)
        dc.add_item(discord.ui.TextDisplay(f"**{EMOJI['musicplayer']} Session Started  •  {len(tracks)} tracks**"))
        dc.add_item(_make_separator(visible=True, large=False))
        dc.add_item(
            discord.ui.TextDisplay(
                f"{_session_summary(state)}\n\n"
                f"**{'Now Playing + Queue' if started else 'Added to Queue'}**  •  {total_lbl}\n"
                + "\n".join(preview_lines)
            )
        )
        done_view.add_item(dc)
        try:
            await interaction.edit_original_response(view=done_view)
        except Exception:
            await notify(f"{EMOJI['check']} Started session with **{len(tracks)}** tracks!")
        if not started and getattr(player, "current", None):
            await refresh_now_playing(player)
        view.stop()
    finally:
        view._launching = False


class _ArtistModal(discord.ui.Modal, title="Choose Artist(s) for Session"):
    artists = discord.ui.TextInput(
        label="Artist name(s), comma-separated (max 4)",
        required=False,
        max_length=200,
        placeholder="e.g. Yuvan Shankar Raja, Anirudh, Arijit Singh",
    )

    def __init__(self, session_view: "SessionView"):
        super().__init__()
        self.session_view = session_view
        self.artists.default = session_view.state.get("artists") or ""

    async def on_submit(self, interaction: discord.Interaction):
        self.session_view.state["artists"] = self.artists.value.strip()[:200]
        self.session_view.rebuild()
        await interaction.response.edit_message(view=self.session_view)


class SessionView(discord.ui.LayoutView):
    """Sleek neutral obsidian Components V2 menu for curating a music session."""

    def __init__(self, author_id: int, initial_state: dict | None = None):
        super().__init__(timeout=300)
        self.author_id = author_id
        self.state = dict(initial_state) if initial_state is not None else _default_state(author_id)
        self.message = None
        self._launching = False
        self.rebuild()

    async def on_timeout(self):
        for child in self.walk_children():
            if hasattr(child, "disabled"):
                child.disabled = True
        if getattr(self, "message", None):
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                f"{EMOJI['cross']} Run `/session` yourself to build your own mix!",
                ephemeral=True,
            )
            return False
        return True

    def rebuild(self):
        self.clear_items()
        if hasattr(self, "_total_children"):
            self._total_children = 0

        container = discord.ui.Container(accent_colour=None)
        container.add_item(discord.ui.TextDisplay(f"**{EMOJI['musicplayer']} Music Session Curator**"))
        container.add_item(_make_separator(visible=True, large=False))
        container.add_item(discord.ui.TextDisplay(_session_summary(self.state)))
        container.add_item(_make_separator(visible=True, large=False))

        # Row 0: Multi-choice Language dropdown (pick up to 4 languages!)
        selected_langs = set(_normalize_languages(self.state.get("languages", self.state.get("language", ["any"]))))
        lang_sel = discord.ui.Select(
            placeholder="Pick 1–4 language(s)...",
            min_values=1,
            max_values=min(4, len(LANGUAGES)),
            options=[
                discord.SelectOption(
                    label=lbl,
                    value=val,
                    description=desc,
                    emoji=em,
                    default=(val in selected_langs),
                )
                for val, lbl, desc, em in LANGUAGES
            ],
        )

        async def _on_lang(inter: discord.Interaction):
            self.state["languages"] = _normalize_languages(lang_sel.values)
            self.rebuild()
            await inter.response.edit_message(view=self)

        lang_sel.callback = _on_lang
        r_lang = discord.ui.ActionRow()
        r_lang.add_item(lang_sel)
        container.add_item(r_lang)

        # Row 1: Genre / Vibe dropdown
        genre_sel = discord.ui.Select(
            placeholder="Pick a genre / vibe...",
            options=[
                discord.SelectOption(
                    label=lbl,
                    value=val,
                    description=desc,
                    emoji=em,
                    default=(self.state.get("genre", "any") == val),
                )
                for val, lbl, desc, em in GENRES
            ],
        )

        async def _on_genre(inter: discord.Interaction):
            self.state["genre"] = genre_sel.values[0]
            self.rebuild()
            await inter.response.edit_message(view=self)

        genre_sel.callback = _on_genre
        r_genre = discord.ui.ActionRow()
        r_genre.add_item(genre_sel)
        container.add_item(r_genre)

        # Row 2: Era / Style dropdown
        style_sel = discord.ui.Select(
            placeholder="Pick an era or version...",
            options=[
                discord.SelectOption(
                    label=lbl,
                    value=val,
                    description=desc,
                    emoji=em,
                    default=(self.state.get("style", "any") == val),
                )
                for val, lbl, desc, em in STYLES
            ],
        )

        async def _on_style(inter: discord.Interaction):
            self.state["style"] = style_sel.values[0]
            self.rebuild()
            await inter.response.edit_message(view=self)

        style_sel.callback = _on_style
        r_style = discord.ui.ActionRow()
        r_style.add_item(style_sel)
        container.add_item(r_style)

        # Row 3: Artist & QoL toggles
        r_qol = discord.ui.ActionRow()
        artist_btn = discord.ui.Button(label="Artist", emoji=EMOJI["search"], style=discord.ButtonStyle.primary)
        size_btn = discord.ui.Button(label=f"Size: {self.state.get('size', 10)}", style=discord.ButtonStyle.secondary)
        auto_on = bool(self.state.get("autoplay", True))
        auto_btn = discord.ui.Button(
            label=f"Autoplay: {'On' if auto_on else 'Off'}",
            emoji=EMOJI["autoplay"],
            style=discord.ButtonStyle.success if auto_on else discord.ButtonStyle.secondary,
        )
        rep = bool(self.state.get("replace", True))
        mode_btn = discord.ui.Button(
            label="Replace Queue" if rep else "Append Queue",
            style=discord.ButtonStyle.secondary,
        )
        fx_val = self.state.get("fx")
        fx_btn = discord.ui.Button(
            label=f"FX: {fx_val.title() if fx_val else 'Off'}",
            emoji=EMOJI["settings"],
            style=discord.ButtonStyle.primary if fx_val else discord.ButtonStyle.secondary,
        )

        async def _artist(inter): await inter.response.send_modal(_ArtistModal(self))

        async def _size(inter):
            cur = self.state.get("size", 10)
            idx = SIZE_CYCLE.index(cur) if cur in SIZE_CYCLE else 1
            self.state["size"] = SIZE_CYCLE[(idx + 1) % len(SIZE_CYCLE)]
            self.rebuild()
            await inter.response.edit_message(view=self)

        async def _auto(inter):
            self.state["autoplay"] = not self.state.get("autoplay", True)
            self.rebuild()
            await inter.response.edit_message(view=self)

        async def _mode(inter):
            self.state["replace"] = not self.state.get("replace", True)
            self.rebuild()
            await inter.response.edit_message(view=self)

        async def _fx(inter):
            cur = self.state.get("fx")
            idx = FX_CYCLE.index(cur) if cur in FX_CYCLE else 0
            self.state["fx"] = FX_CYCLE[(idx + 1) % len(FX_CYCLE)]
            self.rebuild()
            await inter.response.edit_message(view=self)

        artist_btn.callback, size_btn.callback, auto_btn.callback, mode_btn.callback, fx_btn.callback = (
            _artist, _size, _auto, _mode, _fx
        )
        for b in (artist_btn, size_btn, auto_btn, mode_btn, fx_btn):
            r_qol.add_item(b)
        container.add_item(r_qol)

        # Row 4: Action buttons
        r_act = discord.ui.ActionRow()
        start_btn = discord.ui.Button(label="Start Session", emoji=EMOJI["playbuttton"], style=discord.ButtonStyle.success)
        surprise_btn = discord.ui.Button(label="Surprise Me", emoji=EMOJI["sparkle_anim"], style=discord.ButtonStyle.primary)
        save_btn = discord.ui.Button(label="Save Default", emoji=EMOJI["heart"], style=discord.ButtonStyle.secondary)
        reset_btn = discord.ui.Button(label="Reset", emoji=EMOJI["refresh_anim"], style=discord.ButtonStyle.secondary)
        close_btn = discord.ui.Button(label="Close", emoji=EMOJI["cross"], style=discord.ButtonStyle.danger)

        async def _start(inter):
            await _launch_session(inter, dict(self.state), self)

        async def _surprise(inter):
            lang_pool = [k for k, *_ in LANGUAGES if k != "any"]
            pick = {
                "languages": random.sample(lang_pool, k=random.choice((1, 2))),
                "genre": random.choice([k for k, *_ in GENRES if k != "any"]),
                "style": random.choice([k for k, *_ in STYLES]),
                "artists": "",
                "size": self.state.get("size", 10),
                "autoplay": True,
                "replace": bool(self.state.get("replace", True)),
                "fx": self.state.get("fx"),
            }
            await _launch_session(inter, pick, self, update_state_on_success=True)

        async def _save(inter):
            _save_user_preset(self.author_id, self.state)
            await inter.response.send_message(
                f"{EMOJI['check']} Saved this session as your personal default! Next time you run `/session`, it'll load right up.",
                ephemeral=True,
            )

        async def _reset(inter):
            self.state = {
                "languages": ["any"],
                "genre": "any",
                "style": "any",
                "artists": "",
                "size": 10,
                "autoplay": True,
                "replace": True,
                "fx": None,
            }
            self.rebuild()
            await inter.response.edit_message(view=self)

        async def _close(inter):
            done = discord.ui.LayoutView(timeout=None)
            dc = discord.ui.Container(accent_colour=None)
            dc.add_item(discord.ui.TextDisplay(f"{EMOJI['cross']} Session curator closed."))
            done.add_item(dc)
            await inter.response.edit_message(view=done)
            self.stop()

        start_btn.callback, surprise_btn.callback, save_btn.callback, reset_btn.callback, close_btn.callback = (
            _start, _surprise, _save, _reset, _close
        )
        for b in (start_btn, surprise_btn, save_btn, reset_btn, close_btn):
            r_act.add_item(b)
        container.add_item(r_act)

        self.add_item(container)


@bot.command(name="session", aliases=["vibe", "mix", "dj"])
@commands.guild_only()
async def session_cmd(ctx, *, artist: str = None):
    """Open the interactive Music Session Curator (artist, genre, language & QoL)."""
    await _defer_if_slash(ctx)
    state = _default_state(ctx.author.id)
    if artist and artist.strip():
        state["artists"] = artist.strip()[:200]
    view = SessionView(ctx.author.id, initial_state=state)
    view.message = await ctx.send(view=view)
