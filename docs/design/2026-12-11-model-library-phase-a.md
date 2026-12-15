# Model library, Phase A: one chain end to end (debris → population dislocation) on ls6

Status: Draft, 2026-12-11. Tier: Major. Parent: `docs/design/2026-12-11-dso-model-library.md` (phases A-D).

## Goal and success

**Goal:** prove the whole path once, with two models and one chain, before building the library framework:
agent need → analysis type → registered DYNAMO model → flow → run on Marshall Fire data on `ls6`.

**Success (all must hold):**
1. Model 1 (debris volume) runs as a Tapis job on `ls6` on the Marshall Fire survey area and reproduces the current
   result: 54 burned and 57 standing buildings, total debris volume within ±5% of `lidar_result.json`.
2. Model 2 (IN-CORE population dislocation) runs on `ls6` on model 1's output plus census-derived inputs and writes a
   block-group dislocation table; dislocated households are no more than the households in burned buildings.
3. Both are in the DYNAMO catalog with input slots, output files, units and formats, and as pipeline steps bound to
   their Tapis apps. Nothing hand-joins them: starting from the target variable (households dislocated), DYNAMO's
   proposals find the dislocation step, then the debris step for its building-damage input; the flow built from
   those answers passes `/flows/check`, and one approved run of it through the SVO adapter completes.
   (Revised 2026-12-12, user: link them through the problem formulation, not a registered flow.)
4. The agent's recommendation for the debris and housing needs carries the two capability IDs.

## Non-goals

Validating the models for wildfire use; any other IN-CORE analysis; the shared runner and `register.py` generality
(Phase B); papers' models (Phase C); CSDMS (Phase D); publishing outputs to CKAN; deleting catalog entries.

## Design

### Repository (new; name still open: `wmobley/dso-model-library` proposed)

```
models/debris-volume/        Dockerfile, app.json, run.sh, model.yaml, src/, tests/ (synthetic rasters)
models/incore-dislocation/   Dockerfile, app.json, run.sh, model.yaml, tests/ (synthetic tables)
tools/register.py            reads model.yaml; dry run prints every catalog call; --apply writes, logs created ids
.github/workflows/           one build per model, path-filtered
```

`model.yaml` carries: label, description (what the model was built for, and that it is not validated for wildfire
recovery), version, license, upstream source and commit, **readiness** (`description-only`, `runs-on-sample`,
`runs-on-marshall-fire`), and per input/output: standard variable, unit, format, `app_input_name` (inputs) or
`archived_file` (outputs).

### Model 1: post-fire debris volume (our code)

Refactor `.private/wildfire/figures/scripts/debris.py` (and `ept_fetch.py`) into a command-line tool:
- **Inputs:** post-fire surface model (GeoTIFF, from the drone survey); pre-fire ground and surface (GeoTIFF, built
  from USGS 3DEP lidar); optional building footprints (GeoJSON).
- **Parameters:** vertical offset between the surveys (estimated from stable ground when not given; today it is a
  hard-coded 17.63 m), footprint size limits.
- **Outputs:** `buildings.geojson` (id, status burned/standing/unclear, footprint m², debris volume m³), `summary.json`.
- Runs on `ls6` as a Tapis job (container, Apptainer), queue `vm-small` like pygeoflood.

### Model 2: IN-CORE population dislocation

A wrapper around `pyincore` (MPL-2.0, pinned commit) that runs housing unit allocation, then population dislocation:
- **Inputs:** `buildings.geojson` from model 1 (burned → complete damage, standing → none, unclear → excluded and
  counted); housing unit inventory; address point inventory; block group data; value loss parameters.
- **Output:** block-group dislocation table (CSV).
- **Input sources: the open item.** The last four come from the Census through IN-CORE's tools or its data service.
  Step A1 below checks whether they can be built for the Marshall Fire block groups without an account. If not,
  Phase A stops there and asks.

### Chain

Each model is registered as a Tapis-job pipeline step; a flow joins model 1's `buildings.geojson` to model 2's
building-damage input. Model 2 reads model 1's format directly, so no conversion step is needed. `/flows/check` must
pass before the run.

### Agent side

`analysis_types.json` gets two entries (debris volume; displacement and temporary housing demand). The link from
analysis type to capability uses the registry's existing shape (relation and status checked by `build.py`); the
change needed to reference analysis types is listed in step A6 for review.

## Steps and approvals

