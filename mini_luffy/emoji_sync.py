"""Automatic startup sync for Discord Application Emojis.

Uploads any missing icons from assets/emojis/ to the bot's own Discord
Application Emojis (works in every server without USE_EXTERNAL_EMOJIS),
replaces an icon only when its local SHA-256 differs from emoji_cache.json
(or EMOJI_FORCE_UPDATE=1), and mutates config.EMOJI in place BEFORE feature
modules are imported so decorators and constants pick up the live IDs.

Fail-safe: network/API errors are logged and never block bot startup.
Set AUTO_UPLOAD_EMOJIS=0 to disable.
"""

import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from .store import load_json, save_json

ROOT = Path(__file__).resolve().parent.parent
EMOJI_DIR = ROOT / "assets" / "emojis"
EMOJI_CACHE_FILE = "emoji_cache.json"
API_BASE = "https://discord.com/api/v10"

# Maps Mini Luffy's config.EMOJI keys -> filename stem inside assets/emojis/
CONFIG_KEY_MAP = {
    # Original 22 keys (preserving exact names, incl. legacy triple-t playbuttton)
    "help": "ml_help",
    "home": "ml_home",
    "robot": "ml_robot",
    "musicplayer": "ml_equalizer",
    "vinyl": "ml_vinyl_spin",
    "recordbutton": "ml_live_dot",
    "openfolder": "ml_folder",
    "settings": "ml_deck",
    "adminpanel": "ml_shield",
    "crown": "ml_crown",
    "playbuttton": "ml_play",
    "arrowright": "ml_skip",
    "disabled": "ml_stop",
    "heart": "ml_heart",
    "volumeup": "ml_volume_up",
    "clock": "ml_clock",
    "openeddooraperture": "ml_leave",
    "kick": "ml_kick",
    "banuser": "ml_ban",
    "lockx": "ml_lock",
    "unlock": "ml_unlock",
    "permission": "ml_key",
    # New Studio Glass transport & UI keys
    "pause": "ml_pause",
    "prev": "ml_prev",
    "rew": "ml_rew",
    "fwd": "ml_fwd",
    "loop": "ml_loop",
    "shuffle": "ml_shuffle",
    "autoplay": "ml_autoplay",
    "volume_mute": "ml_volume_mute",
    "queue": "ml_queue",
    "lyrics": "ml_lyrics",
    "search": "ml_search",
    "sparkles": "ml_sparkles",
    "loading": "ml_loading",
    "note_float": "ml_note_float",
    "lyric_pulse": "ml_lyric_pulse",
    "sparkle_anim": "ml_sparkle_anim",
    "check": "ml_check",
    "cross": "ml_cross",
    "arrow_left": "ml_arrow_left",
    "arrow_right": "ml_arrow_right",
    "volume_down": "ml_volume_down",
    "trash": "ml_trash",
    "note": "ml_note",
    "timeout": "ml_timeout",
    "fairplay": "ml_fairplay",
    "fire_anim": "ml_fire_anim",
    "warn_anim": "ml_warn_anim",
    "refresh_anim": "ml_refresh_anim",
    # Tic-Tac-Toe Studio Glass game pack
    "ttt_empty": "ml_ttt_empty",
    "ttt_x": "ml_ttt_x",
    "ttt_o": "ml_ttt_o",
    "ttt_x_win_anim": "ml_ttt_x_win_anim",
    "ttt_o_win_anim": "ml_ttt_o_win_anim",
    "ttt_trophy_anim": "ml_ttt_trophy_anim",
    "ttt_flag": "ml_ttt_flag",
    # Extended UI & session icons
    "plus": "ml_plus",
    "broom": "ml_broom",
    "brain": "ml_brain",
    "bolt": "ml_bolt",
    "party_anim": "ml_party_anim",
    "globe": "ml_globe",
    "mic": "ml_mic",
    "radio": "ml_radio",
    # Menu & item pack
    "palm": "ml_palm",
    "clapper": "ml_clapper",
    "drama": "ml_drama",
    "flower": "ml_flower",
    "purple_heart": "ml_purple_heart",
    "sakura": "ml_sakura",
    "dance": "ml_dance",
    "moon": "ml_moon",
    "guitar": "ml_guitar",
    "dumbbell": "ml_dumbbell",
    "cloud": "ml_cloud",
    "broken_heart": "ml_broken_heart",
    "cassette": "ml_cassette",
    "leaf": "ml_leaf",
    "book": "ml_book",
    "wave": "ml_wave",
    "galaxy": "ml_galaxy",
    "rain": "ml_rain",
    "thunder": "ml_thunder",
    "wind": "ml_wind",
    "crickets": "ml_crickets",
    "bird": "ml_bird",
    "cafe": "ml_cafe",
    "dot_green": "ml_dot_green",
    "dot_gold": "ml_dot_gold",
    "dot_orange": "ml_dot_orange",
    "dot_red": "ml_dot_red",
    "dice": "ml_dice",
    "bell": "ml_bell",
    "medal_gold": "ml_medal_gold",
    "medal_silver": "ml_medal_silver",
    "medal_bronze": "ml_medal_bronze",
    "snail": "ml_snail",
    "thumbsup": "ml_thumbsup",
    "ping": "ml_ping",
    "eightball": "ml_eightball",
    "ship_heart": "ml_ship_heart",
    "skull": "ml_skull",
    "ice": "ml_ice",
}


