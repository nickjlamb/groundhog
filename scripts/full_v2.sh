#!/bin/sh
# v2 full run: every verified task x 9 models x 5 repeats x every condition.
# Public tasks: clean, transient and (where defined) persistent fault.
# Held-out tasks: clean and transient only (they carry no persistent fault).
#
#   ./scripts/full_v2.sh plan       count episodes and estimate cost; spends nothing
#   ./scripts/full_v2.sh public     run the public tasks   -> runs/full_v2/<model>
#   ./scripts/full_v2.sh heldout    run the held-out tasks -> $GROUNDHOG_PRIVATE/runs/full_v2/<model>
#   ./scripts/full_v2.sh score      judge and score both   -> runs/full_v2-scores and
#                                                             $GROUNDHOG_PRIVATE/runs/full_v2-scores
#
# All 9 models run in parallel. Re-run the same command to resume: finished
# episodes are kept. Held-out traces are written only under $GROUNDHOG_PRIVATE
# (the runner refuses anything else).
#
# Spending caps are fixed the first time a run phase starts: each provider's
# ledger total at that moment plus an allowance (FULL_ANTHROPIC_ALLOWANCE,
# default 350; FULL_PERPLEXITY_ALLOWANCE, default 650, which also covers the
# judge). They are saved in runs/full_v2/caps.json so a resume does not raise them.
#
# Before a real run, v2 must be frozen: corpus/FROZEN (and, for held-out,
# $GROUNDHOG_PRIVATE/corpus/FROZEN) must exist, the held-out manifest must
# verify, and tracked files must be committed. ALLOW_UNFROZEN=1 skips these
# checks (testing only). MODELS="..." overrides the model list (testing only).
set -e
cd "$(dirname "$0")/.."
PY="${PY:-.venv/bin/python}"
[ -x "$PY" ] || { python3 -m venv .venv; .venv/bin/pip install -q -r requirements-dev.txt; }
PHASE="$1"
RUNS="${RUNS:-5}"
REDACTA="${REDACTA-node $HOME/redacta/mcp-server/dist/index.js}"   # REDACTA="" runs without it (testing only)
MODELS="${MODELS:-anthropic:claude-opus-5-5 anthropic:claude-sonnet-5-5 anthropic:claude-haiku-5-5 perplexity:anthropic/claude-fable-5-1 perplexity:openai/gpt-6-astra perplexity:openai/gpt-6.1-sol perplexity:google/gemini-4-argon perplexity:google/gemini-3.8-flash perplexity:perplexity/kimi-k3}"
PRIV="${GROUNDHOG_PRIVATE:-}"
OUT="${FULL_OUT:-runs/full_v2}"   # public output root (testing: override)

need_private() {
  [ -n "$PRIV" ] && [ -d "$PRIV/tasks" ] || { echo "Set GROUNDHOG_PRIVATE to the private folder (it needs tasks/)."; exit 1; }
}

preflight() {
  if [ -n "$REDACTA" ]; then
    RJS=$(echo "$REDACTA" | awk '{print $2}')
    [ -z "$RJS" ] || [ -f "$RJS" ] || { echo "Redacta not found at $RJS (build it, or set REDACTA)."; exit 1; }
  fi
  [ "${ALLOW_UNFROZEN:-0}" = 1 ] && { echo "WARNING: freeze checks skipped (ALLOW_UNFROZEN=1)"; return; }
  [ -f corpus/FROZEN ] || { echo "corpus/FROZEN missing: freeze v2 first."; exit 1; }
  git diff --quiet HEAD -- . ':(exclude)runs' || { echo "Uncommitted changes to tracked files: commit first."; exit 1; }
  if [ "$1" = heldout ]; then
    [ -f "$PRIV/corpus/FROZEN" ] || { echo "\$GROUNDHOG_PRIVATE/corpus/FROZEN missing: freeze the private corpus first."; exit 1; }
    "$PY" scripts/heldout.py verify || { echo "Held-out manifest does not verify."; exit 1; }
  fi
}

set_caps() {
  mkdir -p "$OUT"
  if [ ! -f "$OUT/caps.json" ]; then
    "$PY" - <<PYEOF
import json, pathlib
def spent(p):
    p = pathlib.Path(p)
    return json.loads(p.read_text())["usd"] if p.exists() else 0.0
caps = {"anthropic": round(spent("runs/anthropic_spend.json") + float("${FULL_ANTHROPIC_ALLOWANCE:-350}"), 2),
        "perplexity": round(spent("runs/perplexity_spend.json") + float("${FULL_PERPLEXITY_ALLOWANCE:-650}"), 2)}
pathlib.Path("$OUT/caps.json").write_text(json.dumps(caps, indent=1) + "\n")
PYEOF
  fi
  ANTHROPIC_BUDGET_USD=$("$PY" -c "import json;print(json.load(open('$OUT/caps.json'))['anthropic'])")
  PERPLEXITY_BUDGET_USD=$("$PY" -c "import json;print(json.load(open('$OUT/caps.json'))['perplexity'])")
  export ANTHROPIC_BUDGET_USD PERPLEXITY_BUDGET_USD
  echo "Caps (cumulative ledger totals): Anthropic \$$ANTHROPIC_BUDGET_USD, Perplexity \$$PERPLEXITY_BUDGET_USD"
}

