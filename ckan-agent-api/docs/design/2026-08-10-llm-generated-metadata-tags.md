# LLM-Generated Metadata Tags

## Status

Implemented

## Objective

Resolve GitHub issue #2 by removing the hardcoded `_extract_keywords` candidate list from the production metadata path and making CKAN package tags an LLM-authored field grounded in file previews, resource descriptions, user context, and schema guidance.

## User Need

Dataset authors need useful CKAN discovery tags for diverse datasets such as ODM outputs, MODFLOW notebooks, tabular CSV resources, drone imagery, and instrument data. A fixed in-code keyword list misses important vocabulary like `drone`, `photogrammetry`, `lidar`, and `odm`, and it can bias the LLM toward a small legacy vocabulary.

## Current Code/System Summary

`build_file_metadata_report()` analyzes local, inline, remote, and URL evidence, builds a deterministic metadata guess, then calls `_prompt_guided_metadata()` when an OpenAI key is configured. The LLM prompt already asked for `ckan_package.tags`, and `_merge_prompt_metadata()` was expected to let prompt tags replace the deterministic guess.

Before this change, the hardcoded `_extract_keywords()` helper still ran inside `_text_metadata()`, `_json_metadata()` notebook parsing, and `_analyze_inline_file()`. `_guess_dataset_metadata()` also collected those `keywords` fields into deterministic fallback tags. That meant production evidence was still seeded by a fixed candidate list even when the LLM wrote final tags.

## Proposed Design

Use the issue's full-removal approach for production code:

- Delete `_extract_keywords()` and stop writing `keywords` into file metadata reports.
- Stop deriving fallback tags from string-matched `keywords`.
- Keep deterministic fallback tags limited to structural evidence such as file formats, GeoJSON, tabular data, and URL domains.
- Strengthen `metadata_guide.md` so the LLM must infer tags directly from evidence and return concise lowercase slug-style discovery tags.
- Add tests proving that prompt evidence sent to the mocked LLM no longer contains hardcoded `keywords`, and that LLM-supplied tags still flow into `metadata_guess`.
- Add representative fixture coverage over the existing five ESS-DIVE datasets by generating evidence from titles, notes, and resources, then asserting the prompt evidence excludes `keywords` and includes the resource vocabulary required for the LLM to generate specific tags.

## Files Likely Affected

| File | Change |
|---|---|
| `app/agents/ckan_registration/nodes.py` | Remove `_extract_keywords`, remove `keywords` report fields, and stop using `keywords` for deterministic tags. |
| `app/prompts/ckan_registration/metadata_guide.md` | Clarify that tags are LLM-generated from source evidence, not parser-provided keyword candidates. |
| `tests/test_metadata_report_graph.py` | Update assertions from deterministic keyword tags to LLM-driven tags and prompt evidence checks. |
| `tests/test_metadata_tag_benchmark.py` | Add focused issue #2 evidence checks and an opt-in live LLM tag-quality benchmark. |
| `docs/design/2026-08-10-llm-generated-metadata-tags.md` | Record design, tradeoffs, benchmark plan, and implementation status. |

## API/Schema Changes

No external API or CKAN schema changes. Internal `file_metadata` evidence will no longer include a `keywords` field from text/notebook/inline-file parsers.

## Data Flow

1. File analyzers produce structural metadata, previews, imports, headings, columns, formats, and resource descriptions.
2. `_guess_dataset_metadata()` creates fallback title, notes, formats, resources, and structural tags only.
3. `_prompt_guided_metadata()` sends the deterministic guess plus raw file evidence to the metadata guide prompt.
4. The LLM returns `ckan_package.tags`.
5. `_merge_prompt_metadata()` merges non-empty LLM tags into `metadata_guess`.
6. `_tag_dicts()` slugifies and deduplicates tags for CKAN payloads.

## Risks And Tradeoffs

