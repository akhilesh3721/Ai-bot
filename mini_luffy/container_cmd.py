"""Interactive Discord Components V2 Container Builder command (/container, ,container, ,card).

Builds and sends a native Components V2 LayoutView message using every V2 feature:
  - Container (optional hex accent color or borderless obsidian default, spoiler toggle)
  - TextDisplay (header bar, full Markdown body, emojis, <t:unix:R> timestamps, -# subtext)
  - Separator (none / small / large native SeparatorSpacing dividers)
  - Section + Thumbnail accessory (optional right-aligned image)
  - MediaGallery (1-4 full-width rounded images)
  - ActionRow Link Buttons (up to 5: Label | https://url)
"""

import datetime
import re

import discord
from discord.ext import commands

from .config import EMOJI, OWNER_ID
from .core import bot
from .v2 import _make_separator

MAX_GALLERY_IMAGES = 4
MAX_LINK_BUTTONS = 5
URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")

COLOR_PRESETS = {
    "none": None,
    "default": None,
    "obsidian": None,
    "dark": None,
    "violet": 0x6F5BD6,
    "purple": 0x8A5CF6,
    "green": 0x1DB954,
    "emerald": 0x1DB954,
    "blue": 0x3498DB,
    "cyan": 0x38E0FF,
    "gold": 0xF1C40F,
    "amber": 0xF5A623,
    "red": 0xE74C3C,
    "rose": 0xFF4D6D,
    "pink": 0xFF69B4,
    "white": 0xF2F3F5,
}


def _can_send_container(member, channel=None) -> bool:
    if getattr(member, "id", None) == OWNER_ID:
        return True
    if channel is not None and hasattr(channel, "permissions_for"):
        perms = channel.permissions_for(member)
        return bool(getattr(perms, "manage_messages", False) or getattr(perms, "manage_guild", False))
    perms = getattr(member, "guild_permissions", None)
    return bool(getattr(perms, "manage_messages", False) or getattr(perms, "manage_guild", False))


def _parse_accent(raw: str | None) -> discord.Color | None:
    text = (raw or "").strip().lower()
    if not text or text in ("none", "default", "obsidian", "clear", "off"):
        return None
    if text in COLOR_PRESETS:
        val = COLOR_PRESETS[text]
        return discord.Color(val) if val is not None else None
    m = HEX_RE.match(text)
    if m:
        return discord.Color(int(m.group(1), 16))
    raise ValueError("Use `none`, a preset (`violet`, `green`, `cyan`, `gold`, `rose`, `red`), or a 6-digit hex like `#FF4D6D`.")


def _parse_urls(raw: str | None, *, limit: int = MAX_GALLERY_IMAGES) -> list[str]:
    if not raw or not raw.strip():
        return []
    text = raw.strip()
    if limit == 1:
        parts = [text]
    else:
        parts = [p.strip() for p in re.split(r"[\n]+|,\s+(?=https?://)", text) if p.strip()]
    out = []
    for url in parts[:limit]:
        if not URL_RE.match(url):
            raise ValueError(f"Invalid URL (must start with http:// or https://): `{url[:80]}`")
        out.append(url)
    return out


def _parse_link_buttons(raw: str | None) -> list[tuple[str, str]]:
    if not raw or not raw.strip():
        return []
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" not in line:
            raise ValueError(f"Each button must be `Label | https://url` (got `{line[:60]}`).")
        label, url = line.split("|", 1)
        label = label.strip()[:80]
        url = url.strip()
        if not label:
            raise ValueError("Button label cannot be empty.")
        if not URL_RE.match(url):
            raise ValueError(f"Invalid button URL: `{url[:80]}`")
        out.append((label, url))
        if len(out) >= MAX_LINK_BUTTONS:
            break
    return out


def _take_budget(text: str, budget: list[int]) -> str:
    if not text or budget[0] <= 0:
        return ""
    if len(text) > budget[0]:
        text = text[: max(0, budget[0] - 1)] + "…"
    budget[0] -= len(text)
    return text


