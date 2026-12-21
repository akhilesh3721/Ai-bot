import aiohttp
import asyncio
import re
import discord
import wavelink
from PIL import Image, ImageDraw, ImageFont
from io import BytesIO

from ..config import EMOJI
from .player import CARD_HEIGHT, CARD_WIDTH, LuffyPlayer, format_duration, track_requester
from .settings import guild_effect, guild_speed, now_playing_views, save_songrequest_channels, songrequest_channels


CARD_UPDATE_INTERVAL = 10  # seconds between progress/time-remaining refreshes on the live card
now_playing_update_tasks = {}  # guild_id -> asyncio.Task

def _load_font(size, bold=True):
    """Tries a few common system font paths, falls back to PIL's ugly-but-guaranteed default."""
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()

_ARTWORK_CACHE = {}  # url -> PIL.Image or None (failed); small FIFO cache
_ARTWORK_CACHE_LIMIT = 64
_ARTWORK_TIMEOUT = aiohttp.ClientTimeout(total=3, connect=1.5, sock_read=2)


def _cache_artwork(url, image):
    if len(_ARTWORK_CACHE) >= _ARTWORK_CACHE_LIMIT and url not in _ARTWORK_CACHE:
        _ARTWORK_CACHE.pop(next(iter(_ARTWORK_CACHE)), None)
    _ARTWORK_CACHE[url] = image


async def _fetch_artwork(url):
    if not url:
        return None
    if url in _ARTWORK_CACHE:
        cached = _ARTWORK_CACHE[url]
        return cached.copy() if cached is not None else None
    try:
        async with aiohttp.ClientSession(timeout=_ARTWORK_TIMEOUT) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    _cache_artwork(url, None)
                    return None
                data = await resp.read()
        image = Image.open(BytesIO(data)).convert("RGB")
        _cache_artwork(url, image)
        return image.copy()
    except Exception as e:
        print(f"Failed to fetch artwork: {e}")
        _cache_artwork(url, None)
        return None

def _truncate_text(draw, text, font, max_width):
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "...", font=font) > max_width:
        text = text[:-1]
    return text + "..." if text else "..."

def _chip(draw, x, y, text, font, fill=(255, 255, 255, 40)):
    """Rounded pill with text; returns the x where the next chip should start."""
    w = int(draw.textlength(text, font=font)) + 20
    draw.rounded_rectangle([x, y, x + w, y + 24], radius=12, fill=fill)
    draw.text((x + 10, y + 4), text, font=font, fill=(240, 240, 245, 240))
    return x + w + 8

def _detail_chips(player):
    chips = []
    if player is None:
        return chips
    chips.append(f"Vol {int(player.volume)}%")
    if player.queue.mode == wavelink.QueueMode.loop:
        chips.append("Loop on")
    effect = guild_effect[player.guild.id]
    if effect:
        chips.append(effect.title())
    speed = guild_speed[player.guild.id]
    if speed != 1.0:
        chips.append(f"{speed:g}x")
    chips.append(f"{len(player.queue)} in queue")
    if player.paused:
        chips.append("Paused")
    return chips

