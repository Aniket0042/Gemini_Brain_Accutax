"""Who called which MCP tool, and the per-user limits on tool calls: per minute and per day.

Each tool call is one JSON line in MCP_AUDIT_LOG: time, Accutax user, the host's OAuth client, tool, organization,
specialist, a SHA-256 of the arguments, outcome and duration. The arguments themselves (the question) are never
written: the hash is enough to match a line to a complaint, and the API's own logs hold the rest.

The speed limit counts tool calls per user per minute on this server process. The API still applies its own usage
limits and credits to every question; this one stops a host from looping on cheap calls.

The daily limit counts a user's successful tool calls from midnight to midnight UAE time. Its counts are kept in
MCP_STATE_DIR, so a restart does not hand out a new day. It assumes one MCP server process, as the OAuth store does.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Optional

from gemini_brain.config.settings import settings

logger = logging.getLogger("gemini_brain.mcp_server.audit")

_BACKEND = Path(__file__).resolve().parents[3]
_write_lock = threading.Lock()


def args_hash(arguments: Dict[str, Any]) -> str:
    text = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _path() -> Optional[Path]:
    raw = (settings.mcp_audit_log or "").strip()
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_absolute() else _BACKEND / path


def record(**fields: Any) -> None:
    """Append one line. A log that cannot be written is reported, never fatal to the tool call."""
    path = _path()
    if path is None:
        return
    line = json.dumps({"ts": round(time.time(), 3), **fields}, ensure_ascii=False, default=str)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _write_lock, path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        logger.warning("MCP audit log not written: %s", e)


class SpeedLimit:
    """At most `per_minute()` calls per key in any 60 seconds."""

    def __init__(self, per_minute: Callable[[], int] = lambda: settings.mcp_tool_calls_per_minute,
                 clock: Callable[[], float] = time.monotonic):
        self._per_minute = per_minute
        self._clock = clock
        self._calls: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            calls = self._calls[key]
            while calls and now - calls[0] >= 60:
                calls.popleft()
            if len(calls) >= self._per_minute():
                return False
            calls.append(now)
            return True


#: The UAE has no daylight saving time, so a fixed offset is exact (and needs no time zone data on the server).
UAE = datetime.timezone(datetime.timedelta(hours=4))


class DailyLimit:
    """At most `per_day()` calls per key in one UAE calendar day. 0 = no limit."""

    def __init__(self, per_day: Callable[[], int] = lambda: settings.mcp_tool_calls_per_day,
                 now: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(UAE),
                 path: Optional[Path] = None):
        self._per_day = per_day
        self._now = now
        state = Path(settings.mcp_state_dir)
        self._path = path or (state if state.is_absolute() else _BACKEND / state) / "daily_calls.json"
        self._lock = threading.Lock()
        self._day, self._used = self._load()

    def _today(self) -> str:
        return self._now().astimezone(UAE).date().isoformat()

    def _load(self) -> tuple[str, Dict[str, int]]:
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
            return str(saved["day"]), {str(k): int(v) for k, v in saved["used"].items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logger.warning("MCP daily counts not read, starting from zero: %s", e)
        return "", {}

    def _save(self) -> None:
        """A count that cannot be written still holds in memory; it is reported, never fatal to the tool call."""
        temp = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps({"day": self._day, "used": self._used}), encoding="utf-8")
            os.replace(temp, self._path)
        except OSError as e:
            logger.warning("MCP daily counts not saved: %s", e)

    def take(self, key: str) -> Optional[str]:
        """Count one call. The day it was counted on, or None when the user has no calls left today."""
        with self._lock:
            today = self._today()
            if today != self._day:
                self._day, self._used = today, {}
            used, limit = self._used.get(key, 0), self._per_day()
            if limit and used >= limit:
                return None
            self._used[key] = used + 1
            self._save()
            return today

    def give_back(self, key: str, day: str) -> None:
        """The call failed: it does not count. Nothing to do once its day is over."""
        with self._lock:
            if day == self._day and self._used.get(key, 0) > 0:
                self._used[key] -= 1
                self._save()
