import asyncio
import discord
import random
import re
import wavelink
from discord.ext import commands

from .core import bot
from .embeds import text_embed
from .music.cmd_play import ensure_voice
from .music.player import LuffyPlayer, search_track
from .store import load_json, save_json


# --- MUSIC MINIGAME - GUESS THE SONG ---
GUESS_SONG_POOL = [
    ("Shape of You", "Ed Sheeran"),
    ("Blinding Lights", "The Weeknd"),
    ("Bohemian Rhapsody", "Queen"),
    ("Uptown Funk", "Mark Ronson"),
    ("Believer", "Imagine Dragons"),
    ("Counting Stars", "OneRepublic"),
    ("Despacito", "Luis Fonsi"),
    ("Rolling in the Deep", "Adele"),
    ("Thunder", "Imagine Dragons"),
    ("Levitating", "Dua Lipa"),
    ("Sweet Child O Mine", "Guns N Roses"),
    ("Smells Like Teen Spirit", "Nirvana"),
    ("Poker Face", "Lady Gaga"),
    ("Someone Like You", "Adele"),
    ("Take On Me", "a-ha"),
    ("Enna Sona", "Arijit Singh"),
    ("Jai Ho", "A.R. Rahman"),
    ("Malare", "Vineeth Sreenivasan"),
    ("Aaromale", "Alphonse Joseph"),
    ("Kanave Kanave", "Sid Sriram"),
    ("Manike Mage Hithe", "Yohani"),
    ("Senorita", "Shawn Mendes"),
    ("Perfect", "Ed Sheeran"),
    ("Old Town Road", "Lil Nas X"),
    ("Watermelon Sugar", "Harry Styles"),
]

GUESS_SNIPPET_SECONDS = 15
guessing_active = {}    # guild_id -> bool, suppresses the normal now-playing card during a round
active_games = {}       # guild_id -> {"title", "artist", "channel_id", "winner", "event"}

GUESS_SCORES_FILE = "guess_song_scores.json"

def load_guess_scores():
    data = load_json(GUESS_SCORES_FILE)
    if not isinstance(data, dict):
        return {}
    clean = {}
    for guild_id, scores in data.items():
        if not isinstance(scores, dict):
            continue
        cleaned_scores = {}
        for user_id, points in scores.items():
            try:
                points = int(points)
            except (TypeError, ValueError):
                continue
            if points > 0:
                cleaned_scores[str(user_id)] = points
        clean[str(guild_id)] = cleaned_scores
    return clean

def save_guess_scores():
    save_json(GUESS_SCORES_FILE, guess_scores)

guess_scores = load_guess_scores()  # guild_id (str) -> {user_id (str): points}

def normalize_guess(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())

async def handle_song_guess(message):
    """Called from on_message - checks a chat message against the active round's answer."""
    if message.guild is None:
        return
    game = active_games.get(message.guild.id)
    if not game or message.channel.id != game.get("channel_id") or game.get("winner") is not None:
        return
    target = normalize_guess(str(game.get("title", "")))
    if not target or target not in normalize_guess(message.content or ""):
        return
    game["winner"] = message.author.id
    event = game.get("event")
    if event is not None:
        event.set()

    guild_id = str(message.guild.id)
    guild_scores = guess_scores.get(guild_id)
    if not isinstance(guild_scores, dict):
        guild_scores = {}
        guess_scores[guild_id] = guild_scores
    user_id = str(message.author.id)
    try:
        guild_scores[user_id] = int(guild_scores.get(user_id, 0) or 0) + 1
    except (TypeError, ValueError):
        guild_scores[user_id] = 1
    try:
        save_guess_scores()
    except Exception as e:
        print(f"[SongGame] Failed to save scores: {e!r}")

    try:
        await message.channel.send(
            embed=text_embed(
                f"🎉 {message.author.mention} got it! The song was **{game['title']}** "
                f"by **{game['artist']}**. (+1 point)"
            )
        )
    except Exception:
        pass
    player: LuffyPlayer = message.guild.voice_client
    if player and player.playing:
        try:
            await player.stop()
        except Exception:
            pass

