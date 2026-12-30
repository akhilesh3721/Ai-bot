import aiohttp
import asyncio
import discord
import json
import random
import re
import time

from .aigate import ai_allowed
from .config import FAST_MODELS, KLIPY_API_KEY, OWNER_ID
from .core import bot
from .llm import complete
from .plain import plain_messages
from .store import load_json, save_json


# --- SITUATIONAL REACTIONS & GIFS ---
# Owner-toggleable flags, persisted as {"enabled": bool}. smart_react costs real LLM calls, so it is opt-in.
TOGGLES = {
    "reactions": {"file": "reactions_enabled.json", "default": True},
    "smart_react": {"file": "smart_react_enabled.json", "default": False},
}
for _t in TOGGLES.values():
    _loaded = load_json(_t["file"])
    _t["enabled"] = bool(_loaded.get("enabled", _t["default"])) if isinstance(_loaded, dict) else _t["default"]

SMART_REACT_MODEL = FAST_MODELS[0]      # cheapest/fastest model, no fallback chain - keep this light
SMART_REACT_CHANCE = 0.25               # only classify ~25% of messages the keyword table missed
SMART_REACT_COOLDOWN_SECONDS = 12       # per channel, since each call is a real (small) LLM cost
SMART_REACT_MAX_CHARS = 300
last_smart_react_time = {}  # channel_id -> timestamp

SMART_REACT_SYSTEM = (
    'Classify the vibe of ONE Discord message for a reaction bot. Reply with ONLY compact JSON, '
    'nothing else: {"emoji": "<single fitting emoji or null>", "gif": "<2-4 word gif search query or null>"}. '
    "Most casual/neutral messages deserve null for both - be selective, only react to messages with "
    "real emotional content (hype, sadness, anger, shock, humor, celebration, etc)."
)

def classify_smart_reaction(content):
    """One small LLM call to pick an emoji/gif-query for a message the keyword table didn't catch."""
    try:
        raw = complete(
            SMART_REACT_MODEL,
            [
                {"role": "system", "content": SMART_REACT_SYSTEM},
                {"role": "user", "content": content[:SMART_REACT_MAX_CHARS]},
            ],
            max_tokens=40,
            temperature=0.4,
            stat="smart_react_uses",
        ).strip()
        raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.I).strip()
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None, None
        emoji = data.get("emoji")
        gif = data.get("gif")
        emoji = emoji.strip() if isinstance(emoji, str) and emoji.strip() else None
        gif = gif.strip() if isinstance(gif, str) and gif.strip() else None
        return emoji, gif
    except Exception as e:
        print(f"Smart react classify failed: {e}")
        return None, None

REACT_CHANCE = 0.6       # don't react to literally every match - keeps it feeling natural
GIF_COOLDOWN_SECONDS = 25  # per-channel, so gifs don't spam
last_gif_time = {}  # channel_id -> monotonic timestamp

# (name, regex, possible emojis, gif search query or None, chance to send a gif when matched)
SITUATIONS = [
    ("congrats", re.compile(r"\b(congrat(s|ulations)?|gg+|well done|nice job|proud of (you|u))\b", re.I),
     ["🎉", "👏"], "congratulations celebration", 0.25),
    ("sad", re.compile(r"\b(rip|so sad|i'?m sad|feeling down|depressed|crying)\b|:\(|😭", re.I),
     ["😢"], "sad anime crying", 0.2),
    ("funny", re.compile(r"\b(lol+|lmao+|rofl|haha+)\b|💀", re.I),
     ["😂"], None, 0),
    ("love", re.compile(r"\b(love (you|u)|i love|so cute)\b|❤️", re.I),
     ["❤️"], None, 0),
    ("angry", re.compile(r"\b(so mad|pissed|furious|so angry)\b", re.I),
     ["😠"], "angry rage anime", 0.15),
    ("fire", re.compile(r"\b(fire|so lit|goated|banger)\b", re.I),
     ["🔥"], None, 0),
    ("shock", re.compile(r"\b(no way|bro what|wtf happened|i'?m shocked)\b", re.I),
     ["😳"], "shocked surprised anime", 0.15),
    ("win", re.compile(r"\b(i won|we won|victory|clutch(ed)?)\b", re.I),
     ["🏆"], "victory celebration anime", 0.2),
    ("lose", re.compile(r"\b(i lost|we lost|i died|game over)\b", re.I),
     ["💀"], "defeat sad anime", 0.15),
    ("onepiece", re.compile(r"\b(one piece|luffy|zoro|gear 5|straw ?hat)\b", re.I),
     ["🏴‍☠️"], None, 0),
    ("minecraft", re.compile(r"\b(creeper|enderman|minecraft)\b", re.I),
     ["⛏️"], None, 0),
]

KLIPY_CUSTOMER_ID = "mini-luffy-bot"  # static id is fine for a single-bot app, not per-user


def _valid_http_url(url):
    return url if isinstance(url, str) and url.lower().startswith(("http://", "https://")) else None


