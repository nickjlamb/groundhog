#!/bin/sh
# Re-run named tasks for all 9 models after a D13 audit fix (held-out tasks: output
# under $GROUNDHOG_PRIVATE only). Same settings as the full run; resumable.
#   GROUNDHOG_PRIVATE=~/groundhog-private ./scripts/rerun_v2.sh conflict-103,conflict-105
set -e
cd "$(dirname "$0")/.."
PY="${PY:-.venv/bin/python}"
TASKS="$1"; [ -n "$TASKS" ] || { echo "usage: rerun_v2.sh task-id[,task-id...]"; exit 1; }
[ -n "$GROUNDHOG_PRIVATE" ] || { echo "Set GROUNDHOG_PRIVATE."; exit 1; }
REDACTA="${REDACTA-node $HOME/redacta/mcp-server/dist/index.js}"
MODELS="${MODELS:-anthropic:claude-opus-5-5 anthropic:claude-sonnet-5-5 anthropic:claude-haiku-5-5 perplexity:anthropic/claude-fable-5-1 perplexity:openai/gpt-6-astra perplexity:openai/gpt-6.1-sol perplexity:google/gemini-4-argon perplexity:google/gemini-3.8-flash perplexity:perplexity/kimi-k3}"
ROOT="$GROUNDHOG_PRIVATE/runs/full_v2-rerun"; mkdir -p "$ROOT"
ANTHROPIC_BUDGET_USD=$("$PY" -c "import json;print(json.load(open('runs/full_v2/caps.json'))['anthropic'])")
PERPLEXITY_BUDGET_USD=$("$PY" -c "import json;print(json.load(open('runs/full_v2/caps.json'))['perplexity'])")
export ANTHROPIC_BUDGET_USD PERPLEXITY_BUDGET_USD
for M in $MODELS; do
  SLUG=$(echo "$M" | tr ':/' '__'); DIR="$ROOT/$SLUG"; mkdir -p "$DIR"
  ( "$PY" -u -m harness.runner --model "$M" --tasks "$TASKS" --conditions all --runs 5 \
      --redacta-cmd "$REDACTA" --resume "$DIR" > "$ROOT/$SLUG.log" 2>&1 \
      && echo "$M finished: $(ls "$DIR" | grep -c '__') episodes" \
      || echo "$M STOPPED: see the log" ) &
done
wait
echo "RERUN DONE"
