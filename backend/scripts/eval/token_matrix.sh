#!/usr/bin/env bash
# Token-optimisation matrix: the same sampled real questions through several model/setting combinations.
# Run on the VM from /opt/accutax-ai/backend as geminibrain:
#   sudo -u geminibrain bash scripts/eval/token_matrix.sh /tmp/token_matrix_$(date +%Y%m%d)
# Paid. Rough cost (30 cases): sonnet 2 runs ~ $3, neon 3 runs ~ $13, carbon 15 cases ~ $4. Set SAMPLE=N to change.
# Compare with: python scripts/eval/token_matrix_report.py OUTDIR
set -u
OUT="${1:?output directory}"
SAMPLE="${SAMPLE:-30}"
PY="${PY:-/opt/accutax-ai/venv/bin/python}"
mkdir -p "$OUT"
IDS=$($PY - "$SAMPLE" <<'PYEOF'
import json, sys
n = int(sys.argv[1])
cases = [c["id"] for c in json.load(open("tests/data/real_questions.json"))["cases"]]
step = max(1, len(cases) // n)
print(",".join(cases[::step][:n]))
PYEOF
)
CARBON_IDS=$(echo "$IDS" | cut -d, -f1-15)
echo "cases: $IDS" | tee "$OUT/cases.txt"

run() {  # name model ids [VAR=value ...]
  local name="$1" model="$2" ids="$3"; shift 3
  echo "=== $name ($model)"
  mkdir -p "$OUT/$name"
  env "$@" $PY scripts/eval/replay_real_questions.py --model "$model" --only "$ids" --out "$OUT/$name" --pause 2 \
    > "$OUT/$name/run.log" 2>&1 || echo "run $name exited non-zero, see $OUT/$name/run.log"
  tail -1 "$OUT/$name/run.log"
}

# Control: Claude, today's prompt order, then rules-first (does the reorder change Claude's cache use or answers?).
run sonnet_base   sonnet-5        "$IDS" AGENT_PROMPT_RULES_FIRST=false
run sonnet_rules  sonnet-5        "$IDS" AGENT_PROMPT_RULES_FIRST=true
# Gemini Neon: as now, then low planner effort + medium writer effort, then that plus rules-first.
run neon_base     gemini-4-neon   "$IDS" AGENT_PROMPT_RULES_FIRST=false
run neon_effort   gemini-4-neon   "$IDS" AGENT_PROMPT_RULES_FIRST=false GEMINI_EFFORT_PLANNER=low GEMINI_EFFORT_WRITER=medium
run neon_both     gemini-4-neon   "$IDS" AGENT_PROMPT_RULES_FIRST=true  GEMINI_EFFORT_PLANNER=low GEMINI_EFFORT_WRITER=medium
# Carbon is dear: a short run, as now and with the effort settings.
run carbon_base   gemini-4-carbon "$CARBON_IDS" AGENT_PROMPT_RULES_FIRST=false
run carbon_effort gemini-4-carbon "$CARBON_IDS" AGENT_PROMPT_RULES_FIRST=false GEMINI_EFFORT_PLANNER=low GEMINI_EFFORT_WRITER=medium
echo "done: python scripts/eval/token_matrix_report.py $OUT"