| Step | Work | External write? |
|---|---|---|
| A1 | Check IN-CORE inputs for the Marshall Fire block groups (Census, IN-CORE data service, anonymous or not) | reads only |
| A2 | Repository locally: model 1 refactor + tests reproducing 54/57 and the volume; model 2 wrapper + synthetic tests | no |
| A3 | Create the GitHub repository and push | **approval** |
| A4 | Build images in CI and publish to ghcr (public) | **approval** |
| A5 | Register two Tapis apps on `ls6`; one test job each | **approval** |
| A6 | `register.py` dry run (standard variables, models, pipeline steps; no flow), then apply, model 1 first | **approval** each |
| A7 | From the target variable, build the flow from `propose_for_flow` answers, check it, and one Marshall Fire run through the SVO adapter | **approval** |
| A8 | Agent side: two analysis types and links; one gate run in which the agent composes the chain itself from the debris and housing needs (propose, check, plan), with no flow given to it | approval for the gate run (tokens) |

## Security controls (from the 2026-12-11 security review)

- Upstream code pinned by commit SHA or package hash; base images by digest; build from source.
- Images scanned (Trivy) before publish; digest recorded in `model.yaml` and referenced by the Tapis app.
- CI: `contents: read` by default; `packages: write` only in the publish job on `main`; no Tapis or DYNAMO secrets;
  actions pinned by SHA; no secrets for pull requests from forks.
- Containers get only job inputs and the output folder; no home directory, no tokens in the environment; no network
  except what a model needs (model 1: none; model 2: none at run time, inputs staged).
- No inline-Python (`tapis_function`) wrappers.
- `register.py`: read-first diff, never updates entries it did not create, model 1 as a canary, a manifest of created
  ids kept for rollback; catalog writes enabled only for the apply session.
- Fixtures synthetic or public only. Marshall Fire drone data, lidar products and any household-level data never go
  into the repository or an image; they stay on `ls6` scratch. A CI check blocks large or unlisted files.
- `pyincore` keeps its MPL notice; each image has a NOTICE file.

## Test plan

- Model 1: synthetic rasters with known buildings (unit tests); on `ls6`, the Marshall Fire run must give 54/57 and
  ±5% volume.
- Model 2: synthetic tables (unit tests); on `ls6`, the bound on dislocated households.
- `register.py`: dry-run output compared with `model.yaml`; after apply, `get_model_configuration` matches.
- Flow check passes; the SVO adapter run finishes with both outputs archived.

## Risks

- **IN-CORE inputs** may need an account or work to build from the Census (step A1 decides).
- **Small area:** the survey covers about 113 pre-fire buildings, so block-group results are a demonstration.
- **Drone data license** (DesignSafe) is still unchecked: outputs stay private until it is.
- **Rollback:** the catalog has no delete tool; who can remove entries is still open.

## Open questions

1. ~~Repository name and owner~~ — In-For-Disaster-Analytics/dso-model-library, MIT (2026-12-11).
2. Catalog admin for rollback (blocks A6).
3. IN-CORE data service account, if A1 finds one is needed (blocks model 2).

## Decisions

### 2026-12-11 (user)

- CSDMS stays in scope as the last wave (Phase D), labelled catalog breadth.
- Start with Phase A (one chain end to end), heavy models on `ls6`.

### 2026-12-11 (A1 and A2 results, Claude; local only, nothing pushed or registered)

- **A1: no IN-CORE account needed to run model 2.** pyincore 1.23.0 runs offline (`IncoreClient(offline=True)`,
  `Dataset.from_file`). Inputs from public sources: Census blocks (TIGER); housing unit inventory from pyncoda
  (`npr99/intersect-community-data`, MPL-2.0, 2010 Census); block group data from pyincore-data `CensusUtil`.
  **Still open:** the value loss table (Bai, Hueste and Gardoni 2009) is only on IN-CORE's data service (sign-in
  returns 401) or must be transcribed from the paper; open question 3 narrows to this one small table.