async def fetch_gif(query):
    """Fetch a random gif URL from Klipy for a search query. Returns None if unavailable."""
    if not KLIPY_API_KEY or not isinstance(query, str) or not query.strip():
        return None
    url = f"https://api.klipy.com/api/v1/{KLIPY_API_KEY}/gifs/search"
    params = {
        "q": query.strip()[:80],
        "customer_id": KLIPY_CUSTOMER_ID,
        "per_page": 12,
        "page": 1,
        "content_filter": "high",
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
            async with session.get(url, params=params) as resp:
                if resp.status != 200:
                    print(f"Klipy HTTP {resp.status}: {await resp.text()}")
                    return None
                data = await resp.json()
                if not isinstance(data, dict):
                    return None
                inner = data.get("data")
                items = inner.get("data") if isinstance(inner, dict) else None
                if not isinstance(items, list) or not items:
                    return None
                item = random.choice([i for i in items if isinstance(i, dict)] or [{}])
                files = item.get("file") or item.get("files") or {}
                if not isinstance(files, dict):
                    return None
                # Klipy's exact response shape isn't fully documented publicly - try
                # a few plausible layouts (quality-tiered vs flat) before giving up.
                for key in ("md", "hd", "sm"):
                    tier = files.get(key)
                    if isinstance(tier, dict):
                        gif = tier.get("gif") or tier
                        if isinstance(gif, dict):
                            found = _valid_http_url(gif.get("url"))
                            if found:
                                return found
                gif = files.get("gif")
                if isinstance(gif, dict):
                    found = _valid_http_url(gif.get("url"))
                    if found:
                        return found
                found = _valid_http_url(gif)
                if found:
                    return found
                print(f"Klipy response shape unrecognized: {item}")
                return None
    except Exception as e:
        print(f"Klipy fetch failed: {e}")
        return None


async def handle_situational_reactions(message):
    if not TOGGLES["reactions"]["enabled"] or not message.content:
        return
    content = message.content
    cid = message.channel.id
    for name, pattern, emojis, gif_query, gif_chance in SITUATIONS:
        if not pattern.search(content):
            continue
        if random.random() <= REACT_CHANCE:
            try:
                await message.add_reaction(random.choice(emojis))
            except Exception as e:
                print(f"Reaction failed ({name}): {e}")
        if gif_query and gif_chance > 0:
            now = time.monotonic()
            prev = last_gif_time.get(cid, -GIF_COOLDOWN_SECONDS - 1)
            if now - prev > GIF_COOLDOWN_SECONDS:
                if random.random() <= gif_chance:
                    last_gif_time[cid] = now
                    gif_url = await fetch_gif(gif_query)
                    if not gif_url:
                        if last_gif_time.get(cid) == now:
                            last_gif_time[cid] = prev
                    else:
                        try:
                            with plain_messages():
                                await message.channel.send(gif_url, allowed_mentions=discord.AllowedMentions.none())
                        except Exception as e:
                            print(f"GIF send failed ({name}): {e}")
        return  # only act on the first matched situation per message

    # Nothing in the keyword table matched - optionally fall back to a small LLM
    # classification call, gated by chance + cooldown so it stays cheap.
    if TOGGLES["smart_react"]["enabled"] and ai_allowed(message):
        now = time.monotonic()
        prev_sr = last_smart_react_time.get(cid, -SMART_REACT_COOLDOWN_SECONDS - 1)
        if now - prev_sr > SMART_REACT_COOLDOWN_SECONDS:
            if random.random() <= SMART_REACT_CHANCE:
                last_smart_react_time[cid] = now
                emoji, gif_query = await asyncio.to_thread(classify_smart_reaction, content)
                if emoji:
                    try:
                        await message.add_reaction(emoji)
                    except Exception as e:
                        print(f"Smart reaction failed: {e}")
                if gif_query:
                    gif_now = time.monotonic()
                    prev_gif = last_gif_time.get(cid, -GIF_COOLDOWN_SECONDS - 1)
                    if gif_now - prev_gif > GIF_COOLDOWN_SECONDS:
                        last_gif_time[cid] = gif_now
                        gif_url = await fetch_gif(gif_query)
                        if not gif_url:
                            if last_gif_time.get(cid) == gif_now:
                                last_gif_time[cid] = prev_gif
                        else:
                            try:
                                with plain_messages():
                                    await message.channel.send(gif_url, allowed_mentions=discord.AllowedMentions.none())
                            except Exception as e:
                                print(f"Smart react GIF send failed: {e}")

async def _toggle_command(ctx, key, toggle, label, extra=""):
    """Shared owner-only on/off handler for `reactions` and `smartreact`."""
    if ctx.author.id != OWNER_ID:
        return
    state = TOGGLES[key]
    cmd = ctx.command.name
    if toggle is None:
        await ctx.send(f"{label} currently **{'ON' if state['enabled'] else 'OFF'}**.\n{extra}Use `,{cmd} on` or `,{cmd} off`.")
        return
    previous = state["enabled"]
    if toggle.lower() in ("on", "enable", "true"):
        state["enabled"] = True
    elif toggle.lower() in ("off", "disable", "false"):
        state["enabled"] = False
    else:
        await ctx.send(f"Usage: `,{cmd} on` or `,{cmd} off`")
        return
    try:
        save_json(state["file"], {"enabled": state["enabled"]})
    except Exception as e:
        state["enabled"] = previous
        await ctx.send(f"❌ Couldn't save that toggle: {e}")
        return
    await ctx.send(f"✅ {label} turned **{'ON' if state['enabled'] else 'OFF'}**.")

@bot.command(with_app_command=False)
async def reactions(ctx, toggle: str = None):
    await _toggle_command(ctx, "reactions", toggle, "Situational reactions/gifs are")

@bot.command(with_app_command=False)
async def smartreact(ctx, toggle: str = None):
    await _toggle_command(
        ctx, "smart_react", toggle, "Smart (LLM-based) reactions are",
        extra=f"This costs real LLM calls on messages the keyword table misses (~{int(SMART_REACT_CHANCE*100)}% "
              f"chance, {SMART_REACT_COOLDOWN_SECONDS}s cooldown per channel). ",
    )
