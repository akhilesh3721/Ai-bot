from discord.ext import commands

from ..config import EMOJI
from ..core import bot
from .card import refresh_now_playing
from .player import LuffyPlayer, apply_filters
from .settings import dj_check, guild_effect, guild_pitch, guild_speed, save_music_settings


async def _toggle_effect(ctx, name):
    if not await dj_check(ctx):
        return
    player: LuffyPlayer = ctx.voice_client
    if player is None or not getattr(player, "connected", False):
        await ctx.send("❌ Not connected to voice.")
        return
    previous = guild_effect[ctx.guild.id]
    guild_effect[ctx.guild.id] = None if previous == name else name
    try:
        await apply_filters(player)
    except Exception as e:
        guild_effect[ctx.guild.id] = previous
        await ctx.send(f"❌ Couldn't apply that effect: {e}")
        return
    save_music_settings()
    state = "ON" if guild_effect[ctx.guild.id] == name else "OFF"
    await ctx.send(f"{EMOJI['settings']} **{name.capitalize()}** turned **{state}**.")
    if player.current:
        await refresh_now_playing(player)


@bot.command()
@commands.guild_only()
async def bassboost(ctx):
    await _toggle_effect(ctx, "bassboost")


@bot.command()
@commands.guild_only()
async def nightcore(ctx):
    await _toggle_effect(ctx, "nightcore")


@bot.command()
@commands.guild_only()
async def vaporwave(ctx):
    await _toggle_effect(ctx, "vaporwave")


@bot.command(name="8d")
@commands.guild_only()
async def eightd(ctx):
    await _toggle_effect(ctx, "8d")


@bot.command()
@commands.guild_only()
async def treble(ctx):
    await _toggle_effect(ctx, "treble")


@bot.command()
@commands.guild_only()
async def karaoke(ctx):
    await _toggle_effect(ctx, "karaoke")


@bot.command()
@commands.guild_only()
async def tremolo(ctx):
    await _toggle_effect(ctx, "tremolo")


@bot.command()
@commands.guild_only()
async def vibrato(ctx):
    await _toggle_effect(ctx, "vibrato")


@bot.command()
@commands.guild_only()
async def rotation(ctx):
    await _toggle_effect(ctx, "rotation")


@bot.command()
@commands.guild_only()
async def effectsoff(ctx):
    if not await dj_check(ctx):
        return
    guild_effect[ctx.guild.id] = None
    guild_pitch[ctx.guild.id] = 0
    guild_speed[ctx.guild.id] = 1.0
    player: LuffyPlayer = ctx.voice_client
    if player and getattr(player, "connected", False):
        try:
            await apply_filters(player)
        except Exception as e:
            await ctx.send(f"❌ Cleared settings, but couldn't update the live player: {e}")
            save_music_settings()
            return
    save_music_settings()
    await ctx.send("✅ Audio effects, speed, and pitch cleared.")
    if player and player.current:
        await refresh_now_playing(player)


@bot.command()
@commands.guild_only()
async def speed(ctx, multiplier: float = None):
    if multiplier is None:
        await ctx.send(f"🏃 Current speed: **{guild_speed[ctx.guild.id]:g}x**")
        return
    if not await dj_check(ctx):
        return
    if not 0.5 <= multiplier <= 2.0:
        await ctx.send("❌ Speed must be between 0.5x and 2.0x.")
        return
    guild_speed[ctx.guild.id] = float(multiplier)
    player: LuffyPlayer = ctx.voice_client
    if player and getattr(player, "connected", False):
        try:
            await apply_filters(player)
        except Exception as e:
            await ctx.send(f"❌ Speed saved, but couldn't update the live player: {e}")
            save_music_settings()
            return
    save_music_settings()
    active_fx = guild_effect[ctx.guild.id]
    note = f"\n-# Note: **{active_fx.title()}** overrides custom speed until turned off." if active_fx in ("nightcore", "vaporwave") else ""
    await ctx.send(f"🏃 Speed set to **{multiplier:g}x**.{note}")
    if player and player.current:
        await refresh_now_playing(player)


@bot.command()
@commands.guild_only()
async def pitch(ctx, semitones: float = None):
    if semitones is None:
        await ctx.send(f"🎼 Current pitch shift: **{guild_pitch[ctx.guild.id]:+.1f} semitones**")
        return
    if not await dj_check(ctx):
        return
    if not -12 <= semitones <= 12:
        await ctx.send("❌ Pitch must be between -12 and +12 semitones.")
        return
    guild_pitch[ctx.guild.id] = float(semitones)
    player: LuffyPlayer = ctx.voice_client
    if player and getattr(player, "connected", False):
        try:
            await apply_filters(player)
        except Exception as e:
            await ctx.send(f"❌ Pitch saved, but couldn't update the live player: {e}")
            save_music_settings()
            return
    save_music_settings()
    active_fx = guild_effect[ctx.guild.id]
    note = f"\n-# Note: **{active_fx.title()}** overrides custom pitch until turned off." if active_fx in ("nightcore", "vaporwave") else ""
    await ctx.send(f"🎼 Pitch set to **{semitones:+.1f} semitones**.{note}")
    if player and player.current:
        await refresh_now_playing(player)
