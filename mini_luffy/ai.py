import re
import time
from datetime import datetime
from memory import get_memory, get_profile
from search import web_search

from .config import CHANNEL_HISTORY_TOTAL_CHAR_CAP, MEMORY_CHAR_CAP, MEMORY_LIMIT, MODE_PROMPTS, OWNER_ID, RATE_LIMIT_SECONDS, SIMPLE_PROMPT_PATTERN, SYSTEM_PROMPT_TEMPLATE, WEB_CHAR_CAP, WEB_SEARCH_TRIGGERS
from .core import bot
from .storage import channel_history, get_ai_mode, get_guild_prefix, last_ai_use


def is_command_message(message):
    if not message.content:
        return False
    prefix = get_guild_prefix(message)
    return message.content.startswith(prefix) or (
        bot.user
        and (
            message.content.startswith(f"<@{bot.user.id}>")
            or message.content.startswith(f"<@!{bot.user.id}>")
        )
    )

# --- HELPERS ---
BLOCKED_WORDS_PATTERN = re.compile(
    r"\b(myre+|punde+|kunne+|pa+ri+|a+ndi+|oo+mbu+|myr|thanth[ae]+)\b",
    re.IGNORECASE,
)


def filter_cursed_words(text):
    """Strip/replace cursed Mallu slang words from AI output as a safety net."""
    if not text:
        return text
    return BLOCKED_WORDS_PATTERN.sub("***", text)


def get_mentioned_text(message):
    bot_id = getattr(getattr(bot, "user", None), "id", None)
    mentions = getattr(message, "mentions", None) or []
    others = [
        f"{getattr(u, 'display_name', getattr(u, 'name', 'unknown'))} ({u.id})"
        for u in mentions
        if bot_id is None or u.id != bot_id
    ]
    return "\n".join(others) if others else "None"

# --- PERSONALIZATION: nickname/fact "remember" commands + server emoji awareness ---
# Checked in this order - nickname patterns first since "remember that I'm Akhil"
# should set the nickname, not become a generic fact bullet that also happens
# to contain a name.
NICKNAME_PATTERNS = [
    re.compile(r"^(?:remember(?: that)? )?(?:you (?:can|should) )?call me (.+)$", re.IGNORECASE),
    re.compile(r"^remember(?: that)? my name is (.+)$", re.IGNORECASE),
    re.compile(r"^(?:remember(?: that)? )?from now on,? call me (.+)$", re.IGNORECASE),
]
GENERIC_REMEMBER_PATTERN = re.compile(r"^remember(?: that)? (.+)$", re.IGNORECASE)

# A couple of common romanized-Manglish words - just enough to flag "this user
# tends to text in Manglish" for familiarity tracking, not a full detector.
MANGLISH_MARKERS = (
    "ariyilla", "sheriyalle", "enthina", "ninak", "polum", "ippo", "cheyyam",
    "mone", "aliya", "myre", "poda", "entha", "ninne",
)


def parse_remember_command(prompt: str) -> dict | None:
    """If the user explicitly asked the bot to remember something, extract
    what action to take. Returns {"type": "nickname", "value": ...} or
    {"type": "fact", "value": ...}, or None if this isn't a remember command."""
    text = prompt.strip()
    for pattern in NICKNAME_PATTERNS:
        match = pattern.match(text)
        if match:
            nickname = match.group(1).strip().strip(".!").strip()
            if nickname:
                return {"type": "nickname", "value": nickname}

    if text.endswith("?"):
        return None  # e.g. "remember when we did X?" is a question, not an instruction to store a fact

    match = GENERIC_REMEMBER_PATTERN.match(text)
    if match:
        fact = match.group(1).strip().strip(".!").strip()
        if fact:
            return {"type": "fact", "value": fact}

    return None


def detect_language_style(prompt: str) -> str | None:
    """Lightweight heuristic so familiarity tracking knows whether a user
    tends to text in Manglish, used to help the bot switch faster for regulars."""
    lower = prompt.lower()
    if any(marker in lower for marker in MANGLISH_MARKERS):
        return "manglish"
    return None


MAX_EMOJIS_IN_PROMPT = 40  # cap so a huge emoji server doesn't blow the token budget

def get_server_context(message) -> str:
    """Builds a short system-message describing which server/channel the bot
    is in and which custom emojis are available, so replies can reference
    them naturally (e.g. reacting to hype with a server's own hype emoji)."""
    guild = getattr(message, "guild", None)
    if guild is None:
        return "Context: this is a Direct Message - there is no server, so don't use any server-specific emojis."

    channel_name = getattr(getattr(message, "channel", None), "name", None) or "unknown"
    lines = [f"Server: {getattr(guild, 'name', 'unknown')} | Channel: #{channel_name}"]

    emojis = []
    try:
        for emoji in getattr(guild, "emojis", ()) or ():
            try:
                usable = emoji.is_usable()
            except Exception:
                usable = False
            if usable:
                emojis.append(emoji)
                if len(emojis) >= MAX_EMOJIS_IN_PROMPT:
                    break
    except Exception:
        emojis = []
    if emojis:
        emoji_list = ", ".join(f"{getattr(e, 'name', 'emoji')} -> {str(e)}" for e in emojis)
        lines.append(
            "Custom emojis available in this server (name -> exact code to use): "
            f"{emoji_list}. "
            "You may use one of these when it genuinely fits the moment (hype, funny, sad, etc), "
            "written exactly as shown. Don't force one into every reply, and never invent an emoji "
            "code that isn't in this list."
        )
    return "\n".join(lines)

