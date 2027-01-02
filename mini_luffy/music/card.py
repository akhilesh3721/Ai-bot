import aiohttp
import asyncio
import colorsys
import hashlib
import math
import re
import discord
import wavelink
from io import BytesIO
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from ..config import EMOJI
from ..embeds import ACCENT_MUTED, ACCENT_MUSIC, ACCENT_PAUSED, meter_bar, safe_md_link
from .player import (
    CARD_HEIGHT,
    CARD_WIDTH,
    LuffyPlayer,
    format_duration,
    queue_duration_ms,
    source_label,
    track_requester,
)
from .settings import (
    auto_lyrics_enabled,
    autoplay_enabled,
    controls_visible,
    fairplay_enabled,
    guild_effect,
    guild_pitch,
    guild_speed,
    now_playing_views,
    persistent_247,
    save_songrequest_channels,
    songrequest_channels,
)


CARD_UPDATE_INTERVAL = 20  # seconds between progress refreshes (keeps event loop & Discord edits light)
now_playing_update_tasks = {}  # guild_id -> asyncio.Task
_DEFAULT_ACCENT = (29, 185, 84)  # Studio Emerald
_PAUSED_ACCENT = (245, 166, 35)   # Warm Amber
_LIVE_ACCENT = (239, 68, 68)      # Broadcast Red
_ENDED_ACCENT = (110, 118, 134)   # Muted Slate

# Track URL -> (PIL.Image or None, accent_rgb)
_ARTWORK_CACHE = {}
_ARTWORK_CACHE_LIMIT = 64
_ARTWORK_MAX_BYTES = 5 * 1024 * 1024
_ARTWORK_TIMEOUT = aiohttp.ClientTimeout(total=3, connect=1.5, sock_read=2)
_ARTWORK_SESSION: aiohttp.ClientSession | None = None
_ARTWORK_SESSION_CREATED_AT: float = 0.0
_ARTWORK_SESSION_MAX_AGE: float = 6 * 3600
_send_np_locks: dict[int, asyncio.Lock] = {}
# Track key -> accent_rgb so embed builder matches the generated PNG without refetching
_TRACK_ACCENT_CACHE = {}
_TRACK_ACCENT_CACHE_LIMIT = 128


def _load_font(size, bold=True):
    """Loads crisp DejaVu/Liberation sans fonts; falls back to Pillow default."""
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


def _sanitize_text(text):
    """Keep printable Latin/punctuation/common symbols so DejaVu never draws ugly tofu boxes."""
    cleaned = []
    for ch in str(text or ""):
        code = ord(ch)
        if ch in ("\n", "\r", "\t"):
            cleaned.append(" ")
        elif 32 <= code <= 0x024F or code in (0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2026, 0x221E):
            cleaned.append(ch)
        elif code in (0x266A, 0x266B):  # ♪ ♫
            cleaned.append(ch)
    result = re.sub(r"\s+", " ", "".join(cleaned)).strip()
    return result or "Unknown"


def extract_dominant_color(image):
    """Pick a vibrant, readable accent RGB from album art for the Studio Glass theme."""
    if image is None:
        return _DEFAULT_ACCENT
    try:
        small = image.convert("RGB").resize((36, 36), Image.Resampling.BILINEAR)
        pixels = list(small.getdata())
        best_r = best_g = best_b = 0.0
        total_w = 0.0
        for r, g, b in pixels:
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            if v < 0.16 or v > 0.96 or s < 0.18:
                continue
            weight = (s ** 1.6) * (0.4 + v)
            best_r += r * weight
            best_g += g * weight
            best_b += b * weight
            total_w += weight
        if total_w <= 0:
            return _DEFAULT_ACCENT
        avg_r, avg_g, avg_b = best_r / total_w, best_g / total_w, best_b / total_w
        h, s, v = colorsys.rgb_to_hsv(avg_r / 255.0, avg_g / 255.0, avg_b / 255.0)
        # Boost vibrancy slightly and keep brightness readable on dark glass.
        s = max(0.55, min(0.88, s * 1.15))
        v = max(0.76, min(0.96, v))
        nr, ng, nb = colorsys.hsv_to_rgb(h, s, v)
        return (int(nr * 255), int(ng * 255), int(nb * 255))
    except Exception:
        return _DEFAULT_ACCENT


def _mix(rgb_a, rgb_b, t):
    t = max(0.0, min(1.0, float(t)))
    return (
        int(rgb_a[0] + (rgb_b[0] - rgb_a[0]) * t),
        int(rgb_a[1] + (rgb_b[1] - rgb_a[1]) * t),
        int(rgb_a[2] + (rgb_b[2] - rgb_a[2]) * t),
    )


def _track_key(track):
    return str(getattr(track, "encoded", None) or getattr(track, "uri", None) or getattr(track, "title", ""))


def _cache_track_accent(key, accent):
    if not key:
        return
    if key in _TRACK_ACCENT_CACHE:
        _TRACK_ACCENT_CACHE.pop(key, None)
    elif len(_TRACK_ACCENT_CACHE) >= _TRACK_ACCENT_CACHE_LIMIT:
        _TRACK_ACCENT_CACHE.pop(next(iter(_TRACK_ACCENT_CACHE)), None)
    _TRACK_ACCENT_CACHE[key] = accent


