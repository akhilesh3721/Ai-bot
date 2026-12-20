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

## Music UI (Components V2)

- Now Playing / Controls cards follow the Groove-Music layout: clickable track title, quoted
  `Author` / `Duration` / `Requester` / `Progress` block, Groove-style text progress bar
  (`▬▬▬🔘▬▬▬`), linked `Up Next` lines, and the generated live artwork card.
- Player buttons use a compact Groove-style playback row (Previous, Pause/Resume, Skip, Like,
  Stop) plus Loop, Autoplay, and More. Previous replays the last track from wavelink's queue history.
- `,queue` (and the Queue button) opens a paged Components V2 queue card with
  Home / Previous / Next / Close buttons.
