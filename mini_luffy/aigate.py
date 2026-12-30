"""AI lock: the AI features (mention/reply chat, image descriptions, ,summarize, ,ask-deep, smart reactions,
,cook/,chill modes) are OFF in every server until the bot owner unlocks that server.

Owner flow:
  ,aicode [uses]        -> generates a code in the current channel (run in a private channel). Default 1 use, max 25.
  ,unlockai             -> (owner) unlock the current server directly, no code needed
  ,lockai [server_id]   -> (owner) lock the current / given server again
  ,ailist               -> (owner) unlocked servers + how many codes are still unused
  ,revokecodes          -> (owner) delete every unused code
Server flow:
  ,unlockai <code>      -> anyone with Manage Server redeems a code you gave them
  ,aistatus             -> shows whether this server is unlocked
Only a hash of each code is stored, so the file never reveals live codes.
"""

import hashlib
import secrets
import time

from .config import EMOJI, OWNER_ID
from .core import bot
from .storage import get_guild_prefix
from .store import load_json, save_json

AI_GATE_FILE = "ai_unlocked.json"
MAX_CODE_USES = 25
NOTICE_COOLDOWN = 300  # seconds between "AI is locked" replies per server

_data = load_json(AI_GATE_FILE)
if not isinstance(_data, dict):
    _data = {}
if not isinstance(_data.get("guilds"), dict):
    _data["guilds"] = {}
if not isinstance(_data.get("codes"), dict):
    _data["codes"] = {}
_last_notice = {}                # guild_id -> ts


def _save():
    try:
        save_json(AI_GATE_FILE, _data)
        return True
    except Exception as exc:
        print(f"[AIGate] Failed to save {AI_GATE_FILE}: {exc!r}")
        return False

def _hash(code):
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()

def is_ai_unlocked(guild_id):
    return str(guild_id) in _data["guilds"]

def ai_allowed(message):
    """The one check every AI feature calls. Server-only."""
    guild = getattr(message, "guild", None)
    if guild is None:
        return False
    return is_ai_unlocked(guild.id)

def ai_allowed_ctx(ctx):
    guild = getattr(ctx, "guild", None)
    if guild is None:
        return False
    return is_ai_unlocked(guild.id)

def locked_notice_due(guild_id):
    """True at most once per NOTICE_COOLDOWN, so a locked server isn't spammed with replies."""
    now = time.time()
    if len(_last_notice) > 256:
        cutoff = now - NOTICE_COOLDOWN
        for gid, ts in list(_last_notice.items()):
            if ts < cutoff:
                _last_notice.pop(gid, None)
    if now - _last_notice.get(guild_id, 0) < NOTICE_COOLDOWN:
        return False
    _last_notice[guild_id] = now
    return True

def locked_text(prefix=","):
    return f"{EMOJI['lockx']} AI is locked on this server. Ask the bot owner for an unlock code, then run `{prefix}unlockai <code>`."

def _is_owner(ctx):
    return getattr(getattr(ctx, "author", None), "id", None) == OWNER_ID

def _can_manage(ctx):
    if _is_owner(ctx):
        return True
    guild = getattr(ctx, "guild", None)
    author = getattr(ctx, "author", None)
    perms = getattr(author, "guild_permissions", None)
    return bool(guild and perms and getattr(perms, "manage_guild", False))


@bot.command(name="aicode", with_app_command=False)
async def aicode(ctx, uses: int = 1):
    if not _is_owner(ctx) or ctx.guild is None:
        return
    uses = max(1, min(uses, MAX_CODE_USES))
    code = f"LUFFY-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
    code_hash = _hash(code)
    _data["codes"][code_hash] = {"uses": uses, "created": int(time.time())}
    if not _save():
        _data["codes"].pop(code_hash, None)
        await ctx.send(f"{EMOJI['cross']} Couldn't save the unlock code right now.")
        return
    try:
        prefix = get_guild_prefix(ctx)
        await ctx.send(
            f"{EMOJI['permission']} New AI unlock code (**{uses}** use{'s' if uses != 1 else ''}):\n`{code}`\n"
            f"Redeem with `{prefix}unlockai {code}` in the target server. "
            f"Use this in a private channel and delete the message once you've shared it."
        )
    except Exception:
        _data["codes"].pop(code_hash, None)
        _save()


