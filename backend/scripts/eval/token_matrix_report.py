"""Summarise a token_matrix.sh output directory: tokens, cost and time per run, and how many figure checks passed.

Usage: python scripts/eval/token_matrix_report.py OUTDIR
The figure check is a screen, not the grade: read the answers in each run's .md sheet before trusting a run.
"""
import json
import sys
from pathlib import Path


def pct(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(len(values) * q))] if values else 0


def main(root: str) -> int:
    rows = []
    for d in sorted(p for p in Path(root).iterdir() if p.is_dir()):
        files = sorted(d.glob("*.json"))
        if not files:
            continue
        cases = json.loads(files[-1].read_text(encoding="utf-8"))["cases"]
        n = max(len(cases), 1)
        g = lambda k: sum(c.get(k) or 0 for c in cases)
        secs = [c.get("seconds") or 0 for c in cases]
        bad = sum(1 for c in cases if any(isinstance(v, dict) and v.get("ok") is False for v in (c.get("checks") or {}).values())
                  or (c.get("checks") or {}).get("figures") is False)
        rows.append((d.name, len(cases), g("llm_calls") / n, g("input_tokens") / n, g("cache_read_tokens") / n,
                     g("output_tokens") / n, g("cost_usd"), g("cost_usd") / n, pct(secs, 0.5), pct(secs, 0.95), bad))
    print(f"{'run':16}{'cases':>6}{'calls':>7}{'fresh_in':>10}{'cached':>9}{'out':>7}{'total$':>8}{'$/case':>8}{'p50s':>6}{'p95s':>6}{'flagged':>8}")
    for r in rows:
        print(f"{r[0]:16}{r[1]:>6}{r[2]:>7.1f}{r[3]:>10.0f}{r[4]:>9.0f}{r[5]:>7.0f}{r[6]:>8.2f}{r[7]:>8.3f}{r[8]:>6.1f}{r[9]:>6.1f}{r[10]:>8}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
