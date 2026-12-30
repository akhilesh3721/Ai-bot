---
name: studio-glass-emojis
description: >-
  Use this skill when adding, redesigning, auditing, or replacing custom
  Studio Glass Discord Application Emojis in Mini Luffy (assets/emojis/,
  scripts/build_emoji_pack.py, mini_luffy/config.py, and mini_luffy/emoji_sync.py).
---

# Studio Glass Emoji Pack Workflow

Discord Application Emojis support up to 2,000 icons per bot and are auto-uploaded on startup by `mini_luffy/emoji_sync.py` (no console commands needed).

## Adding or Redesigning Icons
1. Add the builder function in `scripts/build_emoji_pack.py`:
   - Static PNG (`128×128`, 4× supersampled from `512×512`): register in `STATIC_BUILDERS`.
   - Animated GIF (`128×128`, transparent, `>= 12` frames, `< 256 KiB`): register in `ANIM_BUILDERS`.
2. Add the matching key and valid single-Unicode fallback to `EMOJI` in `mini_luffy/config.py`.
3. Add the exact `config_key -> "ml_<stem>"` mapping to `CONFIG_KEY_MAP` in `mini_luffy/emoji_sync.py`.
4. Rebuild the pack and preview sheet:
   ```bash
   python3 scripts/build_emoji_pack.py --preview <artifact_dir>/emoji_pack_preview.png
   ```
5. Render a focused preview of just the new/changed icons and visually inspect it with `view_file` at both `64px` and `24px`. Fix any clipping or ambiguous silhouettes (e.g., flared shapes instead of parallel bars) before committing.

## Bulk-Replacing Unicode Emojis Safely
- Index file contents as **UTF-8 `bytes`** (`path.read_bytes()`), never decoded `str`, because Python AST `col_offset`/`end_col_offset` are UTF-8 byte offsets.
- Skip `config.py`, `emoji_sync.py`, `embeds.py`, `reactions.py`, console `print()` lines, `DEFAULT_VC_STATUS_IDLE`, modal/`Select` placeholders, Pillow `draw.text()`, and backtick progress bars.
- Check for an existing `EMOJI` import before inserting a new one (including function-local imports).
- Re-parse every modified file with `ast.parse()` and assert zero string constants contain literal `{EMOJI[` (which indicates a missing `f` prefix).

## Verification
- Confirm exact parity across: `assets/emojis/*`, `assets/mini_luffy_emojis.zip`, `config.EMOJI`, and `emoji_sync.CONFIG_KEY_MAP`.
- Verify every asset is `128×128 px`, `< 256 KiB`, and every `.gif` has `>= 12` frames.
- Confirm `0` unknown keys, `0` unused keys, and `0` duplicate `EMOJI` imports.
- Do not commit `emoji_cache.json`.
