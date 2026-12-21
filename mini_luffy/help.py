import discord
import re

from .config import DEFAULT_PREFIX, EMOJI
from .core import bot
from .storage import get_guild_prefix
from .v2 import LuffyPanel


HELP_CATEGORIES = {
    "general": {
        "label": "General",
        "emoji": EMOJI["help"],
        "short": "Chat, memory, images, reminders, fun",
        "description": "Mention me or reply to me to chat with the AI. Send a link and I can read it too.",
        "color": discord.Color.blurple(),
        "commands": [
            ("ping", "Health check"),
            ("unlockai <code>", "Manage Server - unlock AI chat on this server with a code from the bot owner"),
            ("aistatus", "Check whether AI is unlocked on this server"),
            ("help [command]", "Shows this menu, or details on one command"),
            ("setprefix <prefix>", "Change this server's text-command prefix (Manage Server)"),
            ("clearmemory", "Clear your saved memory"),
            ("remember <text>", "Save something to memory"),
            ("image <prompt>", "Generate an image (FLUX)"),
            ("summarize [count]", "Summarize the last N messages (default 20)"),
            ("ask-deep <question>", "Deep web research with Kimi K3.1 Pro (slower; best for hard/current questions)"),
            ("remindme <10m|2h|30s|1d> <text>", "Timed reminder"),
            ("8ball <question>", "Ask the magic 8-ball"),
            ("roast [@user]", "Playful roast"),
            ("cook", "AI roast + total chaos mode"),
            ("chill", "AI ultra-relaxed chill mode"),
            ("normal", "Back to the normal AI personality"),
            ("mode", "Show the current AI mode"),
            ("ship @user1 [@user2]", "Ship compatibility %"),
            ("tictactoe @user", "Challenge someone to a multiplayer Tic-Tac-Toe match"),
            ("guessthesong (,gts)", "Music minigame - guess the song from a clip"),
            ("guessthesongleaderboard (,gtslb)", "Top scorers for the guessing game"),
        ],
    },
    "music": {
        "label": "Music",
        "emoji": EMOJI["musicplayer"],
        "short": "Play music, queues, effects and DJ controls",
        "description": "Now Playing shows a live card with album art, time remaining and control buttons.",
        "color": discord.Color.green(),
        "groups": [
            ("▶️ Playback", [
                ("play <song/URL>", "Play or queue a song"),
                ("playnext <song/URL> (,pnext)", "Queue a song to play right after this one"),
                ("search <query> (,s)", "Pick song(s) from a dropdown - voice is only needed when queuing"),
                ("skip", "Skip the current song"),
                ("pause / resume", "Pause or resume playback"),
                ("stop", "Stop and clear the queue"),
                ("rewind [seconds]", "Move playback backward (default 10 seconds)"),
                ("forward [seconds]", "Move playback forward (default 10 seconds)"),
            ]),
            ("🎚️ Queue & Volume", [
                ("queue [page] (,q)", "Show a paginated queue with durations"),
                ("nowplaying (,np)", "Show the current song"),
                ("lyrics [artist - song] (,ly)", "Live synced lyrics; Malayalam/Tamil/Hindi script shown as Manglish/Tanglish/Hinglish (toggle button)"),
                ("trackinfo", "Show detailed information about the current song"),
                ("musicstatus", "Show music session settings and connection state"),
                ("loop", "Toggle looping the current song"),
                ("shuffle", "Shuffle the queue"),
                ("volume [0-100]", "Get or set the volume"),
            ]),
            ("🔌 Session", [
                ("ambience <preset>", "Loop a chill ambience sound (rain/thunder/fire/etc)"),
                ("247", "Toggle 24/7 mode (stay in voice)"),
                ("autoplay", "Toggle auto-continuing with similar songs"),
                ("leave (,dc)", "Disconnect from voice"),
                ("clearupcoming", "Clear upcoming songs without stopping the current one"),
            ]),
            ("🗂️ Queue Tools", [
                ("move <from> <to>", "Move a queued song's position"),
                ("remove <position>", "Remove a specific song from the queue"),
                ("skipto <position>", "Skip straight to a queue position"),
                ("replay", "Restart the current song from 0:00"),
                ("grab", "Show the current song's link and info"),
                ("fairplay", "Toggle round-robin queue by requester"),
                ("musicsetup #channel (,songrequest)", "Manage Server - turn a channel into a jukebox: type a song there to queue it, one message updates in place"),
            ]),
            ("🎛️ Effects & DJ", [
                ("bassboost / treble", "Toggle bass or treble boost"),
                ("nightcore / vaporwave", "Toggle pitch+tempo shift presets"),
                ("8d / rotation", "Toggle panning/rotation effects"),
                ("karaoke", "Toggle vocal-reduction filter"),
                ("tremolo / vibrato", "Toggle tremolo or vibrato"),
                ("effectsoff", "Clear all active effects and pitch"),
                ("speed [0.5-2.0]", "Get or set playback speed"),
                ("pitch [-12 to 12]", "Get or set pitch shift in semitones"),
                ("seek <sec|mm:ss>", "Jump to a timestamp"),
                ("setdj @role", "Manage Server - restrict music controls to a role"),
            ]),
        ],
    },
    "playlists": {
        "label": "Personal Playlists",
        "emoji": EMOJI["openfolder"],
        "short": "Save songs to your own playlists",
        "description": "Up to 5 playlists per person, 500 songs each.",
        "color": discord.Color.gold(),
        "commands": [
            ("playlist [name]", "List your playlists, or view one's songs"),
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
        "short": "Kick, ban, mute, warn and manage your members",
        "description": "Needs the relevant Discord permission (Timeout Members, Manage Messages, Kick/Ban Members, Manage Channels, or Manage Server, depending on the command).",
        "color": discord.Color.red(),
        "groups": [
            ("⚠️ Discipline", [
                ("timeout @user <10m|2h|1d> [reason] (,mute)", "Timeout a member"),
                ("unmute @user [reason]", "Remove a timeout"),
                ("warn @user [reason]", "Warn a member"),
                ("note @user <text>", "Log a mod note (no action taken)"),
                ("kick @user [reason]", "Kick a member"),
                ("ban @user [reason]", "Ban a user (works even if they've left)"),
                ("unban <user id> [reason]", "Unban a user"),
                ("softban @user [reason]", "Kick + clear recent messages, then unban"),
            ]),
            ("🔍 Records", [
                ("modpanel @user", "Open a button-based moderation dashboard"),
                ("warns [@user]", "Paged warning history (toggle with the buttons)"),
                ("cases [@user]", "Paged history of every mod action on a member, newest first"),
                ("case <id>", "Full details of one case"),
                ("reason <id> <text> (,editcase)", "Edit a case's reason"),
                ("unwarn <id> [reason]", "Remove one warning (kept in history, struck through)"),
                ("clearwarns @user [reason]", "Clear all of a member's active warnings"),
                ("deletecase <id>", "Manage Server - delete a case entry"),
                ("modlog #channel", "Manage Server - auto-post cases there"),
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
        "short": "Bot owner controls",
        "description": None,
        "color": discord.Color.dark_gold(),
        "commands": [
            ("aicode [uses]", "Generate an AI unlock code in a private channel"),
            ("unlockai", "Unlock AI on the current server without a code"),
            ("lockai [server_id]", "Lock AI again on this or another server"),
            ("ailist", "List unlocked servers and unused codes"),
            ("revokecodes", "Delete every unused unlock code"),
            ("setchannel / removechannel", "Restrict/unrestrict AI chat to one channel"),
            ("stats", "Bot usage stats"),
            ("block / unblock <@user|id>", "Block or unblock a user from the AI"),
            ("blocklist", "Show blocked users"),
            ("leaveall [confirm]", "Leave every other server"),
            ("reactions [on|off]", "Toggle situational reactions/gifs"),
            ("smartreact [on|off]", "Toggle LLM-based reaction fallback"),
        ],
    },
}


def _iter_all_commands():
    """Yields (category_key, cmd_string, desc) across every category, flat or grouped."""
    for key, data in HELP_CATEGORIES.items():
        if data.get("groups"):
            for _, cmds in data["groups"]:
                for cmd, desc in cmds:
                    yield key, cmd, desc
        else:
            for cmd, desc in data["commands"]:
                yield key, cmd, desc

def _command_names(cmd):
    """Extracts all invokable names from a help-table entry like 'bassboost / treble',
    'kick @user [reason]', or 'move <from> <to>' - handles the ' / ' compound-entry style."""
    names = []
    for part in cmd.split(" / "):
        first = re.split(r"[ (]", part.strip())[0]
        if first:
            names.append(first.lower())
    return names

def find_command_help(query):
    """Matches a bare command name or alias (e.g. 'mute', 'gts', 'treble') to its full help entry."""
    query = query.strip().lstrip(",").lower().split()[0] if query.strip() else ""
    if not query:
        return None
    for key, cmd, desc in _iter_all_commands():
        names = _command_names(cmd)
        aliases = [a.lower() for a in re.findall(r",(\w+)", cmd)]
        if query in names or query in aliases:
            return key, cmd, desc
    return None

# Minimal permissions the bot needs for its commands (no Administrator required).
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
    """'playlist add <name> <song>' -> 'playlist add', 'lock / unlock [#channel]' -> ['lock', 'unlock'].
    Stops at the first argument-looking token (<x>, [x], @x, #x, (alias) or a digit)."""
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

def build_help_home_embed(prefix=DEFAULT_PREFIX):
    embed = discord.Embed(
        title=f"{EMOJI['help']} Help Panel",
        description=(
            "Select a category from the dropdown menu below to explore my commands.\n\n"
            f"Use `{prefix}help (command)` for details about a specific command."
        ),
        color=discord.Color.blurple(),
    )
    if bot.user is not None:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    return embed

def build_help_category_embed(key, prefix=DEFAULT_PREFIX):
    data = HELP_CATEGORIES[key]
    embed = discord.Embed(
        title=f"{data['emoji']} {data['label']}",
        description=data.get("description") or data.get("short") or None,
        color=data.get("color", discord.Color.blurple()),
    )
    groups = data.get("groups") or [(data["label"], data["commands"])]
    body = "\n\n".join(f"__{name}__\n{_chips(cmds)}" for name, cmds in groups)
    # chips live in one block under the intro; stay inside the 4096-char embed description limit
    intro = (embed.description + "\n\n") if embed.description else ""
    embed.description = (intro + body)[:4000]
    embed.set_footer(text=f"{prefix}help <command> for details on any command")
    return embed

def build_command_detail_embed(key, cmd, desc, prefix=DEFAULT_PREFIX):
    data = HELP_CATEGORIES[key]
    names = _chip_names(cmd)
    aliases = re.findall(r",(\w+)", cmd)
    embed = discord.Embed(
        title=f"{data['emoji']} {prefix}{names[0] if names else cmd}",
        description=desc,
        color=data.get("color", discord.Color.blurple()),
    )
    embed.add_field(name="Usage", value=f"`{prefix}{cmd.split(' (,')[0]}`", inline=False)
    if aliases:
        embed.add_field(name="Aliases", value=" ".join(f"`{prefix}{a}`" for a in aliases), inline=False)
    embed.set_footer(text=f"Category: {data['label']}")
    return embed

class HelpSelect(discord.ui.Select):
    def __init__(self, prefix=DEFAULT_PREFIX):
        self.prefix = prefix
        options = [
            discord.SelectOption(label=data["label"], value=key, description=data["short"][:100], emoji=data["emoji"])
            for key, data in HELP_CATEGORIES.items()
        ]
        super().__init__(placeholder="Select a category...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        # Answer privately so anyone can browse without flooding the channel or hijacking the panel.
        await interaction.response.send_message(embed=build_help_category_embed(self.values[0], self.prefix), ephemeral=True)

class HelpView(LuffyPanel):
    def __init__(self, prefix=DEFAULT_PREFIX):
        super().__init__(timeout=300)
        self.prefix = prefix
        self.message = None
        self.add_item(HelpSelect(prefix))
        url = _invite_url()
        if url:
            self.add_item(discord.ui.Button(label="Invite", emoji="↗️", url=url, row=1))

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
    if query:
        found = find_command_help(query)
        if found:
            key, cmd, desc = found
            await ctx.send(embed=build_command_detail_embed(key, cmd, desc, prefix))
            return
        await ctx.send(f"❌ No command matching `{str(query)[:100]}`. Run `{prefix}help` to browse everything.")
        return
    view = HelpView(prefix)
    msg = await ctx.send(embed=build_help_home_embed(prefix), view=view)
    view.message = msg
