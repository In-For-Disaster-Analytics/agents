# iDSS wildfire slice: meeting themes over time, a literature corpus, and changing recommendations

**Status:** Approved v0.4 (2026-12-10). In progress:
- transcripts are found and have had contact details removed;
- the agent has drafted the problem statement;
- the private CKAN dataset and the first Formulation draft run are under way.
**Date:** 2026-12-10
**Parent architecture:** [iDSS Deep Agents integration](../../2026-12-09-idss-deep-agents-design.md)
**Builds on:** [capability registry slice](2026-12-09-idss-capability-registry.md) (Slice A implemented) and `scientific-dss-kag` issue #30, "Transcript layer: find what meetings assess, then pull method papers"
**Pauses:** the GMA 12 trial (Slice B of the registry spec). Its seven downloaded recordings are kept in `~/Documents/gma12-recordings/`.
**Relation to the parent's milestones:** this is an **experiment**, not the first execution slice. It sits alongside the parent's next milestone; it does not replace it.

**Terms used here**

| Term | Meaning |
|---|---|
| Marshall Fire corpus | Recordings and documents from the Marshall Fire (Boulder County, Colorado) recovery meetings, held in two private datasets on the TACC data catalog (CKAN) |
| DYNAMO | The model-integration apps (model catalog, planner and run manager) that run models and data steps as Tapis workflows on the development server ("MINT dev") |
| Sensemaking | The Semantic-Sensemaking analyses, run through DYNAMO: **formulation** (drafts a lexicon from a problem statement), **narrative frames** (finds recurring themes with embeddings), **dictionary scoring** (counts lexicon terms per document) |
| Lexicon | Groups of terms that stand for concepts, for example "housing recovery: rebuild, permit, temporary housing" |
| Tejas | TACC's hosted language-model service (Llama 3.3 70B), reached through an OpenAI-compatible interface |
| Vista model server | The user's own model server on TACC's Vista machine, used by narrative frames |
| OpenAlex | A free, open index of scholarly papers and their citations |
| Literature layer | Peer-reviewed papers in the scientific DSS evidence service, split into passages with stable IDs that can be cited |
| Phase | A span of dates set before analysis; one replay step per phase |
| Analysis type | A method with or without a model, for example "housing-loss survival analysis" or "debris-volume estimation". It is the evidence service's "scientific method" idea |
| Recommendation | An analysis type the agent proposes for an information need, with paper citations and the DYNAMO capability if one exists |
| Held | A recommendation that appears in at least 2 of the 3 repeat runs of a step |
| Redacted transcript | A transcript after names, addresses, phone numbers and emails are replaced, and after the user has reviewed it |

## Objective

Replay the Marshall Fire recovery meetings in date order. At each phase, have the iDSS agent recommend analysis types (and models where they exist) for what the community is discussing, based on peer-reviewed literature, and record how those recommendations change. Three parts follow a cheap first check:

0. **Step 0, the thin slice.** Before building anything, check that the pieces work end to end on a small scale: real transcripts exist and can be redacted, the agent finishes a run, the literature search route answers, and repeat runs agree with each other well enough to see change. Everything else is gated on this.
1. **Meeting themes over time.** Sensemaking of redacted transcripts with a lexicon frozen early, counted meeting by meeting, plus narrative frames as the corpus grows.
2. **Literature corpus.** A peer-reviewed layer on wildfire recovery methods in the evidence service, aimed at the meeting themes. Built under a companion spec in `scientific-dss-kag`.
3. **Recommendations through time.** At each phase the agent reads theme summaries, searches the literature, and recommends analysis types with citations. Changes between phases are measured against the noise of repeat runs.

## User need

The user wants to "analyze [the wildfire corpus] using the sense making. Then have a corpus that the agent can search to recommend models and analysis types". The corpus is peer-reviewed literature, not the transcripts. The user also wants to go "video by video as if we are going through time to see how recommendations change." This carries out `scientific-dss-kag` issue #30 and adds the iDSS recommendation step and the replay through time.

## Current code/system summary

Checked on 2026-12-10 unless marked otherwise.

**The Marshall Fire corpus** (`modflow-suite/marshall-fire-corpus/`, `SOURCES.csv`, 95 rows):
- **Recordings:** 63, dated 2021-12-30 to 2023-06-08. 32 MP4 videos from the Town of Superior and 31 audio files (m4a) from Boulder County channels and the source catalog.
- **Timing:** front-loaded. December 2021: 2; January 2022: 21; February: 15; March: 5; April: 5; May to October: 10 in all; 2023: 5. So 38 of 63 fall before March 2022.
- **Documents:** 32 (meeting materials, staff reports, notices, news pages printed to PDF), some dated as late as 2025. **Documents do not enter sensemaking in this design**; they are a source for the redaction name list only (see Part 1, step 2).
- **Where they are:** two private datasets in the `socio-sensing-disaster-recovery` organization, `marshall-fire-recovery-corpus-recordings` and `-documents`, licence "other-closed". Their terms: "working copies for research analysis… each file keeps the rights and terms of its original publisher."
- **Transcripts (found 2026-12-10):** DYNAMO run `3bc34862` (plan `444b2ce2`, the wildfire thread on MINT dev, 2026-12-07 to 08) transcribed all 63 recordings with Whisper large-v3: 60.8 hours, about 558,000 words, all 63 marked "ok". One JSON per recording (`text`, timestamped `chunks`, `duration_s`), **no speaker labels**. Repeated filler pieces ("Thank you.") make up at most 5% of any file's words. They are stored in the Tapis job archive on Lonestar6, and a local copy is in `.private/wildfire/run-3bc34862/`.
- **Earlier analyses on the raw transcripts:** the same run also did Dictionary scoring, Formulation draft and finish, narrative frames and a frame comparison, **on the whole corpus at once**. Narrative frames sent raw passages to the user's Vista model server (TACC-hosted). Because they mix all dates, these outputs cannot be used for the replay. They are kept locally only as a reference for a single pass that does not follow time order.

