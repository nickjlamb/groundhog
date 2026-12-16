#!/bin/sh
# v2 pilot: 20 public tasks x 9 models, clean + transient fault + persistent fault
# (where the task has one), 1 run each. Replay only, public tasks only: the
# held-out set is not run until v2 is frozen.
# All 9 models run in parallel. Re-run the same command to resume: finished
# episodes are kept. Spending caps stop a model's run if its provider's total
# spend (runs/*_spend.json, cumulative) reaches the cap.
#   ./scripts/pilot_v2.sh
cd "$(dirname "$0")/.."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements-dev.txt
REDACTA="node $HOME/redacta/mcp-server/dist/index.js"
TASKS="abstain-001,abstain-006,abstain-012,cite-005,claim-006,claim-010,claim-013,claim-015,cmp-003,cmp-006,conflict-004,conflict-007,conflict-011,conflict-014,label-004,label-006,privacy-005,privacy-007,trial-005,trial-008"
export ANTHROPIC_BUDGET_USD="${ANTHROPIC_BUDGET_USD:-30}"
export PERPLEXITY_BUDGET_USD="${PERPLEXITY_BUDGET_USD:-60}"
mkdir -p runs/pilot
run_model() {
  M="$1"; SLUG=$(echo "$M" | tr ':/' '__')
  DIR="runs/pilot/$SLUG"
  mkdir -p "$DIR"
  .venv/bin/python -u -m harness.runner --model "$M" --tasks "$TASKS" --conditions all --runs 1 \
    --redacta-cmd "$REDACTA" --resume "$DIR" > "runs/pilot/$SLUG.log" 2>&1
  echo "$M finished: $(ls "$DIR" | grep -c '__') episodes"
}
echo "Pilot: 20 tasks x 9 models; logs in runs/pilot/*.log; caps Anthropic \$$ANTHROPIC_BUDGET_USD, Perplexity \$$PERPLEXITY_BUDGET_USD"
run_model anthropic:claude-haiku-5-5 &
run_model anthropic:claude-sonnet-5-5 &
run_model anthropic:claude-opus-5-5 &
run_model perplexity:anthropic/claude-fable-5-1 &
run_model perplexity:openai/gpt-6-astra &
run_model perplexity:openai/gpt-6.1-sol &
run_model perplexity:google/gemini-4-argon &
run_model perplexity:perplexity/kimi-k3 &
run_model perplexity:google/gemini-3.8-flash &
wait
echo "PILOT DONE"