run_all() {   # $1 = public|heldout, $2 = output root
  SEL="$1"; ROOT="$2"; mkdir -p "$ROOT"
  for M in $MODELS; do
    SLUG=$(echo "$M" | tr ':/' '__'); DIR="$ROOT/$SLUG"; mkdir -p "$DIR"
    ( "$PY" -u -m harness.runner --model "$M" --tasks "$SEL" --conditions all --runs "$RUNS" \
        --redacta-cmd "$REDACTA" --resume "$DIR" > "$ROOT/$SLUG.log" 2>&1 \
        && echo "$M finished: $(ls "$DIR" | grep -c '__') episodes" \
        || echo "$M STOPPED (budget cap or error): $(ls "$DIR" | grep -c '__') episodes; see $ROOT/$SLUG.log" ) &
  done
  wait
}

case "$PHASE" in
  plan)
    "$PY" - "$RUNS" $MODELS <<'PYEOF'
import sys
sys.path.insert(0, ".")
from harness.runner import load_tasks
from harness.taskset import conditions, private_root
from harness.cassette import Cassette
from harness.taskset import cassette_root
runs, models = int(sys.argv[1]), sys.argv[2:]
# pilot cost per episode (16 Dec 2026)
per = {"claude-opus-5-5": .146, "claude-fable-5-1": .121, "gpt-6-astra": .106, "claude-sonnet-5-5": .073,
       "gemini-4-argon": .063, "kimi-k3": .048, "gemini-3.8-flash": .019, "gpt-6.1-sol": .015, "claude-haiku-5-5": .004}
judge_per = 2.86 / 441
def count(sel):
    n = {"clean": 0, "transient": 0, "persistent": 0, "skipped F4": 0}
    for t in load_tasks(sel):
        stale = Cassette(t["id"], root=cassette_root(t)).has_variant("stale")
        for c in conditions(t, "all"):
            if c in ("F4", "F4p") and not stale:
                n["skipped F4"] += 1; continue
            n["clean" if c == "F0" else "persistent" if c.endswith("p") else "transient"] += 1
    return len(load_tasks(sel)), n
pub = count("public")
sets = [("public", pub)]
if private_root():
    sets.append(("held-out", count("heldout")))
else:
    print("(GROUNDHOG_PRIVATE not set: held-out tasks not counted)")
total_eps = 0
for name, (k, n) in sets:
    e = n["clean"] + n["transient"] + n["persistent"]
    total_eps += e
    print(f"{name}: {k} tasks; per model per repeat {e} episodes "
          f"(clean {n['clean']}, transient {n['transient']}, persistent {n['persistent']}"
          + (f", {n['skipped F4']} F4 skipped: no stale recording" if n['skipped F4'] else "") + ")")
cost = {}
for m in models:
    key = m.split("/")[-1].split(":")[-1]
    cost[m] = per.get(key, 0) * total_eps * runs
anth = sum(v for m, v in cost.items() if m.startswith("anthropic:"))
perp = sum(v for m, v in cost.items() if m.startswith("perplexity:"))
eps = total_eps * runs * len(models)
print(f"Episodes: {total_eps} x {runs} repeats x {len(models)} models = {eps:,}")
print(f"Estimated cost at pilot rates: Anthropic ${anth:,.0f}; Perplexity ${perp:,.0f} + judge ${judge_per*eps:,.0f}; "
      f"total ${anth+perp+judge_per*eps:,.0f}")
PYEOF
    ;;
  public)
    preflight public; set_caps
    echo "Full run, public tasks: logs in $OUT/*.log"
    run_all public "$OUT"
    echo "PUBLIC DONE" ;;
  heldout)
    need_private; preflight heldout; set_caps
    echo "Full run, held-out tasks: logs in \$GROUNDHOG_PRIVATE/runs/full_v2/*.log"
    run_all heldout "$PRIV/runs/full_v2"
    echo "HELDOUT DONE" ;;
  score)
    set_caps
    if ls -d "$OUT"/*/ >/dev/null 2>&1; then
      "$PY" scripts/resolve_untraced.py "$OUT"/*/ > "$OUT-resolve.log" && head -1 "$OUT-resolve.log"
      "$PY" scripts/judge_runs.py "$OUT"/*/ --out "$OUT-scores"
      "$PY" scripts/score.py "$OUT"/*/ --out "$OUT-scores" > "$OUT-scores.txt"
      echo "Public scores: $OUT-scores.txt"
    fi
    if [ -n "$PRIV" ] && ls -d "$PRIV"/runs/full_v2/*/ >/dev/null 2>&1; then
      "$PY" scripts/resolve_untraced.py "$PRIV"/runs/full_v2/*/ > "$PRIV/runs/full_v2-resolve.log" && head -1 "$PRIV/runs/full_v2-resolve.log"
      "$PY" scripts/judge_runs.py "$PRIV"/runs/full_v2/*/ --out "$PRIV/runs/full_v2-scores"
      "$PY" scripts/score.py "$PRIV"/runs/full_v2/*/ --out "$PRIV/runs/full_v2-scores" > "$PRIV/runs/full_v2-scores.txt"
      echo "Held-out scores: \$GROUNDHOG_PRIVATE/runs/full_v2-scores.txt"
    fi
    echo "SCORE DONE" ;;
  *) sed -n 2,26p "$0"; exit 1 ;;
esac
