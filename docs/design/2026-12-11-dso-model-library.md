# One repository of runnable recovery and earth-surface models, registered in DYNAMO

Status: In Review, 2026-12-11 (revised into phases A-D after four reviews; see Decisions). Tier: Major (new repository, catalog writes, third-party code).
Parent: `docs/design/2026-12-10-idss-wildfire-recommendations-over-time.md` (Part 3) and
`docs/design/2026-12-09-idss-capability-registry.md` (analysis types and `serves` links).

## Objective

Turn the wildfire agent's recommendations into models DYNAMO can run and chain. Today every recommendation is an
"unlisted" analysis type, because DYNAMO's catalog holds fire-behaviour, hydrology and drought models but nothing for
recovery (searches for housing, debris, loss, restoration and health return only fire-spread and hydrology models,
best score 0.33). This spec packages three groups of models in **one GitHub repository**, registers each in the
DYNAMO catalog with standard variables, and links each to the analysis types and needs it serves:

1. **Our own code:** the drone-versus-lidar debris volume measurement (the Marshall Fire "Measure" step).
2. **IN-CORE** (`pyincore`, NIST's community resilience library): housing, displacement, restoration, loss.
3. **Models the papers name** (found by scanning the 40,677 passages for software names and code links, names only):
   power distribution, smoke, energy, erosion and insurance models.
4. **CSDMS:** the 26 `pymt` model packages (pymt-lab) and the Landlab components, run through their shared Basic Model
   Interface (BMI).

## User need

The user asked to map analysis types to models, to register models where none exist, to "do all the CSDMS and
IN-CORE plus these other recommended models", and to keep them in one GitHub repository. Running them through
DYNAMO is also how the Measure step moves to DYNAMO's knowledge-graph inference (decided 2026-12-11).

## Current code/system summary

- **DYNAMO catalog** (model catalog API, `mintproject/monorepo`): models, configurations and setups with standard
  variables, categories and regions. The `dso-dynamo` tools `create_model`, `create_configuration_setup`,
  `create_standard_variable` and `update_setup_parameters` write it, dry run by default, and only when the server runs
  with `DYNAMO_ENABLE_CATALOG_WRITES=1`.
- **How a model runs:** every run is a Tapis Workflows pipeline from the SVO adapter. A step is either a
  `tapis_function` (inline Python 3.11, no queue, for light work) or a `tapis_job` (a registered Tapis app, HPC queue,
  for heavy work). `create_etl_piece` needs the Tapis app to exist first; no tool registers Tapis apps.
- **Existing packaging pattern:** one model per repository, for example `pygeoflood-container` (Dockerfile, `app.json`,
  `run.sh`, image on `ghcr.io/wmobley/...`, Tapis app on `ls6`). The MINT monorepo shows the multi-component pattern:
  one build workflow per component, filtered by path.
- **idss-agent registry:** `registry/overlays/analysis_types.json` is empty; `serves.json` holds candidate links for
  the groundwater trial only. The wildfire gate reads `analysis_types.json` but every recommendation so far is
  "unlisted".
- **Analysis types the agent recommended** (53 recommendations across P1-P4, grouped):

| Analysis type | Needs | Times |
|---|---|---|
| Debris volume and removal planning | debris | 4 |
| Temporary housing demand and displacement | housing | 6 |
| Housing and rebuilding recovery over time | housing, rebuild | 3 |
| Utility restoration sequencing | utilities | 8 |
| Insured and economic loss, coverage gaps | insurance | 7 |
| Aid needs and allocation | aid | 5 |
| Smoke, ash and water health risk | health | 9 |
| Energy-efficient rebuilding | rebuild | 1 |
| Permits, codes, guidelines, zoning, planning | rebuild, zoning, planning, fire safety | 9 |
| Shelter, food and care | shelter | 1 |

## Proposed design

### 1. The repository

Name to be decided (placeholder `dso-model-library`), under `wmobley` like the other DSO model containers.

```
dso-model-library/
  models/<group>/<model>/
    model.yaml        # catalog record: label, description, version, license, upstream source and commit,
                      # inputs/outputs with standard variables, analysis types served, run method, test fixture
    Dockerfile        # heavy models (tapis_job); light ones have function.py instead (tapis_function)
    app.json          # Tapis app definition (heavy models)
    run.sh            # entry point: reads inputs, runs, writes outputs in a fixed layout
    tests/            # a tiny fixture and a smoke test that runs in CI in under ~5 minutes
  base/               # shared base images (python-geo, pymt-bmi, pyincore)
  tools/
    validate.py       # checks every model.yaml against a schema (no network)
    register.py       # model.yaml -> DYNAMO catalog calls; dry run by default; prints the plan
  .github/workflows/  # one build per model group, filtered by path; images to ghcr.io/wmobley/<model>
  LICENSES/           # each model keeps its own upstream license; the repository's own code is MIT
```

- **Upstream code is not copied in.** Each container installs the upstream package at a pinned version or commit,
  so the repository holds only our wrappers. This keeps licenses separate and makes updates a version bump.
- **One wrapper per model family, many configurations.** All `pymt` packages share one BMI runner; all IN-CORE
  analyses share one pyincore runner; each registers as many model configurations as it has analyses.

### 2. What gets registered (waves)

Each wave is one review and one approval for its third-party code, images, Tapis apps and catalog writes.

| Wave | Models | Serves | Source and license |
|---|---|---|---|
| 0 | Framework (`model.yaml` schema, `validate.py`, `register.py` dry run), **debris volume** (drone survey vs 2020 lidar) | debris | ours |
| 1 | **IN-CORE:** population dislocation, housing unit allocation, sequential housing recovery, residential building recovery, power facility restoration, water facility restoration, pipeline restoration, building economic loss, social vulnerability score | housing, rebuild, utilities, insurance, aid | `IN-CORE/pyincore`, MPL-2.0 |
| 2 | **From the papers:** OpenDSS (via OpenDSSDirect.py) and GridLAB-D (power distribution restoration); BlueSky (smoke); the wildfire smoke health meta-analysis code; EnergyPlus (energy-efficient rebuilding); WEPP (via wepppy) and RUSLE (erosion and drinking-water risk) | utilities, health, rebuild | OpenDSSDirect.py, GridLAB-D, EnergyPlus, wepppy: licenses to read (GitHub reports "other"); BlueSky GPL-3.0; smoke meta-analysis MIT |
| 3 | **CSDMS:** the 26 pymt-lab packages (for example HydroTrend, CEM, CHILD, Sedflux, PRMS, TopoFlow, GIPL, ECSimpleSnow, and data components such as GridMET, NWIS, ERA5, SoilGrids, Topography) and the Landlab components, one BMI runner | earth-surface and water analyses; erosion and runoff after fire | pymt MIT, Landlab MIT, each pymt package's own license |

**Not registered, recorded as gaps:**
- **FEMA Hazus** (13 papers): a Windows desktop program, not containerisable. Its methods can inform our wrappers.
- **ISLE** (insurance agent-based model) and **Berkeley DINS analysis** (home damage inspections): their repositories
  carry no license, so we may not package them. Ask the authors, or re-implement the method from the papers.
- **Gurobi, CPLEX, GAMS** (debris and restoration optimisation): commercial solvers. Use open solvers (HiGHS, CBC) in
  our wrappers.
- **Permits, codes, zoning, planning, shelter:** review analyses with no software; they stay analysis types without a
  model.

### 3. Catalog records and chaining

- `register.py` turns each `model.yaml` into: one model (software), one version, one configuration per analysis, and a
  default setup; input and output standard variables are reused when DYNAMO already has them and created only when
  missing (each new standard variable listed in the dry run).
- Shared variables make chains: for example, **burned and standing buildings** (from debris volume or observed damage)
  feeds population dislocation, economic loss and debris; **dislocated households** feeds housing allocation and
  recovery. This is what DYNAMO's knowledge graph uses to choose and chain models.
- Categories: a new `Recovery` category for Waves 0-2; Waves 3 uses CSDMS's own domains (Hydrology, Terrestrial,
  Coastal, Climate).

