"""Context manager for sending literal plain-text Discord messages.

The UI patch normally turns every plain ``content`` send into a Components V2
card so commands keep the bot's styled look. AI chat replies should stay normal
chat messages, so wrap those sends in ``plain_messages()`` to bypass the
content-to-embed conversion for the current async task.
"""

import contextlib
import contextvars

_plain_mode = contextvars.ContextVar("luffy_plain_mode", default=False)


def is_plain_mode():
    """True while sending inside a ``plain_messages()`` block."""
    return _plain_mode.get()


@contextlib.contextmanager
def plain_messages():
    """Bypass embed/Components V2 conversion for sends in this context."""
    token = _plain_mode.set(True)
    try:
        yield
    finally:
        _plain_mode.reset(token)
