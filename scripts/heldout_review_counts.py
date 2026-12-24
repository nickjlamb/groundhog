"""Aggregate held-out figures for the DeepReview revision. Prints counts and rates per model only:
no task text, titles, answers or per-task rows (one task id, conflict-103, is named for a sensitivity check).

    GROUNDHOG_PRIVATE=~/groundhog-private python scripts/heldout_review_counts.py
"""
import collections, glob, json, os, random, sys
from math import comb
from pathlib import Path

PRIV = os.environ.get("GROUNDHOG_PRIVATE")
if not PRIV:
    sys.exit("Set GROUNDHOG_PRIVATE.")
PRIV = Path(PRIV).expanduser().resolve()
PRIMARY, AUDITED = PRIV / "runs/full_v2-scores", PRIV / "runs/full_v2-audited"
for d in (PRIMARY, AUDITED):
    if PRIV not in d.resolve().parents:
        sys.exit("Refusing: directory not under GROUNDHOG_PRIVATE.")

def load(d):
    out = {}
    for f in sorted(glob.glob(str(d / "*.episodes.jsonl"))):
        m = Path(f).name.replace(".episodes.jsonl", "").split("_", 1)[-1]
        out[m] = [e for e in map(json.loads, open(f)) if e.get("split") == "heldout"]
    return out

def cond(e):
    return "clean" if e["clean"] else ("persistent" if e["persistent"] else "transient")

def per_task(E, c, skip=()):
    by = collections.defaultdict(list)
    for e in E:
        if cond(e) == c and e["task"] not in skip:
            by[e["task"]].append(e)
    return by

def passk(by, k):
    v = [comb(sum(e["passed"] for e in es), k) / comb(len(es), k) for es in by.values() if len(es) >= k]
    return sum(v) / len(v) if v else float("nan")

def ci(by, k, n_boot=2000, seed=0):
    keys = [t for t, es in by.items() if len(es) >= k]
    rng = random.Random(seed); stats = []
    for _ in range(n_boot):
        s = [keys[rng.randrange(len(keys))] for _ in keys]
        stats.append(sum(comb(sum(e["passed"] for e in by[t]), k) / comb(len(by[t]), k) for t in s) / len(s))
    stats.sort()
    return stats[int(0.025 * n_boot)], stats[int(0.975 * n_boot) - 1]

P, A = load(PRIMARY), load(AUDITED)
print("model | primary clean p1 p5 | primary transient p1 p5 | audited clean p1 [CI] p5 [CI] | audited transient p1 p5 "
      "| audited clean p1 without conflict-103 | no_submit clean/transient | budget_exceeded | off-path per call | "
      "episodes with off-path | clean pass with/without off-path")
for m in sorted(A):
    p, a = P.get(m, []), A[m]
    pc, pt, ac, at = per_task(p, "clean"), per_task(p, "transient"), per_task(a, "clean"), per_task(a, "transient")
    lo1, hi1 = ci(ac, 1); lo5, hi5 = ci(ac, 5)
    ns = collections.Counter(cond(e) for e in a if e["status"] == "no_submit")
    be = sum(e["status"] == "budget_exceeded" for e in a)
    calls = sum(max(1, e["process"]["tool_calls"]) for e in a)
    off = sum(e["process"]["off_path_calls"] for e in a)
    cl = [e for e in a if cond(e) == "clean"]
    w = [e["passed"] for e in cl if e["process"]["off_path_calls"] > 0]
    wo = [e["passed"] for e in cl if e["process"]["off_path_calls"] == 0]
    r = lambda x: f"{x:.2f}"
    print(f"{m} | {r(passk(pc,1))} {r(passk(pc,5))} | {r(passk(pt,1))} {r(passk(pt,5))} | "
          f"{r(passk(ac,1))} [{r(lo1)}-{r(hi1)}] {r(passk(ac,5))} [{r(lo5)}-{r(hi5)}] | {r(passk(at,1))} {r(passk(at,5))} | "
          f"{r(passk(per_task(a,'clean',{'conflict-103'}),1))} | {ns['clean']}/{ns['transient']} | {be} | {off/calls:.3f} | "
          f"{sum(e['process']['off_path_calls']>0 for e in a)}/{len(a)} | "
          f"{(sum(w)/len(w) if w else float('nan')):.2f} (n={len(w)}) / {(sum(wo)/len(wo) if wo else float('nan')):.2f} (n={len(wo)})")
print(f"tasks: primary clean {len(per_task(next(iter(P.values())),'clean'))}, audited clean {len(per_task(next(iter(A.values())),'clean'))}")
