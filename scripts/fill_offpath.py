"""Record, from live PubCrawl, the tool calls agents made that had no recording
("off-path" calls), for the tasks named. Used by the v2 post-run audit (decision D13)
for tasks the audit classes as a recording gap, before re-running them: the replay
then gives agents what the live tool would have returned. Calls the live tool still
cannot answer stay unrecorded. Prints counts only, never arguments or responses.

    GROUNDHOG_PRIVATE=~/groundhog-private python scripts/fill_offpath.py \
        ~/groundhog-private/runs/full_v2 --tasks conflict-103,conflict-105
"""

import argparse
import collections
import glob
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.cassette import Cassette, canonical_key   # noqa: E402
from harness.gateway import RecordGateway              # noqa: E402
from harness.mcp_client import StdioMCPClient          # noqa: E402
from harness.taskset import by_id, cassette_root, private_root   # noqa: E402

LOCAL = {"protect", "check_output", "submit_answer"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs_root")
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--pubcrawl-cmd", default="npx -y @pharmatools/pubcrawl@2.8.0")
    ap.add_argument("--dry-run", action="store_true", help="count only; no live calls, nothing written")
    args = ap.parse_args()
    tasks = by_id()
    root = Path(args.runs_root).expanduser()
    client = None if args.dry_run else StdioMCPClient(args.pubcrawl_cmd.split(), "pubcrawl")
    try:
        for tid in args.tasks.split(","):
            task = tasks[tid]
            if task.get("split") == "heldout":
                pr = private_root()
                if pr is None or not cassette_root(task).resolve().is_relative_to(pr.resolve()):
                    sys.exit(f"{tid}: held-out recordings must stay under GROUNDHOG_PRIVATE")
            calls = {}
            for f in glob.glob(str(root / "*" / f"{tid}__*.json")):
                for s in json.load(open(f)).get("steps", []):
                    if s.get("off_path") and s.get("tool") not in LOCAL:
                        calls.setdefault(canonical_key(s["tool"], s.get("args") or {}), (s["tool"], s.get("args") or {}))
            cas = Cassette(tid, root=cassette_root(task))
            gw = RecordGateway(task, cas, client, recorded_by="offpath-fill (D13 audit)")
            tally = collections.defaultdict(collections.Counter)
            for tool, a in calls.values():
                if cas.lookup(tool, a) is not None:
                    tally[tool]["already recorded"] += 1
                    continue
                if args.dry_run:
                    tally[tool]["to record"] += 1
                    continue
                step = gw._external(tool, a)
                tally[tool]["recorded" if not step["is_error"] else "live tool could not answer"] += 1
            if not args.dry_run:
                cas.save()
            print(f"{tid}: {len(calls)} distinct off-path calls")
            for tool, c in sorted(tally.items()):
                print(f"  {tool}: " + ", ".join(f"{k} {v}" for k, v in c.items()))
    finally:
        if client:
            client.close()


if __name__ == "__main__":
    main()
