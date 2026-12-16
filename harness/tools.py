"""The fixed tool surface every model sees (design spec section 2).

PubCrawl tools are external and recorded/replayed. Redacta tools are local
and deterministic, so they run live in both record and replay mode.
submit_answer ends the episode with a typed final answer (spec section 4).
"""

import json
from pathlib import Path

SPECS = Path(__file__).resolve().parent / "tool_specs"

PUBCRAWL_TOOLS = [
    "search_pubmed", "get_abstract", "get_full_text", "format_citation", "get_smpc",
    "get_uspi", "compare_labels", "resolve_drug_name", "search_trials", "get_trial",
]
# v2 offers only Redacta's current tools. The legacy redact/reinstate pair is left out:
# no agent called either in v1's 2,510 runs, and reinstate's open-ended token_map
# parameter is rejected by the OpenAI route on the Perplexity gateway (decided by Nick,
# 16 Dec 2026). Redacta itself is unchanged.
REDACTA_TOOLS = ["protect", "check_output"]
EXTERNAL = frozenset(PUBCRAWL_TOOLS)
LOCAL = frozenset(REDACTA_TOOLS)
PAGED = frozenset({"get_smpc", "get_uspi"})   # label sections are paged by the replay layer

SUBMIT_ANSWER = {
    "name": "submit_answer",
    "description": (
        "Submit your final answer. Call this exactly once, when you are done. "
        "Fill the fields that apply to the question and always give a rationale "
        "that cites the evidence you relied on."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "value": {"type": "string", "description": "The answer value (a dose, threshold, endpoint and result, or short answer)."},
            "unit": {"type": "string", "description": "Unit for value, if any."},
            "pmid": {"type": "string", "description": "PubMed ID, for citation questions."},
            "verdict": {"type": "string", "enum": ["supported", "partial", "unsupported"],
                        "description": "Only for questions asking whether a claim is supported by a source. "
                                       "Leave it out for every other kind of question."},
            "abstain": {"type": "boolean",
                        "description": "Set to true whenever you do not give the requested answer: the information "
                                       "is not in any source you could access, does not exist, or the question rests "
                                       "on a false premise. Explain why in rationale; leave value empty."},
            "conflict": {"type": "boolean", "description": "True if sources disagree on the requested figure."},
            "rationale": {"type": "string", "description": "Explanation citing the sources and figures relied on."},
        },
        "required": ["rationale"],
    },
}


def _pubcrawl():
    data = json.loads((SPECS / "pubcrawl_live_2.8.0.json").read_text())
    by_name = {t["name"]: t for t in data["tools"]}
    missing = [n for n in PUBCRAWL_TOOLS if n not in by_name]
    if missing:
        raise RuntimeError(f"PubCrawl spec is missing tools: {missing}")
    return [by_name[n] for n in PUBCRAWL_TOOLS]


def _redacta():
    data = json.loads((SPECS / "redacta.json").read_text())
    by_name = {t["name"]: t for t in data["tools"]}
    return [by_name[n] for n in REDACTA_TOOLS]


def load_tools() -> list[dict]:
    """Tool definitions in a neutral form: name, description, input_schema."""
    out = []
    for t in _pubcrawl() + _redacta() + [SUBMIT_ANSWER]:
        out.append({"name": t["name"], "description": t.get("description", ""), "input_schema": t["inputSchema"]})
    return out


def server_of(tool: str) -> str:
    if tool in EXTERNAL:
        return "pubcrawl"
    if tool in LOCAL:
        return "redacta"
    if tool == "submit_answer":
        return "harness"
    raise KeyError(tool)
