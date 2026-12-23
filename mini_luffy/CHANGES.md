# Changes

## AI provider
- Switched AI chat and vision from OpenRouter to the free NVIDIA NIM OpenAI-compatible API (`https://integrate.api.nvidia.com/v1`, `NVIDIA_API_KEY`).
- Default routing: simple/casual chat uses `google/gemma-3-12b-it` (fast, chatty, multilingual 140+ languages, no thinking mode) with a 15s timeout -> `nvidia/nemotron-3.5-super-vl-120b-a12b` with reasoning disabled; heavy questions (code/math/analysis/long/multi-line) use Nemotron Super with reasoning disabled and a larger 2,000-token answer budget (25s timeout) -> `nvidia/nemotron-3.5-lightning-30b-a3b` (thinking disabled). Qwen4 was removed from all default chains after its hosted endpoint repeatedly failed/timed out in production. The system prompt mirrors any language/dialect/code-switch the user writes in (including Manglish) and uses a friendly, human, non-robotic texting style. Low-effort reasoning on Super spent the 1,000-token budget thinking and returned empty content (`finish_reason='length'`), causing smart replies to time out on fallback; keeping reasoning off fixes coding/heavy answers. Override with `FAST_MODELS`, `SMART_MODELS`, `VISION_MODEL`; legacy `CHAT_MODELS` overrides both chat chains.
- **Vision chain:** primary is now `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` (fast omni-modal, reasoning disabled via `reasoning_budget: 0`) with Nemotron Super as fallback. Qwen is omitted from the default vision chain due to image endpoint timeouts and intermittent "content safety screening is temporarily unavailable" (503) errors. Images are inlined as data URIs to avoid Discord CDN fetch issues; transient 503s are retried twice (2s/5s). NVIDIA's hosted image safety screening has also had multi-day global outages across all vision models, so the bot now supports an optional secondary OpenAI-compatible vision provider: set `GEMINI_API_KEY` for free Gemini fallback (`gemini-2.5-flash`), or set `VISION_FALLBACK_API_KEY`, `VISION_FALLBACK_BASE_URL`, and `VISION_FALLBACK_MODELS` for another provider (e.g. Groq). The fallback is tried immediately on a safety-screening 503, before retrying NVIDIA.
- Removed `minimaxai/minimax-m3.1-flash` from interactive default chains after its hosted endpoint (which defaults to max reasoning and rejects effort controls in the public schema) spent the reply budget thinking, causing long waits and empty/error replies.
- Model calls log reply time in the console (and failures log time + reason) so slow responses are easy to spot.
- Added `/ask-deep` (and `,ask-deep`) deep web-research command using `moonshotai/kimi-k3.1-pro` only there, with `nvidia/nemotron-3.5-lightning-30b-a3b` fallback.
- Split models across separate free-tier rate limits; disabled same-model SDK retries so 429/timeout retries once on the fallback.
- Added per-user AI cooldowns (15s for deep research) with full owner bypass.
- Slash AI commands (`/ask-deep`, `/summarize`) defer interactions immediately to avoid Discord's 3-second timeout.
- Model-specific reasoning controls keep short Discord replies from spending the token budget on hidden thinking where supported.
- AI chat replies (regular chat, image/vision replies, `/ask-deep`, `/summarize`) are now sent as plain Discord text instead of Components V2/embed cards. Command and music cards keep the styled Components V2 look.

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