def _truthy(value: str | None, default: bool = False) -> bool:
    if value is None or not str(value).strip():
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _format_markup(obj: dict) -> str:
    prefix = "a" if obj.get("animated") else ""
    return f"<{prefix}:{obj['name']}:{obj['id']}>"


def _discord_req(method: str, path: str, token: str, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bot {token}",
        "User-Agent": "MiniLuffyEmojiSync/1.0",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"

    for _attempt in range(5):
        req = urllib.request.Request(f"{API_BASE}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if exc.code == 429:
                try:
                    wait = min(15.0, max(0.5, float(json.loads(body).get("retry_after", 2.0)) + 0.35))
                except Exception:
                    wait = 2.5
                print(f"[Emojis] Rate limited, waiting {wait:.1f}s...", flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(f"Discord API {method} {path} failed ({exc.code}): {body[:240]}") from exc
    raise RuntimeError(f"Discord API {method} {path} exceeded retry limit")


def _upload_file(app_id: str, token: str, path: Path) -> dict:
    mime = "image/gif" if path.suffix.lower() == ".gif" else "image/png"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return _discord_req(
        "POST",
        f"/applications/{app_id}/emojis",
        token,
        {"name": path.stem, "image": f"data:{mime};base64,{b64}"},
    )


def list_emoji_files(emoji_dir: Path = EMOJI_DIR) -> list[Path]:
    if not emoji_dir.is_dir():
        return []
    return sorted(p for p in emoji_dir.iterdir() if p.suffix.lower() in {".png", ".gif"})


def sync_application_emojis(
    *,
    token: str | None = None,
    emoji_dict: dict | None = None,
    force_update: bool | None = None,
    dry_run: bool = False,
    verbose: bool = False,
) -> dict[str, str]:
    """Ensure all assets/emojis/* exist on Discord and update config.EMOJI in place.

    Returns the dict of mapped ``{config_key: "<:name:id>"}`` entries applied.
    Never raises on network/API failure when called at startup (unless dry_run fails).
    """
    if not dry_run and not _truthy(os.getenv("AUTO_UPLOAD_EMOJIS"), default=True):
        print("[Emojis] Auto-upload disabled (AUTO_UPLOAD_EMOJIS=0).", flush=True)
        return {}

    files = list_emoji_files()
    if not files:
        if verbose:
            print(f"[Emojis] No emoji files found in {EMOJI_DIR}.", flush=True)
        return {}

    if dry_run:
        print(f"[Emojis] Dry run — {len(files)} file(s) ready in {EMOJI_DIR}:")
        for f in files:
            print(f"  :{f.stem}:  ({f.stat().st_size / 1024:.1f} KiB)")
        return {}

    from . import config

    target = emoji_dict if emoji_dict is not None else config.EMOJI
    bot_token = (token or config.DISCORD_TOKEN or "").strip()
    if not bot_token:
        print("[Emojis] Skipping auto-sync: DISCORD_TOKEN missing.", flush=True)
        return {}

    force = _truthy(os.getenv("EMOJI_FORCE_UPDATE"), default=False) if force_update is None else bool(force_update)
    cache = load_json(EMOJI_CACHE_FILE)
    if not isinstance(cache, dict):
        cache = {}
    cached_hashes = cache.get("hashes") if isinstance(cache.get("hashes"), dict) else {}

    try:
        app = _discord_req("GET", "/applications/@me", bot_token)
        app_id = str(app["id"])
        existing_resp = _discord_req("GET", f"/applications/{app_id}/emojis", bot_token)
        existing = {
            item["name"]: item
            for item in (existing_resp.get("items") or [])
            if isinstance(item, dict) and item.get("name") and item.get("id")
        }
    except Exception as exc:
        print(f"[Emojis] Auto-sync skipped (using fallback IDs): {exc}", flush=True)
        return {}

    if cache.get("app_id") and str(cache.get("app_id")) != app_id:
        cached_hashes = {}  # token switched to a different Discord application

    by_name = dict(existing)
    new_hashes = dict(cached_hashes)
    uploaded = 0
    replaced = 0
    reused = 0
    failed = 0

    for path in files:
        stem = path.stem
        try:
            digest = _file_sha256(path)
        except OSError as exc:
            print(f"[Emojis] Couldn't read {path.name}: {exc}", flush=True)
            failed += 1
            continue

        cur = by_name.get(stem)
        needs_replace = cur is not None and (
            force or (stem in cached_hashes and cached_hashes[stem] != digest)
        )

        if cur is not None and not needs_replace:
            new_hashes[stem] = digest
            reused += 1
            if verbose:
                print(f"  [ok]       :{stem}: id={cur.get('id')} animated={bool(cur.get('animated'))}", flush=True)
            continue

        try:
            if needs_replace:
                try:
                    _discord_req("DELETE", f"/applications/{app_id}/emojis/{cur['id']}", bot_token)
                except RuntimeError as del_exc:
                    if "(404)" not in str(del_exc):
                        raise
                by_name.pop(stem, None)
                new_hashes.pop(stem, None)
                time.sleep(0.25)
            obj = _upload_file(app_id, bot_token, path)
            by_name[stem] = obj
            new_hashes[stem] = digest
            if needs_replace:
                replaced += 1
                print(f"  [replaced] :{stem}: id={obj.get('id')} animated={bool(obj.get('animated'))}", flush=True)
            else:
                uploaded += 1
                print(f"  [uploaded] :{stem}: id={obj.get('id')} animated={bool(obj.get('animated'))}", flush=True)
            time.sleep(0.3)
        except Exception as exc:
            failed += 1
            print(f"[Emojis] Failed to sync :{stem}: {exc}", flush=True)

    # Save cache atomically so subsequent restarts only do 1 fast GET check
    try:
        save_json(EMOJI_CACHE_FILE, {"app_id": app_id, "hashes": new_hashes})
    except Exception as exc:
        print(f"[Emojis] Couldn't save {EMOJI_CACHE_FILE}: {exc}", flush=True)

    # Mutate config.EMOJI in place BEFORE feature modules import decorators/constants
    applied: dict[str, str] = {}
    for cfg_key, stem in CONFIG_KEY_MAP.items():
        obj = by_name.get(stem)
        if obj and obj.get("id"):
            markup = _format_markup(obj)
            target[cfg_key] = markup
            applied[cfg_key] = markup

    print(
        f"[Emojis] Synced {len(applied)}/{len(CONFIG_KEY_MAP)} emoji(s) "
        f"(uploaded={uploaded}, replaced={replaced}, reused={reused}, failed={failed}).",
        flush=True,
    )
    return applied