def get_track_accent_rgb(track):
    """Cached RGB accent for a track (falls back to Studio Emerald)."""
    return _TRACK_ACCENT_CACHE.get(_track_key(track), _DEFAULT_ACCENT)


def _cache_artwork(url, image, accent):
    if url in _ARTWORK_CACHE:
        _ARTWORK_CACHE.pop(url, None)
    elif len(_ARTWORK_CACHE) >= _ARTWORK_CACHE_LIMIT:
        _ARTWORK_CACHE.pop(next(iter(_ARTWORK_CACHE)), None)
    _ARTWORK_CACHE[url] = (image, accent)


def _get_artwork_session():
    global _ARTWORK_SESSION, _ARTWORK_SESSION_CREATED_AT
    import time as _t
    now = _t.monotonic()
    stale = _ARTWORK_SESSION is not None and (now - _ARTWORK_SESSION_CREATED_AT) >= _ARTWORK_SESSION_MAX_AGE
    if _ARTWORK_SESSION is None or _ARTWORK_SESSION.closed or stale:
        old = _ARTWORK_SESSION
        if old is not None and not old.closed:
            try:
                from .player import spawn_bg_task
                spawn_bg_task(old.close())
            except Exception:
                pass
        try:
            connector = aiohttp.TCPConnector(limit=16, ttl_dns_cache=300, keepalive_timeout=30, enable_cleanup_closed=True)
            _ARTWORK_SESSION = aiohttp.ClientSession(timeout=_ARTWORK_TIMEOUT, connector=connector)
        except Exception:
            _ARTWORK_SESSION = aiohttp.ClientSession(timeout=_ARTWORK_TIMEOUT)
        _ARTWORK_SESSION_CREATED_AT = now
    return _ARTWORK_SESSION


def _decode_artwork(data):
    image = Image.open(BytesIO(data)).convert("RGB")
    accent = extract_dominant_color(image)
    return image, accent


async def _fetch_artwork(url):
    """Fetch album art and its dominant accent color. Returns (PIL.Image | None, rgb_tuple)."""
    if not url:
        return None, _DEFAULT_ACCENT
    if url in _ARTWORK_CACHE:
        cached, accent = _ARTWORK_CACHE.pop(url)
        _ARTWORK_CACHE[url] = (cached, accent)
        return (cached.copy() if cached is not None else None), accent
    try:
        session = _get_artwork_session()
        async with session.get(url) as resp:
            if resp.status != 200:
                return None, _DEFAULT_ACCENT
            cl = getattr(resp, "content_length", None)
            if cl and cl > _ARTWORK_MAX_BYTES:
                return None, _DEFAULT_ACCENT
            data = await resp.content.read(_ARTWORK_MAX_BYTES + 1)
            if len(data) > _ARTWORK_MAX_BYTES:
                return None, _DEFAULT_ACCENT
        image, accent = await asyncio.to_thread(_decode_artwork, data)
        _cache_artwork(url, image, accent)
        return image.copy(), accent
    except Exception as e:
        print(f"Failed to fetch artwork: {e}")
        return None, _DEFAULT_ACCENT


def _truncate_text(draw, text, font, max_width):
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return (text + "…") if text else "…"


def _chip(draw, x, y, text, font, fill=(255, 255, 255, 28), border=(255, 255, 255, 48), text_fill=(242, 244, 248, 245)):
    """Crisp rounded glass pill; returns the next x position."""
    tw = draw.textlength(text, font=font)
    w = int(tw) + 20
    h = 24
    draw.rounded_rectangle([x, y, x + w, y + h], radius=12, fill=fill, outline=border, width=1)
    draw.text((x + 10, y + 5), text, font=font, fill=text_fill)
    return x + w + 8


def _detail_chips(player, ended=False):
    chips = []
    if player is None:
        return chips
    guild = getattr(player, "guild", None)
    gid = getattr(guild, "id", None)
    chips.append((f"VOL {int(player.volume or 0)}%", False))
    mode = getattr(getattr(player, "queue", None), "mode", None)
    if mode == wavelink.QueueMode.loop:
        chips.append(("LOOP TRACK", True))
    elif mode == wavelink.QueueMode.loop_all:
        chips.append(("LOOP QUEUE", True))
    if not ended and getattr(player, "autoplay", None) == wavelink.AutoPlayMode.enabled:
        chips.append(("AUTOPLAY", True))
    if gid is not None:
        if persistent_247.get(gid):
            chips.append(("24/7", True))
        if fairplay_enabled.get(gid):
            chips.append(("FAIRPLAY", True))
        effect = guild_effect.get(gid)
        if effect:
            chips.append((effect.upper(), True))
        speed = guild_speed.get(gid, 1.0)
        if speed and speed != 1.0:
            chips.append((f"{speed:g}x", True))
        pitch = guild_pitch.get(gid, 0.0)
        if pitch:
            chips.append((f"{pitch:+.1f}st", True))
    qlen = len(getattr(player, "queue", ()) or ())
    if qlen > 0:
        chips.append((f"{qlen} UP NEXT", False))
    return chips


