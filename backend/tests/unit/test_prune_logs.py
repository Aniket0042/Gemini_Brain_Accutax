"""scripts/ops/prune_logs.py: log lines older than the retention period are dropped (KAN-169)."""
import datetime as dt
import json

from scripts.ops import prune_logs

NOW = dt.datetime.now(dt.timezone.utc)


def line(days_ago, **extra):
    return json.dumps({"ts": (NOW - dt.timedelta(days=days_ago)).isoformat(), **extra}) + "\n"


def test_old_lines_go_new_and_undated_lines_stay(tmp_path):
    log = tmp_path / "agent_answers.jsonl"
    log.write_text(line(200, q="old") + line(91, q="old") + line(89, q="new") + line(0, q="today")
                   + "not json\n" + json.dumps({"q": "no ts"}) + "\n", encoding="utf-8")
    assert prune_logs.main(["--days", "90", "--dir", str(tmp_path)]) == 0
    text = log.read_text(encoding="utf-8")
    assert '"old"' not in text
    assert '"new"' in text and '"today"' in text and "not json" in text and "no ts" in text


def test_dry_run_changes_nothing(tmp_path):
    log = tmp_path / "agent_audit.jsonl"
    body = line(400) + line(1)
    log.write_text(body, encoding="utf-8")
    prune_logs.main(["--days", "90", "--dir", str(tmp_path), "--dry-run"])
    assert log.read_text(encoding="utf-8") == body


def test_a_rotated_file_with_only_old_lines_is_deleted(tmp_path):
    (tmp_path / "ai_usage.jsonl.3").write_text(line(120) + line(100), encoding="utf-8")
    (tmp_path / "ai_usage.jsonl").write_text(line(120), encoding="utf-8")
    prune_logs.main(["--days", "90", "--dir", str(tmp_path)])
    assert not (tmp_path / "ai_usage.jsonl.3").exists()
    assert (tmp_path / "ai_usage.jsonl").exists()  # the live file stays, even empty


def test_timestamps_with_z_or_no_zone_are_read():
    assert prune_logs.line_time('{"ts": "2026-01-01T00:00:00Z"}').year == 2026
    assert prune_logs.line_time('{"ts": "2026-01-01T00:00:00"}').tzinfo is not None
    assert prune_logs.line_time('{"ts": "yesterday"}') is None
