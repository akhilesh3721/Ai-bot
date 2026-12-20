import discord

from .embeds import DEFAULT_EMBED_COLOR, EMBED_BRAND, EMBED_FOOTER, style_embed, text_embed


# --- COMPONENTS V2 LAYER ---
# Every card the bot sends is a Components V2 Container (requires discord.py 2.6+).
# Command code can keep building a discord.Embed as a description object and passing
# it to ctx.send / interaction.response.send_message / message.edit / etc. - the
# patches further down convert it into a LayoutView + Container before it is sent.
# Interactive cards use LuffyPanel (a LayoutView) with the buttons/selects placed
# inside the same Container.

if not hasattr(discord.ui, "LayoutView") or not hasattr(discord.ui, "Container"):
    raise RuntimeError(
        "Components V2 needs discord.py 2.6 or newer. Run: pip install -U \"discord.py>=2.6\""
    )

MISSING = discord.utils.MISSING
NO_MENTIONS = discord.AllowedMentions.none()
V2_TEXT_BUDGET = 3800  # Discord caps the combined text of one V2 message at 4000 characters


def _present(value):
    return value is not None and value is not MISSING


def _trim(text, limit):
    text = str(text)
    if limit <= 0:
        return ""
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def embed_to_components(embed):
    """Convert a discord.Embed description into a list of Container children."""
    style_embed(embed)
    items = []
    state = {"left": V2_TEXT_BUDGET}

    def text(value):
        value = _trim(value, state["left"])
        state["left"] -= len(value)
        return value

    head = []
    if embed.author.name and embed.author.name != EMBED_BRAND:
        head.append(f"-# {embed.author.name}")
    if embed.title:
        title = f"[{embed.title}]({embed.url})" if embed.url else embed.title
        head.append(f"## {title}")
    if embed.description:
        head.append(str(embed.description))
    main = text("\n".join(head))

    thumb = embed.thumbnail.url if embed.thumbnail else None
    if main:
        if thumb:
            items.append(
                discord.ui.Section(discord.ui.TextDisplay(main), accessory=discord.ui.Thumbnail(thumb))
            )
        else:
            items.append(discord.ui.TextDisplay(main))

    if embed.fields:
        blocks = []
        previous_inline = False
        for field in embed.fields:
            if field.inline:
                block = f"**{field.name}:** {field.value}"
            else:
                block = f"**{field.name}**\n{field.value}"
            if blocks:
                blocks.append("\n" if (field.inline and previous_inline) else "\n\n")
            blocks.append(block)
            previous_inline = field.inline
        body = text("".join(blocks))
        if body:
            if items:
                items.append(discord.ui.Separator(visible=True))
            items.append(discord.ui.TextDisplay(body))

    image_url = embed.image.url if embed.image else None
    if image_url:
        try:
            gallery = discord.ui.MediaGallery()
            gallery.add_item(media=image_url)
            items.append(gallery)
        except Exception as exc:  # pragma: no cover - depends on discord.py version
            print(f"MediaGallery unavailable, falling back to a link: {exc}")
            items.append(discord.ui.TextDisplay(text(image_url) or "image"))

    footer = embed.footer.text if embed.footer else None
    if footer == EMBED_FOOTER:
        footer = None
    elif footer and footer.endswith(f" • {EMBED_BRAND}"):
        footer = footer[: -len(f" • {EMBED_BRAND}")]
    if embed.timestamp:
        stamp = f"<t:{int(embed.timestamp.timestamp())}:f>"
        footer = f"{footer} • {stamp}" if footer else stamp
    if footer:
        footer = text(f"-# {footer}")
        if footer:
            items.append(discord.ui.TextDisplay(footer))

    if not items:
        items.append(discord.ui.TextDisplay("\u200b" if state["left"] <= 0 else "*(empty)*"))
    return items


def _accent_for(embeds):
    for embed in embeds:
        if embed.color is not None and embed.color.value != 0:
            return embed.color
    return DEFAULT_EMBED_COLOR


def panel_button(*, label=None, emoji=None, style=discord.ButtonStyle.secondary, row=None,
                 disabled=False, custom_id=None):
    """Drop-in for @discord.ui.button inside a LuffyPanel (buttons live inside the Container)."""
    def decorator(func):
        func.__panel_button__ = {
            "label": label, "emoji": emoji, "style": style, "row": row,
            "disabled": disabled, "custom_id": custom_id,
        }
        return func
    return decorator