def _waveform_heights(seed_text, count=52):
    """Deterministic acoustic waveform fingerprint unique to every track."""
    digest = hashlib.sha256(seed_text.encode("utf-8", errors="ignore")).digest()
    heights = []
    for i in range(count):
        # Smooth musical envelope: lower at edges, energetic through the chorus
        env = 0.35 + 0.65 * math.sin((i + 0.5) / count * math.pi)
        raw = digest[i % len(digest)] / 255.0
        raw2 = digest[(i * 7 + 3) % len(digest)] / 255.0
        val = env * (0.38 + 0.62 * (0.65 * raw + 0.35 * raw2))
        heights.append(max(0.18, min(1.0, val)))
    return heights


def _draw_vinyl_disc(canvas, center_x, center_y, radius, accent_rgb, paused=False):
    """Draw a glossy vinyl record with micro-grooves, specular sheen, and color-matched center label."""
    size = radius * 2 + 8
    vinyl = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    vd = ImageDraw.Draw(vinyl, "RGBA")
    cx = cy = size // 2

    # Soft shadow
    vd.ellipse([cx - radius + 3, cy - radius + 4, cx + radius + 3, cy + radius + 4], fill=(0, 0, 0, 110))
    # Outer dark vinyl body
    vd.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(16, 17, 21, 255), outline=(65, 68, 78, 170), width=1)
    # Concentric micro-grooves
    for step in range(radius - 10, int(radius * 0.42), -6):
        alpha = 40 if (step % 12 == 0) else 22
        vd.ellipse([cx - step, cy - step, cx + step, cy + step], outline=(255, 255, 255, alpha), width=1)
    # Subtle diagonal specular highlight wedges
    sheen = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shd = ImageDraw.Draw(sheen, "RGBA")
    shd.pieslice([cx - radius + 3, cy - radius + 3, cx + radius - 3, cy + radius - 3], 298, 336, fill=(255, 255, 255, 20))
    shd.pieslice([cx - radius + 3, cy - radius + 3, cx + radius - 3, cy + radius - 3], 118, 156, fill=(255, 255, 255, 14))
    sheen = sheen.filter(ImageFilter.GaussianBlur(2))
    vinyl.alpha_composite(sheen)
    # Center label matched to album accent
    lbl_r = int(radius * 0.36)
    label_color = (*_mix(accent_rgb, (24, 24, 30), 0.22 if not paused else 0.48), 255)
    vd.ellipse([cx - lbl_r, cy - lbl_r, cx + lbl_r, cy + lbl_r], fill=label_color, outline=(255, 255, 255, 95), width=2)
    inner_r = int(lbl_r * 0.62)
    vd.ellipse([cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r], outline=(0, 0, 0, 75), width=1)
    # Spindle hole
    hole_r = max(4, int(radius * 0.08))
    vd.ellipse([cx - hole_r, cy - hole_r, cx + hole_r, cy + hole_r], fill=(18, 18, 22, 255), outline=(255, 255, 255, 85), width=1)

    canvas.alpha_composite(vinyl, (int(center_x - cx), int(center_y - cy)))


