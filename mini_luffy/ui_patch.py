"""Monkey-patches discord.py send/edit calls so embeds become Components V2 cards."""

import discord

from .embeds import text_embed
from .plain import is_plain_mode
from .v2 import MISSING, _apply_v2, _default_no_mentions, _message_is_v2, _present


# ---- send / edit patches: embeds and plain command text become Components V2 ----

def _is_raw_view(view):
    return isinstance(view, (discord.ui.View, discord.ui.LayoutView))


if not getattr(discord, "_luffy_v2_patched", False):
    discord._luffy_v2_patched = True

    _messageable_send = discord.abc.Messageable.send

    async def _v2_messageable_send(self, content=None, **kwargs):
        if is_plain_mode():
            return await _messageable_send(self, content, **kwargs)
        view = kwargs.get("view")
        if content and not _present(kwargs.get("embed")) and not _present(kwargs.get("embeds")) \
                and not _is_raw_view(view):
            kwargs["embed"] = text_embed(content)
            content = None
        content, kwargs, converted = _apply_v2(kwargs, content, v2_target=False)
        if converted or isinstance(kwargs.get("view"), discord.ui.LayoutView):
            _default_no_mentions(kwargs)
        return await _messageable_send(self, content, **kwargs)

    discord.abc.Messageable.send = _v2_messageable_send

    _interaction_send_message = discord.InteractionResponse.send_message

    async def _v2_interaction_send_message(self, content=None, **kwargs):
        if is_plain_mode():
            return await _interaction_send_message(self, content, **kwargs)
        view = kwargs.get("view")
        if content and not _present(kwargs.get("embed")) and not _present(kwargs.get("embeds")) \
                and not _is_raw_view(view):
            kwargs["embed"] = text_embed(content)
            content = None
        content, kwargs, converted = _apply_v2(kwargs, content, v2_target=False)
        if converted or isinstance(kwargs.get("view"), discord.ui.LayoutView):
            _default_no_mentions(kwargs)
        return await _interaction_send_message(self, content, **kwargs)

    discord.InteractionResponse.send_message = _v2_interaction_send_message

    _interaction_edit_message = discord.InteractionResponse.edit_message

    async def _v2_interaction_edit_message(self, *, content=MISSING, **kwargs):
        if is_plain_mode():
            return await _interaction_edit_message(self, content=content, **kwargs)
        target = _message_is_v2(getattr(self._parent, "message", None))
        text = content if isinstance(content, str) else None
        new_content, kwargs, converted = _apply_v2(kwargs, text, v2_target=target)
        if converted:
            content = MISSING if target else None
            _default_no_mentions(kwargs)
        elif isinstance(kwargs.get("view"), discord.ui.LayoutView):
            _default_no_mentions(kwargs)
        return await _interaction_edit_message(self, content=content, **kwargs)

    discord.InteractionResponse.edit_message = _v2_interaction_edit_message

    _interaction_edit_original_response = discord.Interaction.edit_original_response

    async def _v2_interaction_edit_original_response(self, *, content=MISSING, **kwargs):
        if is_plain_mode():
            return await _interaction_edit_original_response(self, content=content, **kwargs)
        msg = getattr(self, "message", None)
        target = _message_is_v2(msg) if msg is not None else True
        text = content if isinstance(content, str) else None
        view = kwargs.get("view")
        if text and not _present(kwargs.get("embed")) and not _present(kwargs.get("embeds")) \
                and not _is_raw_view(view):
            kwargs["embed"] = text_embed(text)
            text = None
        new_content, kwargs, converted = _apply_v2(kwargs, text, v2_target=target)
        if converted:
            content = MISSING if target else None
            _default_no_mentions(kwargs)
        elif isinstance(kwargs.get("view"), discord.ui.LayoutView):
            _default_no_mentions(kwargs)
        return await _interaction_edit_original_response(self, content=content, **kwargs)

    discord.Interaction.edit_original_response = _v2_interaction_edit_original_response

    _webhook_send = discord.Webhook.send

    async def _v2_webhook_send(self, content=MISSING, **kwargs):
        if is_plain_mode():
            return await _webhook_send(self, content, **kwargs)
        text = content if isinstance(content, str) else None
        view = kwargs.get("view")
        if text and not _present(kwargs.get("embed")) and not _present(kwargs.get("embeds")) \
                and not _is_raw_view(view):
            kwargs["embed"] = text_embed(text)
            text = None
        new_content, kwargs, converted = _apply_v2(kwargs, text, v2_target=False)
        if converted:
            content = MISSING
            _default_no_mentions(kwargs)
        elif isinstance(kwargs.get("view"), discord.ui.LayoutView):
            _default_no_mentions(kwargs)
        return await _webhook_send(self, content, **kwargs)

    discord.Webhook.send = _v2_webhook_send

    def _wrap_edit(original):
        async def _v2_edit(self, *, content=MISSING, **kwargs):
            if is_plain_mode():
                return await original(self, content=content, **kwargs)
            target = _message_is_v2(self)
            text = content if isinstance(content, str) else None
            new_content, kwargs, converted = _apply_v2(kwargs, text, v2_target=target)
            if converted:
                content = MISSING if target else None
                _default_no_mentions(kwargs)
            elif isinstance(kwargs.get("view"), discord.ui.LayoutView):
                _default_no_mentions(kwargs)
            return await original(self, content=content, **kwargs)
        return _v2_edit

    discord.Message.edit = _wrap_edit(discord.Message.edit)
    discord.WebhookMessage.edit = _wrap_edit(discord.WebhookMessage.edit)
    discord.InteractionMessage.edit = _wrap_edit(discord.InteractionMessage.edit)

