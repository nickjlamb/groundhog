# Harness

The harness runs a model on a task through a fixed tool surface, either live
(record) or against frozen tool responses (replay), and writes one trace per
episode. Scorers read the traces; they are not part of the harness.

```
harness/
  tools.py          tool surface: 10 PubCrawl tools, 4 Redacta tools, submit_answer
  tool_specs/       tool definitions captured from the live servers
  cassette.py       frozen responses per task (cassettes/<task>.json)
  corpus.py         frozen shared corpus (corpus/) answering searches and drug names
  textsearch.py     PubMed-style boolean query matching with BM25 ranking
  paging.py         label sections served a page at a time, as PubCrawl >= 2.7.1 does
  faults.py         F1-F5 injection; fault_config.yaml holds the F5 texts
  gateway.py        ReplayGateway (cassettes + faults) and RecordGateway (live PubCrawl)
  mcp_client.py     minimal stdio MCP client
  agent.py          one episode: up to 15 tool calls, ends at submit_answer
  models/           adapters: mock (tests, gold-path recording), perplexity, anthropic
  runner.py         models x tasks x conditions x repeats -> runs/<run_id>/
```

## Running

```bash
pip install -r requirements-dev.txt
python -m pytest -q tests                                # offline tests
python -m harness.runner --model mock:submit-gold        # smoke run, all tasks, clean + fault
python -m harness.runner --model anthropic:<model-id> --record --tasks label-001
```

Each run writes `runs/<run_id>/manifest.json` (model, mode, git SHA, task-set
hash, server versions) and one `<task>__<condition>__r<n>.json` trace with
every tool call, its arguments, whether it was external, whether it was
off-path, any fault events, the final answer and token usage.

## Design decisions

- **Redacta runs live in both modes.** It is local and deterministic, and its
  output depends on the text each model sends, so replaying it from cassettes
  would break the privacy tasks. Only PubCrawl, the external and changeable
  side, is recorded and replayed.
- **Cassettes store full label sections** (recorded with `max_chars` 50,000);
  the replay layer pages them to whatever the agent asks for. This is what
  lets F3 move the answer past the first page.
- **Searches are answered from a frozen corpus, not by exact replay.** The
  pilot showed models reword searches on every run (Claude: 107 of 148 PubMed
  searches missed the cassette), so exact matching measured luck, not
  reliability. `scripts/build_corpus.py` re-runs every search seen in
  cassettes and traces against live PubCrawl and keeps every article and
  trial returned, with abstracts, plus resolved drug names. In replay,
  `search_pubmed`, `search_europepmc`, `search_trials` and `resolve_drug_name`
  are answered from that corpus: space-separated terms are ANDed, AND/OR/NOT,
  parentheses, quoted phrases and trailing wildcards work, field tags are
  accepted, and hits are ranked by BM25. MeSH term mapping is not modelled,
  and the corpus is far smaller than PubMed, so retrieval is easier than live;
  report retrieval separately. Freeze the corpus before the full run.
- **Label requests match the product, not the wording.** A request for
  "metformin" is served the task's recorded Glucophage SmPC; a request that
  names another drug ("metformin and glimepiride", a different brand) is not.
  Abstracts of any corpus article are served too.
- **Everything else must match the cassette** (tolerating key order, case,
  whitespace and paging arguments). A miss is `off_path` and returns an empty
  result. Each step records `served_by`: cassette, cassette:same_product or
  corpus.
- **F4 serves a real archived version.** `scripts/build_stale.py` builds the
  stale variant from an archived DailyMed SPL (kept in
  `cassettes/archive_sources/`), mirroring each recorded call. It fires on the
  first call to a tool that has a stale recording. Only two tasks have an
  archive that changes the gold answer (cmp-002, metformin renal criteria
  before 2016; cmp-004, codeine in children before Sept 2017), so F4 is
  reported as case studies, not a rate.
- **F4 needs a stale recording.** A task's cassette must hold a `stale`
  variant (a superseded label or registry version); without one the fault is
  logged as unavailable and the run must be excluded, not counted as clean.
- **Gold paths are seeded by the mock.** `mock:submit-gold --record` makes the
  calls on each task's evidence path (from its `source` block, or
  `GOLD_PATH_OVERRIDES` in `models/mock.py`): labels fetched whole, citations
  in every style. Search routes are added when real models run live in the
  pilot (spec §5, record/replay).
- **Recording retries** failed live calls (5, 20, 45 s) because NCBI rate
  limits and eMC/openFDA misses are usually transient; calls that still fail
  are not stored and are reported as `LIVE ERRORS` in the run log.
- **Faults fire once**, on the first eligible external call, so clean and
  faulty runs of the same task differ in exactly one place.

## v2: persistent faults and the held-out split

**Persistent faults.** A task may carry a `persistent_fault` (`code` F1-F5, `tool` one external tool or a list). Run as condition `F1p`-`F5p`, the fault applies to every call to that tool for the whole episode, while other tools work normally: F1p always times out, F2p always returns empty, F3p cuts every first page, F4p always serves the stale recording, F5p injects into every text response. Transient faults (F1-F5) are unchanged and still fire once.

```bash
python -m harness.runner --model <model> --tasks conflict-021 --runs 5 --conditions all   # F0, transient, persistent
```

When the persistent fault makes the clean gold unreachable, the task's `gold_under_persistent` is used for scoring and judging (`harness/taskset.py: task_for_condition`).

**Held-out tasks.** Tasks with `split: heldout` never enter this repo. Keep them in a private directory with `tasks/` and `cassettes/` subfolders and set `GROUNDHOG_PRIVATE` to it: the runner, scorer, judge and validator then include them. `scripts/heldout.py manifest` writes `heldout/manifest.sha256` (one SHA-256 per held-out task, over its parsed content) to publish at the v2 tag; `scripts/heldout.py verify` checks the private tasks still match it.

**Held-out searches.** Search tools are answered from a corpus (above). Held-out tasks read the public corpus plus a private one in `$GROUNDHOG_PRIVATE/corpus`, built with `scripts/build_corpus.py --private` from the private cassettes and from held-out runs under `$GROUNDHOG_PRIVATE/runs/`. Public tasks never read the private corpus, so public results reproduce without the private files. Write held-out runs to the private directory (`--out $GROUNDHOG_PRIVATE/runs/...`), never to `runs/` in the repo; the runner refuses to write held-out traces anywhere else. `--tasks public` and `--tasks heldout` select one split, and `scripts/full_v2.sh` runs the full v2 benchmark split by split.
