import discord
import re

from .config import DEFAULT_PREFIX, EMOJI, OWNER_ID
from .core import bot
from .embeds import ACCENT_BRAND, ACCENT_GOLD, ACCENT_MUSIC, ACCENT_DANGER
from .storage import get_guild_prefix
from .v2 import LuffyPanel


HELP_CATEGORIES = {
    "general": {
        "label": "General & AI",
        "emoji": EMOJI["help"],
        "short": "AI chat, memory, images, research, reminders",
        "description": "Mention me or reply to me to chat with the AI (plain-text replies). Send any link and I can read it too.",
        "color": ACCENT_BRAND,
        "commands": [
            ("ping", "Latency, uptime & Lavalink health check"),
            ("unlockai <code>", "Manage Server — unlock AI chat with a code from the owner"),
            ("aistatus", "Check whether AI is unlocked on this server"),
            ("help [command]", "Shows this hub, or details on one command"),
            ("setprefix <prefix>", "Change this server's text-command prefix (Manage Server)"),
            ("profile", "View your nickname, remembered facts & interaction count"),
            ("remember <text>", "Save a nickname or fact to your AI memory"),
            ("forget", "Clear your nickname and explicitly-remembered facts"),
            ("clearmemory", "Clear your saved conversation memory"),
            ("image <prompt>", "Generate an image (FLUX) with one-click regenerate"),
            ("summarize [count]", "Summarize the last N messages (default 20)"),
            ("ask-deep <question>", "Deep web research with Kimi K3.1 Pro"),
            ("remindme <10m|2h|30s|1d> <text>", "Timed reminder"),
            ("8ball <question>", "Ask the mystical magic 8-ball"),
            ("roast [@user]", "Playful roast card"),
            ("cook", "AI roast + total chaos mode"),
            ("chill", "AI ultra-relaxed chill mode"),
            ("normal", "Back to the normal AI personality"),
            ("mode", "Show the current AI mode"),
            ("ship @user1 [@user2]", "Love compatibility meter card"),
            ("tictactoe @user", "Challenge someone to Tic-Tac-Toe with rematch"),
            ("guessthesong (,gts)", "Music minigame — guess the song from a clip"),
            ("guessthesongleaderboard (,gtslb)", "Top scorers for Guess the Song"),
        ],
    },
    "music": {
        "label": "Music Studio",
        "emoji": EMOJI["musicplayer"],
        "short": "Glass Vinyl player, FX deck, queue & live lyrics",
        "description": "Now Playing renders a **Studio Glass Vinyl** card tinted to the album cover with a unique waveform progress bar and one-tap controls.",
        "color": ACCENT_MUSIC,
        "groups": [
            ("▶️ Playback", [
                ("play <song/URL> (,p)", "Play or queue a song, URL, or playlist"),
                ("playnext <song/URL> (,pnext)", "Queue a song to play right after this one"),
                ("search <query> (,s)", "Pick song(s) from a numbered preview + dropdown"),
                ("skip", "Skip the current song"),
                ("pause / resume", "Pause or resume playback"),
                ("stop", "Stop playback and clear the queue"),
                ("rewind [seconds] (,back)", "Move playback backward (default 10s)"),
                ("forward [seconds] (,ff)", "Move playback forward (default 10s)"),
            ]),
            ("🎚️ Queue & Live Card", [
                ("queue [page] (,q)", "Interactive queue dashboard with ETAs"),
                ("nowplaying (,np)", "Show the Studio Glass Now Playing card"),
                ("lyrics [artist - song] (,ly)", "Live-synced lyrics + Manglish/Tanglish/Hinglish toggle"),
                ("trackinfo", "Detailed track inspector with progress bar"),
                ("musicstatus", "Live session telemetry, nodes & settings"),
                ("loop", "Cycle Loop: Off → Track → Queue"),
                ("shuffle", "Shuffle the upcoming queue"),
                ("volume [0-100]", "Visual volume bar or set level"),
            ]),
            ("🔌 Session & Radio", [
                ("ambience [preset]", "Interactive soundscape picker (rain, fire, cafe, study...)"),
                ("247", "Toggle 24/7 mode (stay in voice)"),
                ("autoplay", "Toggle auto-continuing with similar tracks"),
                ("fixaudio (,switchnode)", "Move playback to the healthiest Lavalink node if audio stutters"),
                ("leave (,dc)", "Disconnect from voice"),
                ("clearupcoming (,clearup)", "Clear upcoming songs without stopping"),
            ]),
            ("🗂️ Queue Tools", [
                ("move <from> <to>", "Move a queued song's position"),
                ("remove <position>", "Remove a specific song from the queue"),
                ("skipto <position>", "Skip straight to a queue position"),
                ("replay", "Restart the current song from 0:00"),
                ("grab", "Show the current song's link & details"),
                ("fairplay", "Toggle round-robin queue by requester"),
                ("musicsetup #channel (,songrequest)", "Manage Server — dedicated Jukebox channel"),
            ]),
            ("🎛️ Effects & DJ", [
                ("bassboost / treble", "Toggle bass or treble boost"),
                ("nightcore / vaporwave", "Toggle pitch+tempo shift presets"),
                ("8d / rotation", "Toggle panning/rotation effects"),
                ("karaoke", "Toggle vocal-reduction filter"),
                ("tremolo / vibrato", "Toggle tremolo or vibrato"),
                ("effectsoff", "Clear all active effects, speed & pitch"),
                ("speed [0.5-2.0]", "Get or set playback speed"),
                ("pitch [-12 to 12]", "Get or set pitch shift in semitones"),
                ("seek <sec|mm:ss>", "Jump to a timestamp"),
                ("setdj @role", "Manage Server — restrict music controls to a role"),
            ]),
        ],
    },
    "playlists": {
        "label": "Personal Playlists",
        "emoji": EMOJI["openfolder"],
        "short": "Browse, paginate & play your saved playlists",
        "description": "Up to 5 playlists per person, 500 songs each — complete with interactive browser, pagination & one-click Play All.",
        "color": ACCENT_GOLD,
        "commands": [
            ("playlist [name]", "Interactive playlist library browser or paginated track view"),
            ("playlist create <name>", "Create a new playlist"),
            ("playlist delete <name>", "Delete a playlist"),
            ("playlist rename <old> <new>", "Rename a playlist"),
            ("playlist add <name> <song>", "Add a song to a playlist"),
            ("playlist remove <name> <position>", "Remove a song from a playlist"),
            ("playlist play <name>", "Queue an entire playlist"),
        ],
    },
    "moderation": {
        "label": "Moderation",
        "emoji": EMOJI["adminpanel"],
        "short": "Kick, ban, timeout, warn & mod case history",
        "description": "Needs the relevant Discord permission (Timeout Members, Manage Messages, Kick/Ban Members, Manage Channels, or Manage Server).",
        "color": ACCENT_DANGER,
        "groups": [
            ("⚠️ Discipline", [
                ("timeout @user <10m|2h|1d> [reason] (,mute)", "Timeout a member"),
                ("unmute @user [reason]", "Remove a timeout"),
                ("warn @user [reason]", "Warn a member"),
                ("note @user <text>", "Log a mod note (no action taken)"),
                ("kick @user [reason]", "Kick a member"),
                ("ban @user [reason]", "Ban a user (works even if they left)"),
                ("unban <user id> [reason]", "Unban a user"),
                ("softban @user [reason]", "Kick + clear recent messages, then unban"),
            ]),
            ("🔍 Records & Panel", [
                ("modpanel @user", "Interactive moderation dashboard with risk badge"),
                ("warns [@user]", "Paged warning history with toggle"),
                ("cases [@user]", "Paged history of every mod action, newest first"),
                ("case <id>", "Full details of one case"),
                ("reason <id> <text> (,editcase)", "Edit a case's reason"),
                ("unwarn <id> [reason]", "Remove one warning (kept struck through)"),
                ("clearwarns @user [reason]", "Clear all active warnings"),
                ("deletecase <id>", "Manage Server — delete a case entry"),
                ("modlog #channel", "Manage Server — auto-post cases there"),
            ]),
            ("🛠️ Channel Tools", [
                ("purge <1-100> (,clear)", "Bulk-delete messages"),
                ("lock / unlock [#channel]", "Lock or unlock a channel"),
                ("slowmode <seconds>", "Set channel slowmode (0 to disable)"),
            ]),
        ],
    },
    "owner": {
        "label": "Owner-only",
        "emoji": EMOJI["crown"],
        "short": "Bot owner controls & diagnostics",
        "description": "Restricted strictly to the bot owner.",
        "color": discord.Color.dark_gold(),
        "commands": [
            ("aicode [uses]", "Generate an AI unlock code in a private channel"),
            ("unlockai", "Unlock AI on the current server without a code"),
            ("lockai [server_id]", "Lock AI again on this or another server"),
            ("ailist", "List unlocked servers and unused codes"),
            ("revokecodes", "Delete every unused unlock code"),
            ("setchannel / removechannel", "Restrict/unrestrict AI chat to one channel"),
            ("stats", "Bot usage & token telemetry"),
            ("block / unblock <@user|id>", "Block or unblock a user from AI"),
            ("blocklist", "Show blocked users"),
            ("leaveall [confirm]", "Leave every other server"),
            ("reactions [on|off]", "Toggle situational reactions/gifs"),
            ("smartreact [on|off]", "Toggle LLM-based reaction fallback"),
        ],
    },
}