- **A2: repository built locally** at `~/Documents/Github/dso-model-library` (git initialised, no remote).
  - Model 1 now needs a building mask (pre-fire building raster, e.g. lidar class 6, or footprints GeoJSON), not
    optional footprints: classification starts from pre-fire buildings.
  - Model 1 on the Marshall Fire data (local, and in its container with no network): 54 burned (same), 54 standing
    + 3 unclear (original 57 standing), burned pre-fire volume 63,792 m³ on true 0.2505 m² cells (63,677 at the
    original's 0.25 m²; original 63,678). The 3 differ because the original shifted grids with wrap-around and a
    different resampling; one is at 2.98 m against the 3 m cutoff, two at the smallest house size. Success
    criterion "54/57" should read "54 burned; standing 57 ± 3 with differences listed" — for the user to confirm.
  - Vertical offset is now estimated from open ground: 17.59 m (hand-set was 17.63 m), same counts.
  - Model 2: synthetic tests pass locally and in the container (no network, non-root). pyincore writes caches under
    HOME, so `run.sh` sets HOME inside the job; A5 should also try Apptainer `--no-home`.
  - pyincore imports `requests` without declaring it; the lock lists it. Its PopulationDislocation spec spells the
    value-loss type `incore:valuLossParam`. Without a `bgid` column it reads the 15-digit block id as the block
    group id; the wrapper adds `bgid = blockid // 1000`.
  - Both images build for linux/amd64 from python:3.12-slim pinned by digest, all Python packages pinned by hash.
- **Orthophoto check of model 1 (Claude, by eye, 2026-12-11; not checked by a person):** the lidar "building"
  class includes trees. Burned list: ids 24, 164, 275 are trees (2,302 m³ of the 63,792 m³), id 46 is two houses.
  Standing list: id 440 is trees, id 288 is a burned house with walls and chimney still up (mean 3.9 m), id 226 is
  two houses; other outlines appear to span two houses (not checked one by one). Unclear: 198 is a standing house,
  8 and 211 are trees. So the original 54/57 was not ground truth either. Proposed fix: give model 1 public building
  footprints (`--footprints`) instead of the lidar class, and catch "walls still standing" burned houses with a
  roof-cover test. Value-loss table: not publicly readable (IN-CORE dataset 60354810e379f22e16560dbd needs sign-in;
  paper paywalled; ResearchGate copy refuses automated reads); waiting on the paper.
- **2026-12-11 (user): use Microsoft building footprints; type in Bai et al. 2009 (user supplied the paper).**
  - Value loss table built from Bai, Hueste and Gardoni (2009) Table 9 (p. 1158): ranges 0–1, 1–30, 30–80,
    80–100 %; Beta shape alpha = beta = 2.625 for every state, derived by matching the paper's mean (midpoint) and
    standard deviation (0.2 × range); a test checks the file reproduces Table 9. Built into model 2 as the default
    (`params/value_loss_bai2009.csv`, provenance in `params/README.md`). The user noted these are earthquake
    structural damage factors; with them IN-CORE gives a household in a burned single-family house about a 77 %
    chance of dislocation, so the "all households in burned houses" upper bound stays the headline figure.
  - Model 1 with Microsoft US Building Footprints (ODbL, 133 in the survey area, 2018–2019 imagery, pre-fire) and a
    new rule (standing also needs ≥ 50 % of pre-fire roof cells within 1 m of their pre-fire height): 51 burned,
    59 standing, 5 unclear. Orthophoto check by Claude: all burned and standing labels right; unclear = 3 burned
    houses with walls up + 2 standing houses at the warped survey edge. Footprints are now the preferred input.
    Proposed success criterion: no wrong burned/standing labels in the orthophoto check; unclear listed.
- **2026-12-11 (user): criterion accepted; A3 done.** Success criterion for model 1 is now "no wrong burned or
  standing labels in an orthophoto check, unclear houses listed". Repository created as
  `In-For-Disaster-Analytics/dso-model-library` (public, MIT, branch `main`, first commit 6c2cf67). Image names
  moved to `ghcr.io/in-for-disaster-analytics/...`.
- **2026-12-11 (user approved): A4 done.** CI in `.github/workflows/`: build for linux/amd64, run each model's tests
  inside its image with no network, scan with Trivy 0.77.0 (official image pinned by digest, used instead of the
  trivy GitHub Action) failing on fixable critical/high findings, then on `main` a separate `packages: write` job
  pushes the exact scanned image. Actions pinned by commit; default permissions empty; `repo-checks` blocks files
  over 1 MB and data formats. The pinned python:3.12-slim had 9 fixable high Debian findings, so images now run
  `apt-get upgrade` at build. Published (public, linked to the repo, anonymous pull checked):
  `ghcr.io/in-for-disaster-analytics/dso-debris-volume@sha256:ca1e73d9…f8ef` and
  `ghcr.io/in-for-disaster-analytics/dso-incore-dislocation@sha256:66875be7…decd` (commit 45f925f); digests
  recorded in `app.json` and `model.yaml` (commit 6ad2928).
- **2026-12-11 (user approved): A5 done.** Apps `dso-debris-volume` and `dso-incore-dislocation` v0.1.0 registered
  on the portals tenant for `ls6` (commit c0831d0). Allocation PT2050-DataX (BCS24008 is Vista-only; recent DSO ls6
  jobs use PT2050-DataX). Findings: vm-small VMs do not report x86-64-v2, which numpy ≥ 2.4 (required by pyincore
  1.23.0) needs, so both apps default to `normal`; Tapis caps image references at 128 characters, so apps use tag
  `sha-45f925f` and `model.yaml` keeps the digest; `--no-home` confirmed in the job scripts; outputs are archived at
  the archive root. Test jobs (development queue): debris-volume edb8ed84 on the Marshall Fire survey = 51 / 59 / 5,
  56,335 m³, offset 17.589 m (same as local); incore-dislocation 68398f38 on synthetic tables = same as local.
  Inputs staged at `/scratch/06659/wmobley/dso-model-library/a5/` (scratch is purged by TACC over time).

### 2026-12-12 (A6 dry run, Claude; nothing written to the catalog)

- **`register.py` emits the calls, the DYNAMO tool server makes them.** It writes one JSON file per call (17 in
  order: 12 new standard variables, 1 existing checked, 2 pipeline steps, flow check, flow) and sends nothing. The
  writes go through the tool server's gated `create_standard_variable`, `create_etl_piece`, `check_etl_flow` and
  `create_etl_flow`, so there is no `--apply` and no second write path (deviation from the design above).
- `pre_ground` reuses the catalog's `land_surface__elevation`; no other catalog variable fits, so 12 are new,
  defined once in `registry/standard_variables.yaml`. All 12 dry-run clean; no id clashes; both configuration ids free.
- `create_etl_piece` creates the model, version and configuration in one call, so "models, configurations,
  pipeline steps" are one call per model.
- Model 1's piece dry run stops at validation until its 6 new variables exist (expected). The flow calls need the
  pieces' ids, so they can only be dry-run after the pieces are created.
- **Two gaps the tool server reports:** (1) the link from each input/output to its standard variable cannot be set
  through the catalog's API and has to be applied server-side by someone with catalog database access;
  (2) only flows can be deleted by their owner; variables, models and pieces need an admin. Both need the same
  person as open question 2.
- The tool server is running with catalog writes off (`live_writes_enabled: false`); apply needs it restarted with
  `DYNAMO_ENABLE_CATALOG_WRITES=1` for the apply session only.

### 2026-12-12 (A6 apply, user approved steps 1-4; the user is the catalog admin)

- **Created:** 12 standard variables; both models (model, version, 7 input/output specs, 7 presentations,
  configuration each: `post-fire-debris-volume-cfg`, `household-dislocation-in-core-cfg`). The 14 presentation →
  standard variable links were set by the owner's GraphQL update (no admin needed). Ids are in
  `registry/manifest.json` for rollback.
- **Catalog behind its code:** the deployed catalog refuses `tapis_app_id` and `tapis_app_version` for signed-in
  users on create and on update (`field ... not found in ..._insert_input / _set_input`), though the column exists
  and `modflow-suite/monorepo/graphql_engine/metadata/tables.yaml` grants it. The first model 1 attempt failed at the
  configuration after 23 objects; the re-run reused them. `register.py` now creates with `create_model` and lists the
  binding as `then_bind_tapis_app`; the admin sets it.
- New configurations have no `owner_username` (the catalog's REST create does not record one).
- **Step 4 blocked:** without `tapis_app_id` the adapter would load each model as a code-less inline step, and
  `check_etl_flow` reports both steps not visible. Flow check and create wait for the admin binding and an adapter
  catalog sync.

### 2026-12-12 (pipeline steps without an admin; Claude, after reading the monorepo)

- Correction: the catalog's own metadata gives signed-in users only read access to a configuration's
  `tapis_app_id`; the admin step is by design (svo-adapter design 2026-07-02), not a stale deployment.
- The adapter (monorepo `develop`, live) runs a catalog **ETL process with `runtime_kind: tapis_app`** as a flow
  step: it submits the app's job, waits, and hands on each output from the job's archive by the file name in its
  output contract (`schema_requirement_json.archived_file`). Users may create these (insert permission on
  `modelcatalog_etl_process`). Layout follows `svo-adapter-service/scripts/register_existing_etl_pieces.to_object`
  and `examples/transcribe_recordings_piece.json`. Such a step runs for its owner; for others an admin approves
  its app (`PUT /transform-specs/{id}/app-approval`).
- So each model is registered twice: `create_model` (the catalog entry, done) and a pipeline step
  `etl/dso-debris-volume`, `etl/dso-incore-dislocation` (private, owner-run), which the flow names.
- The DYNAMO tool server had no tool for this; added `create_etl_app_piece` on branch `feat/dynamo-app-piece`
  (worktree `modflow-suite/mcp-suite.worktrees/dynamo-app-piece`, from origin/main), 15 new tests, full suite
  177 passed. Not pushed; the running server still uses `dynamo-main`.
- Steps leave out the app's optional inputs a flow never supplies (`pre_buildings`, `value_loss`; `in_flow: false`
  in model.yaml): the adapter refuses a step whose app file input is linked to nothing.
- Both steps dry-run valid. Open: the two configurations carry an image but no Tapis app, so the adapter's sync may
  list them as code-less steps; clearing `has_software_image` on them (owner may) would avoid it.

### 2026-12-12 (steps created, PR opened; user approved)

- Created `etl/dso-debris-volume` and `etl/dso-incore-dislocation` (private, owner wmobley), added to
  `registry/manifest.json` (removable by the owner with `delete_etl_function_piece`).
- The adapter synced both at once; `check_etl_flow` on the two-step flow returned `ok: true` (step 2's
  `buildings` from step 1's `buildings.geojson`). The flow itself is not created yet.
- Tool server PR: In-For-Disaster-Analytics/mcp-suite#15 (`create_etl_app_piece`).

### 2026-12-12 (user: compose from the problem, not a registered flow)

- The user asked whether the point is to link the models through a problem formulation without a flow. Agreed:
  `register.py` no longer plans a flow; it registers standard variables, catalog models and pipeline steps only.
- Live, read-only: the adapter's `/flows/propose` given only the target `household__dislocation_count` returned the
  `dso-incore-dislocation` step and its four needs; asked for `building__post-fire_damage_status`, it returned
  `dso-debris-volume`. The shared standard variable is the link.
- Today a run is still planned from a stored flow (or a graph of flows); the flow is what the runner builds from the
  proposals, not something registered in advance.
- Added the read-only `propose_for_flow` tool to the DYNAMO MCP server (mcp-suite#15; 187 tests pass).
- Still missing for a full composition: the survey, lidar and Census files are not registered as DYNAMO datasets,
  so every leaf need shows "not met" and no provider.

### 2026-12-12 (catalog lookup, CKAN inputs, toolkit decision)

- **CKAN import resolves names through the catalog.** The adapter's CKAN import now matches resource variable names
  against catalog standard-variable labels, after the hand-kept table (mintproject/mint#560, merged and deployed to
  the dev adapter). Tool-server PR In-For-Disaster-Analytics/mcp-suite#15 (`create_etl_app_piece`,
  `propose_for_flow`) merged.
- **Model 1 inputs are in CKAN and imported** (user approved): three public `mint_dataset` records in
  Socio-Sensing Disaster Recovery: post-fire surface (link to WebODM, ODC-BY, GEER credit), 3DEP pre-fire ground and
  surface grids (uploaded, public domain), Microsoft footprints subset (uploaded, ODbL). Import into the dev adapter:
  4 data objects, no warnings. `propose_for_flow` for building damage status lists one matching dataset for each of
  the debris step's four inputs. The `mint_dataset` type drops the `spatial` field.
- **Composition is two-level.** Asking for household dislocation does not list the debris step as a source of its
  buildings input (propose chains only single-input steps); the agent asks again for the buildings variable.
- **Census inputs wait for a shared geospatial toolkit** (user decision). Census data is stored at the scale it is
  published (national or per state) and cut to the study area by toolkit steps the agent composes, not made by hand.
  The toolkit is one library in `mcp-suite/servers/geo`, used by the Geo Actor (preparation by hand) and as DYNAMO
  steps, covering most of geopandas (at least cut to an area, reproject, join by location, sum by area). Spec:
  `docs/design/2026-12-12-geospatial-toolkit.md`. A7 and A8 wait for it. Rejected: hand-made Boulder County inputs
  as a stopgap; expanding only the Geo Actor (an Abaco actor cannot be a step in a run).

### 2026-12-14 (housing units from Census counts; user decision, Claude proposed)

- **The housing-unit inventory is built directly from 2020 Census counts, not with pyncoda.** The dislocation model
  reads `huid`, `blockid`, `ownershp`, `vacancy`, `numprec`, a single-family flag and the block-group `pblackbg` and
  `phispbg`. It reads no per-home race, Hispanic origin or income, and that is most of pyncoda's work.
- **Housing units:** block-level H12 (owner or renter × household size) and H5 (vacancy type) become one row per home,
  through a new toolkit operation, `expand_counts`.
- **Block-group shares:** P9, using IN-CORE's own definition: non-Hispanic Black alone, and Hispanic of any race, each
  over total population.
- **Details:** `docs/design/2026-12-12-geospatial-toolkit.md` section 11.
- **Checked:** Boulder County's blocks give 140,848 homes (132,551 occupied, 8,297 vacant), equal to the county total.
- **Known simplification:** a household of 7 or more people counts as 7 (0.8% of Boulder County's occupied homes).
- **Removed from the Phase A path:** pyncoda, a Census key at run time, and internet access from ls6.
- **Kept:** pyncoda's approval stands for later models that need race, Hispanic origin or income per home.
- **Found while testing on ls6:** `dso-debris-volume` and `dso-incore-dislocation` set no allocation (`-A`). Jobs from
  an account with several ls6 projects fail at submission ("You have multiple projects to charge to"). Add the
  allocation to both apps before A7 (Tapis app update, approval).

### 2026-12-14 (rollout steps 1-5; user approved "do 1-5")

- **Allocation (step 5):** `dso-debris-volume` and `dso-incore-dislocation` 0.1.0 now charge `-A PT2050-DataX` (live
  Tapis apps patched). This is the same fixed allocation the DSO modflow app uses. The matching `app.json` edits in
  dso-model-library are not committed.
- **Census files (step 3):** two public CKAN `mint_dataset` records in socio-sensing-disaster-recovery:
  - `colorado-census-blocks-2020-housing-counts`: 140,345 blocks, 160 MB GeoParquet, tagged `census_block__boundary`.
    Its H12/H5 counts total 2,491,404 homes, equal to Colorado's H1.
  - `colorado-census-block-groups-2020-demographic-shares`: 4,058 block groups, tagged
    `census_block_group__demographic_shares`.

  Both were built with the toolkit's `join_by_attribute` and imported into DYNAMO (6 upserted, 0 deleted);
  `find_datasets` lists both. Read over HTTP from CKAN, the survey area cost 3.8 MB of the 160 MB file and gave 7
  blocks, which expand to 314 homes. This finishes probe (b).
- **Actor (step 1):** `dso-geo-toolkit` (`RxreVbpklXRlr`) runs image `sha-4f58345`, with no Abaco limits (user
  decision). Smoke test: cut the survey area from the CKAN file and upload GeoJSON to an ls6 run folder in 16 s;
  the file was read back with 7 features. This confirms the Tapis Files upload form.
- **Adapter (step 2):** `SVO_ADAPTER_GEO_TOOLKIT_ACTOR_ID` was set by hand on pod `mintdevsvo`; the SVO runtime sync
  keeps keys it does not manage. The pod restarted at 18:10Z and is healthy.
- **Steps (step 4):** blocked. `POST /transform-specs` drops `constants` (the `TransformSpecIn` field is missing; a
  #561 bug). The fix and a test are on local branch `fix/transform-spec-constants`; pushing it awaits approval.
  The three registrations are written and dry-run: cut blocks (parquet → GeoJSON), cut block-group shares
  (parquet → CSV), and expand housing units (GeoJSON → CSV).
- **Risk found:** the groundwater actor `dso-geo-gdal` (`z8LGLpm7lVqrK`) uses `gdal-actor:latest`, which now points
  to the main build. Main lacks `eac4ad0` (older drain-label support in groundwater budget files). Pin that actor,
  or merge `eac4ad0` into main.

### 2026-12-15 (A7 and A8 results; Phase A status; Claude)

- **A7 done (2026-12-14):** the 5-step flow (debris volume, cut census blocks, expand housing units, cut block-group
  shares, IN-CORE dislocation) was built from DYNAMO's answers, passed `/flows/check` and ran through the SVO adapter
  (debris job `986d50bd`, dislocation job `8f703696`).
- **A8 done:** the agent (gpt-oss-120b) composed the same 5 steps from the debris and housing needs with no flow given
  to it. Two successful runs; both runs' four output files are byte-identical to A7's.
  - First run 745,336 tokens; it failed once with "STUDY_AREA must be a JSON dict" and resubmitted.
  - Fixes since then: `study_area` declared as a required object on the three toolkit steps and checked at submit
    (monorepo #568); search answers shortened (mcp-suite #23); read limits counted per helper task and used-up tools
    hidden (agents #9); run ceiling 4,200,000 tokens.
  - Rerun `20261215T034817Z-0d732ebc`: 429,631 tokens (scout 207,687, build 185,273, 33 model turns), no failed
    submit, judge: same steps as the reference, flow check passed. Ledger 3,566,559 of 4,200,000.
  - The post-fire elevation file (550 MB) now lives on CKAN (resource `2115e883`, sha256 checked) instead of WebODM.
- **Criterion 4 (met, see below):** `registry/overlays/analysis_types.json` gains `debris-volume-estimation` →
  `model:mint/post-fire-debris-volume-cfg` and `temporary-housing-demand-estimation` →
  `model:mint/household-dislocation-in-core-cfg`, reviewed by the user (wmobley, 2026-12-15). A recommendation of a
  reviewed type copies that type's model IDs from the list; the agent never supplies them. The registry's live model
  search now includes "debris volume" and "household dislocation" so snapshots contain both models.
  - Gate run `20261215T120251Z-d9c68683` (P1 summary, by need, gpt-oss-120b, 77,503 tokens): **debris met** — the
    agent chose `debris-volume-estimation` with 2 read citations and the record carries
    `model:mint/post-fire-debris-volume-cfg`.
  - **Housing not met:** the housing run stopped at the per-need limit of 40,000 tokens (41,463; 2 searches, 4 reads,
    one proposal refused as too early, none accepted). A retry (`20261215T120537Z-8a55ba37`) used exactly the same
    tokens and stopped the same way. Earlier P1 housing runs finished in 7 turns and about 21,000 tokens, before the
    listed types appeared in the prompt.
  - The per-need token limit was raised to 60,000 (user approved) and housing rerun (`20261215T124059Z-f91f4b00`):
    identical stop at 41,463 tokens. The limit actually reached is the **12 model turns**: 8 logged tool turns plus 4
    turns with no logged tool call. The run record does not say which limit fired or what those 4 turns were.
  - Fix (user approved): the stop reason now names the limit that fired; each turn records what the reply did (tool
    names or text length, never content); refused passage reads are logged; the per-need turn limit is 16.
  - Rerun `20261215T125342Z-bd281b73` (62,310 tokens, 16 turns): **housing met** — the agent chose
    `temporary-housing-demand-estimation` with 2 read citations and the record carries
    `model:mint/household-dislocation-in-core-cfg`. The turn log shows the 4 earlier unexplained turns: 4
    `read_passage` calls refused without a log entry (already read or never returned), now logged.
  - **Criterion 4 is met** for both needs: debris (`20261215T120251Z-d9c68683`) and housing (`20261215T125342Z-bd281b73`).
    The housing run used all 16 turns and 62,310 tokens (over the 60,000 checked before each turn): it still spends
    turns on re-reads.
- **Open: the pipeline does not reproduce A5's labels.** A7 and A8 report 116 houses: 52 burned, 39 standing,
  25 unclear (offset 17.59 m, as before). A5 on the same survey gave 133 houses: 51 / 59 / 5. The pipeline runs applied
  no grid shift (`pre_shift_cells` 0; A5 passed −1.501 m east, −1.001 m north), which likely explains most unclear
  houses; why 116 footprints instead of 133 is not yet known. Dislocation: 39.5 households (35–42) of 52 in burned
  buildings, inside the criterion-2 bound, but it inherits the 25 left-out houses. Criterion 1 has not been rechecked
  for the pipeline output.
- **Open: agent's study area.** The agent's chosen area covers 16.5 % of the reference area in both runs
  (`area_size_ratio` 0.2), though the outputs still match A7's; why is not yet known.
- **Still open from before:** DesignSafe drone data license (outputs stay private); catalog admin for rollback.
