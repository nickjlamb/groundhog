"""Audited v2 results (decision D13): the primary run with some tasks excluded and
some replaced by a re-run, scored the same way as the primary results.

    # public: primary minus excluded tasks
    python scripts/audit_v2.py --runs runs/full_v2 --exclude abstain-007 --out runs/full_v2-audited

    # held-out: excluded tasks dropped, re-run tasks taken from the re-run
    GROUNDHOG_PRIVATE=~/groundhog-private python scripts/audit_v2.py \
        --runs ~/groundhog-private/runs/full_v2 --rerun ~/groundhog-private/runs/full_v2-rerun \
        --rerun-tasks conflict-103,conflict-105 --exclude abstain-105,cmp-101,claim-103 \
        --out ~/groundhog-private/runs/full_v2-audited

Builds <out>-runs/<model>/ from links to the chosen traces, carries over the primary
judge verdicts for every kept episode (never for re-run tasks, whose episodes are new),
then resolves untraced IDs, judges what is left and scores. The summary is written to
<out>.txt.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


def ids(s):
    return set(filter(None, (s or "").split(",")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--rerun", default="")
    ap.add_argument("--rerun-tasks", default="")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    runs, out = Path(a.runs).expanduser(), Path(a.out).expanduser()
    rerun = Path(a.rerun).expanduser() if a.rerun else None
    excl, again = ids(a.exclude), ids(a.rerun_tasks)
    if again and rerun is None:
        sys.exit("--rerun-tasks needs --rerun")
    merged = Path(str(out) + "-runs")
    merged.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    counts = {}
    for mdir in sorted(p for p in runs.iterdir() if p.is_dir()):
        dest = merged / mdir.name
        dest.mkdir(exist_ok=True)
        for old in dest.glob("*.json"):
            old.unlink()
        n = 0
        for f in mdir.glob("*__*.json"):
            task = f.name.split("__")[0]
            if task in excl or task in again:
                continue
            os.symlink(f.resolve(), dest / f.name)
            n += 1
        if again:
            src = rerun / mdir.name
            for f in src.glob("*__*.json"):
                if f.name.split("__")[0] in again:
                    os.symlink(f.resolve(), dest / f.name)
                    n += 1
        counts[mdir.name] = n
    # Judge verdicts carry over for kept primary episodes only.
    prim_cache = Path(str(runs) + "-scores") / "judge_cache.jsonl"
    kept = 0
    done = out / "judge_cache.jsonl"
    earlier = [l for l in open(done)] if done.exists() else []     # verdicts from an interrupted earlier pass
    with open(done, "w") as fh:
        if prim_cache.exists():
            for line in open(prim_cache):
                key = json.loads(line)["key"]
                task = key.split("/", 1)[1].split("__")[0]
                if task not in excl and task not in again:
                    fh.write(line)
                    kept += 1
        for line in earlier:
            task = json.loads(line)["key"].split("/", 1)[1].split("__")[0]
            if task in again and task not in excl:
                fh.write(line)
    # Judge re-run episodes under the full run's spending caps, not the adapters' defaults.
    caps = ROOT / "runs" / "full_v2" / "caps.json"
    if caps.exists():
        c = json.loads(caps.read_text())
        os.environ.setdefault("PERPLEXITY_BUDGET_USD", str(c["perplexity"]))
        os.environ.setdefault("ANTHROPIC_BUDGET_USD", str(c["anthropic"]))
    dirs = [str(p) for p in sorted(merged.iterdir()) if p.is_dir()]
    print("episodes per model: " + ", ".join(f"{k.split('_', 1)[-1]} {v}" for k, v in counts.items()))
    print(f"judge verdicts carried over: {kept}")
    with open(str(out) + "-resolve.log", "w") as log:
        subprocess.run([PY, str(ROOT / "scripts" / "resolve_untraced.py"), *dirs], check=True, stdout=log)
    subprocess.run([PY, str(ROOT / "scripts" / "judge_runs.py"), *dirs, "--out", str(out)], check=True,
                   stdout=subprocess.DEVNULL)
    with open(str(out) + ".txt", "w") as fh:
        subprocess.run([PY, str(ROOT / "scripts" / "score.py"), *dirs, "--out", str(out)], check=True, stdout=fh)
    print(f"summary: {out}.txt")


if __name__ == "__main__":
    main()
