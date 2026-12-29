import hashlib
import discord
import random
from discord.ext import commands

from .core import bot
from .embeds import ACCENT_BRAND, ACCENT_DANGER, ACCENT_GOLD, ACCENT_SUCCESS, ACCENT_WARN, meter_bar, style_embed
from .v2 import LuffyPanel


# --- FUN COMMANDS (no LLM calls - free) ---
EIGHT_BALL_RESPONSES = [
    ("Yes, definitely.", "pos"),
    ("Absolutely.", "pos"),
    ("For sure.", "pos"),
    ("Signs point to yes.", "pos"),
    ("Ask again later.", "mid"),
    ("The vibes are blurry — try once more.", "mid"),
    ("No way.", "neg"),
    ("Doesn't look good.", "neg"),
    ("Very doubtful.", "neg"),
]

ROASTS = [
    "you're the reason the gene pool needs a lifeguard",
    "you bring everyone so much joy... when you leave the room",
    "you're proof that even AI can't fix everything",
    "you're like a cloud — when you disappear, it's a beautiful day",
    "you're the human equivalent of a Terms of Service nobody reads",
    "your Wi-Fi signal has stronger connections than your takes",
]


def _ship_tier(percent):
    if percent >= 90:
        return "Soulmates 💞", discord.Color.from_rgb(255, 64, 129), "Written in the stars — lock it in!"
    if percent >= 75:
        return "Power Couple 🔥", discord.Color.from_rgb(255, 105, 135), "Serious sparks flying here."
    if percent >= 55:
        return "Good Vibes ✨", discord.Color.from_rgb(255, 159, 67), "Strong chemistry — give it a shot!"
    if percent >= 35:
        return "It's Complicated 🤷", ACCENT_WARN, "Could go either way with some effort."
    if percent >= 15:
        return "Friendzone Alert 🧊", discord.Color.from_rgb(116, 185, 255), "Great banter, questionable romance."
    return "Pure Rivals 💀", ACCENT_DANGER, "Better off teaming up in Tic-Tac-Toe."


@bot.command(name="8ball")
async def eight_ball(ctx, *, question=None):
    if not question or not question.strip():
        await ctx.send("❌ Ask a question first, chief: `,8ball <question>`")
        return
    answer, tone = random.choice(EIGHT_BALL_RESPONSES)
    color = ACCENT_SUCCESS if tone == "pos" else (ACCENT_GOLD if tone == "mid" else ACCENT_DANGER)
    embed = discord.Embed(
        title="🎱 Magic 8-Ball",
        description=f"> *{question.strip()[:300]}*\n\n**{answer}**",
        color=color,
    )
    embed.set_author(name="MYSTICAL ORACLE")
    await ctx.send(embed=embed)


@bot.command()
async def roast(ctx, member: discord.Member = None):
    target = member or ctx.author
    embed = discord.Embed(
        title="🔥 Certified Roast",
        description=f"{target.mention}, {random.choice(ROASTS)} 😭",
        color=discord.Color.from_rgb(255, 90, 31),
    )
    embed.set_author(name="PLAYFUL BURN")
    avatar = getattr(target, "display_avatar", None)
    if avatar:
        embed.set_thumbnail(url=avatar.url)
    await ctx.send(embed=embed)


@bot.command()
async def ship(ctx, member1: discord.Member, member2: discord.Member = None):
    if member2 is None:
        member2 = ctx.author
    low, high = sorted((member1.id, member2.id))
    digest = hashlib.sha256(f"{low}:{high}".encode()).digest()
    percent = int.from_bytes(digest[:8], "big") % 101
    tier, color, verdict = _ship_tier(percent)
    bar = meter_bar(percent, 100, width=10, filled="💖", empty="🖤")
    embed = discord.Embed(
        title=f"💘 {member1.display_name}  ×  {member2.display_name}",
        description=f"{bar}  **{percent}%**\n\n**{tier}** — *{verdict}*",
        color=color,
    )
    embed.set_author(name="COMPATIBILITY METER")
    await ctx.send(embed=embed)


TICTACTOE_GAMES = {}
TICTACTOE_WIN_LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)


def tictactoe_winner_line(board):
    """Returns (symbol, (a, b, c)) when won, or (None, None)."""
    for a, b, c in TICTACTOE_WIN_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a], (a, b, c)
    return None, None


def tictactoe_winner(board):
    winner, _ = tictactoe_winner_line(board)
    return winner


