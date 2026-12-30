import json
import os
import tempfile
import threading
from typing import Any

try:
    from supabase import create_client
except ImportError:  # pragma: no cover - dependency setup reports this separately
    create_client = None


_supabase = None
_supabase_lock = threading.Lock()
_supabase_announced = False


def _get_supabase():
    """Create the Supabase client lazily so env vars loaded later still work."""
    global _supabase, _supabase_announced
    if _supabase is not None:
        return _supabase
    with _supabase_lock:
        if _supabase is not None:
            return _supabase
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_KEY")
        if not (create_client and url and key):
            if not _supabase_announced:
                _supabase_announced = True
                print("Supabase memory is disabled: SUPABASE_URL and SUPABASE_KEY are not configured.")
            return None
        try:
            _supabase = create_client(url, key)
        except Exception as exc:  # pragma: no cover - network/credential dependent
            if not _supabase_announced:
                _supabase_announced = True
                print(f"Supabase memory is disabled: {exc}")
            return None
        return _supabase


def save_memory(user_id: Any, username: str, message: str) -> bool:
    supabase = _get_supabase()
    if supabase is None:
        return False
    try:
        supabase.table("memories").insert(
            {
                "user_id": str(user_id),
                "username": username,
                "message": message,
            }
        ).execute()
        return True
    except Exception as exc:  # pragma: no cover - depends on remote service
        print(f"Couldn't save memory: {exc}")
        return False


def get_memory(user_id: Any, limit: int = 50) -> list[dict[str, Any]]:
    supabase = _get_supabase()
    if supabase is None:
        return []
    try:
        query = supabase.table("memories").select("*").eq("user_id", str(user_id))
        try:
            result = query.order("id", desc=True).limit(limit).execute()
            data = getattr(result, "data", None)
            if isinstance(data, list):
                return list(reversed(data))
        except Exception:
            pass
        result = supabase.table("memories").select("*").eq("user_id", str(user_id)).execute()
        data = getattr(result, "data", None)
        return data[-limit:] if isinstance(data, list) else []
    except Exception as exc:  # pragma: no cover - depends on remote service
        print(f"Couldn't load memory: {exc}")
        return []


def clear_memory(user_id: Any) -> bool:
    """Deletes the user's raw Supabase chat log. Returns True on success."""
    supabase = _get_supabase()
    if supabase is None:
        return False
    try:
        supabase.table("memories").delete().eq("user_id", str(user_id)).execute()
        return True
    except Exception as exc:  # pragma: no cover - depends on remote service
        print(f"Couldn't clear memory: {exc}")
        return False


# ============================================================
# Structured per-user profiles: nickname, explicitly-remembered
# facts, and basic familiarity tracking. Stored locally as JSON
# so this works even without Supabase configured, same pattern
# as bot_stats.json / blocklist.json etc already use.
# ============================================================

PROFILES_FILE = "user_profiles.json"
MAX_FACTS_PER_USER = 25
FACT_CHAR_CAP = 200

_profiles_lock = threading.Lock()


def _load_profiles() -> dict | None:
    """Returns dict on success or missing file; backs up corrupt file and returns None on read/parse errors."""
    try:
        with open(PROFILES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (UnicodeError, json.JSONDecodeError) as exc:
        print(f"Corrupt {PROFILES_FILE}: {exc}")
        try:
            backup = f"{PROFILES_FILE}.corrupt"
            if not os.path.exists(backup):
                os.replace(PROFILES_FILE, backup)
        except OSError:
            pass
        return None
    except (IsADirectoryError, PermissionError, OSError) as exc:
        print(f"Couldn't read {PROFILES_FILE}: {exc}")
        return None
    return data if isinstance(data, dict) else None


def _save_profiles(data: dict) -> bool:
    # Atomic write with a unique temp file in the same directory so a crash
    # mid-write can't corrupt the file and concurrent saves can't collide.
    tmp_path = None
    try:
        directory = os.path.dirname(os.path.abspath(PROFILES_FILE)) or "."
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=directory,
            prefix=f".{os.path.basename(PROFILES_FILE)}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = f.name
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, PROFILES_FILE)
        tmp_path = None
        return True
    except OSError as exc:
        print(f"Couldn't save profiles: {exc}")
        return False
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _profile_entry(profiles: dict, user_id: Any) -> dict:
    entry = profiles.get(str(user_id))
    if not isinstance(entry, dict):
        entry = {}
        profiles[str(user_id)] = entry
    return entry