@bot.command(name="unlockai")
async def unlockai(ctx, code: str = None):
    if ctx.guild is None:
        return
    gid = str(ctx.guild.id)
    if is_ai_unlocked(ctx.guild.id):
        if code is not None:
            try:
                await ctx.message.delete()  # don't leave an unused code sitting in chat
            except Exception:
                pass
        await ctx.send(f"{EMOJI['unlock']} AI is already unlocked on this server.")
        return
    if code is None:
        if _is_owner(ctx):
            _data["guilds"][gid] = {"at": int(time.time()), "by": ctx.author.id, "via": "owner"}
            if not _save():
                _data["guilds"].pop(gid, None)
                await ctx.send(f"{EMOJI['cross']} Couldn't save AI unlock state.")
                return
            await ctx.send(f"{EMOJI['unlock']} AI unlocked on this server.")
        else:
            prefix = get_guild_prefix(ctx)
            await ctx.send(f"{EMOJI['lockx']} Usage: `{prefix}unlockai <code>` - get a code from the bot owner.")
        return
    try:
        await ctx.message.delete()  # hide the code from the channel
    except Exception:
        pass
    if not _can_manage(ctx):
        await ctx.send(f"{EMOJI['cross']} You need **Manage Server** to unlock AI here.")
        return
    code_hash = _hash(code)
    entry = _data["codes"].get(code_hash)
    if not isinstance(entry, dict):
        await ctx.send(f"{EMOJI['cross']} Invalid or already-used code.")
        return
    uses_value = entry.get("uses")
    if not isinstance(uses_value, int) or isinstance(uses_value, bool) or uses_value <= 0:
        _data["codes"].pop(code_hash, None)
        _save()
        await ctx.send(f"{EMOJI['cross']} Invalid or already-used code.")
        return
    prev_entry = dict(entry)
    entry["uses"] = uses_value - 1
    if entry["uses"] <= 0:
        _data["codes"].pop(code_hash, None)
    _data["guilds"][gid] = {"at": int(time.time()), "by": ctx.author.id, "via": "code"}
    if not _save():
        _data["guilds"].pop(gid, None)
        _data["codes"][code_hash] = prev_entry
        await ctx.send(f"{EMOJI['cross']} Couldn't save AI unlock state. Please try again.")
        return
    await ctx.send(f"{EMOJI['unlock']} **AI unlocked** on this server. Mention me or reply to me to chat.")

@bot.command(name="lockai", with_app_command=False)
async def lockai(ctx, guild_id: int = None):
    if not _is_owner(ctx):
        return
    target = guild_id or (ctx.guild.id if ctx.guild else None)
    prev = _data["guilds"].pop(str(target), None) if target is not None else None
    if target is None or prev is None:
        await ctx.send("That server wasn't unlocked.")
        return
    if not _save():
        _data["guilds"][str(target)] = prev
        await ctx.send(f"{EMOJI['cross']} Couldn't save AI lock state.")
        return
    await ctx.send(f"{EMOJI['lockx']} AI locked for `{target}`.")

@bot.command(name="ailist", with_app_command=False)
async def ailist(ctx):
    if not _is_owner(ctx):
        return
    import discord
    from .embeds import ACCENT_SUCCESS
    lines = []
    for gid in list(_data["guilds"])[:60]:
        guild = None
        try:
            guild = bot.get_guild(int(gid))
        except (TypeError, ValueError):
            pass
        lines.append(f"• **{guild.name if guild else 'unknown server'}** (`{gid}`)")
    if len(_data["guilds"]) > 60:
        lines.append(f"… and {len(_data['guilds']) - 60} more")
    body = "\n".join(lines) or "None yet."
    embed = discord.Embed(
        title=f"{EMOJI['unlock']} Unlocked Servers ({len(_data['guilds'])})",
        description=body[:3500],
        color=ACCENT_SUCCESS,
    )
    embed.set_author(name=f"{EMOJI['robot']} AI ACCESS REGISTRY")
    embed.set_footer(text=f"{EMOJI['permission']} Unused unlock codes: {len(_data['codes'])}")
    await ctx.send(embed=embed)

@bot.command(name="revokecodes", with_app_command=False)
async def revokecodes(ctx):
    if not _is_owner(ctx):
        return
    prev_codes = dict(_data["codes"])
    n = len(prev_codes)
    _data["codes"].clear()
    if not _save():
        _data["codes"].update(prev_codes)
        await ctx.send(f"{EMOJI['cross']} Couldn't save revoked codes state.")
        return
    await ctx.send(f"{EMOJI['trash']} Deleted **{n}** unused code(s).")

@bot.command(name="aistatus")
async def aistatus(ctx):
    if ctx.guild is None:
        return
    prefix = get_guild_prefix(ctx)
    await ctx.send(
        f"{EMOJI['unlock']} AI is **unlocked** on this server."
        if is_ai_unlocked(ctx.guild.id)
        else locked_text(prefix)
    )