PROMPT_CHAR_CAP = 800  # cap on raw user prompt to avoid huge pastes costing tokens

def clean_prompt(message):
    text = getattr(message, "content", None) or ""
    bot_id = getattr(getattr(bot, "user", None), "id", None)
    if bot_id is not None:
        for pattern in (f"<@{bot_id}>", f"<@!{bot_id}>"):
            text = text.replace(pattern, "")
    text = text.strip()
    return (text or "Hello")[:PROMPT_CHAR_CAP]

async def should_respond(message):
    bot_user = getattr(bot, "user", None)
    bot_id = getattr(bot_user, "id", None)
    if bot_id is not None:
        mentions = getattr(message, "mentions", None) or []
        if any(getattr(u, "id", None) == bot_id for u in mentions):
            return True
    reference = getattr(message, "reference", None)
    if reference is not None and getattr(reference, "message_id", None) is not None:
        if bot_id is None:
            return False
        try:
            replied = await message.channel.fetch_message(reference.message_id)
            return getattr(getattr(replied, "author", None), "id", None) == bot_id
        except Exception:
            return False
    return False

def is_rate_limited(user_id):
    now = time.time()
    last = last_ai_use.get(user_id, 0)
    if now - last < RATE_LIMIT_SECONDS:
        return True
    last_ai_use[user_id] = now
    return False

def build_messages(message, prompt):
    is_owner = message.author.id == OWNER_ID

    profile = get_profile(message.author.id)
    if not isinstance(profile, dict):
        profile = {}
    nickname = profile.get("nickname") or ""
    display_name = nickname or getattr(getattr(message, "author", None), "display_name", "User")

    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        owner_status="OWNER" if is_owner else "NOT OWNER",
        username=message.author.name,
        display_name=display_name,
        mentioned_text=get_mentioned_text(message),
        current_date=datetime.now().strftime("%d %B %Y"),
    )
    messages = [{"role": "system", "content": system_prompt}]

    mode_prompt = MODE_PROMPTS.get(get_ai_mode(message))
    if mode_prompt:
        messages.append({"role": "system", "content": mode_prompt})

    if nickname:
        messages.append({
            "role": "system",
            "content": f"This user asked you to call them \"{nickname}\" - always address them by that name, not their Discord username.",
        })

    facts = profile.get("facts") or []
    if isinstance(facts, (list, tuple)) and facts:
        facts_text = "\n".join(f"- {f}" for f in facts)
        messages.append({
            "role": "system",
            "content": f"Facts this user explicitly asked you to remember about them:\n{facts_text}\nUse these naturally when relevant, don't just recite them.",
        })

    try:
        interactions = int(profile.get("interactions", 0) or 0)
    except (TypeError, ValueError):
        interactions = 0
    if interactions >= 10:
        messages.append({"role": "system", "content": "This is a regular who talks to you often - you can be a bit more casual/familiar with them."})

    # NEW: server name, channel, and usable custom emojis so replies can fit the server's vibe.
    messages.append({"role": "system", "content": get_server_context(message)})

    # Skip memory/history for trivial prompts (greetings, "thanks", etc) - they
    # don't need context and this is where most wasted tokens go.
    is_simple = bool(SIMPLE_PROMPT_PATTERN.match(prompt.strip()))

    if not is_simple:
        try:
            stored = get_memory(str(message.author.id))
        except Exception:
            stored = []
        if isinstance(stored, (list, tuple)):
            past_memories = [
                m for m in stored[-MEMORY_LIMIT:] if isinstance(m, dict) and m.get("message")
            ]
        else:
            past_memories = []
        if past_memories:
            memory_text = "\n".join(str(m["message"]) for m in past_memories)[:MEMORY_CHAR_CAP]
            messages.append({"role": "system", "content": f"Previous memories:\n{memory_text}"})

        history = channel_history.get(message.channel.id) or []
        if isinstance(history, (list, tuple)):
            recent_history = history[-50:]
        else:
            recent_history = []
        if recent_history:
            history_text = "\n".join(str(name) + ": " + str(content) for name, content in recent_history)
            history_text = history_text[-CHANNEL_HISTORY_TOTAL_CHAR_CAP:]  # keep most recent
            messages.append({"role": "system", "content": f"Recent channel context:\n{history_text}"})

    if any(x in prompt.lower() for x in WEB_SEARCH_TRIGGERS):
        results = web_search(prompt)
        if results:
            messages.append({"role": "system", "content": f"Web results:\n{results[:WEB_CHAR_CAP]}"})

    messages.append({"role": "user", "content": prompt})
    return messages