### 4. idss-agent side

- `analysis_types.json` gets the ~10 reviewed analysis types above (ID, label, method family, needs served, source
  passage IDs from the recommendations).
- `serves.json` gets one link per (model configuration, analysis type), status `candidate` until the user reviews it.
- The gate then recommends listed analysis types with capability IDs, which closes the loop: need → analysis type →
  DYNAMO model → run.

## Files likely affected

- New repository (all files above).
- `idss-agent/registry/overlays/analysis_types.json`, `serves.json`.
- `DSO-Architecture/docs/batch-jobs/<name>.md`, `docs/claude-context/repo-map.md`, `mkdocs.yml` (new repository page).

## API/schema changes

No API changes. New: the `model.yaml` schema (in the new repository). Catalog content changes (models, configurations,
setups, standard variables, a `Recovery` category) through the existing catalog API.

## Data flow

`model.yaml` → `validate.py` → CI builds image → (approved) Tapis app registration → (approved) `register.py --apply` →
DYNAMO catalog → SVO adapter plans a run → Tapis Workflows runs it → outputs to CKAN as today.

## Risks and tradeoffs

- **Scale.** Waves 0-2 are about 20 models; Wave 3 adds 26 packages plus Landlab components. One shared runner per
  family keeps it manageable; without it, this is 60+ containers.
- **Fit.** IN-CORE's damage models are for earthquakes, hurricanes, tornadoes and floods, not wildfire. We skip damage
  modelling and feed observed damage (burned or standing). Its other inputs (fragilities, household data) may come
  from the IN-CORE data service, which may need an account.
- **Validity.** A registered model is runnable, not validated for wildfire recovery. Catalog descriptions say what
  each was built for; `serves` links stay `candidate` until reviewed.
- **Licenses.** Mixed licenses in one repository: each model directory states its upstream license; we never vendor
  upstream code. GPL code (BlueSky) is installed in its own image only.
