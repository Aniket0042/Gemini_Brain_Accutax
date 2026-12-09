"""
store.py — A connector's tokens on disk, encrypted (Fernet), one file per Accutax AI user.

Same design as gmail/store.py and outlook/store.py, once for both file connectors: `TokenStore(key, directory)` where
`key` and `directory` are called when needed (settings can change between tests). A file holds the refresh token, the
current access token and when it expires, the account address, and when it was connected. Nothing else about the
person's files is stored here. Files are written atomically and readable by the service's user only.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional


class TokenStore:
    def __init__(self, name: str, key: Callable[[], str], directory: Callable[[], str]):
        self.name = name
        self._key = key
        self._directory = directory
        self._lock = threading.Lock()

    def _fernet(self):
        from cryptography.fernet import Fernet
        key = (self._key() or "").strip()
        if not key:
            raise RuntimeError(f"The {self.name} token key is not set")
        return Fernet(key.encode())

    def encrypt(self, data: Dict[str, Any]) -> str:
        return self._fernet().encrypt(json.dumps(data).encode()).decode()

    def decrypt(self, token: str, ttl: Optional[int] = None) -> Dict[str, Any]:
        """Raises cryptography.fernet.InvalidToken when the text was not made with this key, or is older than ttl."""
        return json.loads(self._fernet().decrypt(token.encode(), ttl=ttl).decode())

    def directory(self) -> Path:
        d = Path(self._directory() or os.path.join(tempfile.gettempdir(), f"accutax-{self.name}"))
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _path(self, user_id: int) -> Path:
        return self.directory() / f"{int(user_id)}.token"

    def save(self, user_id: int, data: Dict[str, Any]) -> None:
        path = self._path(user_id)
        with self._lock:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(self.encrypt(data), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, path)

    def load(self, user_id: Optional[int]) -> Optional[Dict[str, Any]]:
        """The user's stored token, or None when not connected (or the file cannot be read with this key)."""
        if user_id is None:
            return None
        path = self._path(user_id)
        if not path.exists():
            return None
        try:
            return self.decrypt(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - a key change or a damaged file: treat as not connected
            return None

    def connected(self, user_id: Optional[int]) -> bool:
        try:
            return self.load(user_id) is not None
        except Exception:  # noqa: BLE001
            return False

    def delete(self, user_id: int) -> bool:
        with self._lock:
            removed = False
            try:
                self._path(user_id).unlink()
                removed = True
            except FileNotFoundError:
                pass
            try:
                self.directory().joinpath(f"{int(user_id)}.ids.json").unlink()
            except FileNotFoundError:
                pass
            return removed


def stub(directory: Callable[[], str], default_name: str) -> str:
    """A directory name for a connector with no setting of its own: next to another connector's folder."""
    base = directory()
    return os.path.join(os.path.dirname(base.rstrip("/\\")), default_name) if base else ""
