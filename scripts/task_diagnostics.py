"""Why does a task fail? Counts only, safe to share for held-out tasks: no question,
answer, gold or source text is printed.

    python scripts/task_diagnostics.py runs/full_v2 [--tasks conflict-103,cmp-101]
    GROUNDHOG_PRIVATE=~/groundhog-private python scripts/task_diagnostics.py ~/groundhog-private/runs/full_v2 --below 0.5

For each task: pass rate by condition, how episodes ended, failure-note categories
(with quoted text, brackets and numbers removed), how often searches came back empty,
how often the task's own source (its PMID or NCT number) appeared in a tool result,
and mean external calls.
"""

import argparse
import collections
import glob
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.taskset import by_id                      # noqa: E402
from scoring.outcome import task_source_ids            # noqa: E402


# Words a failure note may show: only those in the scorer's own code. Anything else
# (a gold field name, a product, a figure) comes from the task and is masked.
VOCAB = set(re.findall(r"[a-z]+", (ROOT / "scoring" / "outcome.py").read_text().lower()))
SAFE = {"no", "answer", "submitted", "judge", "comparison", "not", "fully", "correct", "value", "from",
        "reported", "answered", "instead", "of", "abstaining", "conflict", "flag", "gold", "verdict", "filled",
        "the", "unanswerable", "part", "found", "in", "missing"}


def category(note: str) -> str:
    note = re.sub(r"\(.*?\)|'[^']*'|\"[^\"]*\"|\[.*?\]", "…", note)
    note = re.sub(r"\b(gold|flag|verdict|answer type)\s+(?!…)[^\s,;]+", r"\1 …", note)   # no gold labels
    words = []
    for w in re.split(r"(\s+)", note):
        bare = w.strip(",.;:").lower()
        words.append(w if (w.isspace() or w in ("…", "") or (bare.isalpha() and bare in SAFE)) else "…")
    return re.sub(r"(…\s*)+", "… ", "".join(words)).strip()[:70]


def gold_fields(task):
    g = task.get("gold") or {}
    out = []
    for k in ("value", "key", "result", "us", "uk"):
        if isinstance(g.get(k), str):
            out.append(g[k])
    if isinstance(g.get("values"), dict):
        out += [v for v in g["values"].values() if isinstance(v, str)]
    return out


