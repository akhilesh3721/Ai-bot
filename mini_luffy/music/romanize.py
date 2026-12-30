"""Indic script -> casual Latin letters ("Manglish" / "Tanglish" / "Hinglish") for lyrics.

Two layers:
  * romanize_lines()  - asks the bot's LLM (llm.py) for natural chat-style spelling, one batch per song, cached.
  * rule_romanize()   - offline, instant, deterministic fallback (also used if the LLM is down or drops lines).
Transliteration only - nothing is translated.
"""

import asyncio
import re
from collections import OrderedDict

# --- script detection ---------------------------------------------------------------------------------
SCRIPTS = {
    "devanagari": (0x0900, 0x097F),
    "tamil": (0x0B80, 0x0BFF),
    "malayalam": (0x0D00, 0x0D7F),
}
SCRIPT_LABEL = {"devanagari": "Hinglish", "tamil": "Tanglish", "malayalam": "Manglish"}
_IGNORED = {0x200B, 0x200C, 0x200D}  # zero-width joiners used inside Indic words


def script_of(ch):
    cp = ord(ch)
    for name, (lo, hi) in SCRIPTS.items():
        if lo <= cp <= hi:
            return name
    return None


def detect_script(text: str):
    """Most common Indic script in `text` (None if there is none) - decides the label and rule table."""
    counts = {}
    for ch in text:
        s = script_of(ch)
        if s:
            counts[s] = counts.get(s, 0) + 1
    return max(counts, key=counts.get) if counts else None


def has_indic(text: str) -> bool:
    return detect_script(text) is not None


# --- tables -----------------------------------------------------------------------------------------
# Devanagari ------------------------------------------------------------------------------------------
DEV_CONS = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसहळ",
    "k kh g gh n ch chh j jh n t th d dh n t th d dh n p ph b bh m y r l v sh sh s h l".split()))
DEV_NUKTA = {"क": "q", "ख": "kh", "ग": "gh", "ज": "z", "ड": "r", "ढ": "rh", "फ": "f", "य": "y"}
DEV_VOW = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai",
           "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e"}
DEV_SIGN = {"ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai",
            "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e"}
# Malayalam -------------------------------------------------------------------------------------------
MAL_CONS = dict(zip("കഖഗഘങചഛജഝഞടഠഡഢണതഥദധനപഫബഭമയരലവശഷസഹളഴറ",
    "k kh g gh n ch chh j jh n t th d dh n th th d dh n p ph b bh m y r l v sh sh s h l zh R".split()))
MAL_CHILLU = {"ൻ": "n", "ർ": "r", "ൽ": "l", "ൾ": "l", "ൺ": "n", "ൿ": "k"}
MAL_VOW = {"അ": "a", "ആ": "aa", "ഇ": "i", "ഈ": "ee", "ഉ": "u", "ഊ": "oo", "ഋ": "ru", "എ": "e", "ഏ": "e",
           "ഐ": "ai", "ഒ": "o", "ഓ": "o", "ഔ": "au"}
MAL_SIGN = {"ാ": "a", "ി": "i", "ീ": "ee", "ു": "u", "ൂ": "oo", "ൃ": "ru", "െ": "e", "േ": "e",
            "ൈ": "ai", "ൊ": "o", "ോ": "o", "ൌ": "au", "ൗ": "au"}
# Tamil -----------------------------------------------------------------------------------------------
TAM_CONS = dict(zip("கஙசஞடணதநபமயரலவழளறனஜஷஸஹ",
    "k ng ch nj t n th n p m y r l v zh l R n j sh s h".split()))
TAM_VOW = {"அ": "a", "ஆ": "aa", "இ": "i", "ஈ": "ee", "உ": "u", "ஊ": "oo", "எ": "e", "ஏ": "ee",
           "ஐ": "ai", "ஒ": "o", "ஓ": "oo", "ஔ": "au"}
TAM_SIGN = {"ா": "a", "ி": "i", "ீ": "ee", "ு": "u", "ூ": "oo", "ெ": "e", "ே": "e",
            "ை": "ai", "ொ": "o", "ோ": "o", "ௌ": "au"}
