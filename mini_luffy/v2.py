import discord

from .embeds import DEFAULT_EMBED_COLOR, EMBED_BRAND, EMBED_FOOTER, safe_md_link, style_embed, text_embed


# --- COMPONENTS V2 LAYER ---
# Every card the bot sends is a Components V2 Container (requires discord.py 2.6+).
# Command code can keep building a discord.Embed as a description object and passing
# it to ctx.send / interaction.response.send_message / message.edit / etc. - the
# patches in ui_patch.py convert it into a LayoutView + Container before it is sent.
# Interactive cards use LuffyPanel (a LayoutView) with the buttons/selects placed
# inside the same Container.

if not hasattr(discord.ui, "LayoutView") or not hasattr(discord.ui, "Container"):
    raise RuntimeError(
        "Components V2 needs discord.py 2.6 or newer. Run: pip install -U \"discord.py>=2.6\""
    )

MISSING = discord.utils.MISSING
NO_MENTIONS = discord.AllowedMentions.none()
V2_TEXT_BUDGET = 3800  # Discord caps the combined text of one V2 message at 4000 characters
V2_MAX_COMPONENTS = 40
V2_MAX_TOP_LEVEL = 10
MAX_INLINE_PER_LINE = 3
# Neutral obsidian glass card look (no loud colored left accent bar) matching modern Discord V2 cards.
CONTAINER_USE_ACCENT = False


def _present(value):
    return value is not None and value is not MISSING


def _trim(text, limit):
    text = str(text)
    if limit <= 0:
        return ""
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def _escape_link_label(label):
    return str(label or "").replace("[", "(").replace("]", ")")


def _make_separator(*, visible=True, large=False):
    """Build a native Components V2 Separator with Discord's SeparatorSpacing when supported."""
    spacing_enum = getattr(discord, "SeparatorSpacing", None)
    if spacing_enum is not None:
        spacing = spacing_enum.large if large else spacing_enum.small
        try:
            return discord.ui.Separator(visible=visible, spacing=spacing)
        except TypeError:
            pass
    return discord.ui.Separator(visible=visible)