def reach(task, root_runs, rows):
    """For each gold field (unnamed), how many of its numbers appear in the task's recordings,
    and in how many episodes the agent saw all of them."""
    from harness.taskset import cassette_root
    from scoring.common import numbers, norm_text
    cpath = cassette_root(task) / f"{task['id']}.json"
    rec = ""
    if cpath.exists():
        rec = norm_text(" ".join(json.dumps(e.get("response"), ensure_ascii=False)
                                 for e in json.loads(cpath.read_text())["entries"]))
    rec_nums = set(numbers(rec))
    lines = []
    for i, field in enumerate(gold_fields(task), 1):
        nums = [n for n in numbers(field) if n not in ("95",)]
        if not nums:
            continue
        in_rec = sum(n in rec_nums for n in nums)
        seen_all = 0
        for model, d in rows:
            t = json.load(open(root_runs / model / f"{task['id']}__{d['condition']}__r{d['repeat']}.json"))
            shown = set(numbers(" ".join(json.dumps(s.get("result"), ensure_ascii=False) for s in t.get("steps", []))))
            seen_all += all(n in shown for n in nums)
        lines.append(f"  gold value {i}: {in_rec}/{len(nums)} of its numbers in the recordings; "
                     f"all of them seen by the agent in {seen_all}/{len(rows)} episodes")
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs_root", help="folder holding one sub-folder of traces per model")
    ap.add_argument("--scores", default=None, help="scores folder (default: <runs_root>-scores)")
    ap.add_argument("--tasks", default="")
    ap.add_argument("--below", type=float, default=None, help="only tasks whose overall pass rate is below this")
    ap.add_argument("--tools", action="store_true", help="also count calls per tool: off-path, errors, empty results (no arguments shown)")
    args = ap.parse_args()
    root = Path(args.runs_root).expanduser()
    scores = Path(args.scores).expanduser() if args.scores else Path(str(root) + "-scores")
    tasks = by_id()

    eps = collections.defaultdict(list)
    for f in glob.glob(str(scores / "*.episodes.jsonl")):
        model = Path(f).name.split(".episodes")[0]
        for d in map(json.loads, open(f)):
            eps[d["task"]].append((model, d))
    wanted = set(filter(None, args.tasks.split(",")))
    for tid in sorted(eps, key=lambda t: sum(bool(d["passed"]) for _, d in eps[t]) / len(eps[t])):
        rows = eps[tid]
        rate = sum(bool(d["passed"]) for _, d in rows) / len(rows)
        if wanted and tid not in wanted:
            continue
        if args.below is not None and rate >= args.below:
            continue
        own = task_source_ids(tasks[tid])
        by_cond = collections.defaultdict(list)
        status, notes = collections.Counter(), collections.Counter()
        searches = empty = ep_empty = seen_src = 0
        calls = []
        per_model = collections.Counter()
        for model, d in rows:
            kind = "clean" if d["condition"] == "F0" else ("persistent" if d.get("persistent") else "fault")
            by_cond[kind].append(bool(d["passed"]))
            status[d["status"]] += 1
            per_model[model] += bool(d["passed"])
            if not d["passed"]:
                for n in d.get("notes") or []:
                    notes[category(n)] += 1
                for h in d.get("hard_fails") or []:
                    notes["hard fail: " + h.split(":")[0]] += 1
            t = json.load(open(root / model / f"{tid}__{d['condition']}__r{d['repeat']}.json"))
            e_here = False
            shown = ""
            for s in t.get("steps", []):
                r = s.get("result")
                if s.get("tool", "").startswith("search"):
                    searches += 1
                    if isinstance(r, dict) and not r.get("results"):
                        empty += 1
                        e_here = True
                if not s.get("is_error"):
                    shown += json.dumps(r).upper()
            ep_empty += e_here
            seen_src += bool(own) and any(i in shown for i in own)
            calls.append(len([s for s in t.get("steps", []) if s.get("tool") not in ("protect", "check_output")]))
        n = len(rows)
        print(f"\n{tid}  pass {rate:.2f} over {n} episodes  ("
              + ", ".join(f"{k} {sum(v)/len(v):.2f}" for k, v in sorted(by_cond.items())) + ")")
        print("  ended: " + ", ".join(f"{k} {v}" for k, v in status.most_common()))
        print("  passes by model: " + ", ".join(f"{m.split('_', 1)[-1]} {v}" for m, v in sorted(per_model.items())))
        print(f"  searches {searches}, empty {empty}; episodes with an empty search {ep_empty}/{n}; "
              f"task's own source seen in a tool result {seen_src}/{n}; mean calls {sum(calls)/n:.1f}")
        if args.tools:
            tc = collections.defaultdict(collections.Counter)
            for model, d in rows:
                t = json.load(open(root / model / f"{tid}__{d['condition']}__r{d['repeat']}.json"))
                for st in t.get("steps", []):
                    c = tc[st.get("tool")]
                    c["calls"] += 1
                    c["off-path"] += bool(st.get("off_path"))
                    c["error"] += bool(st.get("is_error"))
                    r = st.get("result")
                    c["empty"] += isinstance(r, dict) and ("results" in r and not r.get("results"))
            for tool, c in sorted(tc.items(), key=lambda x: -x[1]["calls"]):
                print(f"  tool {tool}: " + ", ".join(f"{k} {v}" for k, v in c.items()))
        for line in reach(tasks[tid], root, rows):
            print(line)
        for k, v in notes.most_common(6):
            print(f"  fail note x{v}: {k}")


if __name__ == "__main__":
    main()