**The transcription step's output** (from its spec in `modflow-suite`, confirmed on the real files): speaker labels are off, so roles such as "resident" or "staff" cannot be assigned.

**Sensemaking on DYNAMO** (memory and catalog, 2026-12-04):
- Formulation draft and finish run as flows on MINT dev and have been used on the evidence service's paper cards.
- A "Documents" input takes a **collection**: one CKAN resource becomes one file. `create_flow_plan` cannot send collections, so collection plans are posted to the adapter's `/plans/flow` directly.
- Narrative frames sends passages to the user's Vista model server, using a stored credential. Dictionary scoring needs no credential.
- Semantic-Sensemaking reads `.json` transcripts; speaker turns are used if present.

**What issue #30's comment learned:** a drafted lexicon matched paper themes no better than chance, because its phrases rarely appear in the text. Recommended for transcripts: show each term's count in the review step; keep only terms found in at least two meetings; test semantic matching against exact matching.

**The evidence service** (`scientific-dss-kag`):
- Domains are built from a review paper and the papers it cites. Citation chasing through OpenAlex passed its check (recall 0.84 on one review, 0.53 on another).
- Full text is limited to free copies or user-supplied library copies, kept local and never committed. Last time only about 20% of chased references had free copies, so most papers will be abstract-only.
- **Search routes (checked in source by the architecture review):**
  - The deployed multi-project service (`service_api.py`, Tapis sign-in, project membership) has only: get a passage by ID, list sources, and `POST /domains/{id}/ask`. `/ask` retrieves **and** writes an answer with a model, and takes from a shared daily quota before searching.
  - The single-domain app (`api.py`) has `POST /retrieve`, but its model-backed modes refuse non-local callers, and it is not the deployed service.
  - **So no read-only, model-free search route exists for an agent today.** Part 2's companion spec must add one (see API/schema changes).
- Live database writes and merges are done by the user.

**The ontology** (`scientific-dss-kag/docs/ontology.md`): `DecisionProblem —needsInformation→ InformationNeed —addressedBy→ ScientificMethod —implementedBy→ ComputationalModel`. There is no separate "analysis type" class; an analysis type is a scientific method that may have no model.

**The DYNAMO catalog** (search, 2026-12-10): fire models are fire-behavior only (ELMFIRE, QUIC-Fire, and a Solar Park Fire setup of ELMFIRE). There are none for rebuilding, housing, insurance, debris or health. Most recommendations will be "analysis type, no model in the catalog".

**The capability registry** (Slice A, `idss-agent/src/idss_agent/registry/`): builder, overlays (including reviewed `serves` links), search, chain finding, plan checker and token scrubbing, all offline. 95 tests pass. No real build has been run yet.

**Existing private-file and redaction code in `idss-agent`:** `private.py` writes files `0600` inside a `0700` folder, rejects symlinks and writes atomically. `redact.py` removes **credentials only** (tokens, sign-in headers). **No name-removal code exists yet.**

## Proposed design

### Step 0 — The thin slice (gate for everything else)

Cheap checks, in this order. Each stops the work if it fails.

