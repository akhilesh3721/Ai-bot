#!/usr/bin/env python3
"""Manual CLI wrapper around mini_luffy.emoji_sync.

NOTE: The bot now auto-uploads missing/changed emojis automatically on startup!
This script is optional if you ever want to run a dry-run, force-replace all
icons, or inspect the generated EMOJI dict locally.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mini_luffy.emoji_sync import sync_application_emojis


def _load_env_token() -> str:
    import os
    tok = os.getenv("DISCORD_TOKEN", "").strip()
    if tok:
        return tok
    env_file = ROOT / ".env"
    if env_file.exists():
        for raw in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            if k == "DISCORD_TOKEN":
                v = v.strip()
                if len(v) >= 2 and v[0] in "\"'" and v[-1] == v[0]:
                    return v[1:-1]
                return v.split(" #")[0].strip()
    return ""


def main():
    parser = argparse.ArgumentParser(description="Manually sync Mini Luffy's custom emojis to Discord.")
    parser.add_argument("--dry-run", action="store_true", help="List files without contacting Discord")
    parser.add_argument("--force", action="store_true", help="Replace existing emojis even if hashes match")
    parser.add_argument("--write-json", type=Path, default=None, help="Optionally save name->markup JSON")
    args = parser.parse_args()

    if args.dry_run:
        sync_application_emojis(dry_run=True, emoji_dict={})
        return

    token = _load_env_token()
    if not token:
        raise SystemExit("DISCORD_TOKEN not found in environment or .env")

    mapped = sync_application_emojis(
        token=token,
        emoji_dict={},
        force_update=args.force,
        verbose=True,
    )
    print("\nEMOJI = {")
    for k, v in mapped.items():
        print(f'    "{k}": "{v}",')
    print("}")
    if args.write_json and mapped:
        args.write_json.parent.mkdir(parents=True, exist_ok=True)
        args.write_json.write_text(json.dumps(mapped, indent=2) + "\n", encoding="utf-8")
        print(f"\nSaved JSON map -> {args.write_json}")


if __name__ == "__main__":
    main()

