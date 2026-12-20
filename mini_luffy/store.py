"""Tiny JSON persistence helpers shared by every feature module."""

import json
import os
import tempfile
import threading


# All saves in this process go through one lock.  Besides preventing two
# threads from using the same temporary filename, this also means a reader can
# never observe a half-written file (writes are followed by os.replace()).
_save_lock = threading.RLock()


def load_json(path, default=None):
    """Read JSON from ``path``; return ``default`` (or ``{}``) if missing/corrupt."""
    fallback = {} if default is None else default
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError,
            UnicodeError, json.JSONDecodeError):
        return fallback
    return data


def load_int_keys(path):
    """Load a ``{guild_id: value}`` JSON file whose keys were stringified by JSON."""
    data = load_json(path)
    if not isinstance(data, dict):
        return {}
    result = {}
    for key, value in data.items():
        try:
            result[int(key)] = value
        except (TypeError, ValueError):
            continue
    return result


def save_json(path, data):
    """Write JSON atomically so a crash mid-write cannot corrupt the file.

    The temporary file is created in the destination directory with a unique
    name, flushed, and then atomically replaced.  A shared lock makes this safe
    when commands save from different threads (e.g. ``asyncio.to_thread``).
    """
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    tmp_name = None
    try:
        with _save_lock:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=directory,
                prefix=f".{os.path.basename(path)}.",
                suffix=".tmp",
                delete=False,
            ) as f:
                tmp_name = f.name
                json.dump(data, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, path)
            tmp_name = None
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