- **Maintenance.** Upstream changes break wrappers; pinned versions and per-model smoke tests in CI limit this.
- **Catalog noise.** 60+ new entries change what DYNAMO search returns for everyone; the `Recovery` category and clear
  descriptions limit confusion.

## Alternatives considered

- **One repository per model** (the current pattern): rejected by the user; too many repositories to maintain.
- **Register catalog entries without runnable code:** rejected; DYNAMO must be able to run and chain them.
- **Only the wildfire-relevant CSDMS models:** possible, and cheaper; the user asked for all of CSDMS (open question 2).

## Test plan

- `validate.py` on every `model.yaml` (schema, license present, standard variables named, fixture present).
- Per-model smoke test in CI on a tiny fixture; must finish in about 5 minutes.
- `register.py` dry run reviewed by the user before each wave's `--apply`; after apply, `search_models` finds each new
  configuration and `get_model_configuration` matches the YAML.
- One end-to-end chain on Marshall Fire data per wave (Wave 0: debris volume; Wave 1: damage → dislocation → housing
  recovery) through the SVO adapter, approved as a run.

## Documentation plan

Repository README (how to add a model), a DSO-Architecture page for the repository, and each `model.yaml`'s
description as the catalog text.

## Rollout/rollback plan

- Order: spec approval → repository and Wave 0 locally → user review → (approved) create GitHub repository and push →
  (approved) publish images → (approved) Tapis apps → (approved) catalog dry run then apply → Wave 1 → ...
- Every external step is approved separately: repository creation and pushes, image publishing, Tapis app
  registration, catalog writes, model runs.
- Rollback: catalog entries are tagged with the repository and wave in their description; DYNAMO tools have no
  delete, so removal goes through the catalog admin. Tapis apps can be disabled; images deleted from ghcr.

## Open questions

1. Repository name and owner (`wmobley/dso-model-library`?).
2. "All of CSDMS": the 26 pymt-lab packages plus Landlab components (proposed), or the whole CSDMS model repository
   (about 400 entries, most without runnable packages)?
3. Execution system for heavy models: `ls6` (as pygeoflood) or `vista-flexserv-dss`-style Vista systems?
4. IN-CORE data service: use it (account needed) or local inputs only?
5. ISLE and DINS: write to the authors, or re-implement the methods?
6. Who reviews the `serves` links and analysis types?

## Decisions

### 2026-12-11: scope and one repository (user)

- Register CSDMS models, IN-CORE analyses and the models the papers recommend; keep them all in one GitHub repository.
- Recommended models came from a names-only scan of the corpus: software names and code links with counts of papers,
  no passage text read.

### 2026-12-11: four reviews (design quality, architecture, skeptic, security); spec not yet revised

All four ask for changes before approval.
- **Architecture:** chaining is not automatic from shared standard variables. The SVO adapter matches on variable,
  unit, spatial, temporal, format and accessibility; model-to-model chains go through flows of ETL pieces, so each
  chained model also needs a `tapis_job` piece and a flow checked by `/flows/check`. `model.yaml` must carry
  `app_input_name`, `archived_file`, units and formats. The Tapis app is bound on the configuration. `serves.json`
  targets ontology classes, not analysis types. First slice: one model plus one real chain (debris volume, then IN-CORE
  population dislocation), before any library framework.
- **Skeptic:** define "registered" (metadata / runs on sample / runs on Marshall Fire data) and have the agent
  recommend only models that run on Marshall Fire data. IN-CORE housing analyses need housing-unit inventories,
  address points and block-group data, not only observed damage. OpenDSS, GridLAB-D and EnergyPlus need grid or
  building models of the burn area. CSDMS does not serve wildfire recovery: defer, or label it catalog breadth.
- **Security:** pin by commit SHA or hash and base images by digest; scan and sign images; least-privilege CI with no
  Tapis or DYNAMO secrets; containers get only inputs and outputs, no home directory, no tokens; no `tapis_function`
  wrappers; `register.py` idempotent with a read-first diff, a canary model and a manifest of created ids; read the
  unread licenses before publishing; synthetic or public fixtures only, never Marshall Fire or household data in
  images or the repository.
- **Design quality:** four groups, not three; add goals, non-goals and success; exact counts per wave; pass criteria
  for tests; name the catalog admin for rollback; tag open questions with the wave they block.

### 2026-12-11: phases after review (user)

- **Phase A:** one chain end to end (debris volume → IN-CORE population dislocation) on `ls6`, with the security
  controls. Own spec: `docs/design/2026-12-11-model-library-phase-a.md`.
- **Phase B:** framework (`model.yaml` schema, `register.py`, shared runners) and the IN-CORE analyses whose inputs
  can be obtained, checked one by one.
- **Phase C:** the papers' models, after license checks, where Marshall Fire inputs exist.
- **Phase D:** all CSDMS (pymt-lab packages and Landlab components), labelled catalog breadth, readiness marked.
- Heavy models run on `ls6`. Every model carries a readiness level; the agent recommends only
  `runs-on-marshall-fire` by default.
