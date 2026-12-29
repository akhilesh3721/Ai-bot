import discord


EMBED_BRAND = "Mini Luffy"
EMBED_FOOTER = "Mini Luffy • /help for commands"

# --- SIGNATURE DESIGN SYSTEM: Glass Vinyl / Obsidian Studio ---
DEFAULT_EMBED_COLOR = discord.Color.from_rgb(111, 91, 214)   # Cyber Violet (#6F5BD6)
ACCENT_BRAND = DEFAULT_EMBED_COLOR
ACCENT_MUSIC = discord.Color.from_rgb(29, 185, 84)          # Studio Emerald (#1DB954)
ACCENT_PAUSED = discord.Color.from_rgb(245, 166, 35)        # Warm Amber (#F5A623)
ACCENT_MUTED = discord.Color.from_rgb(78, 80, 88)           # Slate Muted (#4E5058)
ACCENT_SUCCESS = discord.Color.from_rgb(46, 204, 113)       # Mint (#2ECC71)
ACCENT_WARN = discord.Color.from_rgb(243, 156, 18)          # Amber (#F39C12)
ACCENT_DANGER = discord.Color.from_rgb(231, 76, 60)         # Crimson (#E74C3C)
ACCENT_GOLD = discord.Color.from_rgb(241, 196, 15)          # Solar Gold (#F1C40F)
ACCENT_INFO = discord.Color.from_rgb(52, 152, 219)          # Electric Sky (#3498DB)
ACCENT_CHILL = discord.Color.from_rgb(82, 183, 136)         # Sage (#52B788)
ACCENT_COOK = discord.Color.from_rgb(255, 90, 31)           # Inferno (#FF5A1F)
ACCENT_LYRICS = discord.Color.from_rgb(138, 92, 246)        # Neon Iris (#8A5CF6)


def meter_bar(value, total=100, width=10, filled="▰", empty="▱"):
    """Crisp segmented meter bar (used for volume, ship %, leaderboards, health)."""
    width = max(3, int(width))
    try:
        v = float(value or 0)
        t = float(total or 1)
    except (TypeError, ValueError):
        v, t = 0.0, 1.0
    if t <= 0:
        ratio = 0.0
    else:
        ratio = max(0.0, min(1.0, v / t))
    count = int(round(ratio * width))
    return filled * count + empty * (width - count)


def safe_md_link(label, url, limit=100):
    """Build a markdown `[label](url)` with bracket escaping and basic URL validation."""
    text = str(label or "Unknown").replace("[", "(").replace("]", ")")
    text = text.replace("\n", " ").strip() or "Unknown"
    if limit and len(text) > limit:
        text = text[: max(0, limit - 1)] + "…"
    uri = url.strip() if isinstance(url, str) else ""
    if uri.startswith(("http://", "https://")):
        return f"[{text}]({uri})"
    return text


def format_uptime(seconds):
    """Human-friendly compact uptime string like `2d 4h 12m` or `5m 30s`."""
    try:
        total = max(0, int(seconds or 0))
    except (TypeError, ValueError):
        total = 0
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    if minutes or hours or days:
        parts.append(f"{minutes}m")
    if not parts:
        parts.append(f"{secs}s")
    return " ".join(parts[:3])


def style_embed(embed):
    """Apply the bot's card styling without overwriting command-specific content.

    NOTE: embeds are no longer sent to Discord. They are only used as a small
    description object (title / text / fields / colour) that the Components V2
    layer turns into a Container."""
    if not isinstance(embed, discord.Embed):
        return embed
    if not embed.author.name:
        embed.set_author(name=EMBED_BRAND)
    if not embed.footer.text:
        embed.set_footer(text=EMBED_FOOTER)
    elif embed.footer.text.strip() and EMBED_BRAND not in embed.footer.text:
        embed.set_footer(text=f"{embed.footer.text} • {EMBED_BRAND}")
    if embed.color is None or embed.color.value == 0:
        embed.color = DEFAULT_EMBED_COLOR
    return embed