def _draw_fallback_sleeve(size, accent_rgb):
    """Stylish studio fallback sleeve when a track has no artwork."""
    sleeve = Image.new("RGBA", (size, size), (24, 24, 34, 255))
    sd = ImageDraw.Draw(sleeve, "RGBA")
    for y in range(size):
        t = y / max(1, size - 1)
        c = _mix(_mix(accent_rgb, (28, 26, 40), 0.55), (14, 15, 22), t)
        sd.line([(0, y), (size, y)], fill=(*c, 255))
    cx, cy = size // 2, size // 2
    for r in (int(size * 0.36), int(size * 0.28), int(size * 0.20)):
        sd.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 255, 255, 48), width=2)
    note_font = _load_font(int(size * 0.32), bold=True)
    text = "♪"
    bbox = sd.textbbox((0, 0), text, font=note_font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    sd.text((cx - tw / 2, cy - th / 2 - bbox[1]), text, font=note_font, fill=(255, 255, 255, 232))
    return sleeve


async def generate_now_playing_card(track, position_ms, requester, player=None, *, ended=False, ended_label="ENDED"):
    """Studio Glass Vinyl Card (900x280): adaptive album-art glow, vinyl disc peek, glass chips,
    and deterministic SoundCloud-style waveform progress bar. Heavy Pillow work runs off-loop."""
    art, art_accent = await _fetch_artwork(getattr(track, "artwork", None))
    _cache_track_accent(_track_key(track), art_accent)

    is_stream = bool(getattr(track, "is_stream", False))
    is_paused = player is not None and bool(getattr(player, "paused", False))
    duration_ms = int(getattr(track, "length", 0) or 0)
    src_clean = source_label(track).upper()
    title_raw = _sanitize_text(getattr(track, "title", None) or "Unknown Track")
    subtitle_raw = _sanitize_text(clean_author(getattr(track, "author", None)))
    req_clean = _sanitize_text(requester or "Autoplay")
    chips = _detail_chips(player, ended=ended)

    return await asyncio.to_thread(
        _render_card_sync,
        art=art,
        art_accent=art_accent,
        is_stream=is_stream,
        is_paused=is_paused,
        ended=ended,
        ended_label=ended_label,
        title_raw=title_raw,
        subtitle_raw=subtitle_raw,
        req_clean=req_clean,
        src_clean=src_clean,
        chips=chips,
        position_ms=position_ms,
        duration_ms=duration_ms,
    )


def _render_card_sync(
    *,
    art,
    art_accent,
    is_stream,
    is_paused,
    ended,
    ended_label,
    title_raw,
    subtitle_raw,
    req_clean,
    src_clean,
    chips,
    position_ms,
    duration_ms,
):
    if ended:
        accent = _ENDED_ACCENT
    elif is_paused:
        accent = _PAUSED_ACCENT
    elif is_stream:
        accent = _LIVE_ACCENT
    else:
        accent = art_accent

    base = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), (14, 15, 20, 255))

    if art is not None:
        # Use math.ceil so background always covers 100% of canvas (no black edge seams)
        scale = max(CARD_WIDTH / max(1, art.width), CARD_HEIGHT / max(1, art.height))
        bw = max(CARD_WIDTH, math.ceil(art.width * scale))
        bh = max(CARD_HEIGHT, math.ceil(art.height * scale))
        bg = art.resize((bw, bh), Image.Resampling.LANCZOS)
        left = (bw - CARD_WIDTH) // 2
        top = (bh - CARD_HEIGHT) // 2
        bg = bg.crop((left, top, left + CARD_WIDTH, top + CARD_HEIGHT))
        bg = bg.filter(ImageFilter.GaussianBlur(26))
        if ended:
            bg = ImageEnhance.Color(bg).enhance(0.18)
            bg = ImageEnhance.Brightness(bg).enhance(0.28)
        else:
            bg = ImageEnhance.Color(bg).enhance(1.18)
            bg = ImageEnhance.Brightness(bg).enhance(0.34)
        base.paste(bg.convert("RGBA"), (0, 0))

    # Radial ambient spotlight tinted to the track accent behind the vinyl/sleeve
    glow = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow, "RGBA")
    glow_alpha = 24 if ended else 88
    gd.ellipse([-100, -110, 420, 390], fill=(*accent, glow_alpha))
    gd.ellipse([CARD_WIDTH - 340, CARD_HEIGHT - 220, CARD_WIDTH + 140, CARD_HEIGHT + 160], fill=(*art_accent, 14 if ended else 42))
    glow = glow.filter(ImageFilter.GaussianBlur(68))
    base.alpha_composite(glow)

    # Dark frosted glass gradient scrim + crisp inner border
    overlay = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay, "RGBA")
    for x in range(0, CARD_WIDTH, 4):
        t = x / CARD_WIDTH
        alpha = int(46 + 96 * t)
        od.rectangle([x, 0, x + 4, CARD_HEIGHT], fill=(10, 11, 16, alpha))
    od.rounded_rectangle(
        [10, 10, CARD_WIDTH - 10, CARD_HEIGHT - 10],
        radius=20,
        fill=(18, 20, 28, 60),
        outline=(255, 255, 255, 36),
        width=1,
    )
    od.rounded_rectangle([10, 48, 14, CARD_HEIGHT - 48], radius=2, fill=(*accent, 215 if not ended else 120))
    base.alpha_composite(overlay)

    # Vinyl disc peeking out behind album sleeve
    thumb_size = 188
    thumb_x, thumb_y = 32, (CARD_HEIGHT - thumb_size) // 2
    vinyl_r = int(thumb_size * 0.45)
    vinyl_peek = 20 if (ended or is_paused) else 50
    vinyl_cx = thumb_x + thumb_size - 42 + vinyl_peek
    vinyl_cy = CARD_HEIGHT // 2
    _draw_vinyl_disc(base, vinyl_cx, vinyl_cy, vinyl_r, accent, paused=(is_paused or ended))

    # Drop shadow behind album sleeve
    shadow = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), (0, 0, 0, 0))
    ImageDraw.Draw(shadow, "RGBA").rounded_rectangle(
        [thumb_x + 4, thumb_y + 8, thumb_x + thumb_size + 4, thumb_y + thumb_size + 8],
        radius=16,
        fill=(0, 0, 0, 150),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(10))
    base.alpha_composite(shadow)

    # Rounded album sleeve
    if art is not None:
        sq = min(art.width, art.height)
        ax, ay = (art.width - sq) // 2, (art.height - sq) // 2
        thumb = art.crop((ax, ay, ax + sq, ay + sq)).resize((thumb_size, thumb_size), Image.Resampling.LANCZOS).convert("RGBA")
        if ended:
            thumb = ImageEnhance.Color(thumb).enhance(0.25)
    else:
        thumb = _draw_fallback_sleeve(thumb_size, accent)
    mask = Image.new("L", (thumb_size, thumb_size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, thumb_size, thumb_size], radius=16, fill=255)
    base.paste(thumb, (thumb_x, thumb_y), mask)

    # Dedicated translucent UI layer (MUST alpha_composite so RGBA pills/waveform blend properly!)
    ui_layer = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ui_layer, "RGBA")

    # Subtle glass rim on sleeve
    draw.rounded_rectangle(
        [thumb_x, thumb_y, thumb_x + thumb_size, thumb_y + thumb_size],
        radius=16,
        outline=(255, 255, 255, 68),
        width=2,
    )

    # Guarantee generous breathing room past the rightmost vinyl edge!
    vinyl_right = vinyl_cx + vinyl_r
    text_x = max(thumb_x + thumb_size + 32, vinyl_right + 28)
    text_width = CARD_WIDTH - text_x - 32

    pill_font = _load_font(11, bold=True)
    title_font = _load_font(28, bold=True)
    sub_font = _load_font(16, bold=False)
    chip_font = _load_font(11, bold=True)
    req_font = _load_font(12, bold=False)
    time_font = _load_font(14, bold=False)
    time_bold = _load_font(14, bold=True)

    # Top row: Status pill with crisp drawn dot indicator (left), source • requester (right)
    if ended:
        status_text = ended_label
        dot_color = (176, 182, 198, 255)
    elif is_paused:
        status_text = "PAUSED"
        dot_color = (*_mix(_PAUSED_ACCENT, (255, 255, 255), 0.2), 255)
    elif is_stream:
        status_text = "LIVE STREAM"
        dot_color = (*_mix(_LIVE_ACCENT, (255, 255, 255), 0.2), 255)
    else:
        status_text = "NOW PLAYING"
        dot_color = (*_mix(accent, (255, 255, 255), 0.3), 255)

    status_bg = (*_mix(accent, (12, 14, 20), 0.72), 215)
    status_border = (*accent, 175)
    status_txt_color = (*_mix(accent, (255, 255, 255), 0.62), 255)
    st_tw = draw.textlength(status_text, font=pill_font)
    st_w = int(st_tw) + 36
    draw.rounded_rectangle([text_x, 30, text_x + st_w, 54], radius=12, fill=status_bg, outline=status_border, width=1)
    if ended:
        draw.rectangle([text_x + 11, 38, text_x + 19, 46], fill=dot_color)
    elif is_paused:
        draw.rectangle([text_x + 11, 37, text_x + 14, 47], fill=dot_color)
        draw.rectangle([text_x + 16, 37, text_x + 19, 47], fill=dot_color)
    else:
        draw.ellipse([text_x + 11, 38, text_x + 19, 46], fill=dot_color)
    draw.text((text_x + 25, 36), status_text, font=pill_font, fill=status_txt_color)

    req_label = _truncate_text(draw, f"{src_clean} • {req_clean}", req_font, max(110, text_width - st_w - 16))
    req_w = draw.textlength(req_label, font=req_font)
    draw.text((text_x + text_width - req_w, 36), req_label, font=req_font, fill=(210, 214, 226, 200))

    # Track title
    title = _truncate_text(draw, title_raw, title_font, text_width)
    draw.text((text_x, 70), title, font=title_font, fill=(255, 255, 255, 255 if not ended else 205))

    # Artist
    subtitle = _truncate_text(draw, subtitle_raw, sub_font, text_width)
    draw.text((text_x, 108), subtitle, font=sub_font, fill=(212, 217, 232, 215 if not ended else 155))

    # Active telemetry chips row (silky frosted glass!)
    chip_x = text_x
    for label, active in chips:
        cw = draw.textlength(label, font=chip_font) + 28
        if chip_x + cw > text_x + text_width:
            break
        if active and not ended:
            c_fill = (*_mix(accent, (16, 18, 26), 0.72), 205)
            c_border = (*accent, 140)
            c_text = (*_mix(accent, (255, 255, 255), 0.68), 255)
        else:
            c_fill = (255, 255, 255, 22)
            c_border = (255, 255, 255, 48)
            c_text = (232, 236, 245, 222 if not ended else 175)
        chip_x = _chip(draw, chip_x, 144, label, chip_font, fill=c_fill, border=c_border, text_fill=c_text)

    # Signature Acoustic Waveform Progress Bar
    wave_top = 186
    wave_height = 40
    wave_mid = wave_top + wave_height // 2
    if is_stream or duration_ms <= 0:
        position_ms = max(0, int(position_ms or 0))
        progress = 1.0 if is_stream else 0.0
    else:
        position_ms = max(0, min(int(position_ms or 0), duration_ms))
        progress = position_ms / duration_ms

    bar_count = 48
    bar_gap = 4
    bar_w = max(3, int((text_width - bar_gap * (bar_count - 1)) / bar_count))
    total_wave_w = bar_count * bar_w + (bar_count - 1) * bar_gap
    wave_start_x = text_x
    heights = _waveform_heights(f"{title_raw}:{subtitle_raw}", count=bar_count)
    played_idx = int(round(progress * bar_count))

    for i, h_norm in enumerate(heights):
        bh_px = max(6, int(h_norm * wave_height))
        bx = wave_start_x + i * (bar_w + bar_gap)
        by1 = wave_mid - bh_px // 2
        by2 = by1 + bh_px
        if i < played_idx:
            t = i / max(1, bar_count - 1)
            col = _mix(accent, (255, 255, 255), 0.28 * t)
            fill = (*col, 248 if not ended else 165)
        else:
            fill = (255, 255, 255, 58)
        draw.rounded_rectangle([bx, by1, bx + bar_w, by2], radius=bar_w // 2 + 1, fill=fill)

    # Glowing playhead marker
    if not ended and not is_stream and duration_ms > 0:
        px = wave_start_x + int(total_wave_w * progress)
        px = max(wave_start_x, min(wave_start_x + total_wave_w, px))
        draw.rounded_rectangle([px - 4, wave_top - 4, px + 4, wave_top + wave_height + 4], radius=4, fill=(*accent, 90))
        draw.rounded_rectangle([px - 2, wave_top - 3, px + 2, wave_top + wave_height + 3], radius=2, fill=(255, 255, 255, 248))

    # Time row below waveform
    ty = wave_top + wave_height + 10
    elapsed_text = _clock(position_ms)
    draw.text((text_x, ty), elapsed_text, font=time_bold, fill=(255, 255, 255, 242 if not ended else 170))

    if ended:
        mid_text = ended_label.title()
        mid_color = (182, 188, 204, 210)
        total_text = format_duration(duration_ms) if duration_ms else "—"
    elif is_stream:
        mid_text = "LIVE"
        mid_color = (*_mix(_LIVE_ACCENT, (255, 255, 255), 0.28), 255)
        total_text = "∞"
    else:
        rem = max(0, duration_ms - position_ms)
        mid_text = f"-{format_duration(rem)} left" if rem > 0 else "0:00"
        mid_color = (*_mix(accent, (255, 255, 255), 0.42), 255)
        total_text = format_duration(duration_ms) if duration_ms > 0 else "—"

    mid_w = draw.textlength(mid_text, font=time_font)
    mid_x = text_x + (total_wave_w - mid_w) / 2
    if is_stream and not ended:
        draw.ellipse([mid_x - 12, ty + 4, mid_x - 4, ty + 12], fill=mid_color)
    draw.text((mid_x, ty), mid_text, font=time_font, fill=mid_color)
    tot_w = draw.textlength(total_text, font=time_font)
    draw.text((text_x + total_wave_w - tot_w, ty), total_text, font=time_font, fill=(205, 210, 224, 215))

    base.alpha_composite(ui_layer)

    buffer = BytesIO()
    base.convert("RGB").save(buffer, format="PNG", compress_level=3)
    buffer.seek(0)
    return buffer


def track_link(track, limit=100):
    """`[Title](uri)` with markdown-hostile brackets neutralised, or a plain title when there is no URL."""
    return safe_md_link(getattr(track, "title", None) or "Unknown", getattr(track, "uri", None), limit=limit)


def clean_author(author):
    """Artist cleanup: drop YouTube's trailing '- Topic' and 'VEVO'."""
    text = re.sub(r"\s*-\s*Topic\s*$|VEVO\s*$", "", str(author or ""), flags=re.IGNORECASE).strip()
    return text or "Unknown Artist"


def progress_bar(position_ms, duration_ms, size=14, is_stream=False):
    """Sleek studio text progress bar (consistent with live streams)."""
    size = max(3, int(size))
    if is_stream:
        return "🔴 LIVE " + "━" * max(3, size - 4)
    bar, knob = "━", "●"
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


def _loop_label(player):
    mode = getattr(getattr(player, "queue", None), "mode", None)
    if mode == wavelink.QueueMode.loop:
        return "Track"
    if mode == wavelink.QueueMode.loop_all:
        return "Queue"
    return "Off"


def build_now_playing_embeds(player: LuffyPlayer, track, *, ended=False, ended_label="Playback Ended"):
    """Two ultra-clean, non-duplicative Components V2 cards:
    (1) Hero Stage: clickable title + slim meta line + Studio Glass Vinyl artwork card
    (2) Command Deck: compact live telemetry strip + Up Next queue preview (controls attach here)."""
    author = clean_author(getattr(track, "author", None))
    requester = str(track_requester(track) or "Autoplay")
    length = getattr(track, "length", 0) or 0
    is_stream = bool(getattr(track, "is_stream", False))
    duration_text = "Live" if is_stream else (format_duration(length) if length else "Unknown")
    src = source_label(track)

    accent_rgb = get_track_accent_rgb(track)
    if ended:
        hero_color = ACCENT_MUTED
        deck_color = ACCENT_MUTED
        eyebrow = f"{EMOJI['disabled']} {ended_label.upper()}"
    elif player.paused:
        hero_color = ACCENT_PAUSED
        deck_color = ACCENT_PAUSED
        eyebrow = f"{EMOJI['vinyl']} PAUSED"
    elif is_stream:
        hero_color = discord.Color.from_rgb(*_LIVE_ACCENT)
        deck_color = hero_color
        eyebrow = f"{EMOJI['recordbutton']} LIVE STREAM"
    else:
        hero_color = discord.Color.from_rgb(*accent_rgb)
        dark_rgb = _mix(accent_rgb, (24, 26, 36), 0.35)
        deck_color = discord.Color.from_rgb(*dark_rgb)
        eyebrow = f"{EMOJI['vinyl']} NOW PLAYING"

    card = discord.Embed(
        description=(
            f"### {track_link(track, 90)}\n"
            f"-# {author}  •  `{duration_text}`  •  {src}  •  Requested by **{requester}**"
        ),
        color=hero_color,
    )
    card.set_author(name=eyebrow)
    card.set_image(url="attachment://now_playing.png")

    # Compact single-container mode when controls are hidden (much shorter vertically!)
    gid = player.guild.id
    vol = int(player.volume or 0)
    autoplay_on = player.autoplay == wavelink.AutoPlayMode.enabled
    show_controls = bool(controls_visible.get(gid))
    if not show_controls:
        if ended:
            card.set_footer(text=ended_label.title())
        else:
            q_len = len(getattr(player, "queue", ()) or ())
            f_bits = [
                f"Vol {vol}%",
                f"Loop {_loop_label(player)}",
                f"Autoplay {'On' if autoplay_on else 'Off'}",
            ]
            if q_len:
                f_bits.append(f"{q_len} queued")
            card.set_footer(text="  •  ".join(f_bits))
        return [card]

    # Container 2 (expanded mode): sleek Command Deck telemetry strip + compact Up Next
    vol_bar = meter_bar(vol, 100, width=6, filled="▰", empty="▱")
    effect = guild_effect.get(gid)
    speed = guild_speed.get(gid, 1.0)
    pitch = guild_pitch.get(gid, 0.0)

    chips = [
        f"{EMOJI['volumeup']} `{vol_bar}` **{vol}%**",
        f"{EMOJI['loop']} **{_loop_label(player)}**",
        f"{EMOJI['autoplay']} **{'On' if autoplay_on else 'Off'}**",
    ]
    if persistent_247.get(gid):
        chips.append(f"{EMOJI['recordbutton']} **24/7**")
    if fairplay_enabled.get(gid):
        chips.append(f"{EMOJI['fairplay']} **Fair**")
    if auto_lyrics_enabled.get(gid):
        chips.append(f"{EMOJI['mic']} **Lyrics**")
    if effect:
        chips.append(f"{EMOJI['settings']} **{effect.title()}**")
    if speed and speed != 1.0:
        chips.append(f"{EMOJI['bolt']} **{speed:g}x**")
    if pitch:
        chips.append(f"{EMOJI['note_float']} **{pitch:+.1f}st**")

    controls = discord.Embed(
        description="  •  ".join(chips)[:4000],
        color=deck_color,
    )
    controls.set_author(name=f"{EMOJI['musicplayer']} STUDIO DECK")

    upcoming = list(player.queue)[:2]
    if ended:
        controls.set_footer(text=f"{ended_label.title()}  •  Use ,play to start again")
    elif upcoming:
        more = len(player.queue) - len(upcoming)
        total_up_ms = queue_duration_ms(player)
        lines = []
        for i, t in enumerate(upcoming):
            t_dur = "Live" if getattr(t, "is_stream", False) else format_duration(getattr(t, "length", 0) or 0)
            t_req = str(track_requester(t) or "Autoplay")
            lines.append(f"`{i + 1}`  {track_link(t, 52)}  —  `{t_dur}`  ·  *{t_req}*")
        if more > 0:
            est = f"  •  `{format_duration(total_up_ms)}`" if total_up_ms else ""
            lines.append(f"-# +{more} more in queue{est}")
        controls.add_field(name=f"Up Next ({len(player.queue)})", value="\n".join(lines)[:1024], inline=False)
    elif autoplay_on:
        controls.set_footer(text="Autoplay on — similar tracks will play next")
    else:
        controls.set_footer(text="Queue empty — use ,play or Studio Deck → Search")
    return [card, controls]


def cancel_now_playing_updates(guild_id):
    task = now_playing_update_tasks.pop(guild_id, None)
    if task:
        task.cancel()


async def _render_card_edit(view, player, interaction=None):
    """Rebuilds the card image + both embeds for whatever is playing right now and edits the live message."""
    from .player import _same_track
    track = player.current
    guild = getattr(player, "guild", None)
    guild_id = getattr(guild, "id", None)
    if (
        not track
        or not view
        or getattr(view, "_now_playing_disabled", False)
        or (interaction is None and not view.message)
    ):
        return False
    buffer = await generate_now_playing_card(track, int(player.position or 0), track_requester(track), player)
    if (
        getattr(view, "_now_playing_disabled", False)
        or (guild_id is not None and now_playing_views.get(guild_id) is not view)
        or not _same_track(getattr(player, "current", None), track)
    ):
        return False  # view disabled, replaced, or track changed while artwork/card rendered
    view._last_track = track
    view.sync(player)
    file = discord.File(buffer, filename="now_playing.png")
    embeds = build_now_playing_embeds(player, track)
    inter_msg = getattr(interaction, "message", None) if interaction is not None else None
    view_msg = getattr(view, "message", None)
    use_inter_edit = (
        interaction is not None
        and (view_msg is None or (inter_msg is not None and getattr(inter_msg, "id", None) == getattr(view_msg, "id", None)))
    )
    if use_inter_edit:
        try:
            await interaction.edit_original_response(embeds=embeds, view=view, attachments=[file])
        except Exception:
            if view_msg:
                file = discord.File(BytesIO(buffer.getvalue()), filename="now_playing.png")
                await view_msg.edit(embeds=embeds, view=view, attachments=[file])
            else:
                raise
    else:
        await view_msg.edit(embeds=embeds, view=view, attachments=[file])
    return True


async def refresh_now_playing(player: LuffyPlayer, interaction=None):
    """Immediate refresh (used by buttons and commands after state changes). Returns True on success."""
    guild = getattr(player, "guild", None)
    if guild is None:
        return False
    try:
        return await _render_card_edit(now_playing_views.get(guild.id), player, interaction=interaction)
    except Exception as e:
        print(f"[Music] refresh_now_playing failed: {e!r}")
        return False


_MAX_PAUSED_IDLE_POLLS = 90  # 90 * 20s = 30 min paused -> stop polling until resumed


def schedule_now_playing_updates(player: LuffyPlayer):
    """Keeps the card's waveform progress bar accurate by periodically regenerating it."""
    guild = getattr(player, "guild", None)
    if guild is None:
        return
    guild_id = guild.id
    cancel_now_playing_updates(guild_id)

    async def _updater():
        from .player import _same_track
        failures = 0
        paused_polls = 0
        expected = player.current
        while True:
            await asyncio.sleep(CARD_UPDATE_INTERVAL)
            if not getattr(player, "connected", False):
                return
            if getattr(getattr(player, "guild", None), "voice_client", None) is not player:
                return
            if player.paused:
                paused_polls += 1
                if paused_polls >= _MAX_PAUSED_IDLE_POLLS:
                    return
                continue
            paused_polls = 0
            if not player.playing or not player.current or not _same_track(player.current, expected):
                return
            view = now_playing_views.get(guild_id)
            if view is None or getattr(view, "_now_playing_disabled", False):
                return
            try:
                ok = await _render_card_edit(view, player)
                if not ok:
                    if not _same_track(getattr(player, "current", None), expected) or getattr(view, "_now_playing_disabled", False):
                        return
                    failures += 1
                    if failures >= 3:
                        return
                else:
                    failures = 0
            except discord.NotFound:
                return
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


async def disable_now_playing(guild_id, *, ended_label="ENDED", player=None):
    """Cancels live updates, disables controls, and switches the card visually to ENDED/STOPPED state."""
    cancel_now_playing_updates(guild_id)
    view = now_playing_views.get(guild_id)
    if not view or getattr(view, "_now_playing_disabled", False):
        return
    view._now_playing_disabled = True
    for child in getattr(view, "controls", []):
        child.disabled = True
    if getattr(view, "message", None):
        try:
            track = getattr(view, "_last_track", None)
            if track is not None and player is not None:
                buffer = await generate_now_playing_card(
                    track,
                    getattr(track, "length", 0) or 0,
                    track_requester(track),
                    player,
                    ended=True,
                    ended_label=ended_label,
                )
                embeds = build_now_playing_embeds(player, track, ended=True, ended_label=ended_label.title())
                file = discord.File(buffer, filename="now_playing.png")
                await view.message.edit(embeds=embeds, view=view, attachments=[file])
            else:
                await view.message.edit(view=view)
        except Exception:
            try:
                await view.message.edit(view=view)
            except Exception:
                pass
    try:
        view.stop()
    except Exception:
        pass


def _get_send_np_lock(guild_id: int) -> asyncio.Lock:
    lock = _send_np_locks.get(guild_id)
    if lock is None:
        if len(_send_np_locks) > 256:
            for gid, lk in list(_send_np_locks.items()):
                if not lk.locked() and gid not in now_playing_views:
                    _send_np_locks.pop(gid, None)
        lock = asyncio.Lock()
        _send_np_locks[guild_id] = lock
    return lock


async def send_now_playing(player: LuffyPlayer, track):
    """Posts the two-container Studio Glass now-playing message. Always builds a fresh control view.
    Serialized per guild so rapid skips or node failovers cannot race and delete newer cards."""
    guild = getattr(player, "guild", None)
    if guild is None:
        return
    guild_id = guild.id
    lock = _get_send_np_lock(guild_id)
    async with lock:
        await _send_now_playing_locked(player, track, guild_id)


async def _send_now_playing_locked(player: LuffyPlayer, track, guild_id: int):
    from .player import _same_track
    from .views import MusicControlView  # lazy: views.py imports this module
    channel = player.home
    if not channel:
        return

    current = getattr(player, "current", None)
    if current is not None and not _same_track(current, track):
        return
    if current is not None:
        track = current

    card_buffer = await generate_now_playing_card(track, int(player.position or 0), track_requester(track), player)
    card_bytes = card_buffer.getvalue()
    embeds = build_now_playing_embeds(player, track)

    if not _same_track(getattr(player, "current", None), track):
        return

    view = MusicControlView(guild_id)
    view._last_track = track
    view.sync(player)
    old_view = now_playing_views.get(guild_id)

    def _new_file():
        return discord.File(BytesIO(card_bytes), filename="now_playing.png")

    sr = songrequest_channels.get(guild_id)
    if sr and sr.get("channel_id") == getattr(channel, "id", None):
        msg = None
        sr_msg_id = sr.get("message_id")
        try:
            if not sr_msg_id:
                raise ValueError("Missing songrequest message_id")
            msg = await channel.fetch_message(sr_msg_id)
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
        if not _same_track(getattr(player, "current", None), track):
            view.stop()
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
    if not _same_track(getattr(player, "current", None), track):
        try:
            await msg.delete()
        except Exception:
            pass
        view.stop()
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