def get_profile(user_id: Any) -> dict:
    """Returns {"nickname": str|None, "facts": [str, ...], "username": str,
    "interactions": int, "last_language": str|None}."""
    with _profiles_lock:
        profiles = _load_profiles() or {}
    profile = profiles.get(str(user_id))
    if not isinstance(profile, dict):
        profile = {}
    facts = profile.get("facts", [])
    if not isinstance(facts, list):
        facts = []
    facts = [str(fact) for fact in facts][-MAX_FACTS_PER_USER:]
    interactions = profile.get("interactions", 0)
    if not isinstance(interactions, int) or isinstance(interactions, bool):
        interactions = 0
    nickname = profile.get("nickname")
    if not isinstance(nickname, str) or not nickname.strip():
        nickname = None
    username = profile.get("username")
    if not isinstance(username, str):
        username = None
    last_language = profile.get("last_language")
    if not isinstance(last_language, str):
        last_language = None
    return {
        "nickname": nickname,
        "facts": facts,
        "username": username,
        "interactions": interactions,
        "last_language": last_language,
    }


def set_nickname(user_id: Any, username: str, nickname: str) -> None:
    """Called when someone says e.g. 'call me Akhil' - the bot should
    address them as that name from now on."""
    nickname = nickname.strip()[:50]
    with _profiles_lock:
        profiles = _load_profiles()
        if profiles is None:
            return
        entry = _profile_entry(profiles, user_id)
        entry["nickname"] = nickname
        entry["username"] = username
        _save_profiles(profiles)


def remember_fact(user_id: Any, username: str, fact: str) -> None:
    """Called for generic 'remember that I ...' statements. Stores the fact
    verbatim (deduped) so it can be fed back into the system prompt later."""
    fact = fact.strip()[:FACT_CHAR_CAP]
    if not fact:
        return
    with _profiles_lock:
        profiles = _load_profiles()
        if profiles is None:
            return
        entry = _profile_entry(profiles, user_id)
        entry["username"] = username
        facts = entry.get("facts")
        if not isinstance(facts, list):
            facts = []
        if fact.lower() not in (str(f).lower() for f in facts):
            facts.append(fact)
        # Keep only the most recent N facts so the prompt doesn't grow unbounded.
        entry["facts"] = facts[-MAX_FACTS_PER_USER:]
        _save_profiles(profiles)


def bump_interaction(user_id: Any, username: str, language: str | None = None) -> int:
    """Tracks how many times this user has talked to the bot, and the last
    language style detected, so replies can adapt (e.g. more casual with
    regulars, default to Manglish faster if they usually use it)."""
    with _profiles_lock:
        profiles = _load_profiles()
        if profiles is None:
            return 0
        entry = _profile_entry(profiles, user_id)
        entry["username"] = username
        interactions = entry.get("interactions", 0)
        if not isinstance(interactions, int) or isinstance(interactions, bool):
            interactions = 0
        interactions += 1
        entry["interactions"] = interactions
        if language:
            entry["last_language"] = language
        _save_profiles(profiles)
        return interactions


def forget_profile(user_id: Any) -> bool:
    """Clears nickname + remembered facts for a user (,forget command)."""
    with _profiles_lock:
        profiles = _load_profiles()
        if profiles is None:
            return False
        profiles.pop(str(user_id), None)
        return _save_profiles(profiles)
