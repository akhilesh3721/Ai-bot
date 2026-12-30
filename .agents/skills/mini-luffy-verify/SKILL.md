---
name: mini-luffy-verify
description: >-
  Use this skill when verifying Python changes in Mini Luffy locally without
  discord.py, wavelink, or aiohttp installed (syntax compilation, AST emoji
  audits, and stubbed async unit tests).
---

# Mini Luffy Local Verification Runbook

`discord.py`, `wavelink`, `openai`, and `aiohttp` are not installed in this VM, so verify changes using `compileall`, AST audits, and minimal `sys.modules` stubs.

## 1. Bytecode Compilation
```bash
python3 -m compileall -q bot.py memory.py search.py web_fetch.py mini_luffy scripts
```

## 2. Stub Setup Quirks
When stubbing modules inline for unit tests:
- Include `discord.utils.MISSING = object()` (imported by `mini_luffy/v2.py`).
- Include `commands.guild_only = lambda: (lambda f: f)` and `discord.app_commands.guild_only`.
- Give `_Bot.group(...)` decorated functions a `.command` decorator attribute (needed by `playlists.py`).
- Give stubbed UI components (`_Component`) a `clear_items()` method (needed by `SessionView.rebuild()`).
- Include `wavelink.NodeStatus = types.SimpleNamespace(CONNECTED=1, DISCONNECTED=0)`.
- Use `config.OWNER_ID` instead of `os.getenv("OWNER_ID")` when testing owner-only paths.
- Stub `discord.ext` and `discord.ext.commands` whenever importing modules that import `mini_luffy.storage`.

## 3. Regression Checklist
- **Lyrics**: test `_dedupe_synced_lines` / `_dedupe_plain_text` with whitespace, casing, and trailing punctuation; confirm `FullLyricsView.toggle` uses `followup.send` when `response.is_done()`.
- **Session**: test `_normalize_languages` (string, duplicates, `"any"` drop, cap at 4), multi-language `_build_queries`, `SessionView` `min_values=1`/`max_values=4`, and `_launch_session` rollback on failure.
- **Music**: test `player_health_issue` with camelCase `sessionId` & empty `voice` dict, `play_previous` rollback (including `queue.mode`), `_start_ambience` while playing, paused handling in `handle_song_request`/`skip`, `on_wavelink_track_end(reason="replaced")`, and stale SoundCloud fallback guard.
- **Now Playing**: test compact (`1` embed, `Show Controls` on row 0) vs expanded (`2` embeds, `Hide Controls` on row 2) toggle and `Auto Lyrics` button persistence.
- **AI Chat**: verify `get_server_context()` omits `guild.emojis`, `strip_custom_emojis()` keeps mentions/Unicode/indentation and trims trailing spaces, and `reactions.py` sends GIFs with `plain.is_plain_mode() == True`.
