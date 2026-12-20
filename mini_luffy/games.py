import hashlib
import discord
import random
from discord.ext import commands

from .core import bot
from .embeds import style_embed
from .v2 import LuffyPanel


# --- FUN COMMANDS (no LLM calls - free) ---
EIGHT_BALL_RESPONSES = [
    "Yes, definitely.", "No way.", "Ask again later.", "Absolutely.",
    "Doesn't look good.", "For sure.", "Very doubtful.", "Signs point to yes.",
]

ROASTS = [
    "you're the reason the gene pool needs a lifeguard",
    "you bring everyone so much joy... when you leave the room",
    "you're proof that even AI can't fix everything",
    "you're like a cloud - when you disappear, it's a beautiful day",
]

@bot.command(name="8ball")
async def eight_ball(ctx, *, question=None):
    if not question or not question.strip():
        await ctx.send("Ask a question first, chief.")
        return
    await ctx.send(f"🎱 {random.choice(EIGHT_BALL_RESPONSES)}")

@bot.command()
async def roast(ctx, member: discord.Member = None):
    target = member or ctx.author
    await ctx.send(f"{target.mention}, {random.choice(ROASTS)} 😭")

@bot.command()
async def ship(ctx, member1: discord.Member, member2: discord.Member = None):
    if member2 is None:
        member2 = ctx.author
    low, high = sorted((member1.id, member2.id))
    digest = hashlib.sha256(f"{low}:{high}".encode()).digest()
    percent = int.from_bytes(digest[:8], "big") % 101
    await ctx.send(f"💘 {member1.display_name} + {member2.display_name} = {percent}% compatible")


TICTACTOE_GAMES = {}
TICTACTOE_WIN_LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)


def tictactoe_winner(board):
    for a, b, c in TICTACTOE_WIN_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    return None


def build_tictactoe_embed(view, guild, status=None):
    x_member = guild.get_member(view.x_player_id) if guild else None
    o_member = guild.get_member(view.o_player_id) if guild else None
    x_name = x_member.mention if x_member else f"<@{view.x_player_id}>"
    o_name = o_member.mention if o_member else f"<@{view.o_player_id}>"
    if status is None:
        current_id = view.x_player_id if view.turn == "X" else view.o_player_id
        current_member = guild.get_member(current_id) if guild else None
        status = f"Turn: **{view.turn}** • {current_member.mention if current_member else f'<@{current_id}>'}"
    embed = discord.Embed(
        title="🎮 Tic-Tac-Toe",
        description=status,
        color=discord.Color.blurple() if status.startswith("Turn:") else discord.Color.green(),
    )
    embed.add_field(name="❌ X", value=x_name, inline=True)
    embed.add_field(name="⭕ O", value=o_name, inline=True)
    embed.set_footer(text="Tap a square to play • One game per channel")
    return style_embed(embed)