@bot.command(aliases=["gts"])
@commands.guild_only()
async def guessthesong(ctx):
    if ctx.guild.id in active_games:
        await ctx.send("❌ A round is already active in this server!")
        return

    player = await ensure_voice(ctx)
    if player is None:
        return
    if player.playing or not player.queue.is_empty:
        await ctx.send("❌ Stop the current music/queue first with `,stop` before starting a minigame.")
        return

    title, artist = random.choice(GUESS_SONG_POOL)
    async with ctx.typing():
        result = await search_track(f"{title} {artist}")
    # Re-check after the awaited search: another user's round may have started and
    # registered while this one was still searching.
    if ctx.guild.id in active_games:
        await ctx.send("❌ A round is already active in this server!")
        return
    if result is None or isinstance(result, wavelink.Playlist):
        await ctx.send("❌ Couldn't load a song for this round - try again.")
        return
    if player.playing or not player.queue.is_empty:
        await ctx.send("❌ The queue isn't empty anymore - stop playback first.")
        return

    guessing_active[ctx.guild.id] = True
    event = asyncio.Event()
    active_games[ctx.guild.id] = {
        "title": title, "artist": artist, "channel_id": ctx.channel.id, "winner": None, "event": event,
    }

    embed = discord.Embed(
        title="🎮 Guess the Song!",
        description=f"Playing a {GUESS_SNIPPET_SECONDS}-second clip - type your guess in chat! First correct answer wins a point.",
        color=discord.Color.gold(),
    )
    try:
        await ctx.send(embed=embed)
    except Exception:
        active_games.pop(ctx.guild.id, None)
        guessing_active[ctx.guild.id] = False
        raise

    start_ms = min(30000, max(0, (getattr(result, "length", 0) or 30000) // 3))
    try:
        await player.play(result, start=start_ms)
    except BaseException as e:
        active_games.pop(ctx.guild.id, None)
        guessing_active[ctx.guild.id] = False
        if not isinstance(e, Exception):
            raise
        try:
            await ctx.send(f"❌ Couldn't play the clip: {e}")
        except Exception:
            pass
        return

    try:
        await asyncio.wait_for(event.wait(), timeout=GUESS_SNIPPET_SECONDS)
    except asyncio.TimeoutError:
        pass
    finally:
        game = active_games.pop(ctx.guild.id, None)
        guessing_active[ctx.guild.id] = False
        if player.playing or player.current:
            try:
                await player.stop()
            except Exception:
                pass

    if game and game.get("winner") is None:
        try:
            await ctx.send(f"⏰ Time's up! The song was **{title}** by **{artist}**.")
        except Exception:
            pass

@bot.command(aliases=["gtslb"])
@commands.guild_only()
async def guessthesongleaderboard(ctx):
    guild_scores = guess_scores.get(str(ctx.guild.id), {})
    if not isinstance(guild_scores, dict):
        guild_scores = {}
    ranked = []
    for user_id, points in guild_scores.items():
        try:
            uid = int(user_id)
            pts = int(points)
        except (TypeError, ValueError):
            continue
        ranked.append((uid, pts))
    ranked.sort(key=lambda kv: kv[1], reverse=True)
    if not ranked:
        await ctx.send("❌ No one's scored yet - play a round with `,guessthesong`!")
        return
    lines = []
    for i, (user_id, points) in enumerate(ranked[:10]):
        member = ctx.guild.get_member(user_id)
        name = member.display_name if member else f"<@{user_id}>"
        lines.append(f"{i + 1}. **{name}** - {points} point(s)")
    embed = discord.Embed(title="🏆 Guess the Song Leaderboard", description="\n".join(lines), color=discord.Color.gold())
    await ctx.send(embed=embed)