def build_tictactoe_embed(view, guild, status=None):
    x_member = guild.get_member(view.x_player_id) if guild else None
    o_member = guild.get_member(view.o_player_id) if guild else None
    x_name = x_member.mention if x_member else f"<@{view.x_player_id}>"
    o_name = o_member.mention if o_member else f"<@{view.o_player_id}>"
    moves = sum(1 for cell in view.board if cell is not None)
    if status is None:
        current_id = view.x_player_id if view.turn == "X" else view.o_player_id
        current_member = guild.get_member(current_id) if guild else None
        status = f"Turn: **{view.turn}** • {current_member.mention if current_member else f'<@{current_id}>'}"
    embed = discord.Embed(
        title="🎮 Tic-Tac-Toe",
        description=status,
        color=ACCENT_BRAND if not view.finished else ACCENT_SUCCESS,
    )
    embed.set_author(name=f"ARENA  •  MOVE {moves}/9")
    embed.add_field(name="❌ X", value=x_name, inline=True)
    embed.add_field(name="⭕ O", value=o_name, inline=True)
    embed.set_footer(text="Tap a square to play • Rematch unlocks when finished")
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
        self._grid_buttons = []

        for position in range(9):
            button = discord.ui.Button(
                label="\u200b",
                emoji="▫️",
                style=discord.ButtonStyle.secondary,
                row=position // 3,
                custom_id=f"ttt:{guild_id}:{channel_id}:{position}",
            )

            async def play_square(interaction, position=position):
                await self.play(interaction, position)

            button.callback = play_square
            self.add_item(button)
            self._grid_buttons.append(button)

        self._forfeit_btn = discord.ui.Button(label="Forfeit", emoji="🏳️", style=discord.ButtonStyle.danger, row=3)
        self._forfeit_btn.callback = self.forfeit
        self.add_item(self._forfeit_btn)

        from .config import EMOJI
        self._rematch_btn = discord.ui.Button(label="Rematch", emoji=EMOJI["refresh_anim"], style=discord.ButtonStyle.success, row=3, disabled=True)
        self._rematch_btn.callback = self.rematch
        self.add_item(self._rematch_btn)

    def _finish_game(self, win_line=None):
        self.finished = True
        key = (self.guild_id, self.channel_id)
        if TICTACTOE_GAMES.get(key) is self:
            TICTACTOE_GAMES.pop(key, None)
        for i, btn in enumerate(self._grid_buttons):
            btn.disabled = True
            if win_line and i in win_line:
                btn.style = discord.ButtonStyle.success
        self._forfeit_btn.disabled = True
        self._rematch_btn.disabled = False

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
        btn = self._grid_buttons[position]
        btn.emoji = "❌" if self.turn == "X" else "⭕"
        btn.style = discord.ButtonStyle.primary if self.turn == "X" else discord.ButtonStyle.secondary
        btn.disabled = True

        winner, win_line = tictactoe_winner_line(self.board)
        if winner:
            winner_id = self.x_player_id if winner == "X" else self.o_player_id
            winner_member = interaction.guild.get_member(winner_id) if interaction.guild else None
            status = f"🏆 {winner_member.mention if winner_member else f'<@{winner_id}>'} wins!"
            self._finish_game(win_line=win_line)
        elif all(self.board):
            status = "🤝 Draw game! Rematch?"
            self._finish_game()
        else:
            self.turn = "O" if self.turn == "X" else "X"
            status = None
        await interaction.response.edit_message(
            embed=build_tictactoe_embed(self, interaction.guild, status),
            view=self,
        )

    async def forfeit(self, interaction):
        if self.finished:
            await interaction.response.send_message("❌ This game has ended.", ephemeral=True)
            return
        winner_id = self.o_player_id if interaction.user.id == self.x_player_id else self.x_player_id
        winner = interaction.guild.get_member(winner_id) if interaction.guild else None
        self._finish_game()
        await interaction.response.edit_message(
            embed=build_tictactoe_embed(
                self,
                interaction.guild,
                f"🏳️ {interaction.user.mention} forfeited • {winner.mention if winner else f'<@{winner_id}>'} wins!",
            ),
            view=self,
        )

    async def rematch(self, interaction):
        if not self.finished:
            return
        key = (self.guild_id, self.channel_id)
        if key in TICTACTOE_GAMES:
            await interaction.response.send_message("❌ Another game is already running in this channel.", ephemeral=True)
            return
        # Swap sides so the previous O starts as X!
        new_view = TicTacToeView(self.guild_id, self.channel_id, self.o_player_id, self.x_player_id)
        TICTACTOE_GAMES[key] = new_view
        self._rematch_btn.disabled = True
        await interaction.response.edit_message(view=self)
        new_view.message = await interaction.followup.send(
            embed=build_tictactoe_embed(new_view, interaction.guild),
            view=new_view,
        )
        self.stop()

    async def on_timeout(self):
        if self.finished:
            return
        self._finish_game()
        self._rematch_btn.disabled = True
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
