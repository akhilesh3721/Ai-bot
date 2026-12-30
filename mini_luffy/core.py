import time
import discord
from discord.ext import commands

from .embeds import style_embeds, text_embed
from .plain import is_plain_mode
from .storage import get_prefix


intents = discord.Intents.default()
intents.message_content = True

class LuffyContext(commands.Context):
    async def send(self, content=None, *, embed=None, embeds=None, **kwargs):
        if is_plain_mode():
            return await super().send(content, embed=embed, embeds=embeds, **kwargs)
        if (
            content
            and embed is None
            and not embeds
            and not isinstance(kwargs.get("view"), discord.ui.View)
        ):
            embed = text_embed(content)
            content = None
        embed, embeds = style_embeds(embed, embeds)
        return await super().send(content, embed=embed, embeds=embeds, **kwargs)

class LuffyBot(commands.Bot):
    async def get_context(self, origin, *, cls=None):
        return await super().get_context(origin, cls=cls or LuffyContext)

bot = LuffyBot(command_prefix=get_prefix, intents=intents, help_command=None)
bot.started_at = time.time()


@bot.check
async def _guild_only_command(ctx):
    return getattr(ctx, "guild", None) is not None


# Keep the existing command implementations while exposing every command in
# Discord's slash-command menu as well. Hybrid commands support both forms.
bot.command = bot.hybrid_command
bot.group = bot.hybrid_group