class LuffyPanel(discord.ui.LayoutView):
    """A Components V2 card: one Container holding the embed-style text plus the controls.

    - Subclass it and use @panel_button(...) exactly like @discord.ui.button.
    - Use self.add_item(Button/Select) for dynamically-created controls.
    - Use self.controls (instead of the old View.children) to loop over buttons/selects.
    - Pass embed=... to the constructor, or just send/edit with embed=...; the send/edit
      patches call set_embeds() for you.
    """

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        cls.__panel_buttons__ = [
            (name, member.__panel_button__)
            for name, member in cls.__dict__.items()
            if callable(member) and hasattr(member, "__panel_button__")
        ]

    def __init__(self, *, timeout=180.0, embed=None, embeds=None):
        self.controls = []  # set before the base __init__ so add_item() is safe during setup
        super().__init__(timeout=timeout)
        self._panel_embeds = list(embeds or ([embed] if embed is not None else []))
        self.message = None
        for name, spec in getattr(type(self), "__panel_buttons__", []):
            func = getattr(type(self), name)
            kwargs = {
                "label": spec["label"], "emoji": spec["emoji"], "style": spec["style"],
                "row": spec["row"], "disabled": spec["disabled"],
            }
            if spec["custom_id"]:
                kwargs["custom_id"] = spec["custom_id"]
            button = discord.ui.Button(**kwargs)
            button.callback = self._bind_callback(func, button)
            self.controls.append(button)

    def _bind_callback(self, func, button):
        async def _callback(interaction):
            await func(self, interaction, button)
        return _callback

    def add_item(self, item):
        if isinstance(item, (discord.ui.Button, discord.ui.Select)):
            self.controls.append(item)
            return self
        return super().add_item(item)

    def set_embeds(self, embeds):
        self._panel_embeds = list(embeds)

    def set_embed(self, embed):
        self._panel_embeds = [embed] if embed is not None else []

    def _control_rows(self):
        buckets, loose = {}, []
        for item in self.controls:
            row = getattr(item, "row", None)
            if row is None:
                loose.append(item)
            else:
                buckets.setdefault(row, []).append(item)

        def pack(group, rows):
            current, weight = [], 0
            for item in group:
                width = 5 if isinstance(item, discord.ui.Select) else 1
                if current and weight + width > 5:
                    rows.append(current)
                    current, weight = [], 0
                current.append(item)
                weight += width
            if current:
                rows.append(current)

        rows = []
        for key in sorted(buckets):
            pack(buckets[key], rows)
        pack(loose, rows)
        return rows

    def _embed_parts(self, embed):
        return embed_to_components(embed)

    def render(self):
        """Rebuild the Container(s) from the current embed(s) and control states."""
        self.clear_items()
        if hasattr(self, "_total_children"):
            self._total_children = 0  # keep discord.py's component counter honest across re-renders
        embeds = self._panel_embeds or [discord.Embed(description="\u200b")]
        rows = self._control_rows()
        split = bool(getattr(self, "split_containers", False)) and len(embeds) > 1

        if not split:
            container = discord.ui.Container(accent_colour=_accent_for(embeds))
            for index, embed in enumerate(embeds):
                if index:
                    container.add_item(discord.ui.Separator(visible=True))
                for part in self._embed_parts(embed):
                    container.add_item(part)
            if rows:
                container.add_item(discord.ui.Separator(visible=False))
                self._add_control_rows(container, rows)
            super().add_item(container)
        else:
            for embed in embeds:
                container = discord.ui.Container(accent_colour=_accent_for([embed]))
                for part in self._embed_parts(embed):
                    container.add_item(part)
                super().add_item(container)
            if rows:
                # Controls stay attached to the final (Controls) card.
                target = container
                target.add_item(discord.ui.Separator(visible=False))
                self._add_control_rows(target, rows)
        return self

    @staticmethod
    def _add_control_rows(container, rows):
        for row_items in rows:
            action_row = discord.ui.ActionRow()
            for item in row_items:
                action_row.add_item(item)
            container.add_item(action_row)


def _collect_embeds(embed, embeds):
    found = []
    if _present(embed):
        found.append(embed)
    if _present(embeds):
        found.extend(embeds)
    return found


def _message_is_v2(message):
    try:
        return bool(message.flags.components_v2)
    except Exception:
        return False


def _v2_view_for(content, embed, embeds, view, *, v2_target):
    """Return the LayoutView to send instead of content/embeds, or None to leave the call alone."""
    if isinstance(view, discord.ui.View):  # old-style view: cannot be mixed into V2, leave untouched
        return None
    embed_list = _collect_embeds(embed, embeds)
    has_text = isinstance(content, str) and content != ""
    if not embed_list and not (v2_target and has_text):
        if isinstance(view, LuffyPanel):
            view.render()  # e.g. edit(view=self) after disabling buttons
        return None
    if has_text:
        embed_list = [text_embed(content)] + embed_list
    if isinstance(view, LuffyPanel):
        view.set_embeds(embed_list)
        return view.render()
    return LuffyPanel(timeout=None, embeds=embed_list).render()


def _apply_v2(kwargs, content, *, v2_target):
    """Shared helper: returns (content, kwargs) with embeds moved into a V2 view when needed."""
    view = _v2_view_for(content, kwargs.get("embed"), kwargs.get("embeds"), kwargs.get("view"), v2_target=v2_target)
    if view is None:
        return content, kwargs, False
    kwargs.pop("embed", None)
    kwargs.pop("embeds", None)
    kwargs["view"] = view
    return None, kwargs, True


def _default_no_mentions(kwargs):
    # Embeds never pinged anyone; Container text does. Keep the old behaviour by default.
    if kwargs.get("allowed_mentions") is None or kwargs.get("allowed_mentions") is MISSING:
        kwargs["allowed_mentions"] = NO_MENTIONS
