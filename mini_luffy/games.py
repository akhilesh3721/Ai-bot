import hashlib
import discord
import random
from discord.ext import commands

from .config import EMOJI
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
        return f"Soulmates {EMOJI['ship_heart']}", discord.Color.from_rgb(255, 64, 129), "Written in the stars — lock it in!"
    if percent >= 75:
        return f"Power Couple {EMOJI['fire_anim']}", discord.Color.from_rgb(255, 105, 135), "Serious sparks flying here."
    if percent >= 55:
        return f"Good Vibes {EMOJI['sparkle_anim']}", discord.Color.from_rgb(255, 159, 67), "Strong chemistry — give it a shot!"
    if percent >= 35:
        return f"It's Complicated {EMOJI['help']}", ACCENT_WARN, "Could go either way with some effort."
    if percent >= 15:
        return f"Friendzone Alert {EMOJI['ice']}", discord.Color.from_rgb(116, 185, 255), "Great banter, questionable romance."
    return f"Pure Rivals {EMOJI['skull']}", ACCENT_DANGER, "Better off teaming up in Tic-Tac-Toe."


@bot.command(name="8ball")
async def eight_ball(ctx, *, question=None):
    if not question or not question.strip():
        await ctx.send(f"{EMOJI['cross']} Ask a question first, chief: `,8ball <question>`")
        return
    answer, tone = random.choice(EIGHT_BALL_RESPONSES)
    color = ACCENT_SUCCESS if tone == "pos" else (ACCENT_GOLD if tone == "mid" else ACCENT_DANGER)
    embed = discord.Embed(
        title=f"{EMOJI['eightball']} Magic 8-Ball",
        description=f"> *{question.strip()[:300]}*\n\n**{answer}**",
        color=color,
    )
    embed.set_author(name="MYSTICAL ORACLE")
    await ctx.send(embed=embed)


