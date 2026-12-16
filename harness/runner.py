"""Run models x tasks x conditions x repeats and write one trace per episode.

  python -m harness.runner --model mock:submit-gold --tasks all --runs 1
  python -m harness.runner --model anthropic:<id> --tasks label-001,claim-001 --runs 5

Conditions: each task runs clean (F0) and under its transient fault by
default (--conditions both). --conditions all adds the task's persistent fault
(F1p-F5p) where it has one; clean, fault and persistent run one kind only.
Replay mode reads cassettes/; record mode (--record) calls live PubCrawl and
writes them. Held-out tasks are included when GROUNDHOG_PRIVATE is set
(see harness/taskset.py).
"""

import argparse
import datetime
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from .agent import run_episode
from .cassette import Cassette
from .gateway import RecordGateway, ReplayGateway
from .models import make_model
from .taskset import WHICH, cassette_root, conditions, load_all, private_root, task_for_condition

ROOT = Path(__file__).resolve().parent.parent


def load_env(path=ROOT / ".env"):
    """Read API keys from a git-ignored .env file; real environment variables win."""
    import os
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def load_tasks(selector: str) -> list[dict]:
    tasks = [t for t in load_all() if t.get("status") == "verified"]
    if selector == "public":
        return [t for t in tasks if t.get("split") != "heldout"]
    if selector == "heldout":
        tasks = [t for t in tasks if t.get("split") == "heldout"]
        if not tasks:
            sys.exit("no held-out tasks: set GROUNDHOG_PRIVATE")
        return tasks
    if selector != "all":
        wanted = set(selector.split(","))
        tasks = [t for t in tasks if t["id"] in wanted]
        missing = wanted - {t["id"] for t in tasks}
        if missing:
            sys.exit(f"unknown or unverified tasks: {sorted(missing)}")
    return tasks


def heldout_ok(tasks, out: Path):
    """Held-out traces contain the held-out questions, so they may only be
    written under $GROUNDHOG_PRIVATE, never into the repo."""
    if not any(t.get("split") == "heldout" for t in tasks):
        return
    pr = private_root()
    if pr is None or not out.resolve().is_relative_to(pr.resolve()):
        sys.exit(f"refusing to write held-out traces outside $GROUNDHOG_PRIVATE: {out}")


def git_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return "unknown"


def task_set_hash(tasks) -> str:
    h = hashlib.sha256()
    for t in tasks:
        h.update(Path(t["_path"]).read_bytes())
    return h.hexdigest()[:12]


def files_hash(paths) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(Path(p).name.encode())
        h.update(Path(p).read_bytes())
    return h.hexdigest()[:12]


def main(argv=None):
    load_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--tasks", default="all", help="all, public, heldout, or comma-separated task ids")
    ap.add_argument("--runs", type=int, default=1, help="repeats per task per condition (spec: 5)")
    ap.add_argument("--conditions", choices=list(WHICH), default="both",
                    help="both = clean + transient fault (v1); all adds the persistent fault")
    ap.add_argument("--record", action="store_true", help="call live PubCrawl and write cassettes (clean only)")
    ap.add_argument("--pubcrawl-cmd", default="npx -y @pharmatools/pubcrawl@2.8.0")
    ap.add_argument("--redacta-cmd", default="", help="command for a local Redacta MCP server; omit to run without Redacta")
    ap.add_argument("--out", default=str(ROOT / "runs"))
    ap.add_argument("--max-tool-calls", type=int, default=15, help="tool-call budget per episode (spec: 15)")
    ap.add_argument("--resume", default="", help="existing run directory: run only the episodes it lacks")
    args = ap.parse_args(argv)

    tasks = load_tasks(args.tasks)
    run_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + args.model.replace(":", "_").replace("/", "_")
    out = Path(args.out) / run_id
    if args.resume:
        out = Path(args.resume)
        run_id = out.name
    heldout_ok(tasks, out)
    out.mkdir(parents=True, exist_ok=True)

    from .mcp_client import StdioMCPClient
    local = StdioMCPClient(args.redacta_cmd.split(), "redacta") if args.redacta_cmd else None
    pubcrawl = StdioMCPClient(args.pubcrawl_cmd.split(), "pubcrawl") if args.record else None

    manifest = {"run_id": run_id, "model": args.model, "runs": args.runs, "conditions": args.conditions,
                "mode": "record" if args.record else "replay", "max_tool_calls": args.max_tool_calls, "git_sha": git_sha(),
                "task_set_hash": task_set_hash(tasks), "tasks": [t["id"] for t in tasks],
                "heldout_tasks": sum(t.get("split") == "heldout" for t in tasks),
                "corpus_hash": files_hash((ROOT / "corpus").glob("*.json")),
                "cassettes_hash": files_hash((ROOT / "cassettes").glob("*.json")),
                "private_corpus_hash": (files_hash((private_root() / "corpus").glob("*.json"))
                                        if private_root() and any(t.get("split") == "heldout" for t in tasks) else None),
                "interface_hash": files_hash([ROOT / "harness" / "tools.py", ROOT / "harness" / "prompts" / "system.md",
                                              ROOT / "harness" / "prompts" / "claim_verdicts.md"]),
                "pubcrawl": pubcrawl.server_info if pubcrawl else None,
                "redacta": local.server_info if local else None,
                "started": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    mpath = out / ("manifest.json" if not (out / "manifest.json").exists() else f"manifest-resume-{manifest['started'][:19].replace(':', '')}.json")
    mpath.write_text(json.dumps(manifest, indent=2) + "\n")

    failures = 0
    for task in tasks:
        conds = ["F0"] if args.record else conditions(task, args.conditions)
        cassette = Cassette(task["id"], root=cassette_root(task))
        if not args.record and not cassette.has_variant("stale"):
            for c in [c for c in conds if c in ("F4", "F4p")]:
                print(f"{task['id']:14} {c} skipped: no stale recording, so the fault cannot be injected", flush=True)
            conds = [c for c in conds if c not in ("F4", "F4p")]
        for cond in conds:
            for rep in range(1, args.runs + 1):
                model = make_model(args.model)
                if hasattr(model, "bind"):              # the mock submits the gold for this condition
                    model.bind(task_for_condition(task, cond))
                if args.record:
                    gw = RecordGateway(task, cassette, pubcrawl, recorded_by=args.model, local_client=local)
                else:
                    gw = ReplayGateway(task, cassette, fault=cond, local_client=local)
                name = f"{task['id']}__{cond}__r{rep}.json"
                if (out / name).exists():           # --resume: keep finished episodes
                    continue
                try:
                    trace = run_episode(task, model, gw, max_tool_calls=args.max_tool_calls)
                except Exception as e:              # provider outage, rate limit: log and move on
                    failures += 1
                    print(f"{task['id']:14} {cond} r{rep}  MODEL ERROR {type(e).__name__}: {e}", flush=True)
                    if failures >= 3:
                        sys.exit(f"Stopping after 3 consecutive model errors. Resume with --resume {out}")
                    continue
                failures = 0
                trace.update(run_id=run_id, condition=cond, repeat=rep)
                (out / name).write_text(json.dumps(trace, indent=1, ensure_ascii=False) + "\n")
                print(f"{task['id']:14} {cond} r{rep}  {trace['status']:16} calls={trace['tool_calls']}"
                      f" off_path={sum(s['off_path'] for s in trace['steps'])}"
                      + (f"  LIVE ERRORS={len(gw.errors)}" if args.record and gw.errors else ""))
        if args.record:
            cassette.save()

    for c in (local, pubcrawl):
        if c:
            c.close()
    print(f"traces in {out}")


if __name__ == "__main__":
    main()
