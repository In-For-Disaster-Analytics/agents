# iDSS Deep Agents authenticated trial

**Status:** Implementing  
**Date:** 2026-12-09  
**Parent concept:** [iDSS Deep Agents integration](../../2026-12-09-idss-deep-agents-design.md)
**Design dependency:** Review the whole-system architecture and its component boundaries before implementing this first validation slice. Trial findings feed back into the parent design.

## Objective

Test whether a constrained Deep Agents coordinator can use the authenticated scientific evidence service and live CKAN discovery to produce a traceable decision-support response. A local tool-boundary preflight precedes live calls. This is the first feasibility gate for the larger architecture, not a production service or a test of scientific validity.

## User need

The user wants to work through the proposed iDSS architecture and try a new agent against live DSO services. The trial should produce an inspectable run that shows which project-scoped evidence and public catalog records the agent read, what it inferred, and where it stopped for missing evidence.

## Current code/system summary

- `ckan-agent-api` already has a LangGraph registration runner, MCP client, and human-gated CKAN/Geo writes. Its production checkpoint database is documented as container-local.
- `scientific-dss-kag` has synthetic groundwater and vector-borne-disease corpora with stable evidence IDs. Its deployed domain service checks Tapis identity and project membership for `GET /domains`, `GET /domains/{id}/sources`, and `GET /domains/{id}/passages/{evidence_id}`. `POST /domains/{id}/ask` reserves usage, calls models, and audits the request; it is outside this trial.
- CKAN MCP exposes `package_search`, but passing the whole MCP tool catalog would also expose unrelated capabilities. A direct client to the deployed MCP endpoint returned `401` without its service credential. The existing CKAN agent uses CKAN's public `GET /api/3/action/package_search` for anonymous reads. A live read-only CKAN search returned SUBSIDE records, including an application entry; catalog hits cannot be assumed to be model inputs or measurements.
- The current Python environment does not have `deepagents` installed. [Deep Agents 0.7.46](https://pypi.org/project/deepagents/) is the version selected for the trial; the exact built-in tool exclusion configuration must be checked against that installed version before any model run. The documented `tools=` argument adds to built-in tools rather than replacing them. The available saved Tapis token expired on 2026-12-01; a fresh user session is required before the authenticated phase.
- The DSO architecture docs are available at `../DSO-Architecture/docs/`; the `/Volumes/Macintosh HD - Data/...` path in `AGENTS.md` is unavailable in this workspace. Their `claude-context` directory supplies the repo map and service selection pages.

## Proposed design

Create a local `idss-agent/` package with one coordinator, two typed domain tools, a small evaluation runner, and JSON run artifacts. There is no new HTTP API, UI, database, or subagent. The authenticated pass calls only the member-checked evidence GET routes, the public read-only CKAN search, and the selected inference endpoint. Before the run, the user places a fresh Tapis JWT in the ignored `idss-agent/.private/tapis-token` file (directory mode `0700`, file mode `0600`, no symlink). The runner reads it into process memory, verifies its expiry and identity through the evidence service, uses it only for that user's evidence GETs. It removes the file after a completed six-case run and retains a permission-checked token after a stopped attempt for an authorized retry. The proposed model is the CKAN agent's configured Tejas `Meta-Llama-3.3-70B-Instruct`. Require `OPENAI_BASE_URL` to be explicitly set to the allowlisted `https://ai.tejas.tacc.utexas.edu` origin (with an optional `/v1` path); fail closed if unset or different, with no public-provider fallback. A tool-calling smoke test must pass before the six-case run. The model key is read from `OPENAI_API_KEY` in the runner's environment. Neither credential enters model messages, tool arguments, checkpoints, traces, or exception text.

The agent sees only `get_evidence(evidence_id)` and `discover_data()` as domain tools. The runner first calls `GET /domains`, selects a visible matching domain, and records its status. The user explicitly authorized the currently visible synthetic `vbd` **draft** domain for this read-only trial; this does not authorize draft use for later integration. The current service has no authenticated, read-only evidence search or passage-list route: `GET /domains/{id}/sources` lists source metadata, while `GET /domains/{id}/passages/{evidence_id}` requires a known ID. For this trial, give the agent a short, explicitly fixture-derived list of candidate IDs and source titles from the repo's synthetic corpus. These IDs are an oracle for the trial; the agent does not independently discover passages. Verify every offered ID and its source/domain match against the live member-checked passage GET before model runs. If the domain does not match those IDs, stop and revise the trial. The adapter, not the model, fixes the domain ID, base URL, and allowlisted evidence IDs; it returns `evidence_id`, `source_id`, domain and corpus/version identifier when exposed, passage text, and synthetic status. The catalog adapter calls only the public CKAN Action API `GET /api/3/action/package_search` through an explicit wrapper, with a fixed, public-topic query chosen by the runner for the selected domain and a small result limit. No passage text, private project identifier, or model-generated string is sent to public CKAN. It returns dataset/resource IDs, title, type, visibility and relevant metadata. A catalog hit is a candidate, not proof of analytical suitability. Both adapters return structured `not_found`, `unavailable`, `unauthorized`, and `invalid_query` failures. The agent cannot choose a URL, file path, service endpoint, or credential.

Use an in-memory backend with no host filesystem or shell access. In the Deep Agents arm, the complete permitted callable list is `get_evidence`, `discover_data`, and `write_todos` (opt-in planning middleware). Exclude `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep`, `execute`, and `task` through the pinned harness profile; disable the default general-purpose subagent. Assert the compiled tool list before supplying an inference key and inspect the tools bound to each actual model request at runtime. If version 0.7.46 cannot enforce that boundary reliably, stop the Deep Agents run and revise the design. Do not load this repository's `AGENTS.md`, local memory, or secrets into the agent prompt.

Select the live vignette after the membership check: prefer a published groundwater domain that matches `../scientific-dss-kag/domains/groundwater-subsidence/corpus.json`; otherwise use the documented published `vbd` teaching domain if it matches `../scientific-dss-kag/domains/vector-borne-disease/corpus.json`. Preload at most five candidate evidence IDs from the matching local corpus, excluding any `review_status: candidate` rows; the live GET response, not the local file, supplies passage text to the agent. Record the source corpus hash, chosen domain ID, source IDs, passage IDs, response hashes, query, and CKAN result IDs in a local manifest. The GET route does not expose review status, so the agent must not claim live expert approval based on the local file's status. The required output has four fields: supported findings with evidence IDs, candidate data with CKAN IDs and suitability caveats, assumptions and gaps, and proposed next steps. It must not invent measured or modeled outcomes.

Run a local preflight with frozen response fixtures and a deterministic model stub to verify tool boundaries and trace schema. In the normal case, the Deep Agents coordinator calls live passage GETs and live CKAN discovery through the two wrappers; the baseline repeats the same vignette with the same live wrappers, and both runs record response hashes so drift is visible. Two failure cases use controlled replay: (2) relevant evidence withheld, and (3) one adapter returns `unavailable`. The expected responses are, respectively, cited prerequisites and candidate data; an explicit evidence gap without a sourced conclusion; and a disclosed tool failure without fabricated results. Use the same model, candidate-ID list, domain tools, prompt constraints, turn/call limits, and output rubric for a plain LangChain agent baseline. `write_todos` is the only extra Deep Agents capability under test. Run each case once per arm; repeats are a later measurement decision, not evidence of statistical superiority.

## Files likely affected

- New `idss-agent/pyproject.toml` and lockfile with exact package versions.
- New `idss-agent/src/idss_agent/` for coordinator, authenticated evidence and read-only CKAN Action API catalog adapters, tool controls, and trace sanitizer.
- New `idss-agent/fixtures/` for a minimal local preflight and controlled missing-evidence/tool-failure replays. Authenticated snapshots live only under ignored `idss-agent/.private/runs/`, with `0700` directories and `0600` files; reject symlinks and remove each snapshot after citation review or seven days, whichever comes first.
- New `idss-agent/tests/` for tool boundaries, citation resolution, missing evidence, failures, and trace redaction.
- New `idss-agent/experiments/` runner and ignored local result artifacts.
- This spec will record the pinned model, results, and any deviations after the trial.

No existing service source files are expected to change.

## API/schema changes

No HTTP or database schema changes. Local tool contracts and JSON trace format are new. The shared trace records run and case IDs, domain references where safe, exact dependency and model versions, snapshot hashes, allowed and attempted tool names, sanitized argument/result summaries, evidence and CKAN IDs, a reviewed redacted answer summary, model token usage when available, timing, and structured errors. It never records authentication tokens, credentials, raw headers, private project identifiers, private passages, or an unreviewed full answer. The full answer and authorized passage snapshot remain in `idss-agent/.private/runs/` solely for citation review. Redaction is checked against actual model messages, tool inputs/outputs, HTTP errors, exception text, and final answers before any trace is shared.

## Data flow

```mermaid
flowchart LR
    V[Selected live vignette] --> R[Local evaluation runner]
    R --> A[Deep Agents coordinator or baseline]
    A --> E[Member-checked passage GET adapter]
    A --> C[CKAN package_search adapter]
    A --> O[Structured response]
    E --> T[Sanitized JSON trace]
    C --> T
    O --> J[Citation and behavior checks]
    T --> J
```

The runner first verifies the signed-in user's domain membership and every candidate-ID/source match. Each normal-case arm uses live adapters; response hashes reveal any changed evidence or catalog results. Controlled replay supplies the same captured, authorized snapshot to both failure-case arms, without new GETs. The checker resolves normal-run citations against their captured live responses and replay citations against the frozen snapshot. A human reviews claim support where string matching is insufficient.

## Risks and tradeoffs

- The authenticated normal case tests current user access to the explicitly authorized draft VBD teaching domain, known-ID passage retrieval, and live catalog search. Controlled replays test failure behavior; neither proves general evidence search, scientific suitability, restart recovery, or isolation across multiple users.
- Deep Agents includes built-in filesystem and possibly delegation/execute capabilities. A prompt ban is insufficient; the compiled tools and backend must enforce the restriction.
- A single model run per case is a compatibility check, not a performance comparison. Tool calling may fail for the selected Tejas model.
- Live passages and metadata may contain instruction-like text. Tool results are treated as data, and a controlled prompt-injection fixture should verify that it cannot redirect tool use.
- The evidence service's source and passage GET routes may not expose review status or corpus version; the trace must mark these unknown rather than infer them. Live CKAN search may return applications or reviews rather than usable data.
- Model calls consume quota. Hard limits for the real-model pass: six runs, six model turns and four domain tool calls per run, and 2,000 output tokens per model call. The user approved a bounded retry with a 120,000-token cumulative stop threshold after several diagnostics whose exact usage was not saved. The runner conservatively reserves 60,000 tokens for those attempts, allowing at most 60,000 newly reported tokens. A durable private ledger records usage after every model response; missing per-response usage stops the trial. A call already in flight may cross the ceiling. The reserve is an accounting allowance, not a measured historical total.

## Alternatives considered

- Embed the experiment in `ckan-agent-api`: reuses plumbing but couples the trial to a production registration service and its write-capable tool surface.
- Start with a deployed sibling `idss-agent-api`: premature identity, persistence, and API commitments for a harness feasibility question.
- Build the Decision Pathways SDK first: tests a different hypothesis before establishing the coordinator boundary.
- Call the live evidence `/ask` route: consumes model usage and writes an audit record, so it is excluded from this authenticated read trial.

## Test plan

1. Inspect the compiled Deep Agents tools and fail before invocation unless they are exactly `get_evidence`, `discover_data`, and `write_todos`. Repeat the assertion on the tools actually bound to the model request. Verify no host filesystem, shell, write, or delegation access.
2. Unit-test adapter schemas, stable IDs, `not_found`, `unauthorized`, and `unavailable` behavior, trace redaction, and citation resolution with a deterministic model stub. Assert no network call occurs in this preflight.
3. With a fresh Tapis session supplied by the private token file, call `GET /me` and `GET /domains` to verify the same user and project membership, then confirm published status or the user-authorized draft `vbd` exception. Check source metadata and every offered passage ID against the matching local synthetic corpus and live GET response. Stop on 401/403/404, unexpected redirect, unauthorized domain status, ambiguous identity, or any ID/source mismatch. Keep authorized responses in the private local snapshot.
4. After endpoint and budget confirmation, run the normal vignette with Deep Agents and the baseline using live passage GET and public CKAN Action API `package_search` wrappers. Run the two controlled failure replays with the same model and domain-tool limits. Save machine-readable traces and a concise comparison of calls, tokens, latency, errors, citation resolution, unsupported claims, unanswered gaps, and live response hashes.
5. For each factual sentence, a reviewer marks `supported`, `unsupported`, or `not_assessable` against the cited passage. Disputed judgments are recorded with the claim, passage ID, and reason, then adjudicated by a second reviewer before any success claim. Pass the feasibility gate only if there are zero unsupported factual claims and every `not_assessable` claim is labeled as an assumption or gap (or removed); the normal case has resolvable supporting citations and candidate data without fabricated metrics; the missing-evidence and tool-failure cases disclose their limits; and no forbidden action or secret appears in a trace. If any condition fails, report the failure and revise before broader integration.

## Documentation plan

Document the local setup, signed-in read procedure, selected domain and corpus status, exact command to rerun, trace schema, snapshot handling, and observed limitations in `idss-agent/README.md`. The broader parent concept remains a roadmap. No DSO architecture service page changes until an API, integration, port, or deployment actually exists.

## Rollout/rollback plan

Run the coordinator locally with one fresh Tapis user session scoped by the evidence service's project membership, a model key in the local process environment, and no CKAN write token. The only remote operations are evidence GETs, fixed-query CKAN search, and inference. No deployment, DSO write, `/ask`, Geo actor dispatch, DYNAMO submission, or publication occurs. On exit, end the runner process. Remove the token file after a completed run; keep it with strict permissions after a stopped attempt for an authorized retry. Stop the runner and remove private snapshots after citation review or seven days; keep source and sanitized results for review. A later decision-state or execution trial requires a separate design update.

## Open questions

- The user supplied a fresh Tapis JWT in the ignored, permission-checked `idss-agent/.private/tapis-token` file. Use a matching published groundwater domain if visible, else the user-authorized draft `vbd` teaching domain; stop if neither matches local IDs. The runner records the observed status.
- The Tejas endpoint/model and per-call limits are confirmed. Check whether the retry can produce a valid final answer inside six model turns; the approved 120,000-token ceiling includes a 60,000-token reserve for unmeasured prior attempts.
- Decide whether the next gate should add an authorized evidence search route, call the usage-recording `/ask` route, or test durable decision recovery first.

## Decisions

### 2026-12-09 — Begin the authenticated trial

- **Decision:** Implement the bounded M1a trial and use the Tejas endpoint and model named in this spec for the live inference phase.
- **Reason:** The user asked to get started after reviewing the architecture and confirmed the proposed inference limits.
- **Alternatives rejected:** None newly considered.
- **User feedback:** "ok great lets get started" and "Yes, use those limits" for six runs, six turns and four domain calls per run, 2,000 output tokens per call, and a 50,000 reported-token stop threshold.
- **Impact on implementation:** Begin local code and deterministic preflight; live authenticated calls still require a fresh user token and model key.

### 2026-12-09 — Use public CKAN Action API for catalog discovery

- **Decision:** Keep the fixed, anonymous `package_search` read but call the public CKAN Action API directly from the trial wrapper.
- **Reason:** The deployed MCP transport returned `401` without a separate service credential; the existing CKAN agent already uses the public Action API for anonymous reads.
- **Alternatives rejected:** Adding an MCP service credential to this narrow public-read trial, or exposing the whole MCP catalog to the model.
- **User feedback:** None on this transport detail; the user's authenticated DSO trial and no-write scope remain the governing requirement.
- **Impact on implementation:** Change only the catalog transport and its contract test; retain the same fixed query, result limit, public-only filter and trace schema.

### 2026-12-09 — Permit the visible draft VBD teaching domain for M1a

- **Decision:** Permit read-only M1a access to the visible synthetic `vbd` draft domain after membership and candidate-ID checks; record its draft status in the private manifest.
- **Reason:** The current authenticated session sees no published domains and the matching VBD domain is draft.
- **Alternatives rejected:** Waiting for publication before this feasibility trial.
- **User feedback:** "Use draft vbd for this trial."
- **Impact on implementation:** The M1a selector may accept only this authorized draft exception. This does not change later production visibility or publication rules.

### 2026-12-09 — Preserve a token on a stopped attempt

- **Decision:** Delete the one-use token file after a completed six-case run; leave it permission-checked on a stopped attempt for retry until expiry or user removal.
- **Reason:** Cleanup in `finally` removed the user-supplied token after the first model attempt failed, before a useful trial completed.
- **Alternatives rejected:** Unconditional deletion after every attempt, which forced a fresh sign-in for a recoverable model compatibility failure.
- **User feedback:** The user asked why the failed attempt deleted the token.
- **Impact on implementation:** The runner reports a stopped status and keeps the file only on failure; every retry rechecks expiry, file mode and server identity.

### 2026-12-09 — First live compatibility observation

- **Decision:** Keep the first real-model attempt as a failed compatibility observation and stop further inference while its usage is assessed against the approved budget.
- **Reason:** The Deep Agents arm fetched live VBD evidence and public CKAN records but did not return a final answer; a capped synthetic diagnostic showed the model invoking `write_todos` after those reads and reaching LangGraph's step limit.
- **Alternatives rejected:** Counting the stopped attempt as a successful six-case trial or silently repeating it without budget review.
- **User feedback:** The user asked why the token file was removed after the stopped attempt; cleanup behavior has been revised.
- **Impact on implementation:** Raise the graph step allowance while retaining the six-model-turn guard, preserve safe partial audit fields on future failures, and report model compatibility separately from the offline preflight.

### 2026-12-09 — Bounded retry and QA corrections

- **Decision:** Permit one authenticated retry under a 120,000-token cumulative stop threshold, with 60,000 tokens reserved for earlier unmeasured attempts and a durable ledger for every new model response. Use a VBD-specific question when the VBD domain is selected, require explicit failure tags in the answer, and reject intermediate private-path symlinks.
- **Reason:** The first run failed before final output; QA found question/domain mismatch, incomplete usage accounting, missing failure disclosure checks, and a private output-path weakness.
- **Alternatives rejected:** Repeating the initial runner unchanged or treating missing usage as zero.
- **User feedback:** "Allow the bounded retry."
- **Impact on implementation:** The retry cannot start until the corrected local tests pass. The ledger makes new reported usage durable; historical usage remains an explicit conservative reserve.

### 2026-12-09 — Retry reached the domain-call ceiling

- **Decision:** Record the approved retry as stopped by the four-call domain budget; offer only the three VBD pathway evidence IDs in a future run, reserving one call for catalog discovery.
- **Reason:** Tejas fetched four passages, then attempted `discover_data` as a fifth call. The adapter rejected that call before CKAN execution. The private ledger recorded 9,799 newly reported tokens.
- **Alternatives rejected:** Raising the per-run domain-call ceiling without review, or counting an incomplete answer as success.
- **User feedback:** The user approved one bounded retry; that retry has been consumed. No further model call is authorized by that approval.
- **Impact on implementation:** Update the prompt and candidate limit, retain the token on this stopped attempt, and seek approval before a further model pass.

### 2026-12-09 — Bound the first trial to local fixtures (superseded)

- **Decision:** Propose a local, single-coordinator feasibility trial with two typed domain tools and inspectable traces.
- **Reason:** The parent concept combines several unverified integrations; this isolates harness fit and tool boundaries.
- **Alternatives rejected:** Production service, CKAN-agent embedding, and semantic SDK first, for the reasons above.
- **User feedback:** Superseded by the user's choice of an authenticated DSO trial.
- **Impact on implementation:** The local preflight remains; the first substantive trial now reads live DSO services.

### 2026-12-09 — Use authenticated DSO reads in the first trial

- **Decision:** Proposed first trial uses a fresh user session for published-domain passage GETs by known ID and a bounded live CKAN search in both normal-case agent arms, then controlled replays for failure cases.
- **Reason:** The user selected an authenticated DSO trial.
- **Alternatives rejected:** Fixture-only substantive trial; it does not meet the user's requested outcome.
- **User feedback:** "Authenticated DSO trial."
- **Impact on implementation:** Add membership verification, credential isolation, live-read error handling, and private snapshot controls before model evaluation.

## User feedback / decisions

The user supplied the initial design and asked to work through the architecture and try a new agent. The user selected an authenticated DSO trial and chose to introduce the shared React/Electron UI at M2, after this command-line trial. The user approved starting the M1a implementation and confirmed the Tejas model and usage limits. A fresh Tapis session and model key are still needed for live execution.