# Tamil has one letter for k/g, ch/s/j, t/d, th/dh, p/b: voiced between vowels or after a nasal.
TAM_VOICED = {"k": "g", "ch": "s", "t": "d", "th": "dh", "p": "b"}
TAM_NASAL_PULLI = {"ng", "nj", "n", "m"}

VIRAMA = {"devanagari": "्", "tamil": "்", "malayalam": "്"}
ANUSVARA = {"ं": "n", "ँ": "n", "ം": "m", "ஂ": "m"}
VISARGA = {"ः": "h", "ഃ": "h", "ஃ": "h"}
NUKTA = "़"


def _parse_word(word, script):
    """Split an Indic word into units [cons, vowel, flags]. vowel: None = inherent 'a', '' = suppressed."""
    cons = {"devanagari": DEV_CONS, "malayalam": MAL_CONS, "tamil": TAM_CONS}[script]
    vow = {"devanagari": DEV_VOW, "malayalam": MAL_VOW, "tamil": TAM_VOW}[script]
    sign = {"devanagari": DEV_SIGN, "malayalam": MAL_SIGN, "tamil": TAM_SIGN}[script]
    virama = VIRAMA[script]
    units, i = [], 0
    chars = [c for c in word if ord(c) not in _IGNORED]
    while i < len(chars):
        c = chars[i]
        if c in cons:
            units.append([cons[c], None, "", c])
        elif c == NUKTA and units and units[-1][3] in DEV_NUKTA:
            units[-1][0] = DEV_NUKTA[units[-1][3]]
        elif c in sign and units:
            units[-1][1] = sign[c]
        elif c == virama and units:
            units[-1][1] = ""
            units[-1][2] = "virama"
        elif c in vow:
            units.append(["", vow[c], "", c])
        elif script == "malayalam" and c in MAL_CHILLU:
            units.append([MAL_CHILLU[c], "", "chillu", c])
        elif c in ANUSVARA:
            units.append([ANUSVARA[c], "", "anusvara", c])
        elif c in VISARGA:
            units.append([VISARGA[c], "", "visarga", c])
        else:
            units.append([c, "", "other", c])
        i += 1
    return units


def _render_devanagari(units):
    # conjunct specials
    out, n = [], len(units)
    for idx, (c, v, flag, orig) in enumerate(units):
        if flag in ("anusvara", "visarga", "other"):
            out.append(c)
            continue
        if v is None:  # inherent schwa: Hindi drops it at word end and in V C_ C V position
            last = idx == n - 1
            prev_has_vowel = idx > 0 and units[idx - 1][1] != ""
            next_explicit = idx + 1 < n and units[idx + 1][1] not in (None, "")
            if last or (idx > 0 and prev_has_vowel and next_explicit):
                v = ""
            else:
                v = "a"
        # Detect Devanagari conjunct ज्ञ (ज् + ञ) directly from parsed units
        if idx + 1 < n and orig == "ज" and flag == "virama" and units[idx + 1][3] == "ञ":
            out.append("g")
            continue
        if idx > 0 and orig == "ञ" and units[idx - 1][3] == "ज" and units[idx - 1][2] == "virama":
            out.append("y" + v)
            continue
        out.append(c + v)
    return "".join(out)


def _render_malayalam(units):
    out, n = [], len(units)
    for idx, (c, v, flag, orig) in enumerate(units):
        if flag in ("anusvara", "visarga", "other", "chillu"):
            out.append(c)
            continue
        if v is None:
            v = "a"
        elif v == "" and flag == "virama" and idx == n - 1:
            v = "u"  # word-final chandrakkala is pronounced as a short "u"
        out.append(c + v)
    w = "".join(out)
    for old, new in (("nR", "nt"), ("RR", "tt"), ("R", "r"), ("thth", "tth"), ("kk", "kk")):
        w = w.replace(old, new)
    return w


