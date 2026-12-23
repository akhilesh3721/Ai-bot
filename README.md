# Mini Luffy – module map

Run with `python bot.py`. `mini_luffy/app.py` lists every feature in `FEATURES`;
comment one out to check whether a bug comes from it.

| Where to look                         | File(s) |
|---------------------------------------|---------|
| Tokens, emoji, models, prompts, limits | `config.py` |
| JSON persistence (prefixes, blocklist, stats…) | `store.py` (helpers), `storage.py` (state) |
| Bot object, context class              | `core.py` |
| Embed styling / Components V2 cards    | `embeds.py`, `v2.py`, `ui_patch.py` |
| Slash-command descriptions             | `slash.py` |
| LLM calls (fallback chain, usage stats)| `llm.py` |
| Safe external link fetching           | `web_fetch.py` (SSRF checks, size/time caps, HTML text extraction) |
| Message → AI reply pipeline            | `events.py` (`on_message`), `ai.py` (prompt building) |
| Emoji/GIF reactions + owner toggles    | `reactions.py` |
| Usage hints for command errors         | `usage.py` |
| General / owner commands, help, modes  | `general.py`, `help.py`, `ai_modes.py` |
| Fun + tic-tac-toe                      | `games.py` |
| Moderation                             | `modcases.py` (cases/log), `modpanel.py` (panel UI), `moderation.py` (commands) |
| Music                                  | `music/` – `settings`, `node` (Lavalink), `player`, `card`, `views`, `events`, `cmd_play`, `cmd_controls`, `cmd_effects`, `cmd_queue`, `playlists` |
| Guess-the-song, reminders, summarize, deep research | `songgame.py`, `utility.py` |

## Deployment

See [DEPLOY.md](DEPLOY.md) for step-by-step Wispbyte hosting instructions.

## Server-only behavior

- Direct messages are ignored; AI chat, commands, moderation, reminders and music all work in servers only.
- Unlock codes (`,aicode`) are posted in the current channel, so run it in a private channel and delete the message after sharing.
- `,grab` posts the current track's link/details in the current channel instead of DMing you.
- Moderation warnings/timeouts/kicks/bans are recorded in cases/mod-log only (no DM notifications).

## AI behavior

- Uses the free NVIDIA NIM OpenAI-compatible API (`https://integrate.api.nvidia.com/v1`,
  key from `build.nvidia.com/settings`). Automatic model routing, with no extra
  classifier call:
  - Simple/casual/short questions -> fast chain `google/gemma-3-12b-it`
    (fast chatty multilingual, 140+ languages, no thinking mode), fallback
    `nvidia/nemotron-3.5-super-vl-120b-a12b` (reliable, reasoning disabled),
    with a 15s timeout so a stuck model doesn't stall replies.
  - Heavy questions (coding, math, analysis, explanations, multi-step, long/multi-line
    prompts) -> smart chain `nvidia/nemotron-3.5-super-vl-120b-a12b` (strong model
    with reasoning disabled and a larger 2,000-token answer budget, 25s timeout),
    fallback `nvidia/nemotron-3.5-lightning-30b-a3b` (thinking disabled).
  - Replies are friendly and human-like, and mirror whatever language or mix the
    user writes in (English, Malayalam, Manglish, Hindi/Hinglish, Tamil, Arabic,
    etc.), defaulting to English only when the language is unclear.
  - Images use the multimodal vision chain with **Nemotron 3 Nano Omni** first (reasoning
    disabled via `reasoning_budget: 0`), falling back to Nemotron Super, 15s timeout.
    Qwen is omitted from the default vision chain: its hosted image endpoint was timing
    out and intermittently returning "content safety screening is temporarily unavailable".
    NVIDIA's hosted image safety screening has also had multi-day global 503 outages across
    all of its vision models. When that happens the bot retries twice (2s/5s) and, if
    configured, automatically falls back to a secondary OpenAI-compatible vision provider.
    Set `GEMINI_API_KEY` for a free Gemini fallback (defaults to `gemini-2.5-flash`), or set
    `VISION_FALLBACK_API_KEY`, `VISION_FALLBACK_BASE_URL`, and `VISION_FALLBACK_MODELS`
    for any other provider (e.g. Groq with `GROQ_API_KEY` and
    `VISION_FALLBACK_MODELS=meta-llama/llama-4-scout-17b-16e-instruct`).
  Override with `FAST_MODELS=model/a,model/b`, `SMART_MODELS=model/a,model/b`, and
  `VISION_MODEL`; legacy `CHAT_MODELS` still overrides both chat chains.
- `/ask-deep <question>` (or `,ask-deep <question>`) is the opt-in deep web-research
  command. It uses `moonshotai/kimi-k3.1-pro` (slower, best research quality) with
  `nvidia/nemotron-3.5-lightning-30b-a3b` as fallback; override with
  `DEEP_MODELS=model/a,model/b`.
  Kimi is never used in the default chat chain.
- Each model has its own free-tier rate limit (~40 requests/minute), so normal chat,
  deep research, and fallbacks don't all compete for one model's quota.
- Per-user cooldowns limit AI abuse (5s for normal replies, 15s for `/ask-deep`);
  the bot owner bypasses cooldowns and has no quota. Slash AI commands defer the
  interaction immediately before slow work.
- On a 429, timeout, error, or empty reply, the request retries once on the fallback
  model instead of retrying the same model. Reasoning is disabled/kept minimal per
  model where its NIM schema supports it, so short replies don't spend tokens on
  hidden thinking.
- Prompt includes IST date/time, richer remembered facts, recent channel history
  (user and bot messages), quoted reply context, and smarter Tavily web search
  with an answer summary. `/ask-deep` always runs web search when `TAVILY_API_KEY`
  is configured and also reads links included in the question.
- Image attachments answer the user's caption/question using the full persona and
  context, not just a generic description.
- **External links:** any `http(s)` URL in the message is fetched server-side and its readable
  text is added to the prompt (up to 3 links/message, 4,000 chars total, 8s timeout, 512 KB
  response cap, HTML script/style stripped). Localhost/private-network targets, credential URLs,
  unsupported binary content types, and unsafe redirects are blocked. Works without a Tavily key;
  search queries still use `TAVILY_API_KEY` when set.
- Fast/vision requests time out after 15s, smart replies after 25s (deep research 60s)
  with no same-model SDK retry; a 429/timeout/error retries once on the fallback model.
- Vision safety-screening 503s are retried twice (2s/5s) and then use the optional fallback
  vision provider if configured; images are inlined as data URIs so NVIDIA doesn't need to
  fetch Discord's expiring CDN links.
- AI chat replies (regular chat, vision replies, `/ask-deep`, `/summarize`) are sent as
  plain Discord text, not embed/Components V2 cards. Command and music panels keep their
  Components V2 styling.

## Music UI (Components V2)

- Now Playing / Controls cards follow the Groove-Music layout: clickable track title, quoted
  `Author` / `Duration` / `Requester` / `Progress` block, Groove-style text progress bar
  (`▬▬▬🔘▬▬▬`), linked `Up Next` lines, and the generated live artwork card.
- Player buttons use a compact Groove-style playback row (Previous, Pause/Resume, Skip, Like,
  Stop) plus Loop, Autoplay, and More. Previous replays the last track from wavelink's queue history.
- `,queue` (and the Queue button) opens a paged Components V2 queue card with
  Home / Previous / Next / Close buttons.
