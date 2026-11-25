"""
store.py — Gmail tokens on disk, encrypted (Fernet, GMAIL_TOKEN_KEY), one file per Accutax AI user.

A file holds the refresh token, the current access token and when it expires, the mailbox address and when it was
connected. Nothing else about the mailbox is stored here. Files are written atomically and readable by the
service's user only.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from gemini_brain.config.settings import settings

_lock = threading.Lock()


def _fernet():
    from cryptography.fernet import Fernet
    key = (settings.gmail_token_key or "").strip()
    if not key:
        raise RuntimeError("GMAIL_TOKEN_KEY is not set")
    return Fernet(key.encode())


def encrypt(data: Dict[str, Any]) -> str:
    return _fernet().encrypt(json.dumps(data).encode()).decode()


def decrypt(token: str, ttl: Optional[int] = None) -> Dict[str, Any]:
    """Raises cryptography.fernet.InvalidToken when the text was not made with this key, or is older than ttl."""
    return json.loads(_fernet().decrypt(token.encode(), ttl=ttl).decode())


def _dir() -> Path:
    d = Path(settings.gmail_token_dir or os.path.join(tempfile.gettempdir(), "accutax-gmail"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(user_id: int) -> Path:
    return _dir() / f"{int(user_id)}.token"


def save(user_id: int, data: Dict[str, Any]) -> None:
    path = _path(user_id)
    with _lock:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(encrypt(data), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)


def load(user_id: Optional[int]) -> Optional[Dict[str, Any]]:
    """The user's stored token, or None when not connected (or the file cannot be read with this key)."""
    if user_id is None:
        return None
    path = _path(user_id)
    if not path.exists():
        return None
    try:
        return decrypt(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a key change or a damaged file: treat as not connected
        return None


def connected(user_id: Optional[int]) -> bool:
    try:
        return load(user_id) is not None
    except Exception:  # noqa: BLE001
        return False


def delete(user_id: int) -> bool:
    with _lock:
        try:
            _path(user_id).unlink()
            return True
        except FileNotFoundError:
            return False


def now() -> float:
    return time.time()