def _apply_prefix(text, prefix):
    if not text or prefix == ",":
        return text
    return re.sub(r"(?<![A-Za-z0-9]),([A-Za-z0-9_-]+)", lambda m: f"{prefix}{m.group(1)}", text)


def _iter_all_commands():
    for key, data in HELP_CATEGORIES.items():
        if data.get("groups"):
            for _, cmds in data["groups"]:
                for cmd, desc in cmds:
                    yield key, cmd, desc
        else:
            for cmd, desc in data["commands"]:
                yield key, cmd, desc


def _category_command_count(data):
    if data.get("groups"):
        return sum(len(cmds) for _, cmds in data["groups"])
    return len(data.get("commands", ()))


def _command_names(cmd):
    names = []
    for part in cmd.split(" / "):
        first = re.split(r"[ (]", part.strip())[0]
        if first:
            names.append(first.lower())
    return names


def _visible_categories(is_owner=False):
    if is_owner:
        return HELP_CATEGORIES
    return {k: v for k, v in HELP_CATEGORIES.items() if k != "owner"}


def find_command_help(query, include_owner=False):
    query = query.strip().lstrip(",!/.").lower().split()[0] if query and query.strip() else ""
    if not query:
        return None
    for key, cmd, desc in _iter_all_commands():
        if key == "owner" and not include_owner:
            continue
        names = _command_names(cmd)
        aliases = [a.lower() for a in re.findall(r",(\w+)", cmd)]
        if query in names or query in aliases:
            return key, cmd, desc
    return None


