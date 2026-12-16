"""Anthropic Messages API adapter (agent runs, the gateway cross-check and the judge).

Spending cap: every call's cost is worked out from the token counts the API
returns, using PRICES (USD per million tokens, from
https://platform.claude.com/docs/en/about-claude/pricing, checked 15 Dec 2026),
and added to a ledger, runs/anthropic_spend.json. A call that would start with
the ledger at or above ANTHROPIC_BUDGET_USD (default 100) raises
BudgetExceeded instead of spending. Each call's cost is also returned in its
usage, so traces record what every run cost.

Requires the `anthropic` package and ANTHROPIC_API_KEY. Not exercised by the
offline tests except for cost and cap logic.
"""

import json
import os
from pathlib import Path

LEDGER = Path(__file__).resolve().parents[2] / "runs" / "anthropic_spend.json"

# (input, output, cache write 5m, cache read) USD per million tokens.
# Unknown models get the Opus price, so the cap errs towards stopping early.
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),    # prompts of 100k tokens or fewer
    "claude-fable-5-1": (10.00, 50.00, 12.50, 0.25),
    "claude-sonnet-5": (2.00, 10.00, 2.50, 0.20),
    "claude-opus-5": (5.00, 25.00, 6.25, 0.50),
}
DEFAULT_PRICE = (5.00, 25.00, 6.25, 0.50)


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


def cost_usd(model: str, usage: dict) -> float:
    pin, pout, pwrite, pread = PRICES.get(model, DEFAULT_PRICE)
    return (usage.get("input_tokens", 0) * pin + usage.get("output_tokens", 0) * pout
            + usage.get("cache_creation_input_tokens", 0) * pwrite
            + usage.get("cache_read_input_tokens", 0) * pread) / 1e6


class AnthropicModel:
    def __init__(self, model_id: str, max_tokens: int = 2048):
        import anthropic  # imported lazily so offline runs need no SDK
        self.client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], max_retries=6)
        self.model_id = model_id
        self.max_tokens = max_tokens
        self.name = f"anthropic:{model_id}"
        self.budget = float(os.environ.get("ANTHROPIC_BUDGET_USD", "100"))

    @staticmethod
    def _to_api(messages):
        out = []
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                blocks = [{"type": "text", "text": m["text"]}] if m.get("text") else []
                blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c.get("args", {})}
                           for c in m.get("tool_calls", [])]
                out.append({"role": "assistant", "content": blocks})
            elif m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"],
                         "is_error": m.get("is_error", False)}
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
        return out

    def complete(self, system, messages, tools):
        if spent() >= self.budget:
            raise BudgetExceeded(f"Anthropic spend ${spent():.2f} has reached the ${self.budget:.2f} cap")
        resp = self.client.messages.create(
            model=self.model_id, max_tokens=self.max_tokens, system=system,
            tools=[{"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]} for t in tools],
            messages=self._to_api(messages),
        )
        text = "".join(b.text for b in resp.content if b.type == "text")
        calls = [{"id": b.id, "name": b.name, "args": b.input} for b in resp.content if b.type == "tool_use"]
        u = resp.usage
        usage = {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                 "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
                 "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0}
        usage["cost_usd"] = cost_usd(self.model_id, usage)
        _add_spend(usage["cost_usd"], self.model_id)
        return {"text": text, "tool_calls": calls, "usage": usage}
