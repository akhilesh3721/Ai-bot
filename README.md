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
| Guess-the-song, reminders, summarize   | `songgame.py`, `utility.py` |

## Deployment

See [DEPLOY.md](DEPLOY.md) for step-by-step Wispbyte hosting instructions.

## Server-only behavior

- Direct messages are ignored; AI chat, commands, moderation, reminders and music all work in servers only.
- Unlock codes (`,aicode`) are posted in the current channel, so run it in a private channel and delete the message after sharing.
- `,grab` posts the current track's link/details in the current channel instead of DMing you.
- Moderation warnings/timeouts/kicks/bans are recorded in cases/mod-log only (no DM notifications).

## AI behavior

- Uses the free NVIDIA NIM OpenAI-compatible API (`https://integrate.api.nvidia.com/v1`,
  key from `build.nvidia.com/settings`). Primary model is `qwen/qwen4-35b-a3b` with
  automatic fallback to `nvidia/nemotron-3.5-super-vl-120b-a12b`,
  `z-ai/glm-5.3-flash`, and `moonshotai/kimi-k3.1-pro`. Override the chain via
  `CHAT_MODELS=model/a,model/b` and the vision chain via `VISION_MODEL`.
- Reasoning is disabled or kept minimal per model so short Discord replies don't
  spend their token budget on hidden reasoning.
- Prompt includes IST date/time, richer remembered facts, recent channel history
  (user and bot messages), quoted reply context, and smarter Tavily web search
  with an answer summary.
- Image attachments answer the user's caption/question using the full persona and
  context, not just a generic description.
- **External links:** any `http(s)` URL in the message is fetched server-side and its readable
  text is added to the prompt (up to 3 links/message, 4,000 chars total, 8s timeout, 512 KB
  response cap, HTML script/style stripped). Localhost/private-network targets, credential URLs,
  unsupported binary content types, and unsafe redirects are blocked. Works without a Tavily key;
  search queries still use `TAVILY_API_KEY` when set.
- Requests time out after 30s (one retry) and empty model replies trigger fallback.

## Music UI (Components V2)

- Now Playing / Controls cards follow the Groove-Music layout: clickable track title, quoted
  `Author` / `Duration` / `Requester` / `Progress` block, Groove-style text progress bar
  (`▬▬▬🔘▬▬▬`), linked `Up Next` lines, and the generated live artwork card.
- Player buttons use a compact Groove-style playback row (Previous, Pause/Resume, Skip, Like,
  Stop) plus Loop, Autoplay, and More. Previous replays the last track from wavelink's queue history.
- `,queue` (and the Queue button) opens a paged Components V2 queue card with
  Home / Previous / Next / Close buttons.
