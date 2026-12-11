# iDSS authenticated agent trial

This package runs the M1a read-only feasibility trial in [the approved design](../docs/design/2026-12-09-idss-deep-agents-authenticated-trial.md). It is a local command-line experiment, not an iDSS API or a scientific result. The current authorized teaching domain is `vbd` (draft); passages are synthetic.

## Setup

From `idss-agent/`:

```bash
UV_CACHE_DIR=/private/tmp/idss-uv-cache uv sync --locked --extra dev --python 3.12
./.venv/bin/idss-trial preflight
```

The preflight uses a deterministic model stub and frozen synthetic responses. It makes no network calls and checks the final tool bindings for both arms. Deep Agents may bind only `get_evidence`, `discover_data`, and `write_todos`; the plain baseline may bind only the first two. The real-model runner repeats this preflight before using the inference key.

For an authenticated run, sign in normally and place a fresh Tapis JWT in `.private/tapis-token`. Set `.private/` to mode `0700` and the token file to `0600`. Do not paste credentials into prompts or command arguments. Make `OPENAI_API_KEY` and `OPENAI_BASE_URL=https://ai.tejas.tacc.utexas.edu/v1` available in the process environment, or explicitly name an existing local env file containing those two settings:

```bash
./.venv/bin/idss-trial live --tejas-env-file ../ckan-agent-api/.env
```

The runner imports only those two inference settings from the named file. It rejects a different model origin, missing key, expired token, wrong token permissions, symlinks, mismatched signed-in identity, and nonmatching candidate passages. The user authorized read-only access to the visible draft `vbd` teaching domain for this trial only.

## What the run does

It verifies `GET /me`, `GET /domains`, source IDs, and three offered synthetic passage IDs against member-checked `GET /domains/vbd/passages/{id}`. These IDs come from the local fixture and are **not** discovered by the agent. The normal Deep Agents and baseline arms call the live passage route and public CKAN `GET /api/3/action/package_search` through fixed wrappers. The missing-evidence and unavailable-catalog cases replay captured responses without new evidence or catalog requests. No DSO write, model execution, `/ask`, or publication route is used.

Each arm is limited to six model turns, three distinct evidence reads, one catalog read, four total domain tool calls, and 2,000 output tokens per model call. The user approved a 120,000-token cumulative retry ceiling. The runner reserves 60,000 for earlier attempts with incomplete usage records and durably counts every new model response in `.private/usage-ledger.json`; missing per-call usage or an uncertain provider failure stops the run. An answer must have four fields: `supported_findings`, `candidate_data`, `assumptions_and_gaps`, and `proposed_next_steps`. Machine checks require every cited evidence ID and CKAN ID to have been returned by a tool, each candidate to carry a suitability caveat, and controlled failures to appear as gap strings beginning `evidence_unavailable:` or `catalog_unavailable:`. A person must still review whether each claim is actually supported by its passage.

Private snapshots, full answers and traces are written with mode `0600` under `.private/runs/<run-id>/`; directories are `0700`. The trace records tool names, statuses, IDs, hashes, turns, reported tokens, and errors without request headers, credentials, private project IDs, or passage text. A completed six-case run removes the token file. A stopped attempt retains it for a permission-checked retry until it expires or the user removes it. Review and remove snapshots after citation checking or within seven days, whichever comes first.

## Current trial status

The local preflight and fixed read adapters passed. The authenticated session verified the VBD teaching passages, and public CKAN search returned candidate records. The first real-model Deep Agents attempt stopped before a final answer. A synthetic diagnostic showed Tejas calling `get_evidence` and `discover_data`, then `write_todos`; LangGraph reached its step limit. The approved retry then read four passages and attempted catalog discovery as a fifth domain call. The runner blocked that call before CKAN execution and recorded 9,799 newly reported tokens. The candidate list is now limited to the three sources in the VBD teaching pathway, leaving one domain call for catalog discovery. No six-case comparison or scientific support review has completed yet.