1. **Look at real transcripts locally. Done 2026-12-10** (see the corpus summary above). Only counts were inspected, never text: anything read in the conversation would leave TACC.
2. **Run the redaction on those 2 transcripts** (Part 1, step 2) and have the user read the output. Pass means zero names, addresses, phone numbers or emails found by the user.
3. **Check the search route** with one call against a small test domain: either the new search route if it exists by then, or `/ask` as a labelled fallback that counts against the budget.
4. **Agent on a hand-written summary.** The user (or I, from the user's review of the 2 transcripts) writes one theme summary of a few lines in roles only. The agent runs **3 times** on it against about 30 papers already in the evidence service. Measured: does each run finish with valid output; how many recommendations hold; tokens per run (tests whether 25,000 is enough). No sensemaking and no registry are needed.
5. **Null check.** Run the same summary 3 more times reworded (same content, different wording). The share of recommendations that differ between the two sets of 3 is the **noise floor**. Later "change" must exceed it.

If step 0.4 fails to produce a final answer in at least 2 of 3 runs, stop and revise the agent setup before anything else (the earlier authenticated trial failed to finish twice).

### Part 1 — Meeting themes over time

1. **Order and phases.**
   - Each recording gets a date from its file name and `SOURCES.csv`.
   - Counting is per meeting. Recommendation steps group meetings into **phases set before analysis**. Proposed:
     - P1, response: 2021-12-30 to 2022-01-15;
     - P2, early recovery: 2022-01-16 to 2022-02-28;
     - P3, rebuilding policy: 2022-03-01 to 2022-10-31;
     - P4, long-term: 2023.
   - The user confirms or changes the cut dates (Open question 6). A **sensitivity check with one alternative split is required**, not optional.
2. **Redaction, on this machine, before anything leaves it.**
   - **Raw transcripts never reach a model, DYNAMO, or any service.** They are read from wherever they are (Open question 1) onto this machine, redacted here, reviewed, and only then uploaded.
   - New module `idss_agent/wildfire/redact_names.py`. It uses no language model:
     - a **name list** built from speaker labels, the agendas and staff reports in the documents dataset, and public town and county staff pages;
     - **fuzzy matching** of that list, to catch speech-to-text misspellings and first-name-only mentions;
     - **patterns** for phone numbers, emails, street addresses and zip codes;
     - a **capitalized-word pass** that flags Title-Case words not in a dictionary or the name list, for the user to decide.
   - Every name becomes `[person]`. Phone numbers, emails, street addresses and Colorado zip codes become `[phone]`, `[email]`, `[address]` and `[zip]`. With no speaker labels there are no roles to assign. No name-to-label mapping is kept, so there is no key that could re-identify anyone. Long personal stories cannot be found without a model or speaker turns, so the user's review covers them.
   - **Built 2026-12-10:** `idss-trial wildfire candidates | redact | reviewed | status`. The first pass found 796 candidate words: 31 are pre-marked "keep" from `keep_terms.json` and 765 are left for the user. It replaced 46 phone numbers and 25 addresses. All 63 meetings are held until the user's review.
   - **The user reviews every P1 transcript and about 20% of later ones.** Any meeting with an unresolved flag is held back. Unreviewed meetings are not sent anywhere (fail closed).
   - The review files (`candidates.csv`, `names_extra.json`, `keep_extra.json`, `reviewed.json`, per-meeting flag files) are `0600` under `.private/wildfire/review/`, which must not sit in a synced folder (iCloud, Dropbox). They are deleted at the end of the work and never go to CKAN, git or a log.
   - Pass criterion: zero known names in output on the review set, plus tests for addresses and phone numbers.
3. **A new private CKAN dataset of redacted transcripts** (needed because DYNAMO collection inputs read one CKAN resource per file). Its own dry run and the user's approval come first. Settings:
   - organization `socio-sensing-disaster-recovery`, private, licence "other-closed";
   - description: "names removed, not guaranteed anonymous, research analysis only, no onward sharing";
   - resources named by date and meeting number only;
   - provenance: redaction module version and settings, and the source recording's ID. Never the mapping.
   - A guard in the plan builder refuses any sensemaking input that is not on this dataset's resource list.
4. **A lexicon frozen early.**
   - Formulation draft runs on **P1 only**. The problem statement is **drafted by the agent** from the P1 summaries (decided), and the draft is recorded with the run.
   - The user reviews the draft with each term's count shown. Terms found in fewer than two P1 meetings are dropped or reworded.
   - Formulation finish fixes the lexicon as **version 1**. Later phases are counted against it.
   - **New vocabulary** (frequent later, absent from version 1) is reported and **fed into the agent's inputs on equal footing with the counts**, so a response-phase lexicon does not make later themes look like they faded.
   - A version 2 lexicon may be made later, as a separate, recorded decision.
5. **Counts per meeting.** Dictionary scoring runs per meeting, giving term-group counts per meeting. **Per-role counts only if speaker labels exist**, and any count drawn from fewer than 5 speakers is merged or suppressed.
6. **Narrative frames on the growing corpus.** Frames run once per phase over everything up to the end of that phase. Matching to the previous phase uses a rule fixed before the run: **continuing** if at least 30% of its passages overlap with an earlier frame or the label embeddings are at least 0.8 similar; otherwise **new**; an earlier frame with no match is **faded**. The thresholds are recorded with the results.
7. **Hand coding: deferred.** The user decided step 0 and a first pass should show whether this can be done at all before any hand coding. Until hand coding is done, counts are reported as **unvalidated**. The plan below applies when it is picked up.
   - The user codes **8 meetings**: 2 from each phase where possible (P4 has 5 recordings), so at least 4 from P1 and P2 together. 2 of the 8 are re-coded after a week to check consistency.
   - **Agreement measure:** for each meeting and lexicon group, present or absent, by hand and by scoring. Agreement is Cohen's kappa per group across the 8 meetings. Counts are trusted for a group only if kappa reaches the level the user sets before seeing results (Open question 3; a common bar is 0.6).
   - Exact and semantic matching are both compared; the better one is kept.
   - Only groups that pass go into the agent's inputs.
8. **Output checks.** Every sensemaking output (frame labels, example passages, lexicon terms) is run through the same redaction check before it reaches the agent or the timeline. Example text in agent inputs is capped at 12 words per item. DYNAMO run artifacts are treated as private, run-owner only; where they live and how to delete them is written in the README.

### Part 2 — Literature corpus (companion spec in `scientific-dss-kag`)

Built under its own spec in that repository. This spec fixes only what Part 3 needs:

1. **Seed (decided):** OpenAlex searches built from the lexicon groups, then citation chasing.
   - **Excluded:** papers about the Marshall Fire itself, found by title, abstract or keywords ("Marshall Fire", or Superior and Louisville with "2021 fire"), plus a manual check of borderline cases.
   - All other papers are allowed whatever their date.
2. **Aim:** citation chasing and screening are aimed at the lexicon groups, new vocabulary and frames from Part 1.
3. **Full text:** free and user-supplied library copies only, local, never committed. Papers without full text are marked abstract-only.
4. **Publication dates** are recorded, but no date limit is applied (decided). Hindsight is controlled by excluding papers about the Marshall Fire itself.
5. **A read-only search route** (see API/schema changes).
6. **Result:** a `wildfire-recovery` domain. The user runs the database loads.

### Part 3 — Recommendations through time (`idss-agent`)

1. **Inputs at phase *t*:** the trusted counts, new vocabulary and frames up to the end of phase *t*, as summaries in roles only; the literature (full or date-limited); and, only if the first real registry build has been approved and run, the frozen registry snapshot. Without a snapshot, the capability list is left empty and marked "registry not used".
2. **Agent tools:** the registry tools from Slice A (if used); `search_literature(question, published_before?)`; `propose_recommendations(items)`.
3. **What a recommendation is** (so runs can be compared):
   - **Identity key:** (information need ID, analysis type ID). Both come from **closed, reviewed lists**:
     - information needs: one per trusted lexicon group or accepted frame, given a local ID;
     - analysis types: a small reviewed list in `idss-agent` (ID, label, method family, source passage IDs), using the same overlay-and-reviewer pattern as the registry's `serves` links, and linked to the evidence service's scientific-method IDs where they exist. The agent may propose a new analysis type, but it is counted as "unlisted" until the user reviews it.
   - **Body:** cited passages, each as an evidence link in the parent design's form (service, domain, source, passage ID, corpus version, review status "unreviewed"); zero or more capability IDs admitted only through a reviewed `serves` link (an empty list is the explicit "none in catalog" result); assumptions and gaps.
   - The shape is a proposed "selected method" on an information need, as in the parent design, so it can later become a decision revision without migration. Nothing is submitted or activated.
4. **Repeats, noise and baselines.**
   - Each phase runs **3 times** with frozen settings. A recommendation **holds** if its key appears in at least 2 of 3. The hold rule is an experiment measure, not a decision rule.
   - Report the **hold rate** before any change.
   - A change between phases counts only if it exceeds the **noise floor** from step 0.5.
   - **Fixed-themes baseline:** one extra set of runs uses P1 inputs at every phase (literature as in the main runs). Change seen there comes from noise or the literature, not the meetings.
5. **Recording change.** For each pair of phases: held recommendations added, dropped and re-ranked, each listed **alongside** the theme counts, new vocabulary or frames that shifted between those phases. This is co-occurrence, not cause. The agent's own stated reason is recorded and labelled as the model's account.
6. **Checks.** A machine check confirms every cited passage ID exists, was returned by a search in that run, and carries a corpus version; every capability ID is in the snapshot. A person reviews whether citations support their recommendations on 20 per phase.
7. **Output.** A timeline file, a **view derived from the run records**, never a store of its own. Per phase: themes, held recommendations with citations, changes beyond the noise floor, and catalog gaps (analysis types with no reviewed model link).
8. **Arms.** Deep Agents coordinator only. The plain-agent comparison is deferred.

**Where things live:** themes, counts and frames are derived from private transcripts and stay local in `.private/wildfire/`. Recommendations and change records are local files in the parent's object shapes. Phase themes become an information-need proposal in a decision only after a human accepts them. Nothing goes into the evidence service, which owns literature only.

### Limits (proposed; each needs approval)

- **Step 0:** 6 agent runs (3 plus 3 reworded), 10 turns, 8 searches, 25,000 reported tokens each.
- **Sensemaking:** 1 Formulation draft, 1 Formulation finish, 4 narrative-frames runs, and dictionary scoring (1 run if the flow reports per-document counts, otherwise 1 per meeting). Each run approved separately.
- **Agent, pilot:** P1 and P2, 3 repeats each, plus the fixed-themes baseline at P2: 9 runs. The pilot is read as a working check, **not as a trend**.
- **Agent, full:** P3 and P4 plus baselines: 9 more runs. 18 runs in all beyond step 0.
- **Ceilings:** 10 turns per run (the last 2 for writing only), 8 searches, 2,000 output tokens per call, 25,000 reported tokens per run (revised after step 0), 600,000 in total, recorded in a new ledger.

## Files likely affected

**`idss-agent/` (new):**
- `src/idss_agent/wildfire/redact_names.py` (name, address, phone and email removal; review queue)
- `src/idss_agent/wildfire/` (`phases.py`, `inputs.py`, `recommend.py`, `diff.py`, `timeline.py`)
- `src/idss_agent/literature.py` (read-only search wrapper)
- `registry/overlays/analysis_types.json` (reviewed list; starts empty)
- `tests/test_wildfire_*.py`, `tests/fixtures/wildfire/` (synthetic transcripts and phase inputs only)

**`idss-agent/` (changed):** `cli.py` (a `wildfire` command group), `README.md` (commands, privacy handling, where DYNAMO artifacts live and how to delete them), `.gitignore` (confirm `.private/`).

**Private and local only, never committed:** `.private/wildfire/` holding the mapping, raw-transcript working copies, themes, counts, frames and run outputs.

**`scientific-dss-kag`:** a companion spec for the `wildfire-recovery` domain and the search route, then code. The issue #30 items "transcript splitting by speaker turn" and "transcripts as their own layer" are **not** needed.

**`modflow-suite/Semantic-Sensemaking`:** none expected.

## API/schema changes

- **Evidence service (companion spec, blocker for Part 3):** `POST /domains/{id}/search`, project-member role, read-only, no answer generation and no model call. Body: `query`, `k`, optional `published_before`. Response per hit: passage ID, source ID, year, score, `full_text` or `abstract_only`; plus the corpus version and search mode. Counted separately from `/ask`. Until it exists, `/ask` is the labelled fallback and counts against the budget.
- **`idss-agent` local schemas:** phase definition, step input, information need, analysis type, recommendation item (with evidence links in the parent design's form), run result, change record. The timeline is derived.
- **CKAN:** one new private dataset (Part 1, step 3). No schema change.

## Data flow

```mermaid
flowchart LR
    subgraph LOCAL[This machine only]
      RAW[Raw transcripts] --> RED[Redact names, addresses, phones]
      RED --> REV[User review - fail closed]
    end
    REV --> CK[(Private CKAN dataset: redacted transcripts)]
    subgraph P1[Part 1 - meeting themes, DYNAMO]
      CK --> FD[Formulation draft on P1]
      FD --> LR[User reviews lexicon, counts shown]
      LR --> FF[Lexicon v1 frozen]
      FF --> DS[Dictionary scoring per meeting]
      CK --> NF[Narrative frames per phase]
      HC[Hand coding, 8 meetings] --> CHK{Kappa per group}
      DS --> CHK
    end
    subgraph P2[Part 2 - literature, scientific-dss-kag]
      SEED[Seed review or OpenAlex search] --> CC[Citation chasing + screening]
      CC --> LAY[(wildfire-recovery domain + search route)]
    end
    CHK --> OC[Output redaction check]
    NF --> OC
    OC --> ST[Phase inputs: summaries only]
    ST --> AG[Agent x3 + fixed-themes baseline]
    LAY --> AG
    REG[(Registry snapshot, optional)] --> AG
    AG --> REC[Recommendations keyed by need + analysis type]
    REC --> DIFF[Hold rates, changes above noise floor]
    DIFF --> TL[Timeline view]
```

## Risks and tradeoffs

- **Privacy (largest risk).** Transcripts name residents and staff, and speech-to-text garbles names, so a name list alone will miss some. Layers: local-only redaction, patterns, fuzzy matching, flagged words, user review with fail-closed holding, output checks, a 12-word cap on example text, suppression of small counts. Re-identification by role and date in a small community is still possible; coarse role labels and cut personal stories reduce it. **This is a new rule**: the earlier rule allowed published-paper passages to go to Tejas; transcript-derived text is personal data and needs the user's explicit approval (Open question 2). Whether the original publishers' terms allow a redacted derivative is unverified and may need the data owner or the review board.
- **The model may not finish.** The earlier trial failed to finish twice. Step 0 tests this before any build.
- **Noise mistaken for change.** Closed lists for recommendation keys, the noise floor, hold rates and the fixed-themes baseline address it. With 4 phases there are only 3 transitions; results are described, not claimed as a trend.
- **An early lexicon misses later topics.** New vocabulary and frames enter the inputs alongside counts; a version 2 lexicon is a recorded option.
- **The lexicon may not work on speech.** The paper test was at chance. Only groups passing the hand-coding check enter the inputs. If none pass, stop Part 3 and revise.
- **The phase split drives the story.** Dates are fixed in advance; the alternative-split check is required.
- **Thin literature.** About 20% free full text; most support will be abstract-only, and is marked so.
- **Hindsight.** With undated literature, recommendations can draw on papers written after the meetings. Open question 5 decides; the output says which.
- **Catalog gaps dominate.** Most themes have no DYNAMO model. The registry is optional for the pilot, and "none in catalog" is a finding.
- **Transcripts may not exist in usable form.** If they must be produced, Part 1 waits on DYNAMO's transcription step.
- **Cost.** Tejas usage is capped and piloted; sensemaking uses MINT dev compute and is approved run by run.

## Alternatives considered

- **Build the corpus from the transcripts.** Rejected by the user: the corpus is peer-reviewed literature.
- **Build all three parts, then test.** Rejected after review: step 0 tests the riskiest assumptions (transcripts, redaction, the model finishing, noise) for a few runs.
- **Draft the lexicon from all meetings.** Leaks later meetings into earlier steps. Rejected for the replay.
- **Run the agent per meeting.** 63 steps × 3 repeats is costly and noise would swamp signal. Per-phase is the default; counts stay per meeting.
- **Free-text recommendations compared by similarity.** Rejected: runs would rarely match. Closed lists make the hold rule well defined.
- **Redact with a language model.** Rejected: it would send raw text to a model first.
- **Add an "analysis type" class to the ontology now.** Deferred: an analysis type is a scientific method with no model, which already fits. Propose an ontology change only if three or more themes need it.
- **Have the agent read transcript passages directly.** Rejected: more personal text to models, and transcripts are never cited as evidence for a method.

## Test plan

1. **Phase assignment:** each recording falls in exactly one phase (unit tests on `SOURCES.csv`).
2. **Redaction:** synthetic transcripts with names (including misspelled and first-name-only), addresses, phone numbers and emails produce none of them; flagged words go to the review queue; an unreviewed meeting cannot be exported. The mapping file is `0600` under `.private`.
3. **Input guard:** a plan whose input is not on the redacted dataset's resource list is refused.
4. **Output check:** a frame label or example containing a listed name is caught; example text over 12 words is cut.
5. **No future leakage:** phase *t* inputs contain no meeting dated after phase *t* (property test).
6. **Hold rule, noise floor and change records:** synthetic runs with known overlaps give the expected held sets, and a change below the noise floor is not reported.
7. **Citation and capability checks:** an invented passage ID, a passage not returned by a search in that run, a missing corpus version, or a capability without a reviewed `serves` link each fails.
8. **Hand coding:** kappa per group on the 8 meetings; only passing groups reach the inputs.
9. **Step 0 and pilot reviews:** finish rate, hold rate, noise floor, tokens per run, and citation support on 20 items, reviewed by the user before going further.

## Documentation plan

- `idss-agent/README.md`: `wildfire` commands, the redaction and review procedure, where DYNAMO run artifacts live and how to delete them.
- A decision entry in the parent design (done for the pivot; another after step 0).
- A comment on `scientific-dss-kag` issue #30 linking this spec and the companion spec.
- DSO architecture docs change only if a service changes (the new search route would be one).

## Rollout/rollback plan

- **Order:** step 0 → user review → Part 1 redaction and CKAN dataset → hand coding → sensemaking runs → Part 2 (can start in parallel once the lexicon exists) → pilot → user review → full replay.
- **Each external action is approved separately:** creating the CKAN dataset and uploading (dry run first); each DYNAMO run; Tejas and Vista calls carrying transcript-derived text; evidence-service searches (read-only, but query text is checked for resident details); any later CKAN edit or delete.
- **No service is deployed** by this spec. The search route is deployed under the companion spec. Literature database loads are run by the user.
- **Rollback:** delete `.private/wildfire/` (including the mapping) and local outputs; delete the redacted CKAN dataset; request deletion of DYNAMO run artifacts; rotate the Vista model-server credential if it was used.

## Open questions

Answered on 2026-12-10:
1. Transcripts: found in DYNAMO run `3bc34862` (see above).
2. Privacy: approved. This covers the redaction approach with user review, sending redacted text to Tejas and the Vista server, and a private CKAN dataset of redacted transcripts.
3. Hand coding: deferred until step 0 shows the approach can work.
4. Seed: OpenAlex searches.
5. Literature: all papers, excluding those about the Marshall Fire.
6. Phases: the proposed dates are accepted for now.
7. Problem statement: drafted by the agent.
8. to 10. Sensemaking runs, agent limits and the registry build: approved. Each live run is still confirmed when it starts.

Still open:
- Which alternative phase split to use for the sensitivity check. I will propose one after the pilot.
- Whether the publishers' terms allow a redacted derivative in CKAN. The user approved creating the dataset; confirming the terms is left to the user.

## Decisions

### 2026-12-10 — Needs drive the literature; the agent works one need at a time; token ceiling raised to 1,000,000

- **Literature from the needs (user):** the phase's information needs decide which papers are collected. The agent drafts
  2-3 queries per need from the need and the approved lexicon terms (`idss-trial wildfire draft-queries`); OpenAlex
  search, Tejas screening against the need, download and a repository retry follow, and each round has its own folder.
  P1 added 169 papers; the domain holds 334 papers and 36,559 passages. The query pod's memory was raised from 3 GB to
  6 GB to hold them (user approved).
- **One need per run:** the all-needs run answered one need and stopped. `gate --by-need` runs the agent once per need
  in a fresh context. The code refuses a proposal until there have been 2 searches and 2 reads, and a required
  `plan_searches` step (meaning, phrasings, look-alikes to avoid) comes before any search. The plan is recorded. The
  need's approved lexicon terms are in the prompt.
- **Model:** Llama-3.3-70B cited the first hit and planned badly; for debris its avoid list excluded the useful
  other-disaster papers. gpt-oss-120b (TACC-hosted) planned correctly and read the right papers, but needs about 35,000
  tokens per need. Per-need cap: 40,000.
- **Ceiling (user, 2026-12-10):** the wildfire ledger ceiling is raised from 600,000 to 1,000,000 reported tokens, to
  rerun all of P1 with gpt-oss-120b and leave room for later phases. At the change, 422,878 tokens had been used. Paper
  screening (about 309,000 tokens through scientific-dss-kag's scripts) is not in this ledger.

### 2026-12-10 — Analyse the Marshall Fire corpus; pause GMA 12

- **Decision:** Make the Marshall Fire wildfire corpus the next iDSS use case. Pause the GMA 12 trial and keep its downloads.
- **Reason:** The user said the wildfire corpus is ready and should be analysed with sensemaking.
- **Alternatives rejected:** Finishing the GMA 12 CKAN upload first.
- **User feedback:** "actually we have a wildfire corpus already ready. We need to analyze it. using the sense making." Transcripts exist. All three sensemaking analyses. The corpus goes in an evidence-service domain. Pause GMA 12.
- **Impact on implementation:** This spec. The registry spec's Slice B is paused.

### 2026-12-10 — The searchable corpus is peer-reviewed literature

- **Decision:** The evidence-service domain is built from peer-reviewed literature aimed at the meeting themes. Transcripts feed sensemaking only and are never cited as evidence for a method.
- **Reason:** The user corrected the plan. It matches issue #30.
- **Alternatives rejected:** A domain built from transcript passages.
- **User feedback:** "no we need to build a corpus from peer reviewed literature."
- **Impact on implementation:** Part 2 is built in `scientific-dss-kag` under a companion spec.

### 2026-12-10 — Replay through time with the recommended defaults

- **Decision:** Replay in date order with no future leakage; lexicon frozen on P1 with new vocabulary flagged; counts per meeting, frames per phase on the growing corpus; recommendations per phase with 3 repeats and a 2-of-3 hold rule; literature date limit left to the user.
- **Reason:** The user asked to go "video by video as if we are going through time to see how recommendations change" and accepted the proposed defaults.
- **Alternatives rejected:** Agent runs per meeting; a lexicon drafted from all meetings.
- **User feedback:** "yes write the spec with those defaults."
- **Impact on implementation:** Part 1, Part 3 and the limits.

### 2026-12-10 — v0.2 changes from four reviews (proposed, not yet approved)

- **Decision:** Revise the draft after the spec-quality, skeptic, privacy and architecture reviews:
  - add step 0, a thin slice that gates everything else, with a noise floor from reworded repeats;
  - specify redaction (local only, no model, user review, fail closed), a new private CKAN dataset of redacted transcripts, an input guard and output checks;
  - drop per-role counts unless speaker labels exist;
  - key recommendations on (information need, analysis type) from closed, reviewed lists, shaped as the parent's selected-method proposals with its evidence-link form;
  - add a fixed-themes baseline and report change as co-occurrence, not cause;
  - require a model-free search route in the companion spec;
  - hand-code 8 meetings with kappa per group; make the phase sensitivity check required;
  - make the registry optional for the pilot; mark this an experiment beside the parent's milestones.
- **Reason:** The reviews found that the draft built all three parts before testing whether a change signal could exist; that redaction was unspecified and raw text's path was unclear; that the transcription step's output has no speaker roles by default; and that no agent-usable search route exists.
- **Alternatives rejected:** Keeping free-text recommendations; a two-phase pilot read as a trend; redaction with a language model.
- **User feedback:** Pending.
- **Impact on implementation:** Step 0, Part 1 steps 2–8, Part 3 steps 1–7, limits, files, API changes.

### 2026-12-10 — The user's answers; transcripts found

- **Decision:** v0.2 is approved, with these answers:
  - transcripts come from the earlier DYNAMO run;
  - privacy approach approved;
  - hand coding deferred;
  - OpenAlex seed;
  - all literature except papers about the Marshall Fire;
  - phases accepted;
  - the agent drafts the problem statement;
  - runs, limits and the registry build approved.
- **Reason:** The user wants to see whether the replay can work before doing a full process.
- **Alternatives rejected:** limiting literature by date; hand coding first; a problem statement written by a person.
- **User feedback:** "you'll have to look up transcriptions from a previous run. 2) yes 3) for now we are trying to set up the can this be done before we go through a full process. 4) lets search open alex to start. 5) all papers will be fine. Just not ones that are written about the marshal fire. 6) these are fine for now. 7) this should be done by the agent. I approve the rest"
- **Impact on implementation:**
  - Step 0.1 is done.
  - Redaction is built.
  - Names become `[person]` and no mapping is kept.
  - Counts are reported as unvalidated.
  - Part 2 seeds from OpenAlex with the Marshall Fire exclusion.

### 2026-12-10 — Public meetings: remove contact details only, keep names

- **Decision:**
  - Names are kept.
  - Only phone numbers, emails, street addresses and zip codes are removed, locally, with no model (`idss_agent/wildfire/redact_contacts.py`). The first pass removed 46 phone numbers and 25 addresses.
  - The name review sheet, the `[person]` replacement and the review gate were dropped and their code removed.
  - Outputs still carry summaries, not quotes.
  - I still never print transcript text into the conversation.
- **Reason:** 61 of 63 recordings were posted by the Town of Superior or on public YouTube channels; 2 came from Google Drive links in the source catalog. Speakers knew the meetings were public. The real risk is resurfacing personal stories in outputs, and summaries-only outputs already handle that.
- **Alternatives rejected:** full name review (765 words for the user) with fail-closed holding.
- **User feedback:** "Do we need to redact them if they are public forum videos?" then "yes switch it and keep going".
- **Impact on implementation:**
  - Part 1 steps 2 and 8 are simplified.
  - The CKAN dataset description says names are kept.
  - The two Google Drive recordings are treated the same as the rest.
  - The earlier whole-corpus analyses (run `3bc34862`) are not used anywhere; the user thinks they were likely wrong.

### 2026-12-10 — Phase subsets go to the flows as file lists

- **Decision:** One private CKAN dataset holds all 63 redacted transcripts. Each phase's plan passes only that phase's files as the collection (`/plans/flow`, `collections.<input>.resources`). Formulation draft uses flow `f4cb9cba` (it shows the model distinctive words and short excerpts), with the problem statement the agent drafted from the response-phase digest (1 Tejas call, 1,169 tokens).
- **Reason:** The adapter takes an explicit file list per collection, so no per-phase datasets are needed and no run can see later meetings.

### 2026-12-10 — First results: lexicon drafts miss speech; frames carry the theme signal

- **What ran:**
  - **Formulation draft on the response phase, twice.** Run `3df9ac97` used keyword grounding. Run `b1cf8f2c` used semantic grounding and the agent's statement without its concept list.
  - **Why the older flows can't be used.** Flows built on older step versions fail at startup. They download the library anonymously from `helpfultangent/Semantic-Sensemaking`, which is now private (404). Only the newer flows work (draft `435ee492`, frames `f894c2cc`).
- **Finding:**
  - Of the 117 drafted terms, 20 (keyword run) and 15 (semantic run) occur word for word in two or more response-phase meetings.
  - Nine groups are generic science fields with no matches.
  - Semantic grounding accepts terms at similarity 0.45 to 0.55, including phrases never said. That score does not separate real terms from invented ones.
  - This repeats issue #30's result on speech.
- **Decision:**
  - **Lexicon version 1:** the 29 terms (13 groups) from either draft that occur word for word in two or more response-phase meetings (`wildfire/lexicon.py`). Counts are exact and computed locally, the same as dictionary scoring, and marked unvalidated.
  - **New vocabulary** goes into the agent's inputs: per phase, words much more frequent than in the response phase and not in the lexicon.
  - **Narrative frames** per phase are the main theme signal: 4 cumulative runs, one after another.
- **Early signal:**
  - Lexicon rates fall in the rebuilding phase. Debris removal goes from 10.5 to 4.4 per 10,000 words.
  - New vocabulary marks each phase's topics:
    - **early recovery:** setbacks, fencing, footprint, research surveys;
    - **rebuilding:** accessory dwellings, energy code (passive, induction, heat pump, rebates);
    - **long term:** property-tax appeals, appraisal, small-business loans, duplication of benefits, criminal investigation.
- **Literature check (OpenAlex counts, read-only):**
  - 80 to 6,000 papers per theme query, and OpenAlex marks almost all of them open access.
  - 347 papers mention "Marshall Fire". The exclusion will also require Colorado, Boulder, Superior or Louisville.

### 2026-12-10 — Part 3 runner built; two choices beyond the spec (proposed, not yet approved)

- **A third tool, `read_passage`.** The search route returns passage IDs, titles and years but no text (the service's rule: text is fetched separately). The agent reads up to 12 passages a run, only ones a search in that run returned.
- **Citations must be read, not only returned.** Stricter than test plan item 7: a cited passage must have been returned by a search *and* read in the run. A proposal that fails is sent back with its problems, once.
- **Tools answer `limit_reached` instead of raising**, so a run that uses up its searches can still propose (the 2026-12-09 trial stopped twice this way). A run completes when a proposal is accepted.
- **Not yet:** `published_before` on search (the route does not take it), registry capability IDs (always empty, marked "registry not used"), the reworded null check (step 0.5).
- Code: `idss-agent/src/idss_agent/literature.py`, `wildfire/recommend.py`, `wildfire gate` in `wildfire/cli.py`; reviewed analysis types start empty in `registry/overlays/analysis_types.json`.

### 2026-12-10 — Step 0.4 summary approved

- The user approved the response-phase summary for the agent check (`.private/wildfire/summaries/P1.json`, local only). It was drafted from lexicon version 1 counts over the 15 response-phase meetings, in roles only, with no transcript text.
- Six information needs: debris and hazardous materials; air and water safety; damage assessment and insurance; financial assistance; rebuilding and building codes; shelter and mental health support. Groups that name people or emergency work (community members, decision makers, firefighting, containment, missing persons) were left out.

### 2026-12-10 — Lexicon version 2: the agent groups the meetings' own words (proposed, awaiting review)

- **Why:** the draft step's model sees only the problem statement (the meetings only filter its terms), so version 1 missed what people said: "insurance" 329 times vs 15 lexicon hits; FEMA, permit, gas, power absent.
- **How:** `idss-trial wildfire revise-lexicon` (one Tejas call per pass; 2,545 and 3,398 tokens). The agent gets the problem statement, version 1, and the phase's most specific words and two-word phrases with counts (ranked by times said, weighted down by how many of all 63 meetings use them; near-universal words and meeting talk dropped). Code rejects any term not in those lists. Claude then suggested keep/drop/add edits in the review sheet (marked in its `note` column).
- **Result:** 10 groups. Rates per 10,000 words across the four phases: insurance 41 / 11 / 14 / 20, debris 35 / 30 / 13 / 3, federal and financial aid 20 / 9 / 3 / 12, utilities 6.5 / 1.3 / 5 / 8.4, shelter and food 4.1 / 0.3 / 0.5 / 0.
- **Response-phase summary redrafted** from version 2 with 8 information needs (insurance, debris, aid, health hazards, rebuilding, housing, utilities, shelter and care); the version-1 draft is kept as `P1-v1.json`.
- **Approved by the user (2026-12-10):** version 2 edits and the redrafted summary. The agent check runs on it once the ingest is done.
- **Correction:** an earlier entry said the draft flow "shows the model distinctive words and short excerpts". It does not; the problem-statement step does.

## User feedback / decisions

Approved 2026-12-10 (see the last decision). Done:
- transcripts downloaded to the private folder;
- redaction tool built and run once;
- 102 tests pass.

Nothing has been sent to a model and no external write has been made. Next: the user reviews the candidate sheet.
