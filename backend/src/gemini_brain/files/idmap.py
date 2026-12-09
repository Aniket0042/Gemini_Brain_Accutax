"""
idmap.py — Short file ids for the model, kept per person.

A search result gets a short id (`sp_3f9a2c1b4d`) for each file; the real reference (provider id, drive id, name) is
kept in a small file next to the person's token and found again when the model passes the short id to a read tool.
The short id is a hash of the person and the reference, so the same file has the same id in every search. The map keeps
the last MAX_ENTRIES files, newest last; an id that fell out of it is answered with "search again".
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from gemini_brain.semantic.catalog import ToolInputError

MAX_ENTRIES = 500
_SHORT = re.compile(r"^[a-z]{2,3}_[0-9a-f]{10}$")


class IdMap:
    def __init__(self, prefix: str, directory: Callable[[], Path]):
        self.prefix = prefix
        self._directory = directory
        self._lock = threading.Lock()

    def _path(self, user_id: int) -> Path:
        return self._directory() / f"{int(user_id)}.ids.json"

    def _load(self, user_id: int) -> Dict[str, Dict[str, Any]]:
        try:
            data = json.loads(self._path(user_id).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def shorten_many(self, user_id: int, refs: list) -> list:
        """The short ids of these references, in order. New ones are stored."""
        ids = []
        for ref in refs:
            raw = json.dumps(ref, sort_keys=True)
            ids.append(f"{self.prefix}_{hashlib.sha256(f'{user_id}:{raw}'.encode()).hexdigest()[:10]}")
        with self._lock:
            known = self._load(user_id)
            for short, ref in zip(ids, refs):
                known.pop(short, None)  # re-added last: the newest stay
                known[short] = ref
            while len(known) > MAX_ENTRIES:
                known.pop(next(iter(known)))
            path = self._path(user_id)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(known), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, path)
        return ids

    def attach(self, user_id: int, entries: list) -> list:
        """Entries with a `ref` become entries with a short `file_id` (and no ref), the shape the model sees."""
        shorts = self.shorten_many(user_id, [e["ref"] for e in entries])
        return [{"file_id": s, **{k: v for k, v in e.items() if k != "ref"}} for s, e in zip(shorts, entries)]

    def resolve(self, user_id: int, short: Any) -> Dict[str, Any]:
        s = str(short or "").strip()
        if not _SHORT.match(s) or not s.startswith(self.prefix + "_"):
            raise ToolInputError(f"file_id must be an id from a search or folder listing (it starts with {self.prefix}_)")
        ref = self._load(user_id).get(s)
        if ref is None:
            raise ToolInputError("That file id is not in this person's recent results. Search again, then use the new id.")
        return ref
