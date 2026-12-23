# Deploying Mini Luffy on Wispbyte (free plan)

Wispbyte runs the bot on its own Python image, so the repo's `Dockerfile` is **not** used there
(it's only for local testing or a VPS). Wispbyte only needs the project files, `requirements.txt`,
a startup command, and environment variables.

## 1. Create the server

1. Sign up at <https://wispbyte.com/client> and open **Create Server**.
2. Pick the **Free** plan (512 MB RAM, 1 GB disk, no card).
3. Choose the **Python** Docker image.
4. Submit and open the server once it appears on the dashboard.

## 2. Upload the project

1. Download this repo as a ZIP from GitHub (**Code → Download ZIP**).
2. In the server panel open **Files** and upload the ZIP, then extract it (or upload the files directly).
3. Make sure `bot.py`, `requirements.txt`, and `mini_luffy/` are in the server's root directory
   (not inside a nested `project/` or repo-name folder). Runtime JSON data files are created
   automatically on first run and are intentionally **not** in the repo.

## 3. Configure startup

Open **Startup** in the server sidebar:

- **Startup command:** `python bot.py`
- **Python image:** Python (same as chosen at creation)
- **Additional Python packages:** leave empty if `requirements.txt` is in the root — Wispbyte installs
  it automatically. If you see `ModuleNotFoundError`, paste the packages from `requirements.txt`
  there (space-separated).
- **Environment variables** (Server Configuration) — add these here instead of uploading a `.env`:

| Variable | Required | Notes |
|---|---|---|
| `DISCORD_TOKEN` | ✅ | Bot token from the Discord Developer Portal |
| `NVIDIA_API_KEY` | ✅ | Free NVIDIA NIM API key (`build.nvidia.com/settings`) |
| `KLIPY_API_KEY` | optional | GIF reactions |
| `SUPABASE_URL`, `SUPABASE_KEY` | optional | Persistence |
| `TAVILY_API_KEY` | optional | Web search / deep research |
| `FAST_MODELS`, `SMART_MODELS`, `CHAT_MODELS`, `VISION_MODEL`, `DEEP_MODELS` | optional | Override AI model chains (defaults: Gemma 3 12B fast chat with Nemotron Super fallback, Nemotron Super smart chat with Nemotron Lightning fallback, Nemotron Nano Omni for vision; Kimi only for `/ask-deep`; legacy `CHAT_MODELS` overrides both chat chains) |
| `GEMINI_API_KEY` or `VISION_FALLBACK_API_KEY`, `VISION_FALLBACK_BASE_URL`, `VISION_FALLBACK_MODELS` | optional | Secondary vision provider used when NVIDIA's image safety screening returns 503. `GEMINI_API_KEY` auto-configures Gemini (`gemini-2.5-flash`); any OpenAI-compatible provider can be set with the three `VISION_FALLBACK_*` variables |
| `LAVALINK_HOST`, `LAVALINK_PORT`, `LAVALINK_PASSWORD`, `LAVALINK_SSL` | optional | Single Lavalink node |
| `LAVALINK_NODES` | optional | Multiple nodes: `host:port:password:ssl,host2:port:password:ssl` |

Panel variables take priority over any `.env` file. **Never commit `.env`.**

## 4. Start and verify

1. Open **Console** and press **Start**.
2. Wait for pip installs to finish and look for the bot's logged-in message.
3. Test a basic command and a music command in Discord.

## 5. Keep it online

- **Log in to the Wispbyte panel at least once every 14 days.** Free servers are stopped when the
  account has been inactive for two weeks (files are kept, but the bot goes offline).
- One Discord bot per free server.
- Free tier has 512 MB RAM. The bot itself fits; **do not run Lavalink on the same server**.
- The JSON files (`prefixes.json`, `user_profiles.json`, `ai_unlocked.json`, etc.) are the bot's
  database and are gitignored — auto-deploys will not overwrite them. Keep a backup from the
  Files tab occasionally. If your host wipes files missing from the repo on deploy, restore them
  from that backup once after updating.

## Music / Lavalink

Audio is handled by an external Lavalink v4 node, not by the bot process:

- **Lavahost free** (<https://lavahost.net/free-lavalink-hosting>): 1 concurrent player,
  100 tracks/day, no card. Set `LAVALINK_HOST`, `LAVALINK_PORT`, `LAVALINK_PASSWORD`, `LAVALINK_SSL`.
- Or any public v4 node (shared and less reliable).
- For reliable/heavy music use, self-host Lavalink on a VPS (Oracle Always Free or similar).

Wispbyte's own rule: music bots are CPU-heavy, so keep playback light on the free tier.

## Troubleshooting

- `Missing required configuration: DISCORD_TOKEN...` — an env var wasn't saved in Startup.
- `No module named discord` — `requirements.txt` isn't in the server root, or packages weren't
  installed; add the package names in Startup and restart.
- Bot offline after weeks — log in to the panel to reactivate the archived free server.
- `davey`/`PyNaCl` install failure — check the console pip output; the Python image usually has
  prebuilt wheels, otherwise add them via Additional Python Packages and restart.
