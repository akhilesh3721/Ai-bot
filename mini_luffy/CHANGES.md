# Changes

## AI provider
- Switched AI chat and vision from OpenRouter to the free NVIDIA NIM OpenAI-compatible API (`https://integrate.api.nvidia.com/v1`, `NVIDIA_API_KEY`).
- Default chain: `qwen/qwen4-35b-a3b` -> `nvidia/nemotron-3.5-super-vl-120b-a12b` -> `z-ai/glm-5.3-flash` -> `moonshotai/kimi-k3.1-pro`.
- Model-specific reasoning controls keep short Discord replies from spending the token budget on hidden thinking.

## Lyrics
- `,lyrics` (`,ly`, `/lyrics`) is now registered in `app.py` FEATURES (it was never loaded before).
- Rebuilt as Components V2 cards (LuffyPanel) instead of old-style views; Full Lyrics opens a private pager.
- Live-syncing card (edits every 4s while playing, pauses with the song, freezes on "Lyrics ended").
- Smarter lookup: several artist/title guesses, LRCLIB exact -> fuzzy search -> lyrics.ovh fallback.
- Guards against the song changing while lyrics are being fetched.

## Mod cases (modcases.py / moderation.py / modpanel.py)
- `,cases` / `,warns`: paged (5 per page, newest first) with Prev/Next, Warnings-only toggle, Close.
- New: `,case <id>`, `,reason <id> <text>` (`,editcase`), `,unwarn <id>`, `,clearwarns @user`, `,unban <user>`.
- Removed warnings stay in history (struck through) but no longer count as active.
- Shared hierarchy check: can't act on yourself, the bot, the server owner, or equal/higher roles (kick/ban/softban/timeout).
- Moderation actions are recorded in cases/mod-log only; no DM notifications are sent.
- Per-type emoji/colour table; one card builder for the reply and the mod-log (no more duplicate code).
- Confirmation card: 15s, shows "timed out" instead of leaving dead buttons; long reasons are trimmed.
- Mod panel "Cases" button uses the pager; warning count ignores removed warnings.
- Usage hints: non-member bad arguments now say "Invalid argument" instead of "Couldn't find that member".

## Lyrics romanization
- Malayalam / Tamil / Hindi (Devanagari) lyrics are shown as Manglish / Tanglish / Hinglish by default.
- A button on the card flips between romanized and original script (also switches the live card and Full Lyrics).
- Songs already in Latin letters are untouched (no button).
- `music/romanize.py`: LLM pass (via llm.py, one cached call per song) with an offline rule-based fallback.

## Lavalink failover
- Connects to every node in `LAVALINK_NODES` (settings.py defaults: 6 public v4 nodes, or set `LAVALINK_NODES=host:port:password:ssl,...` in .env).
- A dead node no longer blocks startup; wavelink uses whichever connected node has the least load.
- `ensure_lavalink_connected()` is true if ANY node is alive and retries all nodes when none are.
- `LAVALINK_HOST/PORT/PASSWORD/SSL` in .env still work and are tried first.

## Playback fixes (from your logs)
- If YouTube blocks a track ("This video requires login"), the bot retries the same song on SoundCloud once instead of skipping it.
- "Track failed / stuck" notices are rate-limited (1 per 30s per server) so error spam can't trigger Discord 429s.
- Setting LAVALINK_HOST or LAVALINK_NODES now uses ONLY your nodes (no more 1/7 dead public nodes in the log).
- Kit: youtube-plugin 1.18.2 and an optional OAuth block for YouTube login errors.