INVITE_PERMISSIONS = discord.Permissions(
    view_channel=True,
    send_messages=True,
    send_messages_in_threads=True,
    read_message_history=True,
    embed_links=True,
    attach_files=True,
    add_reactions=True,
    use_external_emojis=True,
    manage_messages=True,
    manage_channels=True,
    kick_members=True,
    ban_members=True,
    moderate_members=True,
    connect=True,
    speak=True,
)


def _invite_url():
    if bot.user is None:
        return None
    return discord.utils.oauth_url(
        bot.user.id,
        permissions=INVITE_PERMISSIONS,
        scopes=("bot", "applications.commands"),
    )


def _chip_names(cmd):
    names = []
    for part in cmd.split(" / "):
        words = []
        for i, w in enumerate(part.strip().split()):
            if w[0] in "<[(@#" or (i and w[0].isdigit()):
                break
            words.append(w)
        if words:
            names.append(" ".join(words))
    return names


def _chips(cmds):
    seen, out = set(), []
    for cmd, _ in cmds:
        for name in _chip_names(cmd):
            if name not in seen:
                seen.add(name)
                out.append(f"`{name}`")
    return " ".join(out)


def build_help_home_embed(prefix=DEFAULT_PREFIX, is_owner=False):
    categories = _visible_categories(is_owner=is_owner)
    total_cmds = sum(_category_command_count(data) for data in categories.values())
    cat_lines = [
        f"{data['emoji']} **{data['label']}** (`{_category_command_count(data)}`) — {data['short']}"
        for data in categories.values()
    ]
    embed = discord.Embed(
        title=f"{EMOJI['help']} Command Hub",
        description=(
            f"Browse **{total_cmds}** commands across **{len(categories)}** modules using the dropdown below.\n"
            f"Server prefix: `{prefix}`  •  Slash commands: `/`"
        ),
        color=ACCENT_BRAND,
    )
    embed.set_author(name=f"{EMOJI['robot']} MINI LUFFY  •  AI + STUDIO MUSIC + MOD")
    embed.add_field(name="Modules", value="\n".join(cat_lines), inline=False)
    embed.set_footer(text=f"Tip: {prefix}help <command> for usage, aliases & examples")
    if bot.user is not None:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    return embed


