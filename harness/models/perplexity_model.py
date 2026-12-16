"""Perplexity Agent API adapter: the single gateway for every model in the
main run (design spec section 4a).

POST https://api.perplexity.ai/v1/agent, Responses-style: custom tools are
{"type": "function", "name", "description", "parameters"}; the model returns
"function_call" items (call_id, name, arguments as a JSON string); results go
back as "function_call_output" items. Each request resends the whole
conversation, so no server-side state is relied on.

Spending cap: Perplexity reports each call's cost; it is added to a ledger,
runs/perplexity_spend.json. A call that would start with the ledger at or above
PERPLEXITY_BUDGET_USD (default 200) raises BudgetExceeded instead of spending.

Needs PERPLEXITY_API_KEY. Uses only the standard library.
"""

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

ENDPOINT = "https://api.perplexity.ai/v1/agent"
LEDGER = Path(__file__).resolve().parents[2] / "runs" / "perplexity_spend.json"


class BudgetExceeded(RuntimeError):
    pass


def spent() -> float:
    try:
        return json.loads(LEDGER.read_text())["usd"]
    except (OSError, ValueError, KeyError):
        return 0.0


def _add_spend(usd: float, model: str):
    """Add to the ledger under an exclusive lock, so parallel runs don't overwrite each other."""
    import fcntl
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = {"usd": 0.0, "by_model": {}}
        try:
            data = json.loads(LEDGER.read_text())
        except (OSError, ValueError):
            pass
        data["usd"] = round(data.get("usd", 0.0) + usd, 6)
        data.setdefault("by_model", {})[model] = round(data["by_model"].get(model, 0.0) + usd, 6)
        tmp = LEDGER.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(LEDGER)


def to_input(messages: list[dict]) -> list[dict]:
    items = []
    for m in messages:
        if m["role"] == "user":
            items.append({"type": "message", "role": "user", "content": m["content"]})
        elif m["role"] == "assistant":
            if m.get("text"):
                items.append({"type": "message", "role": "assistant", "content": m["text"]})
            for c in m.get("tool_calls", []):
                items.append({"type": "function_call", "call_id": c["id"], "name": c["name"],
                              "arguments": json.dumps(c.get("args", {}), ensure_ascii=False)})
        elif m["role"] == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": m["content"]})
    return items


def to_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}
            for t in tools]


def parse_response(body: dict) -> dict:
    text, calls = [], []
    for item in body.get("output", []) or []:
        if item.get("type") == "message":
            for part in item.get("content", []) or []:
                if part.get("type") in ("output_text", "text"):
                    text.append(part.get("text", ""))
        elif item.get("type") == "function_call":
            try:
                args = json.loads(item.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"_unparsed_arguments": item.get("arguments")}
            calls.append({"id": item["call_id"], "name": item["name"], "args": args})
    u = body.get("usage", {}) or {}
    usage = {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0),
             "cost_usd": (u.get("cost") or {}).get("total_cost", 0.0)}
    return {"text": "".join(text), "tool_calls": calls, "usage": usage, "model_served": body.get("model")}


RETRY_WAITS = (10, 30, 60, 120, 180, 300, None)   # rate limits are per minute
MIN_INTERVAL = 2.5   # seconds between requests; keeps under ~33 requests a minute
_last_request = [0.0]


class PerplexityModel:
    def __init__(self, model_id: str, max_output_tokens: int = 4096, timeout: int = 180):
        self.model_id = model_id
        self.max_output_tokens = max_output_tokens
        self.timeout = timeout
        self.name = f"perplexity:{model_id}"
        self.key = os.environ["PERPLEXITY_API_KEY"]
        self.budget = float(os.environ.get("PERPLEXITY_BUDGET_USD", "200"))

    def complete(self, system, messages, tools):
        if spent() >= self.budget:
            raise BudgetExceeded(f"Perplexity spend ${spent():.2f} has reached the ${self.budget:.2f} cap")
        payload = {"model": self.model_id, "instructions": system, "input": to_input(messages),
                   "tools": to_tools(tools), "max_output_tokens": self.max_output_tokens, "store": False}
        req = urllib.request.Request(ENDPOINT, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        for attempt, wait in enumerate(RETRY_WAITS):
            gap = time.time() - _last_request[0]
            if gap < MIN_INTERVAL:
                time.sleep(MIN_INTERVAL - gap)
            _last_request[0] = time.time()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    out = parse_response(json.loads(r.read()))
                _add_spend(out["usage"]["cost_usd"] or 0.0, self.model_id)
                return out
            except urllib.error.HTTPError as e:
                if e.code not in (429, 500, 502, 503, 504) or wait is None:
                    raise
                retry_after = e.headers.get("Retry-After") if e.headers else None
                time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else wait)
            except (urllib.error.URLError, TimeoutError):
                if wait is None:
                    raise
                time.sleep(wait)