async def generate_now_playing_card(track, position_ms, requester, player=None):
    """Full-bleed blurred-artwork card: art, title/artist, status chips, progress with elapsed / remaining."""
    from PIL import ImageFilter, ImageEnhance

    card = Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT), (20, 18, 22))
    art = await _fetch_artwork(getattr(track, "artwork", None))

    if art:
        scale = max(CARD_WIDTH / art.width, CARD_HEIGHT / art.height)
        bg = art.resize((int(art.width * scale), int(art.height * scale)))
        left = (bg.width - CARD_WIDTH) // 2
        top = (bg.height - CARD_HEIGHT) // 2
        bg = bg.crop((left, top, left + CARD_WIDTH, top + CARD_HEIGHT))
        bg = bg.filter(ImageFilter.GaussianBlur(18))
        bg = ImageEnhance.Brightness(bg).enhance(0.45)
        card.paste(bg, (0, 0))

    draw = ImageDraw.Draw(card, "RGBA")

    thumb_size = CARD_HEIGHT - 50
    thumb_x, thumb_y = 25, 25
    if art:
        thumb = art.resize((thumb_size, thumb_size))
        mask = Image.new("L", (thumb_size, thumb_size), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, thumb_size, thumb_size], radius=14, fill=255)
        card.paste(thumb, (thumb_x, thumb_y), mask)
    else:
        draw.rounded_rectangle(
            [thumb_x, thumb_y, thumb_x + thumb_size, thumb_y + thumb_size], radius=14, fill=(60, 60, 70, 255)
        )

    label_font = _load_font(13)
    title_font = _load_font(28)
    sub_font = _load_font(17, bold=False)
    chip_font = _load_font(12, bold=False)
    time_font = _load_font(15, bold=False)
    time_bold = _load_font(15)

    text_x = thumb_x + thumb_size + 25
    text_width = CARD_WIDTH - text_x - 25

    # Header: status label left, requester right
    status = "PAUSED" if (player is not None and player.paused) else "NOW PLAYING"
    draw.text((text_x, 24), status, font=label_font, fill=(88, 191, 122, 255))
    footer = _truncate_text(draw, f"requested by {requester}", time_font, text_width // 2)
    footer_w = draw.textlength(footer, font=time_font)
    draw.text((text_x + text_width - footer_w, 23), footer, font=time_font, fill=(200, 200, 210, 220))

    title = _truncate_text(draw, track.title, title_font, text_width)
    draw.text((text_x, 46), title, font=title_font, fill=(255, 255, 255, 255))

    subtitle = getattr(track, "author", None) or ""
    if subtitle:
        subtitle = _truncate_text(draw, subtitle, sub_font, text_width)
        draw.text((text_x, 84), subtitle, font=sub_font, fill=(210, 210, 220, 230))

    # Chips row (volume / loop / effect / queue size)
    chip_x = text_x
    for text in _detail_chips(player):
        if chip_x + draw.textlength(text, font=chip_font) + 28 > text_x + text_width:
            break
        chip_x = _chip(draw, chip_x, 124, text, chip_font)

    # Progress bar
    bar_y = CARD_HEIGHT - 70
    bar_height = 8
    duration_ms = track.length or 1
    is_stream = bool(getattr(track, "is_stream", False))
    position_ms = max(0, min(position_ms, duration_ms))
    progress = 1.0 if is_stream else position_ms / duration_ms
    draw.rounded_rectangle([text_x, bar_y, text_x + text_width, bar_y + bar_height], radius=4, fill=(255, 255, 255, 60))
    filled_width = int(text_width * progress)
    if filled_width > 0:
        draw.rounded_rectangle([text_x, bar_y, text_x + filled_width, bar_y + bar_height], radius=4, fill=(88, 191, 122, 255))
    knob_x = text_x + filled_width
    draw.ellipse([knob_x - 7, bar_y - 3, knob_x + 7, bar_y + 11], fill=(255, 255, 255, 255))

    # Times: elapsed left, remaining centre-right, total right
    ty = bar_y + 22
    draw.text((text_x, ty), format_duration(position_ms), font=time_bold, fill=(255, 255, 255, 240))
    if is_stream:
        remaining_text = "LIVE"
    else:
        remaining_text = f"-{format_duration(duration_ms - position_ms)} left"
    rem_w = draw.textlength(remaining_text, font=time_font)
    draw.text((text_x + (text_width - rem_w) / 2, ty), remaining_text, font=time_font, fill=(88, 191, 122, 255))
    total_text = format_duration(duration_ms)
    total_w = draw.textlength(total_text, font=time_font)
    draw.text((text_x + text_width - total_w, ty), total_text, font=time_font, fill=(200, 200, 210, 220))

    buffer = BytesIO()
    card.convert("RGB").save(buffer, format="PNG")
    buffer.seek(0)
    return buffer

def track_link(track, limit=100):
    """`[Title](uri)` with markdown-hostile brackets neutralised, or a plain title when there is no URL."""
    title = str(getattr(track, "title", None) or "Unknown").replace("[", "(").replace("]", ")")
    if limit and len(title) > limit:
        title = title[: max(0, limit - 1)] + "…"
    uri = getattr(track, "uri", None)
    if isinstance(uri, str) and uri.strip():
        return f"[{title}]({uri.strip()})"
    return title


def clean_author(author):
    """Groove-style artist cleanup: drop YouTube's trailing '- Topic'."""
    text = re.sub(r"\s*-\s*Topic\s*$", "", str(author or ""), flags=re.IGNORECASE).strip()
    return text or "Unknown Artist"


def progress_bar(position_ms, duration_ms, size=15):
    """Groove-Music style text progress bar: `▬▬▬🔘▬▬▬▬▬▬`. Always `size` symbols wide."""
    size = max(3, int(size))
    bar, knob = "▬", "🔘"
    try:
        position_ms = max(0, int(position_ms or 0))
        duration_ms = int(duration_ms or 0)
    except (TypeError, ValueError):
        position_ms, duration_ms = 0, 0
    if duration_ms <= 0:
        return knob + bar * (size - 1)
    ratio = min(1.0, position_ms / duration_ms)
    filled = min(size - 1, max(0, int(round((size - 1) * ratio))))
    return bar * filled + knob + bar * (size - filled - 1)


def _clock(ms):
    ms = max(0, int(ms or 0))
    return format_duration(ms) if ms else "0:00"


def build_now_playing_embeds(player: LuffyPlayer, track):
    """Two Groove-Music styled cards: (1) Now Playing with the generated artwork card plus the
    quoted info/progress block, (2) Controls with live status + Up Next. MusicControlView attaches
    the buttons to the second one."""
    author = clean_author(getattr(track, "author", None))
    requester = str(track_requester(track) or "Autoplay")
    length = getattr(track, "length", 0) or 0
    position = getattr(player, "position", 0) or 0
    is_stream = bool(getattr(track, "is_stream", False))
    if is_stream:
        duration_text, progress = "Live", f"`{progress_bar(position, length)}` `{_clock(position)}`"
    elif length:
        duration_text = format_duration(length)
        progress = f"`{progress_bar(position, length)}` `{_clock(position)} / {duration_text}`"
    else:
        duration_text, progress = "Unknown", f"`{progress_bar(position, length)}` `{_clock(position)}`"

    lines = [
        f"### {track_link(track)}",
        f"> - **Author:** {author}",
        f"> - **Duration:** `{duration_text}`",
        f"> - **Requester:** {requester}",
        f"> - **Progress:** {progress}",
    ]
    if player.paused:
        lines.append("> - **State:** `Paused`")
    card = discord.Embed(
        title=f"{EMOJI['vinyl']} Now Playing",
        description="\n".join(lines)[:4000],
        color=discord.Color.orange() if player.paused else discord.Color.green(),
    )
    card.set_image(url="attachment://now_playing.png")

    loop_on = player.queue.mode == wavelink.QueueMode.loop
    autoplay_on = player.autoplay == wavelink.AutoPlayMode.enabled
    effect = guild_effect[player.guild.id]
    bits = [
        f"**Volume** `{int(player.volume)}%`",
        f"**Loop** `{'On' if loop_on else 'Off'}`",
        f"**Autoplay** `{'On' if autoplay_on else 'Off'}`",
    ]
    if effect:
        bits.append(f"**Effect** `{effect.title()}`")
    if player.paused:
        bits.insert(0, "**Paused**")
    controls = discord.Embed(
        title=f"{EMOJI['settings']} Controls",
        description=" • ".join(bits)[:4000],
        color=discord.Color.blurple(),
    )
    upcoming = list(player.queue)[:3]
    if upcoming:
        more = len(player.queue) - len(upcoming)
        value = "\n".join(
            f"**`{i + 1}` | {track_link(t, 60)} - `{format_duration(getattr(t, 'length', 0) or 0)}`**"
            for i, t in enumerate(upcoming)
        )
        if more > 0:
            value += f"\n-# +{more} more queued"
        controls.add_field(name="Up Next", value=value[:1024], inline=False)
    elif autoplay_on:
        controls.add_field(name="Up Next", value="Autoplay will pick something similar.", inline=False)
    return [card, controls]

def cancel_now_playing_updates(guild_id):
    task = now_playing_update_tasks.pop(guild_id, None)
    if task:
        task.cancel()

async def _render_card_edit(view, player, interaction=None):
    """Rebuilds the card image + both embeds for whatever is playing right now and edits the live message.
    When an interaction is supplied the edit is sent as its original-response edit so deferred
    component interactions are always completed."""
    track = player.current
    if not track or not view or (interaction is None and not view.message):
        return False
    buffer = await generate_now_playing_card(track, player.position, track_requester(track), player)
    if getattr(player, "current", None) is not track:
        return False  # the track changed while the artwork/card was rendering
    view.sync(player)
    file = discord.File(buffer, filename="now_playing.png")
    embeds = build_now_playing_embeds(player, track)
    if interaction is not None:
        try:
            await interaction.edit_original_response(embeds=embeds, view=view, attachments=[file])
        except Exception:
            # Fall back to a normal message edit when the interaction token is no longer usable.
            if view.message:
                file = discord.File(BytesIO(buffer.getvalue()), filename="now_playing.png")
                await view.message.edit(embeds=embeds, view=view, attachments=[file])
            else:
                raise
    else:
        await view.message.edit(embeds=embeds, view=view, attachments=[file])
    return True

async def refresh_now_playing(player: LuffyPlayer, interaction=None):
    """Immediate refresh (used by buttons after toggling loop/autoplay/pause). Returns True on success."""
    try:
        return await _render_card_edit(now_playing_views.get(player.guild.id), player, interaction=interaction)
    except Exception as e:
        print(f"[Music] refresh_now_playing failed: {e!r}")
        return False

def schedule_now_playing_updates(player: LuffyPlayer):
    """Keeps the card's progress bar accurate by periodically regenerating and re-uploading it.
    Survives transient errors (autoplay swapping tracks, rate limits) instead of silently dying."""
    guild_id = player.guild.id
    cancel_now_playing_updates(guild_id)

    async def _updater():
        failures = 0
        expected = player.current
        while True:
            await asyncio.sleep(CARD_UPDATE_INTERVAL)
            if player.paused:
                continue  # paused: nothing moves, the pause button re-schedules us anyway
            if not player.playing or not player.current or player.current is not expected:
                return  # track ended/changed - the next track_start schedules a fresh updater
            try:
                await _render_card_edit(now_playing_views.get(guild_id), player)
                failures = 0
            except discord.NotFound:
                return  # card was deleted
            except Exception as e:
                failures += 1
                print(f"[Music] card refresh failed ({failures}/3): {e!r}")
                if failures >= 3:
                    return

    task = asyncio.create_task(_updater())
    now_playing_update_tasks[guild_id] = task

    def _done(_task):
        if now_playing_update_tasks.get(guild_id) is _task:
            now_playing_update_tasks.pop(guild_id, None)

    task.add_done_callback(_done)

async def disable_now_playing(guild_id):
    """Cancels the live updater and disables controls on the current now-playing card.
    Keeps the view tracked so the next track's card deletes this one instead of leaving it behind."""
    cancel_now_playing_updates(guild_id)
    view = now_playing_views.get(guild_id)
    if not view or getattr(view, "_now_playing_disabled", False):
        return
    view._now_playing_disabled = True
    for child in getattr(view, "controls", []):
        child.disabled = True
    if getattr(view, "message", None):
        try:
            await view.message.edit(view=view)
        except Exception:
            pass
    try:
        view.stop()
    except Exception:
        pass

async def send_now_playing(player: LuffyPlayer, track):
    """Posts the two-card now-playing message (card + controls). Always builds a FRESH control view
    so a previous Stop/disabled state can never leak into the next track, and only deletes the old
    message after the new one is safely posted."""
    from .views import MusicControlView  # lazy: views.py imports this module
    guild_id = player.guild.id
    channel = player.home
    if not channel:
        return

    # Normalise event-decoded copies of the current track to the original Playable (keeps requester extras).
    current = getattr(player, "current", None)
    if current is not None and current is not track:
        try:
            same = bool(getattr(current, "encoded", None)) and current.encoded == getattr(track, "encoded", None)
        except Exception:
            same = False
        if not same:
            return  # a newer track replaced this one before we started rendering
        track = current

    card_buffer = await generate_now_playing_card(track, player.position, track_requester(track), player)
    card_bytes = card_buffer.getvalue()
    embeds = build_now_playing_embeds(player, track)

    # The track can change while the artwork/card is being generated; don't overwrite a newer card.
    if getattr(player, "current", None) is not track:
        return

    view = MusicControlView(guild_id)
    view.sync(player)
    old_view = now_playing_views.get(guild_id)

    def _new_file():
        return discord.File(BytesIO(card_bytes), filename="now_playing.png")

    sr = songrequest_channels.get(guild_id)
    if sr and sr.get("channel_id") == getattr(channel, "id", None):
        msg = None
        try:
            msg = await channel.fetch_message(sr["message_id"])
            await msg.edit(embeds=embeds, view=view, attachments=[_new_file()])
        except Exception as e:
            print(f"[Music] songrequest now-playing edit failed, sending a new one: {e!r}")
            try:
                msg = await channel.send(embeds=embeds, view=view, file=_new_file())
                sr["message_id"] = msg.id
                save_songrequest_channels()
            except Exception as e2:
                print(f"[Music] Failed to send songrequest now-playing card: {e2!r}")
                return
        view.message = msg
        now_playing_views[guild_id] = view
        if old_view and old_view is not view:
            if old_view.message and msg and old_view.message.id != msg.id:
                try:
                    await old_view.message.delete()
                except Exception:
                    pass
            try:
                old_view.stop()
            except Exception:
                pass
        schedule_now_playing_updates(player)
        return

    try:
        msg = await channel.send(embeds=embeds, view=view, file=_new_file())
    except Exception as e:
        print(f"[Music] Failed to send now-playing card: {e!r}")
        return
    view.message = msg
    now_playing_views[guild_id] = view
    if old_view and old_view is not view:
        if old_view.message and old_view.message.id != msg.id:
            try:
                await old_view.message.delete()
            except Exception:
                pass
        try:
            old_view.stop()
        except Exception:
            pass
    schedule_now_playing_updates(player)
