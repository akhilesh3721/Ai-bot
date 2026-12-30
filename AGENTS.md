# Mini Luffy Project Guidelines

## Deployment & Repository
- Hosting (Wispbyte) auto-pulls `origin/main` and restarts with **no interactive console access**. Always commit and push verified changes to `origin/main`; never rely on manual console commands (custom emojis auto-sync on boot via `mini_luffy/emoji_sync.py`).
- Never commit `.env`, API secrets, or runtime state JSON files (`emoji_cache.json`, `music_settings.json`, `session_presets.json`, etc.).
- Keep global slash commands under Discord's 100-command cap (currently `63/100`). Owner-only commands must use `with_app_command=False` and stay hidden from non-owners in `,help`.
- `OWNER_ID` is hardcoded in `mini_luffy/config.py` (not read from env). Reference `config.OWNER_ID` in tests and checks.

## Discord UI & Components V2
- Render cards as borderless obsidian Components V2 containers (`accent_colour=None`, hairline `SeparatorSpacing.small`, no default `Mini Luffy` brand header clutter).
- `mini_luffy/ui_patch.py` globally converts plain `content` sends into Components V2 cards. Wrap AI chat replies, vision replies, and raw GIF URLs (`mini_luffy/reactions.py`) in `with plain_messages():` so they render natively without embed boxes.
- Keep Now Playing compact by default (`controls_visible` defaults to `False`, with the `Show Controls` / `Hide Controls` toggle persisted per guild).
- Defer slash/hybrid commands immediately (`_defer_if_slash`) before voice reconnects or Lavalink searches.

## Custom Studio Glass Emojis
- Use `EMOJI[...]` keys from `mini_luffy/config.py` for all user-facing UI (buttons, `SelectOption` dropdowns, embeds, titles, headers, and items).
- Preserve the legacy typo key `EMOJI["playbuttton"]` (triple `t`).
- Never call `.upper()` on strings containing custom emoji markup (Discord names are case-sensitive) — use `_upper_preserve_emojis()`.
- Keep plain text/Unicode (do **not** insert `<:name:id>` markup) in: console `print()` logs, Pillow `draw.text()` (`card.py`), backtick code spans (e.g. progress bars), modal/`Select` `placeholder` text, `DEFAULT_VC_STATUS_IDLE`, `embeds.py` prefix-matching tuples, and `reactions.py` message reactions.

## AI Chat Behavior
- Do **not** inject `guild.emojis` into `get_server_context()` and always pass AI chat and vision replies through `strip_custom_emojis()` in `mini_luffy/events.py`.
- Keep reaction/smart-react GIF sends wrapped in `with plain_messages():`.

## Music / Wavelink 3 Invariants
- Always check `player.playing or player.paused` (and `player.current` for skip/pause) — never bare `player.playing` — so paused tracks are not overwritten and remain skippable.
- Release `player.queue_lock` **before** awaiting `safe_start_playback()` (which may sleep/reconnect). Snapshot and restore both queue items and `queue.mode` on failure; pass synchronous rollback callbacks to `_under_lock()` (never unawaited `async def` functions).
- In `player_health_issue()`, accept both `session_id` and camelCase `sessionId`, and ignore empty `voice` dicts.
- Use `_same_track()` (not strict `is`) across live updates, lyrics, and fallback guards; ignore `reason == "replaced"` in `on_wavelink_track_end`.
- Re-verify `voice_client`, `_same_track()`, `paused`, `connected`, and `has_human_listeners()` **after** any `await` in watchdogs or SoundCloud fallback searches.