- No-LLM requests may get fewer fallback tags, because the code no longer guesses tags from a fixed text vocabulary.
- LLM quality depends on the available file preview, notebook headings/imports, resource names, and user context.
- Removing candidate keywords reduces bias but also removes a weak signal for generic cases.
- Domain-vocabulary seeding remains a future option if schema profiles provide controlled vocabularies.

## Alternatives Considered

- Current partial approach: retain `_extract_keywords` as evidence. Rejected because it violates the issue goal and keeps the hardcoded list in production.
- Full removal: chosen because it eliminates fixed vocabulary bias and makes the LLM responsible for final tag selection.
- Domain-vocabulary seeding: deferred because no schema-level controlled tag vocabulary is currently wired into this node. It can be added later without reintroducing code-level keyword matching.

## Test Plan

- Run focused metadata graph tests.
- Add a mocked-LLM regression proving final tags come from the prompt response and hardcoded `keywords` are absent from prompt evidence.
- Cover five representative ESS-DIVE fixture datasets by sending their titles, notes, and resources through the prompt path with a mocked LLM and checking prompt evidence contains resource context but no parser `keywords` key.
- Provide an opt-in live LLM quality benchmark against the same five representative datasets.
- Normal runnable command: `uv run python -m pytest -q tests/test_metadata_tag_benchmark.py`
- Live benchmark command with visible generated tags: `CKAN_AGENT_RUN_LIVE_TAG_BENCHMARK=1 OPENAI_API_KEY=<key> uv run python -m pytest -q -s tests/test_metadata_tag_benchmark.py::test_live_llm_tag_quality_benchmark`
- Live benchmark report path: `/tmp/ckan-agent-tag-benchmark-report.json` by default, override with `CKAN_AGENT_TAG_BENCHMARK_REPORT=/path/to/report.json`.
- Run Ruff on changed Python tests and production code where feasible.

## Documentation Plan

The behavior change is captured in this design note and the metadata prompt. No README change is needed because public request/response shape does not change.

## Rollout/Rollback Plan

Roll out as a normal code change. Rollback is to restore `_extract_keywords()` and the former `keywords` fields in text/notebook/inline reports if tag quality regresses in real traces.

## Open Questions

- Should schema profiles later expose optional controlled tag vocabularies for domain-specific seeding?
- Should no-LLM fallback tags include normalized file extensions as tags, or should fallback tags remain minimal?

## Decisions

### 2026-08-10 - Remove Code-Level Keyword Candidates

- **Decision:** Use the full-removal approach for production code and rely on LLM-generated tags when the prompt path is enabled.
- **Reason:** It directly satisfies issue #2 and avoids silently biasing the model with a stale hardcoded candidate set.
- **Alternatives Rejected:** Keeping `_extract_keywords` as evidence was rejected because it keeps the production code path tied to the fixed list. Domain-vocabulary seeding was deferred until schema profiles provide explicit vocabularies.
- **User Feedback:** The user asked to start work on issue #2.
- **Impact On Implementation:** `nodes.py`, `metadata_guide.md`, and focused metadata tests will change; no API schema changes are planned.

## User Feedback / Decisions

The user approved starting issue #2 implementation on 2026-08-10.

The user personally reviewed the live benchmark-generated tags on 2026-08-10 and said they work well.

## Implementation Notes

Implemented on 2026-08-10. The production metadata node no longer exposes parser-generated `keywords` evidence, `ckan_package.tags` is always accepted from the metadata guide even when the active schema profile uses `tag_string`, and focused five-fixture coverage exercises ODM/photogrammetry, hydrology/code, tabular, drone imagery, and NetCDF-style metadata without live LLM calls. `tests/test_metadata_tag_benchmark.py` also includes an opt-in live LLM tag-quality benchmark gated by `CKAN_AGENT_RUN_LIVE_TAG_BENCHMARK=1`; it prints generated tags with `pytest -s` and writes a JSON report for manual review.