def build_help_category_embed(key, prefix=DEFAULT_PREFIX):
    data = HELP_CATEGORIES[key]
    count = _category_command_count(data)
    embed = discord.Embed(
        title=f"{data['emoji']} {data['label']}",
        description=data.get("description") or data.get("short") or None,
        color=data.get("color", ACCENT_BRAND),
    )
    embed.set_author(name=f"CATEGORY  •  {count} ENTRIES")
    groups = data.get("groups") or [(data["label"], data["commands"])]
    body = "\n\n".join(f"**{name}**\n{_chips(cmds)}" for name, cmds in groups)
    intro = (embed.description + "\n\n") if embed.description else ""
    embed.description = (intro + body)[:3700]
    embed.set_footer(text=f"{prefix}help <command> for full details • Prefix: {prefix}")
    return embed


def build_command_detail_embed(key, cmd, desc, prefix=DEFAULT_PREFIX):
    data = HELP_CATEGORIES[key]
    names = _chip_names(cmd)
    aliases = re.findall(r",(\w+)", cmd)
    usage_raw = _apply_prefix(cmd.split(" (,")[0], prefix)
    embed = discord.Embed(
        title=f"{data['emoji']} {prefix}{names[0] if names else cmd}",
        description=_apply_prefix(desc, prefix),
        color=data.get("color", ACCENT_BRAND),
    )
    embed.set_author(name=f"COMMAND DETAIL  •  {data['label'].upper()}")
    embed.add_field(name="Usage", value=f"`{prefix}{usage_raw}`", inline=False)
    if aliases:
        embed.add_field(name="Aliases", value="  ".join(f"`{prefix}{a}`" for a in aliases), inline=True)
    embed.add_field(name="Slash", value=f"`/{names[0]}`" if names else "`—`", inline=True)
    embed.set_footer(text=f"Category: {data['label']} • <> required, [] optional")
    return embed


class HelpSelect(discord.ui.Select):
    def __init__(self, prefix=DEFAULT_PREFIX, is_owner=False):
        self.prefix = prefix
        categories = _visible_categories(is_owner=is_owner)
        options = [
            discord.SelectOption(
                label=data["label"],
                value=key,
                description=f"{_category_command_count(data)} cmds • {data['short']}"[:100],
                emoji=data["emoji"],
            )
            for key, data in categories.items()
        ]
        super().__init__(placeholder="Explore a command category...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        chosen = self.values[0]
        if chosen == "owner" and interaction.user.id != OWNER_ID:
            await interaction.response.send_message("❌ This category is restricted to the bot owner.", ephemeral=True)
            return
        embed = build_help_category_embed(chosen, self.prefix)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class HelpView(LuffyPanel):
    def __init__(self, prefix=DEFAULT_PREFIX, is_owner=False):
        super().__init__(timeout=300)
        self.prefix = prefix
        self.message = None
        self.add_item(HelpSelect(prefix, is_owner=is_owner))
        url = _invite_url()
        if url:
            self.add_item(discord.ui.Button(label="Invite Mini Luffy", emoji="↗️", url=url, row=1))

    async def on_timeout(self):
        for child in self.controls:
            if not getattr(child, "url", None):
                child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


@bot.command()
async def help(ctx, *, query: str = None):
    prefix = get_guild_prefix(ctx.message)
    is_owner = getattr(ctx.author, "id", None) == OWNER_ID
    if query:
        found = find_command_help(query, include_owner=is_owner)
        if found:
            key, cmd, desc = found
            await ctx.send(embed=build_command_detail_embed(key, cmd, desc, prefix))
            return
        await ctx.send(f"❌ No command matching `{str(query)[:100]}`. Run `{prefix}help` to browse everything.")
        return
    view = HelpView(prefix, is_owner=is_owner)
    msg = await ctx.send(embed=build_help_home_embed(prefix, is_owner=is_owner), view=view)
    view.message = msg