class TicTacToeView(LuffyPanel):
    def __init__(self, guild_id, channel_id, x_player_id, o_player_id):
        super().__init__(timeout=180)
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.x_player_id = x_player_id
        self.o_player_id = o_player_id
        self.board = [None] * 9
        self.turn = "X"
        self.message = None
        self.finished = False

        for position in range(9):
            button = discord.ui.Button(
                label="▫️",
                style=discord.ButtonStyle.secondary,
                row=position // 3,
                custom_id=f"ttt:{guild_id}:{channel_id}:{position}",
            )

            async def play_square(interaction, position=position):
                await self.play(interaction, position)

            button.callback = play_square
            self.add_item(button)

        forfeit = discord.ui.Button(label="Forfeit", emoji="🏳️", style=discord.ButtonStyle.danger, row=3)
        forfeit.callback = self.forfeit
        self.add_item(forfeit)

    async def interaction_check(self, interaction):
        if interaction.guild is None or interaction.guild.id != self.guild_id or interaction.channel_id != self.channel_id:
            await interaction.response.send_message("❌ This game belongs to another channel.", ephemeral=True)
            return False
        if interaction.user.id not in {self.x_player_id, self.o_player_id}:
            await interaction.response.send_message("❌ You are not one of the players.", ephemeral=True)
            return False
        return True

    async def play(self, interaction, position):
        if self.finished:
            await interaction.response.send_message("❌ This game has ended.", ephemeral=True)
            return
        expected_id = self.x_player_id if self.turn == "X" else self.o_player_id
        if interaction.user.id != expected_id:
            await interaction.response.send_message(f"⏳ It is **{self.turn}**'s turn.", ephemeral=True)
            return
        if self.board[position] is not None:
            await interaction.response.send_message("❌ That square is already taken.", ephemeral=True)
            return

        self.board[position] = self.turn
        self.controls[position].label = "❌" if self.turn == "X" else "⭕"
        self.controls[position].style = (
            discord.ButtonStyle.primary if self.turn == "X" else discord.ButtonStyle.success
        )
        self.controls[position].disabled = True

        winner = tictactoe_winner(self.board)
        if winner:
            self.finished = True
            winner_id = self.x_player_id if winner == "X" else self.o_player_id
            winner_member = interaction.guild.get_member(winner_id) if interaction.guild else None
            status = f"🏆 {winner_member.mention if winner_member else f'<@{winner_id}>'} wins!"
            key = (self.guild_id, self.channel_id)
            if TICTACTOE_GAMES.get(key) is self:
                TICTACTOE_GAMES.pop(key, None)
            for child in self.controls:
                child.disabled = True
        elif all(self.board):
            self.finished = True
            status = "🤝 Draw game!"
            key = (self.guild_id, self.channel_id)
            if TICTACTOE_GAMES.get(key) is self:
                TICTACTOE_GAMES.pop(key, None)
            for child in self.controls:
                child.disabled = True
        else:
            self.turn = "O" if self.turn == "X" else "X"
            status = None
        await interaction.response.edit_message(
            embed=build_tictactoe_embed(self, interaction.guild, status),
            view=self,
        )
        if self.finished:
            self.stop()

    async def forfeit(self, interaction):
        if self.finished:
            await interaction.response.send_message("❌ This game has ended.", ephemeral=True)
            return
        self.finished = True
        winner_id = self.o_player_id if interaction.user.id == self.x_player_id else self.x_player_id
        winner = interaction.guild.get_member(winner_id) if interaction.guild else None
        key = (self.guild_id, self.channel_id)
        if TICTACTOE_GAMES.get(key) is self:
            TICTACTOE_GAMES.pop(key, None)
        for child in self.controls:
            child.disabled = True
        await interaction.response.edit_message(
            embed=build_tictactoe_embed(
                self,
                interaction.guild,
                f"🏳️ {interaction.user.mention} forfeited • {winner.mention if winner else f'<@{winner_id}>'} wins!",
            ),
            view=self,
        )
        self.stop()

    async def on_timeout(self):
        if self.finished:
            return
        self.finished = True
        key = (self.guild_id, self.channel_id)
        if TICTACTOE_GAMES.get(key) is self:
            TICTACTOE_GAMES.pop(key, None)
        for child in self.controls:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(
                    embed=build_tictactoe_embed(self, getattr(self.message, "guild", None), "⌛ Game expired due to inactivity."),
                    view=self,
                )
            except Exception:
                pass


@bot.command(name="tictactoe", aliases=["ttt"])
@commands.guild_only()
async def tictactoe(ctx, member: discord.Member):
    if member.bot or member.id == ctx.author.id:
        await ctx.send("❌ Choose another human member to play against.")
        return
    key = (ctx.guild.id, ctx.channel.id)
    if key in TICTACTOE_GAMES:
        await ctx.send("❌ A Tic-Tac-Toe game is already active in this channel.")
        return
    view = TicTacToeView(ctx.guild.id, ctx.channel.id, ctx.author.id, member.id)
    TICTACTOE_GAMES[key] = view
    try:
        view.message = await ctx.send(
            embed=build_tictactoe_embed(view, ctx.guild),
            view=view,
        )
    except Exception as e:
        if TICTACTOE_GAMES.get(key) is view:
            TICTACTOE_GAMES.pop(key, None)
        view.stop()
        print(f"[Games] Failed to start tictactoe: {e!r}")
        raise