def build_v2_container_view(state: dict, *, preview: bool = False) -> discord.ui.LayoutView:
    """Construct a pure native Components V2 LayoutView directly from builder state."""
    view = discord.ui.LayoutView(timeout=None)
    accent = state.get("accent")
    spoiler = bool(state.get("spoiler", False))
    sep_mode = state.get("separator", "small")  # "none" | "small" | "large"
    budget = [3800]

    def _add_sep(target):
        if sep_mode == "none":
            return
        target.add_item(_make_separator(visible=True, large=(sep_mode == "large")))

    container_kwargs = {"accent_colour": accent}
    if spoiler and not preview:
        container_kwargs["spoiler"] = True
    try:
        container = discord.ui.Container(**container_kwargs)
    except TypeError:
        container = discord.ui.Container(accent_colour=accent)

    header = (state.get("header") or "").strip()
    body = (state.get("body") or "").strip()
    footer = (state.get("footer") or "").strip()
    thumb = (state.get("thumbnail") or "").strip() or None
    images = list(state.get("images") or [])
    buttons = list(state.get("buttons") or [])
    show_timestamp = bool(state.get("timestamp", False))

    if header:
        hdr_raw = f"**{header}**" if not (header.startswith("**") and header.endswith("**")) else header
        hdr_text = _take_budget(hdr_raw, budget)
        if hdr_text:
            container.add_item(discord.ui.TextDisplay(hdr_text))
            if body or thumb or images or footer or buttons:
                _add_sep(container)

    if body:
        body_text = _take_budget(body[:3500], budget)
        if body_text:
            if thumb:
                container.add_item(
                    discord.ui.Section(
                        discord.ui.TextDisplay(body_text),
                        accessory=discord.ui.Thumbnail(thumb),
                    )
                )
            else:
                container.add_item(discord.ui.TextDisplay(body_text))
    elif thumb:
        container.add_item(
            discord.ui.Section(
                discord.ui.TextDisplay("\u200b"),
                accessory=discord.ui.Thumbnail(thumb),
            )
        )

    if images:
        try:
            gallery = discord.ui.MediaGallery()
            for img_url in images[:MAX_GALLERY_IMAGES]:
                gallery.add_item(media=img_url)
            if body or header or thumb:
                container.add_item(_make_separator(visible=False, large=False))
            container.add_item(gallery)
        except Exception as e:
            print(f"[Container] MediaGallery unavailable: {e!r}")
            fb = _take_budget("\n".join(images[:MAX_GALLERY_IMAGES]), budget)
            if fb:
                container.add_item(discord.ui.TextDisplay(fb))

    footer_line = footer
    if show_timestamp:
        stamp = f"<t:{int(datetime.datetime.now(datetime.timezone.utc).timestamp())}:R>"
        footer_line = f"{footer_line}  •  {stamp}" if footer_line else stamp
    if footer_line:
        f_text = _take_budget(f"-# {footer_line[:500]}", budget)
        if f_text:
            _add_sep(container)
            container.add_item(discord.ui.TextDisplay(f_text))

    if buttons:
        _add_sep(container)
        row = discord.ui.ActionRow()
        for label, url in buttons[:MAX_LINK_BUTTONS]:
            row.add_item(discord.ui.Button(label=label, url=url, style=discord.ButtonStyle.link))
        container.add_item(row)

    if not container.children:
        container.add_item(discord.ui.TextDisplay("*(Empty container — click Edit Content to add text!)*"))

    view.add_item(container)
    return view


class _ContentModal(discord.ui.Modal, title="Edit Container Content"):
    header = discord.ui.TextInput(label="Header (emojis & markdown ok)", required=False, max_length=150, placeholder="📢 Announcement from Mini Luffy")
    body = discord.ui.TextInput(label="Body Markdown", style=discord.TextStyle.paragraph, required=True, max_length=3000, placeholder="Write your message here...\nSupports **bold**, -# subtext, <t:1767000000:R>, emojis!")
    footer = discord.ui.TextInput(label="Footer subtext (optional)", required=False, max_length=200, placeholder="Updated by Staff")

    def __init__(self, builder: "ContainerBuilderView"):
        super().__init__()
        self.builder = builder
        self.header.default = builder.state.get("header") or ""
        self.body.default = builder.state.get("body") or ""
        self.footer.default = builder.state.get("footer") or ""

    async def on_submit(self, interaction: discord.Interaction):
        self.builder.state["header"] = self.header.value.strip()
        self.builder.state["body"] = self.body.value.strip()
        self.builder.state["footer"] = self.footer.value.strip()
        self.builder.rebuild()
        await interaction.response.edit_message(view=self.builder)


