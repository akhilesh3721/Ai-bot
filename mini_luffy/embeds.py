import discord


EMBED_BRAND = "Mini Luffy"
EMBED_FOOTER = "Mini Luffy • /help for commands"
DEFAULT_EMBED_COLOR = discord.Color.from_rgb(111, 91, 214)


def style_embed(embed):
    """Apply the bot's card styling without overwriting command-specific content.

    NOTE: embeds are no longer sent to Discord. They are only used as a small
    description object (title / text / fields / colour) that the Components V2
    layer below turns into a Container."""
    if not isinstance(embed, discord.Embed):
        return embed
    if not embed.author.name:
        embed.set_author(name=EMBED_BRAND)
    if not embed.footer.text:
        embed.set_footer(text=EMBED_FOOTER)
    elif EMBED_BRAND not in embed.footer.text:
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


def text_embed(content, color=None):
    content = str(content)
    if len(content) > 4096:
        content = content[:4093] + "..."
    if color is None:
        if content.startswith(("❌", "🚫")):
            color = discord.Color.red()
        elif content.startswith(("✅", "➕", "📬")):
            color = discord.Color.green()
        elif content.startswith(("⏰", "⚠️")):
            color = discord.Color.orange()
        else:
            color = DEFAULT_EMBED_COLOR
    return style_embed(discord.Embed(description=content, color=color))
