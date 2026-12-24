"""Look up, once, every PMID or NCT number that appears in an answer but was
never shown to the agent, and cache what it resolves to (scoring/id_cache.json).
Scoring then stays offline: a resolvable ID whose title matches the answer is
'untraced' (a process flag); anything else is 'fabricated' (a hard fail).

    python scripts/resolve_untraced.py runs/full/*/ runs/budget30/*/
"""
import glob
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from harness.mcp_client import StdioMCPClient          # noqa: E402
from scoring.outcome import ID_CACHE, _cache, private_id_cache, unseen_ids   # noqa: E402
from harness.taskset import by_id                       # noqa: E402

TASKS = by_id()     # held-out tasks too, when GROUNDHOG_PRIVATE is set


def main(dirs):
    known = _cache()                     # public cache, plus the private one when GROUNDHOG_PRIVATE is set
    todo, heldout = set(), False
    for d in dirs:
        for f in glob.glob(str(Path(d) / "*__*.json")):
            t = json.load(open(f))
            task = TASKS[t["task_id"]]
            heldout |= task.get("split") == "heldout"
            todo.update(i for i in unseen_ids(task, t, t.get("answer") or {}) if i not in known)
    # IDs from held-out answers go to the private cache only: their titles would hint at held-out content.
    target = private_id_cache() if heldout else ID_CACHE
    if heldout and (target is None or any(not Path(d).resolve().is_relative_to(target.parent.resolve()) for d in dirs)):
        sys.exit("Held-out runs: set GROUNDHOG_PRIVATE and pass only directories under it (public and held-out separately).")
    cache = json.loads(target.read_text()) if target.exists() else {}
    print(f"{len(todo)} IDs to resolve")
    if todo:
        client = StdioMCPClient("npx -y @pharmatools/pubcrawl@2.8.0".split(), "pubcrawl")
        try:
            for i in sorted(todo):
                if i.upper().startswith("NCT"):
                    res, err = client.call_tool("get_trial", {"nctId": i})
                    title = (res or {}).get("title") or (res or {}).get("brief_title") if not err else None
                else:
                    res, err = client.call_tool("get_abstract", {"pmid": i})
                    title = (res or {}).get("title") if not err and isinstance(res, dict) and res.get("pmid") else None
                cache[i] = {"exists": bool(title), "title": title or ""}
                if not heldout:
                    print(i, cache[i])
        finally:
            client.close()
    target.write_text(json.dumps(dict(sorted(cache.items())), indent=1, ensure_ascii=False) + "\n")
    print(f"cache: {target}")


if __name__ == "__main__":
    main(sys.argv[1:])