def _render_tamil(units):
    out, n = [], len(units)
    prev = "start"  # start | vowel | nasal_pulli | pulli | other
    for idx, (c, v, flag, orig) in enumerate(units):
        if flag in ("anusvara", "visarga", "other"):
            out.append(c)
            prev = "other"
            continue
        base = c
        geminate_next = flag == "virama" and idx + 1 < n and units[idx + 1][3] == orig
        if c in TAM_VOICED and prev in ("vowel", "nasal_pulli") and not geminate_next:
            base = TAM_VOICED[c]
        elif c == "ch" and prev == "start":
            base = "s"
        elif c == "R":  # ற: "r" alone, "ndr" after ன், "tt" when doubled
            if prev == "nasal_pulli" and idx and units[idx - 1][3] == "ன":
                base = "dr"
            elif prev == "pulli" and idx and units[idx - 1][3] == "ற":
                base = "t"
                out[-1] = "t"
            elif flag == "virama" and idx + 1 < n and units[idx + 1][3] == "ற":
                base = "t"
            else:
                base = "r"
        if v is None:
            v = "a"
        out.append(base + v)
        if flag == "virama":
            prev = "nasal_pulli" if c in TAM_NASAL_PULLI else "pulli"
        else:
            prev = "vowel"
    return "".join(out)


_RENDER = {"devanagari": _render_devanagari, "malayalam": _render_malayalam, "tamil": _render_tamil}
_RUN = re.compile(r"[\u0900-\u097F\u200B-\u200D]+|[\u0B80-\u0BFF\u200B-\u200D]+|[\u0D00-\u0D7F\u200B-\u200D]+")


def rule_romanize(text: str) -> str:
    """Offline transliteration of every Indic word in `text`; Latin text, digits and punctuation pass through."""
    def convert(match):
        word = match.group(0)
        script = detect_script(word)
        if script is None:
            return word
        return _RENDER[script](_parse_word(word, script)).lower()
    return _RUN.sub(convert, text)


# --- LLM layer -------------------------------------------------------------------------------------------
_CACHE: "OrderedDict[tuple[bool, str], list[str]]" = OrderedDict()
_CACHE_MAX = 60
MAX_LLM_LINES = 160


def _system_prompt(label):
    return (
        f"You transliterate song lyrics written in Indic scripts into casual Latin letters, the way people type "
        f"them in chat ({label} style: e.g. 'nee', 'ente', 'pyaar', 'enna'). TRANSLITERATE ONLY - never translate, "
        f"never explain, never add or drop words. Leave lines that are already in Latin letters unchanged. "
        f"Input lines look like `12|text`. Reply with exactly the same numbers, one per line, as `12|romanized text`."
    )


async def _llm_romanize(lines, label):
    from ..llm import chat_async  # lazy: keeps this module importable without the AI stack
    numbered = "\n".join(f"{i}|{t}" for i, t in enumerate(lines))
    reply, _model = await asyncio.wait_for(
        chat_async(
            [{"role": "system", "content": _system_prompt(label)}, {"role": "user", "content": numbered}],
            max_tokens=min(4000, 40 * len(lines) + 200),
            temperature=0.2,
        ),
        timeout=40,
    )
    out = {}
    for raw in (reply or "").splitlines():
        m = re.match(r"^\s*(\d+)\s*\|\s*(.*)$", raw)
        if m and int(m.group(1)) < len(lines):
            out[int(m.group(1))] = m.group(2).strip()
    return out


async def romanize_lines(lines: list[str], use_llm: bool = True) -> list[str]:
    """Romanize each line. Order and count are preserved. Never raises: any LLM problem falls back to the rules."""
    if not any(has_indic(l) for l in lines):
        return list(lines)
    joined = "\n".join(lines)
    key = (bool(use_llm), joined)
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return list(_CACHE[key])

    result = [rule_romanize(l) for l in lines]  # baseline for every line
    llm_failed = False
    if use_llm:
        # send only lines that actually contain Indic script (saves tokens), capped for very long songs
        targets = [i for i, l in enumerate(lines) if has_indic(l)][:MAX_LLM_LINES]
        script = detect_script(joined)
        try:
            got = await _llm_romanize([lines[i] for i in targets], SCRIPT_LABEL.get(script, "Hinglish"))
            for pos, i in enumerate(targets):
                text = got.get(pos)
                # accept only plausible answers: non-empty and actually Latin
                if text and not has_indic(text):
                    result[i] = text
        except Exception as e:
            llm_failed = True
            print(f"[Music] LLM romanize failed, using rules: {e!r}")

    if not llm_failed:
        _CACHE[key] = list(result)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return result