class _StyleMediaModal(discord.ui.Modal, title="Style & Media"):
    accent = discord.ui.TextInput(label="Accent (none, preset, or #HEX)", required=False, max_length=20, placeholder="none / violet / green / #FF4D6D")
    separator = discord.ui.TextInput(label="Dividers (none, small, large)", required=False, max_length=10, placeholder="small")
    thumbnail = discord.ui.TextInput(label="Thumbnail URL (Section accessory)", required=False, max_length=500, placeholder="https://example.com/icon.png")
    images = discord.ui.TextInput(label="Gallery Image URLs (1-4, newline or ', ')", style=discord.TextStyle.paragraph, required=False, max_length=1200, placeholder="https://example.com/banner.png")

    def __init__(self, builder: "ContainerBuilderView"):
        super().__init__()
        self.builder = builder
        acc = builder.state.get("accent")
        self.accent.default = f"#{acc.value:06X}" if acc is not None else "none"
        self.separator.default = builder.state.get("separator", "small")
        self.thumbnail.default = builder.state.get("thumbnail") or ""
        self.images.default = "\n".join(builder.state.get("images") or [])

    async def on_submit(self, interaction: discord.Interaction):
        try:
            accent = _parse_accent(self.accent.value)
            sep = (self.separator.value or "small").strip().lower()
            if sep not in ("none", "small", "large"):
                raise ValueError("Divider must be `none`, `small`, or `large`.")
            thumb_list = _parse_urls(self.thumbnail.value, limit=1)
            images = _parse_urls(self.images.value, limit=MAX_GALLERY_IMAGES)
        except ValueError as e:
            await interaction.response.send_message(f"{EMOJI['cross']} {e}", ephemeral=True)
            return
        self.builder.state["accent"] = accent
        self.builder.state["separator"] = sep
        self.builder.state["thumbnail"] = thumb_list[0] if thumb_list else ""
        self.builder.state["images"] = images
        self.builder.rebuild()
        await interaction.response.edit_message(view=self.builder)


class _ButtonsModal(discord.ui.Modal, title="Link Buttons (up to 5)"):
    buttons = discord.ui.TextInput(
        label="One per line: Label | https://url",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1000,
        placeholder="Website | https://example.com\nSupport | https://discord.gg/example",
    )

    def __init__(self, builder: "ContainerBuilderView"):
        super().__init__()
        self.builder = builder
        self.buttons.default = "\n".join(f"{lbl} | {url}" for lbl, url in (builder.state.get("buttons") or []))

    async def on_submit(self, interaction: discord.Interaction):
        try:
            parsed = _parse_link_buttons(self.buttons.value)
        except ValueError as e:
            await interaction.response.send_message(f"{EMOJI['cross']} {e}", ephemeral=True)
            return
        self.builder.state["buttons"] = parsed
        self.builder.rebuild()
        await interaction.response.edit_message(view=self.builder)


