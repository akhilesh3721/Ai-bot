#!/usr/bin/env python3
"""Bulk-upload assets/emojis/* to Discord Application Emojis and print the EMOJI dict.

Usage:
    python3 scripts/upload_emojis.py              # uses DISCORD_TOKEN from env or .env
    python3 scripts/upload_emojis.py --dry-run    # preview what would be uploaded
    python3 scripts/upload_emojis.py --write-json emojis_map.json

Uses only Python's standard library (zero extra packages required).
Uploads go to Discord Application Emojis (works in every server with no
USE_EXTERNAL_EMOJIS permission required, up to 2,000 emojis).
"""

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EMOJI_DIR = ROOT / "assets" / "emojis"
API_BASE = "https://discord.com/api/v10"

# Maps Mini Luffy's existing config.py EMOJI keys -> uploaded emoji filename stem
CONFIG_KEY_MAP = {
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
    "playbuttton": "ml_play",  # matches existing key spelling in mini_luffy/config.py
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
    # Extra Studio Glass icons ready to use across buttons & menus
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
}


def load_token() -> str:
    tok = os.getenv("DISCORD_TOKEN", "").strip()
    if tok:
        return tok
    env_file = ROOT / ".env"
    if env_file.exists():
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "DISCORD_TOKEN":
                val = v.strip().strip('"').strip("'")
                if val:
                    return val
    raise SystemExit("DISCORD_TOKEN not found in environment or .env")


def discord_req(method: str, path: str, token: str, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bot {token}",
        "User-Agent": "MiniLuffyEmojiUploader/1.0",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"

    for attempt in range(5):
        req = urllib.request.Request(f"{API_BASE}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            if e.code == 429:
                try:
                    wait = float(json.loads(body).get("retry_after", 2.0)) + 0.3
                except Exception:
                    wait = 2.5
                print(f"  [rate limit] sleeping {wait:.1f}s...", flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(f"Discord API {method} {path} failed ({e.code}): {body[:300]}")
    raise RuntimeError(f"Discord API {method} {path} exceeded retry limit")


def format_markup(obj: dict) -> str:
    prefix = "a" if obj.get("animated") else ""
    return f"<{prefix}:{obj['name']}:{obj['id']}>"


def main():
    parser = argparse.ArgumentParser(description="Upload Mini Luffy's custom emojis to Discord.")
    parser.add_argument("--dry-run", action="store_true", help="List files without contacting Discord")
    parser.add_argument("--write-json", type=Path, default=None, help="Optionally save raw name->markup JSON")
    args = parser.parse_args()

    files = sorted(p for p in EMOJI_DIR.iterdir() if p.suffix.lower() in {".png", ".gif"})
    if not files:
        raise SystemExit(f"No emoji files found in {EMOJI_DIR}. Run scripts/build_emoji_pack.py first.")

    if args.dry_run:
        print(f"Dry run — {len(files)} file(s) ready in {EMOJI_DIR}:")
        for f in files:
            print(f"  :{f.stem}:  ({f.stat().st_size / 1024:.1f} KiB)")
        return

    token = load_token()
    app = discord_req("GET", "/applications/@me", token)
    app_id = app["id"]
    print(f"Connected to application: {app.get('name', 'Unknown')} ({app_id})")

    existing_resp = discord_req("GET", f"/applications/{app_id}/emojis", token)
    existing = {item["name"]: item for item in existing_resp.get("items", [])}
    uploaded_by_name = dict(existing)

    created_count = 0
    for f in files:
        name = f.stem
        if name in existing:
            print(f"  [skip]     :{name}: already exists -> {format_markup(existing[name])}")
            continue
        mime = "image/gif" if f.suffix.lower() == ".gif" else "image/png"
        b64 = base64.b64encode(f.read_bytes()).decode("ascii")
        data_uri = f"data:{mime};base64,{b64}"
        obj = discord_req("POST", f"/applications/{app_id}/emojis", token, {"name": name, "image": data_uri})
        uploaded_by_name[name] = obj
        created_count += 1
        print(f"  [uploaded] :{name}: -> {format_markup(obj)}")
        time.sleep(0.35)

    mapped = {}
    for cfg_key, stem in CONFIG_KEY_MAP.items():
        if stem in uploaded_by_name:
            mapped[cfg_key] = format_markup(uploaded_by_name[stem])

    print(f"\nDone! Uploaded {created_count} new emoji(s), {len(existing)} already existed.")
    print("\nPaste this into mini_luffy/config.py (replace EMOJI dict):\n")
    print("EMOJI = {")
    for k, v in mapped.items():
        print(f'    "{k}": "{v}",')
    print("}")

    if args.write_json:
        args.write_json.write_text(json.dumps(mapped, indent=2) + "\n", encoding="utf-8")
        print(f"\nSaved JSON map -> {args.write_json}")


if __name__ == "__main__":
    main()
