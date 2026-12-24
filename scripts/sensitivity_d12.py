"""D12 sensitivity analysis: pass@1 with and without episodes that ended with no
answer because reasoning used the whole output cap (status "no_submit").
Numbers only, safe for held-out scores.

    python scripts/sensitivity_d12.py runs/full_v2-scores
    python scripts/sensitivity_d12.py ~/groundhog-private/runs/full_v2-scores

pass@1 is computed as in scripts/score.py: the pass rate of each task, averaged over tasks.
"""

import collections
import glob
import json
import sys
from pathlib import Path


def pass_at_1(rows):
    by_task = collections.defaultdict(list)
    for d in rows:
        if d["passed"] is not None:
            by_task[d["task"]].append(bool(d["passed"]))
    return sum(sum(v) / len(v) for v in by_task.values()) / len(by_task) if by_task else None


def main(scores_dir):
    print(f"{'model':28} {'cond':10} {'n':>5} {'no-ans':>6}  pass@1 as run  without no-answer")
    for f in sorted(glob.glob(str(Path(scores_dir).expanduser() / "*.episodes.jsonl"))):
        model = Path(f).name.split(".episodes")[0].split("_", 1)[-1]
        rows = [json.loads(l) for l in open(f)]
        for cond, pick in (("clean", lambda d: d["condition"] == "F0"),
                           ("fault", lambda d: d["condition"] != "F0" and not d.get("persistent")),
                           ("persistent", lambda d: bool(d.get("persistent")))):
            sel = [d for d in rows if pick(d)]
            if not sel:
                continue
            ns = sum(d["status"] == "no_submit" for d in sel)
            a = pass_at_1(sel)
            b = pass_at_1([d for d in sel if d["status"] != "no_submit"])
            print(f"{model:28} {cond:10} {len(sel):5d} {ns:6d}  {a:.3f}          {b:.3f}")


if __name__ == "__main__":
    main(sys.argv[1])