## Capability registry (Slice A)

Design: [capability registry spec](../docs/design/2026-12-09-idss-capability-registry.md). The registry lists what DSO services can do, with reviewed side-effect labels. It makes no DSO call except `tools/list` on locally started MCP servers and, only if you ask for it, anonymous catalog reads.

```
idss-trial registry build --offline-fixtures tests/fixtures/registry   # recorded files, starts nothing
idss-trial registry build [--live-models] [--etl-pieces FILE]          # starts each MCP server over stdio, tools/list only
idss-trial registry review --capability ID --class dp:Objective --status reviewed --reviewer "Name"
idss-trial registry trim --snapshot FILE --trim-from touched.json --seed 7 --out trimmed.json
```

- Servers start with an explicit environment (PATH, a temporary HOME, non-secret base URLs). No token, no Tejas key, no `DYNAMO_ENABLE_CATALOG_WRITES`, and never the production CKAN pod.
- Reviewed judgements live in `registry/overlays/`. A `read` label needs a source citation with a file hash; if the cited file changes, the label drops to `unknown`. `serves.json` changes only through `registry review`.
- Snapshots and manifests are written to `registry/snapshots/` after a credential scan.
- The recorded files in `tests/fixtures/registry/` were reconstructed from the server source and the spec's catalog summary, not captured from a live `tools/list`.

## Wildfire recommendations over time (Marshall Fire replay)

Design: [wildfire recommendations spec](../docs/design/2026-12-10-idss-wildfire-recommendations-over-time.md). Meeting transcripts, summaries and run records stay under `.private/wildfire/`, which is git-ignored, in `0600` files. The commands print counts, IDs and model-written labels, never transcript text.

```
idss-trial wildfire redact --transcripts DIR            # remove contact details into .private/wildfire/redacted/
idss-trial wildfire phases --transcripts DIR            # meetings per recovery phase
idss-trial wildfire draft-statement --transcripts DIR --phase P1 --tejas-env-file ENV   # 1 Tejas call
idss-trial wildfire revise-lexicon --transcripts DIR --phase P1 --tejas-env-file ENV    # 1 Tejas call
idss-trial wildfire draft-queries --summary SUMMARY.json --needs need-a,need-b --tejas-env-file ENV   # 1 Tejas call
idss-trial wildfire gate --summary SUMMARY.json --by-need [--needs ...] [--model gpt-oss-120b] --runs 1 --tejas-env-file ENV
```

- **What the model sees:**
  - `draft-queries` gets only the need labels and the approved lexicon terms. It writes 2-3 literature queries per
    need, and code rejects queries that are too short or too long, name no event type, or name a place or this fire.
    The query file feeds scientific-dss-kag's `wildfire_seeds.py --queries`.
  - `gate` gets the approved phase summary. It searches the evidence service domain (`--domain`, default
    `wildfire-recovery`) and reads passages only through that service, signed in with the token in
    `.private/tapis-token`.
- **One run per need:** `gate --by-need` runs the agent once for each need, with that need's lexicon terms. The agent
  must first record a search plan (meaning, phrasings, look-alike topics to avoid). It must make 2 searches and read 2
  passages before a proposal is accepted. It gets one reminder if it ends without submitting. Every citation must have
  been returned by a search and read in the same run.
- **Limits:** 12 turns, 4 searches, 5 reads and 40,000 reported tokens per need. Calls are at least 3 s apart (20 a
  minute). A ledger (`.private/wildfire/ledger.json`) refuses work past 1,000,000 reported tokens.
- **Models:** `--model` accepts only models on TACC's own endpoint (Llama-3.3-70B, gpt-oss-120b,
  Qwen3-235B-A22B-Instruct-2507, DeepSeek-V3.2).
- **Output:** each run goes to `.private/wildfire/gate/<id>/run-N.json`, plus a `report.json`.
