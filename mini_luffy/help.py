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
            ("container [#channel] [Header | Body] (,card, ,v2embed)", "Interactive Components V2 container builder (all features)"),
            ("8ball <question>", "Ask the mystical magic 8-ball"),
            ("roast [@user]", "Playful roast card"),
            ("mode [cook|chill|normal]", "View or switch the AI personality mode"),
            ("ship @user1 [@user2]", "Love compatibility meter card"),
            ("tictactoe [@user | ai] (,ttt)", "Play Tic-Tac-Toe vs a friend or Mini Luffy AI (easy/medium/unbeatable)"),
            ("guessthesong (,gts)", "Music minigame — guess the song from a clip"),
            ("guessthesongleaderboard (,gtslb)", "Top scorers for Guess the Song"),
        ],
    },
    "music": {
        "label": "Music Studio",
        "emoji": EMOJI["musicplayer"],
        "short": "Glass Vinyl player, FX deck, queue & live lyrics",
        "description": "Now Playing renders a **Studio Glass Vinyl** card tinted to the album cover with a unique waveform progress bar and one-tap controls (including Effects, Speed, Pitch, Fairplay & Queue tools right inside the Studio panel).",
        "color": ACCENT_MUSIC,
        "groups": [
            (f"{EMOJI['playbuttton']} Playback", [
                ("play <song/URL> (,p)", "Play or queue a song, URL, or playlist"),
                ("playnext <song/URL> (,pnext)", "Queue a song to play right after this one"),
                ("search <query> (,s)", "Pick song(s) from a numbered preview + dropdown"),
                ("skip", "Skip the current song"),
                ("pause / resume", "Pause or resume playback"),
                ("stop (,clearqueue)", "Stop playback and clear the queue"),
                ("seek <sec|mm:ss>", "Jump to a timestamp"),
            ]),
            (f"{EMOJI['settings']} Queue & Live Card", [
                ("queue [page] (,q)", "Interactive queue dashboard with ETAs"),
                ("nowplaying (,np)", "Show the Studio Glass Now Playing card"),
                ("lyrics [artist - song] (,ly, ,lyric)", "Live-synced lyrics + Manglish/Tanglish/Hinglish toggle"),
                ("loop", "Cycle Loop: Off → Track → Queue"),
                ("shuffle", "Shuffle the upcoming queue"),
                ("volume [0-100]", "Visual volume bar or set level"),
            ]),
            (f"{EMOJI['radio']} Session & Radio", [
                ("session [artist] (,vibe, ,mix, ,dj)", "Interactive curator: artist, language, genre, era, FX & QoL"),
                ("ambience [preset]", "Interactive soundscape picker (rain, fire, cafe, study...)"),
                ("247 (,24/7)", "Toggle 24/7 mode (stay in voice; autoplay pauses after 10m alone)"),
                ("autoplay", "Toggle auto-continuing with similar tracks"),
                ("vcstatus [playing|idle|on|off|reset] [template] (,voicestatus, ,vcs)", "Customize voice chat status with emojis & variables"),
                ("leave (,dc, ,disconnect)", "Disconnect from voice"),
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
            ("playlist remove <name> <position>", "Remove a track from a playlist"),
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
            (f"{EMOJI['warn_anim']} Discipline", [
                ("timeout @user <10m|2h|1d> [reason] (,mute)", "Timeout a member"),
                ("unmute @user [reason] (,untimeout)", "Remove a timeout"),
                ("warn @user [reason]", "Warn a member"),
                ("note @user <text>", "Log a mod note (visible in cases & mod-log)"),
                ("kick @user [reason]", "Kick a member"),
                ("ban @user [reason]", "Ban a user (works even if they left)"),
                ("unban <user id> [reason]", "Unban a user"),
                ("softban @user [reason]", "Kick + clear recent messages, then unban"),
            ]),
            (f"{EMOJI['search']} Records & Panel", [
                ("modpanel @user", "Interactive moderation dashboard with risk badge"),
                ("warns [@user]", "Paged warning history with toggle"),
                ("cases [@user]", "Paged history of every mod action, newest first"),
                ("case <id>", "Full details of one case"),
                ("reason <id> <text> (,editcase)", "Edit a case's reason"),
                ("unwarn <id> [reason]", "Remove one warning (kept struck through)"),
                ("clearwarns @user [reason]", "Clear all active warnings"),
                ("deletecase <id> (,delcase)", "Manage Server — delete a case entry"),
                ("modlog [#channel|clear]", "Manage Server — view, set, or clear mod-log channel"),
            ]),
            (f"{EMOJI['settings']} Channel Tools", [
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
            ("sync [here|clear]", "Force-sync slash commands globally or instantly here"),
        ],
    },
}


def _apply_prefix(text, prefix):
    if not text or prefix == ",":
        return text
    return re.sub(r"(?<![A-Za-z0-9]),([A-Za-z0-9_/-]+)", lambda m: f"{prefix}{m.group(1)}", text)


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
        aliases = [a.lower() for a in re.findall(r",([A-Za-z0-9_/-]+)", cmd)]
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
        f"{data['emoji']} **{data['label']}** (`{_category_command_count(data)}`)\n{data['short']}"
        for data in categories.values()
    ]
    embed = discord.Embed(
        description=(
            f"Browse **{total_cmds}** commands across **{len(categories)}** modules using the dropdown below.\n\n"
            f"Prefix: `{prefix}`   •   Slash: `/`\n\n"
            + "\n\n".join(cat_lines)
        ),
        color=ACCENT_BRAND,
    )
    embed.set_author(name=f"{EMOJI['robot']} Mini Luffy  •  Command Hub")
    embed.set_footer(text=f"Tip: {prefix}help <command> for usage, aliases & details")
    if bot.user is not None:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    return embed


def build_help_category_embed(key, prefix=DEFAULT_PREFIX):
    data = HELP_CATEGORIES[key]
    count = _category_command_count(data)
    embed = discord.Embed(
        description=data.get("description") or data.get("short") or None,
        color=data.get("color", ACCENT_BRAND),
    )
    embed.set_author(name=f"{data['emoji']} {data['label']}  •  {count} commands")
    groups = data.get("groups") or [(data["label"], data["commands"])]
    body_blocks = []
    for group_name, cmds in groups:
        if len(groups) > 1:
            body_blocks.append(f"**{group_name}**")
        for cmd, desc in cmds:
            names = _chip_names(cmd)
            label = f"{prefix}{names[0]}" if names else cmd
            if " / " in cmd:
                label = " / ".join(f"{prefix}{n}" for n in names)
            body_blocks.append(f"`{label}` — {_apply_prefix(desc, prefix)}")
    intro = (embed.description + "\n\n") if embed.description else ""
    embed.description = (intro + "\n\n".join(body_blocks))[:3650]
    embed.set_footer(text=f"{prefix}help <command> for full details  •  Prefix: {prefix}")
    return embed


def _has_slash_command(name: str) -> bool:
    tree = getattr(bot, "tree", None)
    if tree is None or not name:
        return False
    root = name.split()[0]
    try:
        return tree.get_command(root) is not None
    except Exception:
        return False


def build_command_detail_embed(key, cmd, desc, prefix=DEFAULT_PREFIX, query=None):
    data = HELP_CATEGORIES[key]
    names = _chip_names(cmd)
    q_clean = query.strip().lstrip(",!/.").lower().split()[0] if query and query.strip() else ""
    display_name = names[0] if names else cmd
    if q_clean:
        for n in names:
            if n.lower() == q_clean:
                display_name = n
                break
    aliases = re.findall(r",([A-Za-z0-9_/-]+)", cmd)
    usage_raw = _apply_prefix(cmd.split(" (,")[0], prefix)
    slash_text = f"`/{display_name}`" if _has_slash_command(display_name) else "Text only"
    embed = discord.Embed(
        description=_apply_prefix(desc, prefix),
        color=data.get("color", ACCENT_BRAND),
    )
    embed.set_author(name=f"{data['emoji']} {prefix}{display_name}  •  {data['label']}")
    embed.add_field(name="Usage", value=f"`{prefix}{usage_raw}`", inline=False)
    if aliases:
        embed.add_field(name="Aliases", value="  ".join(f"`{prefix}{a}`" for a in aliases), inline=True)
    embed.add_field(name="Slash", value=slash_text, inline=True)
    embed.set_footer(text=f"Category: {data['label']}  •  <> required, [] optional")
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
            await interaction.response.send_message(f"{EMOJI['cross']} This category is restricted to the bot owner.", ephemeral=True)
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
            await ctx.send(embed=build_command_detail_embed(key, cmd, desc, prefix, query=query))
            return
        await ctx.send(f"{EMOJI['cross']} No command matching `{str(query)[:100]}`. Run `{prefix}help` to browse everything.")
        return
    view = HelpView(prefix, is_owner=is_owner)
    msg = await ctx.send(embed=build_help_home_embed(prefix, is_owner=is_owner), view=view)
    view.message = msg