def _clean_header_text(raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    # Strip trailing/leading markdown heading hashes so the top bar stays sleek like a native V2 header.
    if text.startswith(("# ", "## ", "### ")):
        text = text.lstrip("#").strip()
    if text.startswith("**") and text.endswith("**") and len(text) > 4:
        return text
    return f"**{text}**"


def _format_fields_block(fields):
    """Render embed fields with clean breathing room matching modern Discord V2 cards."""
    blocks = []
    inline_run = []

    def flush_inline():
        if not inline_run:
            return
        for i in range(0, len(inline_run), MAX_INLINE_PER_LINE):
            chunk = inline_run[i : i + MAX_INLINE_PER_LINE]
            blocks.append("   •   ".join(f"**{name}:** {value}" for name, value in chunk))
        inline_run.clear()

    for field in fields:
        name = str(field.name or "").strip() or "\u200b"
        value = str(field.value or "").strip() or "\u200b"
        if field.inline:
            inline_run.append((name, value))
        else:
            flush_inline()
            blocks.append(f"**{name}**\n\n{value}" if "\n\n" in value else f"**{name}**\n{value}")
    flush_inline()
    return "\n\n".join(blocks)


def embed_to_components(embed, _state=None):
    """Convert a discord.Embed description into modern, neutral obsidian Components V2 children:
    - Sleek single-line header bar (**emoji Label**) + hairline Separator (when a header exists)
    - Generous spacing for body text & fields
    - Section + Thumbnail accessory for side-by-side avatars/artwork
    - MediaGallery for full-width rounded images
    - Quiet subtext footer + native Discord timestamps

    `_state` carries the shared remaining character budget across multi-container
    messages so Discord's 4000-char V2 limit is never exceeded."""
    style_embed(embed)
    items = []
    state = _state if _state is not None else {"left": V2_TEXT_BUDGET}

    def text(value):
        value = str(value or "")
        if not value.strip():
            return ""
        value = _trim(value, state["left"])
        if not value.strip():
            return ""
        state["left"] -= len(value)
        return value

    author_name = (embed.author.name or "").strip() if embed.author else ""
    has_custom_author = bool(author_name) and author_name != EMBED_BRAND
    title_str = str(embed.title).strip() if embed.title else ""
    desc_str = str(embed.description).strip() if embed.description and str(embed.description).strip() else ""

    if title_str:
        rendered_title = safe_md_link(title_str, embed.url, limit=None) if embed.url else title_str
    else:
        rendered_title = ""

    # Determine the clean top header bar + hairline divider (matching Vynox-style V2 cards).
    header_line = ""
    body_parts = []
    if has_custom_author and (rendered_title or desc_str or embed.fields):
        header_line = _clean_header_text(author_name)
        if rendered_title:
            if rendered_title.lstrip().startswith(("# ", "## ", "### ")):
                body_parts.append(rendered_title)
            else:
                body_parts.append(f"**{rendered_title}**")
        if desc_str:
            body_parts.append(desc_str)
    elif rendered_title and (desc_str or embed.fields):
        header_line = _clean_header_text(rendered_title)
        if desc_str:
            body_parts.append(desc_str)
    else:
        # Compact single-message card (e.g. short status replies): no unnecessary divider.
        if has_custom_author:
            body_parts.append(_clean_header_text(author_name))
        if rendered_title:
            body_parts.append(_clean_header_text(rendered_title))
        if desc_str:
            body_parts.append(desc_str)

    if header_line:
        hdr = text(header_line)
        if hdr:
            items.append(discord.ui.TextDisplay(hdr))
            if (body_parts or embed.fields) and state["left"] > 0:
                items.append(_make_separator(visible=True, large=False))

    main = text("\n\n".join(body_parts)) if body_parts else ""
    thumb = embed.thumbnail.url if embed.thumbnail else None
    thumb_used = False
    if main:
        if thumb:
            items.append(
                discord.ui.Section(discord.ui.TextDisplay(main), accessory=discord.ui.Thumbnail(thumb))
            )
            thumb_used = True
        else:
            items.append(discord.ui.TextDisplay(main))

    if embed.fields:
        body = text(_format_fields_block(embed.fields))
        if body:
            if main:
                items.append(_make_separator(visible=True, large=False))
            if thumb and not thumb_used:
                items.append(
                    discord.ui.Section(discord.ui.TextDisplay(body), accessory=discord.ui.Thumbnail(thumb))
                )
                thumb_used = True
            else:
                items.append(discord.ui.TextDisplay(body))

    image_url = embed.image.url if embed.image else None
    if image_url:
        try:
            gallery = discord.ui.MediaGallery()
            gallery.add_item(media=image_url)
            items.append(gallery)
        except Exception as exc:  # pragma: no cover - depends on discord.py version
            print(f"MediaGallery unavailable, falling back to a link: {exc}")
            fallback = text(image_url)
            if fallback:
                items.append(discord.ui.TextDisplay(fallback))

    footer = embed.footer.text if embed.footer else None
    if footer:
        footer = footer.strip()
    if footer == EMBED_FOOTER or not footer:
        footer = None
    elif footer.endswith(f" • {EMBED_BRAND}"):
        footer = footer[: -len(f" • {EMBED_BRAND}")].strip() or None
    if embed.timestamp:
        stamp = f"<t:{int(embed.timestamp.timestamp())}:R>"
        footer = f"{footer}  •  {stamp}" if footer else stamp
    if footer:
        footer_line = text(f"-# {footer}")
        if footer_line:
            items.append(_make_separator(visible=True, large=False))
            items.append(discord.ui.TextDisplay(footer_line))

    if not items:
        items.append(discord.ui.TextDisplay("\u200b" if state["left"] <= 0 else "*(empty)*"))
    return items


def _accent_for(embeds, *, keep_accent=False):
    if not (CONTAINER_USE_ACCENT or keep_accent):
        return None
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


def _count_component_cost(item) -> int:
    if isinstance(item, discord.ui.Section):
        return 1 + len(getattr(item, "children", ()) or ()) + (1 if getattr(item, "accessory", None) is not None else 0)
    if isinstance(item, discord.ui.ActionRow):
        return 1 + len(getattr(item, "children", ()) or ())
    if isinstance(item, discord.ui.Container):
        return 1 + sum(_count_component_cost(c) for c in (getattr(item, "children", ()) or ()))
    return 1


class LuffyPanel(discord.ui.LayoutView):
    """A Components V2 card: one Container holding the embed-style text plus the controls.

    - Subclass it and use @panel_button(...) exactly like @discord.ui.button.
    - Use self.add_item(Button/Select) for dynamically-created controls.
    - Use self.controls (instead of the old View.children) to loop over buttons/selects.
    - Use self.control_by_name(name) to access a @panel_button by method name safely.
    - Pass embed=... to the constructor, or just send/edit with embed=...; the send/edit
      patches call set_embeds() for you.
    """

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        collected = {}
        for base in reversed(cls.__mro__):
            for name, member in base.__dict__.items():
                if callable(member) and hasattr(member, "__panel_button__"):
                    collected[name] = member.__panel_button__
        cls.__panel_buttons__ = list(collected.items())

    def __init__(self, *, timeout=180.0, embed=None, embeds=None):
        self.controls = []  # set before the base __init__ so add_item() is safe during setup
        self._controls_by_name = {}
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
            self._controls_by_name[name] = button

    def control_by_name(self, name):
        """Safely retrieve a @panel_button control by its handler method name."""
        return self._controls_by_name.get(name)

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

    def _embed_parts(self, embed, _state=None):
        return embed_to_components(embed, _state=_state)

    def render(self):
        """Rebuild the Container(s) from the current embed(s) and control states within Discord V2 limits."""
        self.clear_items()
        if hasattr(self, "_total_children"):
            self._total_children = 0  # keep discord.py's component counter honest across re-renders
        embeds = self._panel_embeds or [discord.Embed(description="\u200b")]
        rows = self._control_rows()
        split = bool(getattr(self, "split_containers", False)) and len(embeds) > 1
        keep_accent = bool(getattr(self, "keep_accent", False))
        shared_state = {"left": V2_TEXT_BUDGET}
        control_cost = (1 + sum(1 + len(r) for r in rows)) if rows else 0
        budget = {"comp_left": max(0, V2_MAX_COMPONENTS - control_cost)}

        def _try_add(container, part):
            cost = _count_component_cost(part)
            if budget["comp_left"] - cost < 0:
                return False
            container.add_item(part)
            budget["comp_left"] -= cost
            return True

        if not split:
            budget["comp_left"] = max(0, budget["comp_left"] - 1)
            container = discord.ui.Container(accent_colour=_accent_for(embeds, keep_accent=keep_accent))
            for index, embed in enumerate(embeds):
                if index:
                    _try_add(container, _make_separator(visible=True, large=False))
                for part in self._embed_parts(embed, _state=shared_state):
                    if not _try_add(container, part):
                        break
            if rows:
                container.add_item(_make_separator(visible=True, large=False))
                self._add_control_rows(container, rows)
            super().add_item(container)
        else:
            last_container = None
            for embed in embeds[:V2_MAX_TOP_LEVEL]:
                if budget["comp_left"] < 1:
                    break
                budget["comp_left"] -= 1
                container = discord.ui.Container(accent_colour=_accent_for([embed], keep_accent=keep_accent))
                for part in self._embed_parts(embed, _state=shared_state):
                    if not _try_add(container, part):
                        break
                super().add_item(container)
                last_container = container
            if rows and last_container is not None:
                # Controls stay attached to the final (Controls) card.
                last_container.add_item(_make_separator(visible=True, large=False))
                self._add_control_rows(last_container, rows)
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
    if isinstance(view, discord.ui.LayoutView) and not isinstance(view, LuffyPanel):
        return None  # custom LayoutView (e.g. SessionView / ContainerBuilderView): leave untouched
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
