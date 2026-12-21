"""Drop log lines older than the retention period (KAN-169: our own logs were kept forever).

Every JSONL log in backend/logs holds questions, answers, user ids or model calls: agent_answers, agent_audit,
ai_usage (and its rotated .1 .. .N files), pii_sentinel, mcp_audit, artifact audit. Each line has an ISO "ts".
This keeps lines from the last RETENTION days, drops older ones, and deletes rotated files whose every line is old.
A line without a readable "ts" is kept: nothing is dropped on a guess. Privacy snapshots prune themselves
(PII_SNAPSHOT_DAYS) and are not touched here.

The app opens a log, appends one line and closes it, so the file is rewritten to a temporary file and swapped in.
Lines appended while the rewrite runs are carried over before the swap.

Run nightly (cron, as the service user):  python scripts/ops/prune_logs.py --days 90 [--dir logs] [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Iterable, Optional, Tuple


def line_time(line: str) -> Optional[dt.datetime]:
    """The line's "ts" as an aware datetime, or None when it has none or it does not parse."""
    try:
        ts = json.loads(line).get("ts")
        when = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (ValueError, AttributeError, TypeError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)


def keep(line: str, cutoff: dt.datetime) -> bool:
    when = line_time(line)
    return when is None or when >= cutoff


def prune_file(path: Path, cutoff: dt.datetime, dry_run: bool = False) -> Tuple[int, int]:
    """(kept, dropped) for one file. A file left with no lines and a rotated name (.jsonl.N) is deleted."""
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        lines = fh.readlines()
        read_upto = fh.tell()
    kept = [l for l in lines if l.strip() and keep(l, cutoff)]
    dropped = sum(1 for l in lines if l.strip()) - len(kept)
    if dry_run or dropped == 0:
        return len(kept), dropped
    rotated = not path.name.endswith(".jsonl")
    if rotated and not kept:
        path.unlink()
        return 0, dropped
    tmp = path.with_name(path.name + ".prune-tmp")
    with tmp.open("w", encoding="utf-8") as out:
        out.writelines(kept)
        with path.open("r", encoding="utf-8", errors="replace") as fh:  # lines the app appended meanwhile
            fh.seek(read_upto)
            out.write(fh.read())
    try:
        os.chmod(tmp, path.stat().st_mode)
    except OSError:
        pass
    os.replace(tmp, path)
    return len(kept), dropped


def log_files(root: Path) -> Iterable[Path]:
    for p in sorted(root.glob("*.jsonl*")):
        if p.is_file() and not p.name.endswith(".prune-tmp"):
            yield p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--dir", default=str(Path(__file__).resolve().parents[2] / "logs"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.days < 1:
        ap.error("--days must be at least 1")
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=args.days)
    total = 0
    for path in log_files(Path(args.dir)):
        kept, dropped = prune_file(path, cutoff, args.dry_run)
        total += dropped
        print(f"{path.name}: kept {kept}, {'would drop' if args.dry_run else 'dropped'} {dropped}")
    print(f"cutoff {cutoff:%Y-%m-%d %H:%M} UTC; {'would drop' if args.dry_run else 'dropped'} {total} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