class ContainerBuilderView(discord.ui.LayoutView):
    """Live interactive preview + control bar for crafting a native Components V2 Container."""

    def __init__(self, author_id: int, target_channel: discord.abc.Messageable, initial_state: dict | None = None):
        super().__init__(timeout=600)
        self.author_id = author_id
        self.target_channel = target_channel
        self.message = None
        self._sending = False
        self.state = initial_state or {
            "header": f"{EMOJI['sparkles']} Announcement",
            "body": "Use **Edit Content**, **Style & Media**, and **Link Buttons** below to customize every Components V2 feature.\n\nPress **Send** when it looks right!",
            "footer": "",
            "accent": None,
            "separator": "small",
            "thumbnail": "",
            "images": [],
            "buttons": [],
            "spoiler": False,
            "timestamp": False,
        }
        self.rebuild()

    async def on_timeout(self):
        for child in self.walk_children():
            if hasattr(child, "disabled"):
                child.disabled = True
        if getattr(self, "message", None):
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(f"{EMOJI['cross']} Only the person who opened this builder can edit it.", ephemeral=True)
            return False
        return True

    def rebuild(self):
        self.clear_items()
        if hasattr(self, "_total_children"):
            self._total_children = 0

        # Container 1: live preview of the real V2 card
        preview_view = build_v2_container_view(self.state, preview=True)
        for item in list(preview_view.children):
            self.add_item(item)

        # Container 2: builder toolbar (kept separate so preview matches final output 1:1)
        ch_mention = getattr(self.target_channel, "mention", "this channel")
        acc_label = f"#{self.state['accent'].value:06X}" if self.state.get("accent") is not None else "None"
        spoiler_label = "On" if self.state.get("spoiler") else "Off"
        ts_label = "On" if self.state.get("timestamp") else "Off"
        bar = discord.ui.Container(accent_colour=None)
        bar.add_item(
            discord.ui.TextDisplay(
                f"**{EMOJI['settings']} Container Builder**\n"
                f"-# Target: {ch_mention}  •  Accent: `{acc_label}`  •  Divider: `{self.state.get('separator', 'small')}`  •  Spoiler: `{spoiler_label}`  •  Time: `{ts_label}`"
            )
        )
        bar.add_item(_make_separator(visible=True, large=False))

        r1 = discord.ui.ActionRow()
        edit_btn = discord.ui.Button(label="Edit Content", emoji=EMOJI["note"], style=discord.ButtonStyle.primary)
        style_btn = discord.ui.Button(label="Style & Media", emoji=EMOJI["settings"], style=discord.ButtonStyle.secondary)
        links_btn = discord.ui.Button(label="Link Buttons", emoji=EMOJI["arrow_right"], style=discord.ButtonStyle.secondary)

        async def _edit(inter): await inter.response.send_modal(_ContentModal(self))
        async def _style(inter): await inter.response.send_modal(_StyleMediaModal(self))
        async def _links(inter): await inter.response.send_modal(_ButtonsModal(self))
        edit_btn.callback, style_btn.callback, links_btn.callback = _edit, _style, _links
        r1.add_item(edit_btn); r1.add_item(style_btn); r1.add_item(links_btn)

        r2 = discord.ui.ActionRow()
        sp_btn = discord.ui.Button(label=f"Spoiler: {spoiler_label}", style=discord.ButtonStyle.secondary)
        ts_btn = discord.ui.Button(label=f"Timestamp: {ts_label}", style=discord.ButtonStyle.secondary)
        send_btn = discord.ui.Button(label="Send", emoji=EMOJI["check"], style=discord.ButtonStyle.success)
        cancel_btn = discord.ui.Button(label="Cancel", emoji=EMOJI["cross"], style=discord.ButtonStyle.danger)

        async def _toggle_spoiler(inter):
            self.state["spoiler"] = not self.state.get("spoiler", False)
            self.rebuild()
            await inter.response.edit_message(view=self)

        async def _toggle_ts(inter):
            self.state["timestamp"] = not self.state.get("timestamp", False)
            self.rebuild()
            await inter.response.edit_message(view=self)

        async def _send(inter):
            if self._sending:
                await inter.response.send_message(f"{EMOJI['clock']} Already sending…", ephemeral=True)
                return
            self._sending = True
            try:
                await inter.response.defer()
                final_view = build_v2_container_view(self.state, preview=False)
                try:
                    sent = await self.target_channel.send(view=final_view, allowed_mentions=discord.AllowedMentions.none())
                except Exception as e:
                    await inter.followup.send(f"{EMOJI['cross']} Couldn't send container: {e}", ephemeral=True)
                    return
                jump = getattr(sent, "jump_url", None)
                done = discord.ui.LayoutView(timeout=None)
                dc = discord.ui.Container(accent_colour=None)
                dc.add_item(discord.ui.TextDisplay(f"{EMOJI['check']} Sent container to {ch_mention}!" + (f" [Jump to message]({jump})" if jump else "")))
                done.add_item(dc)
                await inter.edit_original_response(view=done)
                self.stop()
            finally:
                self._sending = False

        async def _cancel(inter):
            done = discord.ui.LayoutView(timeout=None)
            dc = discord.ui.Container(accent_colour=None)
            dc.add_item(discord.ui.TextDisplay(f"{EMOJI['cross']} Container builder closed."))
            done.add_item(dc)
            await inter.response.edit_message(view=done)
            self.stop()

        sp_btn.callback, ts_btn.callback = _toggle_spoiler, _toggle_ts
        send_btn.callback, cancel_btn.callback = _send, _cancel
        r2.add_item(sp_btn); r2.add_item(ts_btn); r2.add_item(send_btn); r2.add_item(cancel_btn)

        bar.add_item(r1)
        bar.add_item(r2)
        self.add_item(bar)


@bot.command(name="container", aliases=["card", "v2embed"])
@commands.guild_only()
async def container_cmd(ctx, channel: discord.TextChannel = None, *, quick: str = None):
    """Open an interactive Components V2 Container Builder, or quick-send with `Header | Body`."""
    target = channel or ctx.channel
    if not _can_send_container(ctx.author, target):
        await ctx.send(f"{EMOJI['cross']} You need **Manage Messages** or **Manage Server** in {target.mention} to send containers.")
        return

    # Quick one-liner send mode: ,container [#channel] Header | Body text
    if quick and quick.strip():
        if "|" in quick:
            hdr, bdy = quick.split("|", 1)
            state = {"header": hdr.strip(), "body": bdy.strip(), "separator": "small", "accent": None}
        else:
            state = {"header": "", "body": quick.strip(), "separator": "none", "accent": None}
        final_view = build_v2_container_view(state, preview=False)
        try:
            sent = await target.send(view=final_view, allowed_mentions=discord.AllowedMentions.none())
        except Exception as e:
            await ctx.send(f"{EMOJI['cross']} Couldn't send container: {e}")
            return
        if target.id != ctx.channel.id:
            await ctx.send(f"{EMOJI['check']} Sent container to {target.mention}! [Jump]({sent.jump_url})")
        return

    builder = ContainerBuilderView(ctx.author.id, target)
    builder.message = await ctx.send(view=builder)