@bot.command()
async def roast(ctx, member: discord.Member = None):
    target = member or ctx.author
    embed = discord.Embed(
        title=f"{EMOJI['fire_anim']} Certified Roast",
        description=f"{target.mention}, {random.choice(ROASTS)} {EMOJI['skull']}",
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
    bar = meter_bar(percent, 100, width=10, filled=EMOJI["ship_heart"], empty=EMOJI["ttt_empty"])
    embed = discord.Embed(
        title=f"{EMOJI['ship_heart']} {member1.display_name}  ×  {member2.display_name}",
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

TTT_COLOR_X = discord.Color.from_rgb(255, 77, 109)   # Matches ml_ttt_x (Rose/Crimson)
TTT_COLOR_O = discord.Color.from_rgb(56, 224, 255)   # Matches ml_ttt_o (Electric Cyan)


def _ttt_emojis():
    return EMOJI


def tictactoe_winner_line(board):
    """Returns (symbol, (a, b, c)) when won, or (None, None)."""
    for a, b, c in TICTACTOE_WIN_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a], (a, b, c)
    return None, None


def tictactoe_winner(board):
    winner, _ = tictactoe_winner_line(board)
    return winner


def build_tictactoe_embed(view, guild, status=None, *, outcome=None):
    E = _ttt_emojis()
    x_member = guild.get_member(view.x_player_id) if guild else None
    o_member = guild.get_member(view.o_player_id) if guild else None
    x_mention = x_member.mention if x_member else f"<@{view.x_player_id}>"
    o_mention = o_member.mention if o_member else f"<@{view.o_player_id}>"
    moves = sum(1 for cell in view.board if cell is not None)

    if status is None:
        current_id = view.x_player_id if view.turn == "X" else view.o_player_id
        current_emoji = E["ttt_x"] if view.turn == "X" else E["ttt_o"]
        current_member = guild.get_member(current_id) if guild else None
        status = f"{E['sparkle_anim']} Turn: {current_emoji} {current_member.mention if current_member else f'<@{current_id}>'}"

    if not view.finished:
        color = TTT_COLOR_X if view.turn == "X" else TTT_COLOR_O
    elif outcome == "win":
        color = ACCENT_GOLD
    elif outcome == "draw":
        color = ACCENT_WARN
    else:
        color = ACCENT_DANGER

    x_wins = view.scores.get(view.x_player_id, 0)
    o_wins = view.scores.get(view.o_player_id, 0)
    draws = view.scores.get("draws", 0)
    total_games = x_wins + o_wins + draws

    x_label = f"{E['ttt_x']} Player X" + (f"  {E['sparkle_anim']}" if not view.finished and view.turn == "X" else "")
    o_label = f"{E['ttt_o']} Player O" + (f"  {E['sparkle_anim']}" if not view.finished and view.turn == "O" else "")
    if outcome == "win" and view.winner_id == view.x_player_id:
        x_label = f"{E['crown']} {E['ttt_x']} Winner"
    elif outcome == "win" and view.winner_id == view.o_player_id:
        o_label = f"{E['crown']} {E['ttt_o']} Winner"

    board_bar = meter_bar(moves, 9, width=9, filled="▰", empty="▱")
    desc = f"{status}\n-# Board: `{board_bar}`  `{moves}/9`"
    if total_games > 0:
        desc += f"  •  Series: `{x_wins}`–`{o_wins}`" + (f" (`{draws}` draw{'s' if draws != 1 else ''})" if draws else "")

    embed = discord.Embed(
        title=f"{E['sparkle_anim']} Tic-Tac-Toe",
        description=desc,
        color=color,
    )
    game_num = total_games if outcome in ("win", "draw", "forfeit") else total_games + 1
    embed.set_author(name=f"ARENA  •  GAME {game_num}  •  MOVE {moves}/9")
    embed.add_field(name=x_label, value=f"{x_mention}" + (f"\n-# Wins: `{x_wins}`" if total_games > 0 else ""), inline=True)
    embed.add_field(name=o_label, value=f"{o_mention}" + (f"\n-# Wins: `{o_wins}`" if total_games > 0 else ""), inline=True)
    embed.set_footer(text="Tap a frosted square to play • Rematch swaps X/O and keeps score")
    return style_embed(embed)


class TicTacToeView(LuffyPanel):
    def __init__(self, guild_id, channel_id, x_player_id, o_player_id, *, scores=None):
        super().__init__(timeout=180)
        E = _ttt_emojis()
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.x_player_id = x_player_id
        self.o_player_id = o_player_id
        self.scores = dict(scores) if scores is not None else {x_player_id: 0, o_player_id: 0, "draws": 0}
        self.board = [None] * 9
        self.turn = "X"
        self.message = None
        self.finished = False
        self.winner_id = None
        self._grid_buttons = []

        for position in range(9):
            button = discord.ui.Button(
                label="\u200b",
                emoji=E["ttt_empty"],
                style=discord.ButtonStyle.secondary,
                row=position // 3,
                custom_id=f"ttt:{guild_id}:{channel_id}:{position}",
            )

            async def play_square(interaction, position=position):
                await self.play(interaction, position)

            button.callback = play_square
            self.add_item(button)
            self._grid_buttons.append(button)

        self._forfeit_btn = discord.ui.Button(label="Forfeit", emoji=E["ttt_flag"], style=discord.ButtonStyle.danger, row=3)
        self._forfeit_btn.callback = self.forfeit
        self.add_item(self._forfeit_btn)

        self._rematch_btn = discord.ui.Button(label="Rematch", emoji=E["refresh_anim"], style=discord.ButtonStyle.success, row=3, disabled=True)
        self._rematch_btn.callback = self.rematch
        self.add_item(self._rematch_btn)

    def _snapshot(self):
        return (
            list(self.board),
            self.turn,
            dict(self.scores),
            self.finished,
            self.winner_id,
            [(b.emoji, b.style, b.disabled) for b in self._grid_buttons],
            self._forfeit_btn.disabled,
            self._rematch_btn.disabled,
            TICTACTOE_GAMES.get((self.guild_id, self.channel_id)),
        )

    def _restore(self, snap):
        board, turn, scores, finished, winner_id, grid_states, f_dis, r_dis, reg_view = snap
        self.board = board
        self.turn = turn
        self.scores = scores
        self.finished = finished
        self.winner_id = winner_id
        for btn, (emoji, style, disabled) in zip(self._grid_buttons, grid_states):
            btn.emoji, btn.style, btn.disabled = emoji, style, disabled
        self._forfeit_btn.disabled = f_dis
        self._rematch_btn.disabled = r_dis
        key = (self.guild_id, self.channel_id)
        if reg_view is self:
            TICTACTOE_GAMES[key] = self

    def _finish_game(self, win_line=None, winner_symbol=None):
        E = _ttt_emojis()
        self.finished = True
        key = (self.guild_id, self.channel_id)
        if TICTACTOE_GAMES.get(key) is self:
            TICTACTOE_GAMES.pop(key, None)
        for i, btn in enumerate(self._grid_buttons):
            btn.disabled = True
            if win_line and i in win_line:
                btn.style = discord.ButtonStyle.success
                if winner_symbol == "X":
                    btn.emoji = E["ttt_x_win_anim"]
                elif winner_symbol == "O":
                    btn.emoji = E["ttt_o_win_anim"]
        self._forfeit_btn.disabled = True
        self._rematch_btn.disabled = False

    async def interaction_check(self, interaction):
        E = _ttt_emojis()
        if interaction.guild is None or interaction.guild.id != self.guild_id or interaction.channel_id != self.channel_id:
            await interaction.response.send_message(f"{E['cross']} This game belongs to another channel.", ephemeral=True)
            return False
        if interaction.user.id not in {self.x_player_id, self.o_player_id}:
            await interaction.response.send_message(f"{E['cross']} You are not one of the players.", ephemeral=True)
            return False
        return True

    async def play(self, interaction, position):
        E = _ttt_emojis()
        if self.finished:
            await interaction.response.send_message(f"{E['cross']} This game has ended.", ephemeral=True)
            return
        expected_id = self.x_player_id if self.turn == "X" else self.o_player_id
        if interaction.user.id != expected_id:
            turn_emoji = E["ttt_x"] if self.turn == "X" else E["ttt_o"]
            await interaction.response.send_message(f"{E['clock']} It is {turn_emoji} **{self.turn}**'s turn.", ephemeral=True)
            return
        if self.board[position] is not None:
            await interaction.response.send_message(f"{E['cross']} That square is already taken.", ephemeral=True)
            return

        snap = self._snapshot()
        self.board[position] = self.turn
        btn = self._grid_buttons[position]
        btn.emoji = E["ttt_x"] if self.turn == "X" else E["ttt_o"]
        # Dark slate surface keeps glowing coral X and cyan O super crisp.
        btn.style = discord.ButtonStyle.secondary
        btn.disabled = True

        winner, win_line = tictactoe_winner_line(self.board)
        outcome = None
        if winner:
            winner_id = self.x_player_id if winner == "X" else self.o_player_id
            self.winner_id = winner_id
            self.scores[winner_id] = self.scores.get(winner_id, 0) + 1
            winner_member = interaction.guild.get_member(winner_id) if interaction.guild else None
            win_badge = E["ttt_x"] if winner == "X" else E["ttt_o"]
            status = f"{E['ttt_trophy_anim']} {winner_member.mention if winner_member else f'<@{winner_id}>'} ({win_badge}) wins!"
            outcome = "win"
            self._finish_game(win_line=win_line, winner_symbol=winner)
        elif all(self.board):
            self.scores["draws"] = self.scores.get("draws", 0) + 1
            status = f"{E['fairplay']} Draw game! Run it back?"
            outcome = "draw"
            self._finish_game()
        else:
            self.turn = "O" if self.turn == "X" else "X"
            status = None
        try:
            await interaction.response.edit_message(
                embed=build_tictactoe_embed(self, interaction.guild, status, outcome=outcome),
                view=self,
            )
        except Exception:
            self._restore(snap)
            raise

    async def forfeit(self, interaction):
        E = _ttt_emojis()
        if self.finished:
            await interaction.response.send_message(f"{E['cross']} This game has ended.", ephemeral=True)
            return
        snap = self._snapshot()
        winner_id = self.o_player_id if interaction.user.id == self.x_player_id else self.x_player_id
        self.winner_id = winner_id
        self.scores[winner_id] = self.scores.get(winner_id, 0) + 1
        winner = interaction.guild.get_member(winner_id) if interaction.guild else None
        self._finish_game()
        try:
            await interaction.response.edit_message(
                embed=build_tictactoe_embed(
                    self,
                    interaction.guild,
                    f"{E['ttt_flag']} {interaction.user.mention} forfeited • {E['ttt_trophy_anim']} {winner.mention if winner else f'<@{winner_id}>'} wins!",
                    outcome="forfeit",
                ),
                view=self,
            )
        except Exception:
            self._restore(snap)
            raise

    async def rematch(self, interaction):
        E = _ttt_emojis()
        if not self.finished:
            return
        key = (self.guild_id, self.channel_id)
        if key in TICTACTOE_GAMES:
            await interaction.response.send_message(f"{E['cross']} Another game is already running in this channel.", ephemeral=True)
            return
        # Swap sides so the previous O starts as X and keep the series score!
        new_view = TicTacToeView(
            self.guild_id,
            self.channel_id,
            self.o_player_id,
            self.x_player_id,
            scores=self.scores,
        )
        TICTACTOE_GAMES[key] = new_view
        self._rematch_btn.disabled = True
        try:
            await interaction.response.edit_message(view=self)
            new_view.message = await interaction.followup.send(
                embed=build_tictactoe_embed(new_view, interaction.guild),
                view=new_view,
            )
        except Exception:
            if TICTACTOE_GAMES.get(key) is new_view:
                TICTACTOE_GAMES.pop(key, None)
            new_view.stop()
            self._rematch_btn.disabled = False
            try:
                if getattr(self, "message", None):
                    await self.message.edit(view=self)
            except Exception:
                pass
            raise
        self.stop()

    async def on_timeout(self):
        E = _ttt_emojis()
        if self.finished:
            self._rematch_btn.disabled = True
            if self.message:
                try:
                    await self.message.edit(view=self)
                except Exception:
                    pass
            return
        self._finish_game()
        self._rematch_btn.disabled = True
        if self.message:
            try:
                await self.message.edit(
                    embed=build_tictactoe_embed(
                        self,
                        getattr(self.message, "guild", None),
                        f"{E['clock']} Game expired due to inactivity.",
                        outcome="expired",
                    ),
                    view=self,
                )
            except Exception:
                pass


@bot.command(name="tictactoe", aliases=["ttt"])
@commands.guild_only()
async def tictactoe(ctx, member: discord.Member):
    E = _ttt_emojis()
    if member.bot or member.id == ctx.author.id:
        await ctx.send(f"{E['cross']} Choose another human member to play against.")
        return
    key = (ctx.guild.id, ctx.channel.id)
    if key in TICTACTOE_GAMES:
        await ctx.send(f"{E['cross']} A Tic-Tac-Toe game is already active in this channel.")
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