def style_embeds(embed=None, embeds=None):
    if embed is not None:
        embed = style_embed(embed)
    if embeds:
        embeds = [style_embed(item) for item in embeds]
    return embed, embeds


def card_embed(
    title=None,
    description=None,
    *,
    color=None,
    eyebrow=None,
    footer=None,
    thumbnail=None,
    image=None,
    url=None,
    timestamp=None,
):
    """Convenience builder for consistent Mini Luffy Components V2 cards."""
    kwargs = {"color": color or DEFAULT_EMBED_COLOR}
    if title:
        kwargs["title"] = str(title)[:256]
    if description is not None and str(description).strip():
        kwargs["description"] = str(description)[:4096]
    if url:
        kwargs["url"] = url
    if timestamp:
        kwargs["timestamp"] = timestamp
    embed = discord.Embed(**kwargs)
    if eyebrow:
        embed.set_author(name=str(eyebrow)[:256])
    if footer:
        embed.set_footer(text=str(footer)[:2048])
    if thumbnail:
        embed.set_thumbnail(url=thumbnail)
    if image:
        embed.set_image(url=image)
    return style_embed(embed)


def _custom_emoji_tuple(*keys):
    try:
        from .config import EMOJI
    except Exception:
        return ()
    return tuple(EMOJI[k] for k in keys if k in EMOJI)


def text_embed(content, color=None):
    content = str(content)
    if len(content) > 4096:
        content = content[:4093] + "..."
    if color is None:
        danger_prefixes = ("❌", "🚫", "🛑", "⛔") + _custom_emoji_tuple("disabled", "banuser", "kick", "cross", "trash")
        success_prefixes = ("✅", "➕", "📬", "🎉", "🔓", "♻️") + _custom_emoji_tuple("unlock", "check")
        warn_prefixes = ("⏰", "⚠️", "⌛", "⏳", "🔒") + _custom_emoji_tuple("lockx", "permission", "loading", "warn_anim", "timeout")
        music_prefixes = (
            "▶️", "🎵", "🎶", "🎧", "⏮️", "⏭️", "⏯️", "⏸️", "🔁", "🔀",
            "♾️", "🔊", "🔉", "⏩", "⏪", "⏫", "📻", "🎚️", "🎛️",
        ) + _custom_emoji_tuple(
            "playbuttton", "pause", "prev", "rew", "fwd", "loop", "shuffle",
            "autoplay", "volume_mute", "volume_down", "musicplayer", "vinyl", "recordbutton",
            "volumeup", "openeddooraperture", "note_float", "lyric_pulse", "fairplay",
        )
        info_prefixes = ("🔎", "🔍", "ℹ️", "📋", "📝", "🧠", "🧹") + _custom_emoji_tuple(
            "help", "robot", "settings", "openfolder", "clock", "queue", "lyrics", "search",
            "note", "refresh_anim", "arrow_left", "arrow_right",
        )
        if content.startswith(danger_prefixes):
            color = ACCENT_DANGER
        elif content.startswith(success_prefixes):
            color = ACCENT_SUCCESS
        elif content.startswith(warn_prefixes):
            color = ACCENT_WARN
        elif content.startswith(music_prefixes):
            color = ACCENT_MUSIC
        elif content.startswith(info_prefixes):
            color = ACCENT_INFO
        elif content.startswith(("🔥",) + _custom_emoji_tuple("fire_anim")):
            color = ACCENT_COOK
        elif content.startswith(("🌿",)):
            color = ACCENT_CHILL
        elif content.startswith(("🏆", "⭐", "✨") + _custom_emoji_tuple("crown", "heart", "sparkles", "sparkle_anim")):
            color = ACCENT_GOLD
        else:
            color = DEFAULT_EMBED_COLOR
    return style_embed(discord.Embed(description=content, color=color))
