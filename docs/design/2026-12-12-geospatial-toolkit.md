# Geospatial toolkit: one library in the Geo Actor, used by hand and by DYNAMO steps

**Status:** Merged and partly deployed (2026-12-14): mcp-suite#16, mintproject/mint#561; actor `dso-geo-toolkit` (`RxreVbpklXRlr`, image `sha-4f58345`) registered and set on the dev adapter; Colorado files in CKAN; steps not yet registered (route fix pending). Earlier: implemented locally (2026-12-14). Probes: (b), (c) passed; (a) limits need TACC Abaco admins (user requesting). Built on feat/geo-toolkit (mcp-suite: 7 operations, 250 new tests) and feat/geo-toolkit-step (monorepo: adapter step, 41 tests); nothing committed. Built-in choices: by-hand calls return `output_path` (no `output`); a file with no CRS is always refused, including GeoParquet without `crs` metadata; the step reads `INPUT_ROLES`, `OPERATION`, `OUTPUT_FORMAT`, `WAIT_SECONDS` constants.
**Date:** 2026-12-12
**Tier:** Major (new library and image contents, new processing surface, new adapter code path, new registrations)
**Related:** Phase A spec `docs/design/2026-12-11-model-library-phase-a.md`. Steps A7 and A8 wait for this toolkit.

**How this was checked:** code read from mcp-suite `origin/main` (ba24d97; `servers/geo` identical in the
`dynamo-main` worktree) and monorepo `origin/develop` (`svo-adapter-service/app`). Facts marked *verified* were checked
by Claude on 2026-12-12; facts marked **[ASSUMPTION — confirm]** were not.

**Terms used in this spec:**
- **Geo Actor:** the Tapis Abaco actor (a Tapis service that runs a container each time it is sent a message), built
  from `servers/geo/gdal-actor`.
- **DYNAMO:** the system that composes data-preparation steps and model runs. A **step** is a **piece** or
  **transform spec** in the adapter's registry.
- **SVO adapter:** the DYNAMO service that holds the step registry, proposes steps, and builds runs as Tapis
  Workflows pipelines.
- **Built-in step:** a step whose Python code is part of the adapter (`app/task_code.py`), chosen by its
  `transform_type`, and run as a Tapis Workflows function task (Python 3.11, no heavy packages).
- **CKAN:** the data portal. **Standard variable:** a catalog name for what a dataset measures.
- **GDAL:** the geospatial library behind the actor's raster commands. **CRS:** coordinate reference system.
- **Vector data:** points, lines, polygons. **Raster data:** grids of values.
- **GeoParquet:** a column file format for vector data that can be read for one area without reading the whole file.
- **SSRF guard:** a check that stops a server from being tricked into fetching internal addresses.
- **HPC job:** a batch job on a TACC supercomputer, with a queue and an allocation.
- **Abaco:** the Tapis service that runs actors. **Tapis Files:** Tapis's file service; a location is written
  `tapis://<system>/<path>`. **ghcr:** GitHub's container image registry.
- **Transform spec / piece:** both names for a registered step in the adapter's registry. A **converter** is a step
  whose input and output have the same standard variable (e.g. "cut blocks to an area").
- **IN-CORE:** the NIST community-resilience modelling library used by the household-dislocation model.
  **pyncoda:** a tool that builds a housing-unit inventory for a county from public Census tables.
- **TIGER/Line:** the Census Bureau's boundary files (e.g. census block outlines).
- **Phase A:** two models chained for the Marshall Fire (debris volume → household dislocation). **A7:** propose
  and run that chain once; **A8:** the agent composes the chain itself from the wanted result.
- **Wheel:** a prebuilt Python package. **Row group:** a block of rows in a Parquet file that a reader can skip.
- **sjoin:** geopandas' join by location.

---

## Objective

Put a shared geospatial library inside the Geo Actor, with one operation catalog. The same operations run two ways:

1. **By hand:** a person or the agent calls a Geo tool; the actor runs the operation; the result is saved as a new
   CKAN resource (as today).
2. **Inside model runs:** DYNAMO steps that the agent composes itself call the same actor. DYNAMO proposes these steps
   from a wanted standard variable; nobody hand-registers flows.

First use: unblock Phase A (IN-CORE household dislocation for the Marshall Fire). Its Census inputs are stored at the
scale they are published and cut to the study area by composed steps, not made by hand.

---

## User need

- **Primary user:** the project owner, who registers data and approves runs.
- **Secondary users:** the agent (reads step contracts and composes chains); maintainers of `mcp-suite` and the adapter
  (one operation written once, tested once).
- **Job to be done:** get study-area inputs for a model from files published at national or state scale, with no
  hand-made files, and have the agent build the chain itself.
- **Current pain:**
  - The Geo Actor's file operations are raster only; vector work is limited to the groundwater helpers listed below.
  - National and state files are too large to download whole into the actor or a job.
- **Definition of success:**
  - For the Marshall Fire study area, the agent produces the Census inputs by composing toolkit steps.
  - The same operation on the same input gives the same result by hand and inside a run.
  - The Phase A gate run (A7, A8) completes.

---

## Current code/system summary

### Geo Actor (`servers/geo/gdal-actor`)
- `actor.py` runs one operation per message; `validators.py` allows 13: raster file operations (`gdalinfo`,
  `reproject`, `cog`, `clip`, `overviews`) and groundwater/raster helpers (`extract_point`, `aggregate_gma`,
  `extract_budget_gma`, `extract_satthk_gma`, `hds_to_geotiff`, `hds_aggregate_gma`, `rasterize_points`,
  `dis_top_to_geotiff`).
- Outputs are written to `OUTPUT_DIR` (default `/data/out`) inside the actor's container and returned as
  `output_path`. The by-hand tools then register the output to CKAN.
- Raster reads use `/vsicurl/` range reads; other inputs go through `_download_to_temp`, which reads the whole file.
- Image: `ghcr.io/osgeo/gdal:ubuntu-small-3.9.2` plus a venv with flopy 3.9.3, rasterio 1.4.3, numpy 2.2.6,
  shapely 2.1.0. The Dockerfile header ("stdlib-only, no pip install") is stale.
- *Verified:* the base image's GDAL has FlatGeobuf and GeoPackage drivers but **no Parquet/Arrow driver**
  (`ogrinfo --formats` on the official image).
- Guards: operation allowlist, bare output names, host allowlists, CKAN host check and SSRF guard, token scrubbing,
  no shell, per-command timeouts (`*_TIMEOUT` variables).

### Geo tool server (`servers/geo/src/dso_geo_mcp`)
- Raster transform and metadata tools; each sends a message to the actor and registers outputs to CKAN.

### Runs already call the Geo Actor (adapter, `app/task_code.py`)
- *Verified:* built-in steps do no heavy work themselves. Their code sends a message to the Geo Actor, polls until it
  finishes, and parses its JSON result (`_ACTOR_HELPER`: up to 60 polls, 5 s apart, so about 5 minutes).
- The actor ID, the Tapis base URL and the caller's token reach the step as run settings (`GEO_ACTOR_ID` from
  `SVO_ADAPTER_GEO_ACTOR_ID`, `TAPIS_TOKEN`).
- Actor-backed steps today call `extract_point`, `aggregate_gma`, `extract_budget_gma` and other groundwater
  operations. Two built-in steps (`boundary_normalize`, `boundary_intersect`) send `boundary_to_geojson` and
  `intersect_boundaries`, which **no actor build has** (*verified*: absent from every mcp-suite branch); those two
  steps would be refused by the actor today.
- A step hands its result to the next task as JSON through the workflow's task output (`_emit_result` →
  `_ctx.set_output("result", ...)`). *No existing step hands on a file the actor wrote*; that is new here.
- *Verified:* the dev adapter's actor (`dso-geo-gdal`, Abaco) runs image
  `ghcr.io/in-for-disaster-analytics/mcp-suite/gdal-actor:sha-eac4ad0`, built from branch
  `fix/dfc-hds-gma-actor`, **not from main**. That commit has actor code main lacks (heads-file aggregation by
  groundwater area, legacy drain labels). The actor has no memory or CPU limit set (`mem_limit`, `max_cpus` empty).
- `get_code(transform_type)` picks the code; an unknown type fails closed.

### Step registry and proposals (adapter)
- Steps are registered as transform specs (`POST /transform-specs`, an operator route needing the admin secret), each
  with fixed input and output contracts, and listed by `GET /transform-specs`. Proposals (`flow_propose.py`) search
  this registry.
- *Verified from code:* a step is proposed for a wanted result only if its output names that standard variable; a
  step with a blank output variable works inside chains but is never proposed for a wanted result, and it is offered
  for everything. Chains use single-input steps only, at most 3 long.
- `input_plan.py`: a study area is a GeoJSON polygon or a bounding box, with limits (160,000 km², 500 polygons,
  50,000 vertices).
- `/datasets/find` accepts an area filter but ignores it (*verified from code*). The CKAN `mint_dataset` type drops
  the `spatial` field (*verified*). So the agent cannot yet choose a file by location.

### Census inputs for Phase A
- Block outlines (TIGER/Line) are published per state and nationally (about 8 million polygons nationally).
- Block-group demographic shares: about 240,000 rows nationally; small enough for one national file.
- The housing-unit inventory does not exist as a published file; it is generated county by county
  (pyncoda / IN-CORE tooling). Nothing has been generated yet.

---

## Proposed design

### 1. One operation catalog, in the actor

- A catalog module in `servers/geo` lists each operation: name, input roles, parameters (JSON Schema), output kind,
  limits. The actor dispatches by catalog name; the Geo tools are generated from the catalog; tests call the catalog
  functions directly.
- Operations are written with geopandas and friends (section 4), not as shell commands.

### 2. One generic run path: the `geo_toolkit` built-in step

- Add one built-in step type to the adapter, `geo_toolkit`. Its code (in `task_code.py`, reusing `_ACTOR_HELPER`)
  sends the actor a message with the operation name, the step's input URLs, the parameters and the caller's token,
  waits, and returns the output's location.
- Each registered step is a transform spec with `transform_type: geo_toolkit`, the operation name in its runtime
  settings, and fixed contracts. Adding an operation needs **no new adapter code**, only a catalog entry in the actor
  and a registration.
- **One step per (operation, standard variable, format)** is registered, because DYNAMO proposes a step only for the
  variable its output names (see the summary above). Example: "cut census blocks to an area" with input and output
  `census_block__boundary`, GeoParquet. This is a converter in DYNAMO's terms. Phase A needs about two or three.
- A generic step whose output variable follows its input would need a change to DYNAMO's matching rule. Not in this
  spec.

### 3. What has to change for runs to call the actor reliably (the file hand-off is new and unproven)

| Issue (from the code) | Proposal |
|---|---|
| The step waits at most about 5 minutes | Make the wait a per-step setting with a ceiling (e.g. 30 minutes) **[ASSUMPTION — confirm the ceiling]** |
| Actor outputs stay in its container (`/data/out`) | The actor uploads each output to **Tapis Files** (user decision) and returns its `tapis://<system>/<path>` location, which travels to the next step in the step's JSON result and is read with the caller's token. **Depends on open question 2** (system, folder layout, and whether the caller's token may write there). |
| Actor results are read from its logs | Keep JSON results small (location, counts, bounds); never put data in the logs |
| Unknown actor memory and time limits on Abaco | Measure them with a test message; set file-size and feature-count limits below them **[ASSUMPTION — confirm]** |
| Work too big for the actor | Fallback: the same catalog runs as a Tapis app job (same image), registered with `create_etl_app_piece`. Only when a case exceeds the actor's limits. |

### 4. Base the work on the deployed actor

- Start from the deployed actor's commit (`eac4ad0`) merged into main, so the groundwater operations the dev runs
  use are not lost when the actor image is replaced. Merging that branch is the first step (approval: push/merge).

### 5. Libraries

Approved by the user (2026-12-12): **geopandas** and **GeoParquet** as the stored format.

| Library | Why | Status |
|---|---|---|
| geopandas | Vector operations: cut, reproject, joins by attribute and by location (`sjoin`, `sjoin_nearest`), overlay, dissolve, buffer, area/length | Approved |
| pyogrio, pyproj, pandas | Required by geopandas 1.x (file reading and writing, coordinate systems, tables) | Approved |
| pyarrow | GeoParquet reading and writing (the base GDAL has no Parquet driver, *verified*) | Approved |
| shapely, numpy, rasterio | Geometry, arrays, raster reads; raster values per polygon (`rasterio.mask`) | Already in the image |
| networkx | Network analysis: shortest paths, travel distance, connectivity, on road or utility networks built from line data | Approved; in v1 |
| momepy | Turns line layers into networkx graphs (and street-form measures) | Approved; added when first used |
| libpysal + esda | Spatial statistics: neighbours, spatial autocorrelation, hot spots | Approved; added when first used |
| scipy | Nearest-neighbour search, interpolation | Approved; added when first used |
| osmnx | Downloads street networks from OpenStreetMap | **Not proposed for v1:** it calls an outside service (Overpass), which needs its own host allowlist and review |

- Wheels for pyogrio and pyproj bundle their own GDAL and PROJ, as rasterio's already does. The image will hold more
  than one copy; accepted for simplicity **[ASSUMPTION — confirm]**.
- Every version is pinned in the Dockerfile and `uv.lock`; no package is added without approval.

### 6. Operations

**v1 (needed now):**
- `cut_to_area` (vector): keep features inside the study area. Reads GeoParquet by area. Whole features, no geometry
  clipping **[ASSUMPTION — confirm]**.
- `filter_by_key` (table or vector): keep rows whose key is in a list or in another input's key column (e.g. housing
  units in the study area's blocks).
- `reproject_vector`.
- `join_by_location` (vector + vector), `join_by_attribute` (table or vector + table).
- `sum_by_area`: totals of a vector attribute or raster values inside each polygon.
- `expand_counts` (table or vector, added 2026-12-14): turn count columns into one row per counted unit, e.g. Census
  homes per block into one row per home (section 11). Deterministic; no random draws.
- **CSV output for tables (added 2026-12-14).** The toolkit writes GeoParquet and GeoJSON today; the dislocation model
  reads its housing-unit and block-group inputs as CSV. Add `csv` as an output format for results without geometry
  (geometry dropped, text keys kept as text).

- `network_paths` (networkx): shortest path / travel distance between points over a line network, and the area
  reachable within a distance (service area). In v1 (user decision). Reads a line layer (e.g. roads, with an
  optional speed or cost column) and points; returns a table of distances or a polygon layer of reachable areas.
  Standard variables to be chosen when a model needs it; **not needed for Phase A**, so it adds no Phase A
  registration. Network size limit (edges) to be measured with the actor limits.

**Later, on request (the "most of geopandas" goal):** buffer, dissolve, overlay (intersection, union, difference),
nearest-feature join, centroids and representative points, area/length, simplify; more network measures (momepy);
spatial statistics with libpysal/esda. Each is a catalog entry plus registrations; no
adapter change.

**No arbitrary code.** Filters use a fixed grammar (`field op value`, `op` in `= != < <= > >= in`, combined with
`and`/`or`, field names checked against the identifier rule). No `eval`, no expressions, no function calls.

### 7. Large inputs and storage

- National and state files are converted once to GeoParquet, with a bounding-box column and row groups sorted by
  location, so a reader can skip everything outside the study area.
- The actor reads by area: geopandas `read_parquet(bbox=...)` on a local or remote file **[ASSUMPTION — confirm
  remote range reads work against the storage chosen; CKAN download URLs redirect]**. Otherwise download once per
  actor run, within the size limit.
- Outputs: GeoParquet; small outputs may also be written as GeoJSON for models that read GeoJSON (the dislocation
  model reads its blocks with `gpd.read_file`, which reads GeoJSON and, with pyarrow, Parquet via geopandas)
  **[ASSUMPTION — confirm the model reads the chosen format]**.

### 8. Study area

- v1: a run parameter (bounding box or GeoJSON polygon), checked with the `input_plan.py` limits. Keeps each cut a
  single-input step that DYNAMO can chain.
- Later: take the area from another input (e.g. the buildings' extent), and choose files by location once
  `/datasets/find` honours its area filter and CKAN records keep their area. Both are separate fixes.

### 9. Safety

- All existing actor guards stay (allowlist, host checks, SSRF guard, token scrubbing, no shell, timeouts).
- New limits per operation: input size read, feature count, vertex count, run time.
- The caller's token is used for reads and uploads and never written to outputs or logs (extend `_scrub` tests).
- **Security review required before approval:** new processing surface (vector operations, filters), new uploads
  from the actor to Tapis Files (whose credential writes, and to which folders), operator-route registrations,
  and the actor running with no memory or CPU limit today.

### 10. Phase A unblock order

Revised 2026-12-14 (pyncoda replaced by Census counts, section 11):

1. Prepare two Colorado files once, by hand through the Geo Actor, from 2020 Census tables (about three Census
   requests for the state): block outlines with the H12 and H5 counts as columns, and block-group outlines with
   `pblackbg` and `phispbg`. Register them in CKAN with their standard variables (CKAN write, approval).
2. Build `expand_counts` and CSV output (section 6), with the tests in section 11.
3. Register the steps: `cut_to_area` for the block file (gives `census_block__boundary`, also the dislocation model's
   blocks input) and for the block-group file (gives `census_block_group__demographic_shares`, CSV), and
   `expand_counts` from the cut block counts to `housing_unit__inventory` (CSV). Every step has one input, so
   proposals can chain them (catalog writes, approval).
4. Phase A A7 (propose, check, one run) and A8 (the agent composes the chain itself).

### 11. Housing-unit inventory from Census counts (2026-12-14; replaces pyncoda for Phase A)

**Why.** The dislocation model reads few housing fields (checked in pyincore 1.x source, 2026-12-14):

| IN-CORE step | Fields it reads |
|---|---|
| Housing-unit allocation (matches homes to buildings) | `huid`, `blockid`, `ownershp`, `vacancy` |
| Population dislocation (logistic formula) | value loss from damage, single-family flag (`huestimate` = 1, from address points), block-group `pblackbg`, `phispbg` |
| Our wrapper (`incore-dislocation/cli.py`) | `numprec` (people counted), `vacancy` (occupied homes) |

Race, Hispanic origin and income per home are not read. pyncoda's main work is drawing those at random so separate
tables agree, so for this model it adds a third-party package, a Census key at run time and an internet need on ls6
without changing any field the model uses. pyncoda also does not produce `pblackbg` or `phispbg`.

**Housing units (block level, 2020 DHC).**

| Rows | Census variables | Fields set |
|---|---|---|
| Occupied, owner | `H12_003N`…`H12_009N` (1 to 7-or-more people) | `ownershp` 1, `vacancy` 0, `numprec` 1…7 |
| Occupied, renter | `H12_011N`…`H12_017N` | `ownershp` 2, `vacancy` 0, `numprec` 1…7 |
| Vacant | `H5_002N`…`H5_008N` (for rent, rented not occupied, for sale, sold not occupied, seasonal, migrant workers, other) | `vacancy` 1…7 in that order, `numprec` 0, `ownershp` empty |

Each row also gets `blockid` (15-character text with the leading state digits) and `bgid` (first 12 characters).
`huid` is a text id built from the block id and a running number within the block, so it is unique and the same on
every run.

- **Known simplification:** a "7 or more people" household counts as 7. In Boulder County that is 1,044 of 132,551
  occupied homes (0.8%).
- **Not included:** people in group quarters (dorms, care homes, table P18), as for households in this model.
- **Checked 2026-12-14:** Boulder County's 6,023 blocks give 132,551 occupied + 8,297 vacant = 140,848 homes, equal to
  the county total in `H1_001N`.
- **[ASSUMPTION — check in the first test]** IN-CORE's allocation accepts an empty `ownershp` on vacant homes. If not,
  use the code pyncoda uses for vacant homes.
- **[ASSUMPTION — check]** pyncoda's vacancy codes follow the same Census order (1 = for rent … 7 = other vacant).

**Block-group shares (2020 DHC table P9).** Same definition as IN-CORE's own helper (`pyincore_data` `censusutil.py`,
2010 table P5: non-Hispanic Black alone, and Hispanic of any race, each over total population, times 100):

- `pblackbg` = `P9_006N` / `P9_001N` × 100 (not Hispanic, Black alone)
- `phispbg` = `P9_002N` / `P9_001N` × 100 (Hispanic of any race)
- Block groups with no population: both left empty. **[ASSUMPTION — check]** they hold no homes, so the model never
  reads them.

**`expand_counts` operation.**

- Input: one table or vector layer with a key column and count columns.
- Params: the key column (`key_output` renames it, e.g. `GEOID20` → `blockid` for the model); a list of cells, each
  naming a count column and the fixed field values its rows get; an id pattern (key + running number); key prefixes
  (`bgid` = first 12 characters); which columns to carry over.
- **Built 2026-12-14** (`toolkit/tables.py`, not committed). Boulder County check with the real H12 and H5 counts:
  140,848 rows in 0.4 s; 132,551 occupied, 8,297 vacant, 313,992 people (7-or-more households counted as 7);
  228 block groups; ids unique.
- Rules:
  - counts must be whole numbers of zero or more; floats, negatives and blanks are refused;
  - a row cap on the output (default 5 million) is checked before expanding;
  - key columns stay text.
- Output: one row per counted unit, without geometry (CSV or Parquet).

**Storage.** The counts are stored as columns on the block outlines, and the shares on the block-group outlines, so
one `cut_to_area` step gives both the outlines and the counts for the study area. No two-input `filter_by_key` step
is needed on the Phase A path.

**Tests.**

- Unit tests with a synthetic table: a known answer per cell; the total rows equal the sum of the counts; the same
  output on every run.
- Boulder County: the row total equals `H1_001N` (140,848).
- Share formulas checked against a hand calculation for three block groups.

**What it does not cover.** Models that need race, Hispanic origin or income per home (e.g. housing value recovery)
would bring pyncoda back as its own step. Its approval (2026-12-14) stands for that case.

---

## Message contract (fixed 2026-12-12 for implementation)

**Adapter step → toolkit actor** (one JSON message):

```json
{
  "schema_version": 1,
  "operation": "cut_to_area",
  "inputs": {"source": "https://ckan.tacc.utexas.edu/.../blocks.parquet"},
  "params": {"key_field": "GEOID20"},
  "study_area": {"kind": "bbox", "bbox": [-105.17, 39.96, -105.15, 39.98]},
  "output": {"location": "tapis://ls6/scratch/06659/wmobley/dynamo-runs/<run_id>/<step>/", "format": "parquet"},
  "read_token": "<caller's Tapis token>"
}
```

- `inputs`: role → `https://` URL on an allowed host, or `tapis://<allowed system>/<path>`. Roles come from the
  catalog entry (e.g. `source`, `keys`, `zones`, `values`, `network`, `points`).
- `study_area`: `{"kind": "bbox", "bbox": [xmin, ymin, xmax, ymax]}` or `{"kind": "geojson", "geometry": {...}}`,
  EPSG:4326, `input_plan.py` limits. Optional for operations that do not use an area.
- `output.location`: a folder. The actor accepts it only if the system is allowed (`ls6`) and the path is
  `/<scratch or work root>/<digits>/<username>/dynamo-runs/<run id>/<step>/`, where `<username>` is the token's
  username claim; no `..` (also after percent-decoding). The actor writes `<operation>.<ext>` there with the
  caller's token. Without `output`, the actor behaves as today for by-hand calls (local `output_path`).
- Formats: `parquet` (GeoParquet, 1,000-row groups, Hilbert-sorted, bbox column) or `geojson` (small outputs).

**Toolkit actor → step** (last JSON line of the execution log):

```json
{"schema_version": 1, "status": "ok", "operation": "cut_to_area",
 "output_location": "tapis://ls6/.../<step>/cut_to_area.parquet",
 "counts": {"rows_in": 140345, "rows_read": 3000, "rows_out": 8},
 "bounds": [xmin, ymin, xmax, ymax], "crs": "EPSG:4326", "key_types": {"GEOID20": "string"},
 "bytes_read": 2560000, "provenance": {"inputs": {...}, "params": {...}, "username": "...", "image": "...", "finished": "ISO time"}}
```

or `{"schema_version": 1, "status": "error", "code": "...", "message": "..."}` (token-scrubbed). Zero input rows,
a missing coordinate system, or any cap exceeded is an error, never a partial result.

**Step → next step:** the `geo_toolkit` step sets its `result` output to the bare `output_location` and prints
`{"status": "ok", "svo_flow_outputs": {"result": "<output_location>"}}`; the full JSON above goes to a second output
`details` and stdout.

## Files likely affected

- `mcp-suite/servers/geo/gdal-actor/`: `actor.py` (catalog dispatch, output upload), `validators.py`, `Dockerfile`
  (packages, stale header), `tests/`. New: `gdal-actor/toolkit/catalog.py` and one module per operation group
  (`vector.py`, `network.py`) **[ASSUMPTION — confirm layout]**; the image copies the folder.
- `mcp-suite/servers/geo/src/dso_geo_mcp/`: tools generated from the catalog; `message.py`.
- `mcp-suite/servers/geo/`: `pyproject.toml`, `uv.lock`, `README.md`, `register-actor.sh`.
- `monorepo/svo-adapter-service/app/task_code.py`: `geo_toolkit` code path; configurable wait. Tests alongside.
- Registrations: **undecided** whether toolkit steps join `dso-model-library`'s `registry/` and `tools/register.py`,
  or get their own plan file in `servers/geo`. Either way: dry-run JSON per step, sent through the operator route.
- `agents/docs/design/`: this spec; Phase A status.

## API/schema changes

- **Actor message:** new `operation` values with catalog-defined `params`. The upload to Tapis Files is asked for
  per message (`output_to: tapis`); without it the actor returns `output_path` as today, so existing operations
  and by-hand tools are unchanged.
- **Geo tools:** new tools generated from the catalog; existing tools unchanged.
- **Adapter:** one new `transform_type` (`geo_toolkit`). No database change **[ASSUMPTION — confirm]**.
- **Registry:** new transform specs (operator route), one per (operation, variable, format).
- **Ports, URLs, endpoints, auth:** no change. If the actor uploads to a new storage location, the architecture docs
  are updated first.

## Data flow

**By hand:** Geo tool → actor (reads by area, runs the operation, uploads the output) → CKAN resource (as today).

**Inside a run:**
1. The agent asks DYNAMO for the wanted result; for each unmet input it asks again until each is met by a dataset or
   a step.
2. The adapter builds the run. A `geo_toolkit` step sends the actor its operation, input URLs, parameters and the
   caller's token.
3. The actor reads only the study area, runs the operation, uploads the output to Tapis Files, and returns its
   location (**depends on open question 2**).
4. The step puts that location in its JSON result; the next step reads it (new: no step hands on an actor file
   today).

## Risks and tradeoffs

1. **Actor limits unknown** (memory, time on Abaco). Mitigation: measure; limits in the catalog; Tapis job fallback.
2. **Output hand-off is new.** Today the actor's outputs stay in its container. Mitigation: decide the storage
   (open question 3) before building; test the hand-off in a small run.
3. **Per-variable registrations grow** with each new variable. Accepted for now; a DYNAMO matching change is the
   long-term fix.
4. **Two-level composition** for multi-input operations (joins, sums): the agent asks for each input. Already the
   Phase A pattern.
5. **Silent area filter** in `/datasets/find`. Mitigation: the area is a parameter; fix the handler separately.
6. **New packages** add size and supply-chain exposure. Mitigation: per-package approval, pinned versions,
   official sources.
7. **Deployed actor is not main.** Mitigation: section 4 (merge `eac4ad0` first; groundwater regression test).
8. **Network operations can be large** (graph size, memory). Mitigation: edge-count limit from the measured actor limits.
9. **Shared actor load:** by-hand and in-run calls share one actor. Mitigation: per-operation limits; watch
   execution times.

## Alternatives considered

- **Tapis app jobs as the main runner.** First draft's proposal. Not chosen: HPC queue wait and allocation for light
  work; kept as the fallback for work beyond the actor's limits.
- **Users' own inline Python steps.** Not chosen: off by default, approved per source hash, cannot import the
  library.
- **One generic step with a blank output variable.** Not chosen: never proposed for a wanted result and offered for
  everything.
- **Change only one model to read part of a file.** Rejected by the user as too narrow.
- **Hand-made Boulder County inputs.** Rejected by the user.

## Test plan

| Test | Passes when |
|---|---|
| Unit tests per operation, synthetic or public fixtures (no drone, lidar or household data) | Known answers match exactly, including features on the area boundary and empty results |
| Validator tests | Bad areas, limits exceeded, code-like filters and bad field names are refused with a JSON error |
| Token tests | No token text appears in outputs, logs or errors |
| Catalog consistency | Geo tools, actor allowlist and catalog list the same operations |
| By hand vs inside a run | The same operation on the same input gives byte-identical GeoParquet (or the same features and attributes) both ways |
| Adapter `geo_toolkit` tests | Builds the right actor message; fails closed on actor errors; honours the wait setting |
| Groundwater regression | The operations of the deployed actor (`eac4ad0`) give the same results on the new image |
| Actor limits (approval) | Recorded: largest state block file read by area within the wait ceiling and memory |
| Registration dry runs, proposal test | `want` for each Phase A Census variable returns the toolkit step |
| `expand_counts` and CSV output | Section 11 tests: per-cell known answers, row total = sum of counts, same output every run, Boulder total = 140,848 |
| Phase A gate (approval) | Cut blocks = the 2020 blocks intersecting the study area (count checked against a direct read of the state file); housing units and block-group shares only for those blocks; the dislocation run completes |

## Documentation plan

- `servers/geo` READMEs: operations, parameters, limits, libraries. Correct the stale Dockerfile header.
- Adapter docs: the `geo_toolkit` step type and its settings.
- How to add an operation: catalog entry, tests, image rebuild, registration (one short section in the actor README).
- DSO-Architecture: only if storage, endpoints or auth change.
- Phase A spec: status of A7 and A8.

## Rollout/rollback plan

1. Approve this spec.
2. Probes R7 (a)-(c). **Approval each** (test actor registration, live reads and writes).
3. Build and test locally; one operation end to end on a county-sized file.
4. Publish the toolkit image to ghcr. **Approval.**
5. Register the `dso-geo-toolkit` actor with memory and CPU limits. **Approval.**
6. Merge and deploy the adapter's `geo_toolkit` path to dev. **Approval.**
7. Register the toolkit steps from the catalog (dry run, then live). **Approval.**
8. Colorado state file, then Phase A A7 and A8. **Approval.**
(Separately: merge `fix/dfc-hds-gma-actor` into main, approval.)

**Rollback:**
- Actor: the toolkit is a separate actor (R4); disable or delete it, and the groundwater actor (`sha-eac4ad0`) is
  untouched. Keep previous toolkit tags in ghcr for a month. Runs in flight finish on the image they started with (each actor message runs in its own container)
  **[ASSUMPTION — confirm Abaco behaviour]**.
- Adapter: revert the `geo_toolkit` change (no database change).
- Registrations: remove through the operator route.
- Data: Census files registered in CKAN are deleted or marked deprecated (CKAN write, approval); run outputs in
  Tapis Files are removed from the run folders (open question 2 sets where).

## Review outcome (2026-12-12): required changes

Three reviews (architect: fits with changes; skeptic: revise; security: high risk as written, medium once blockers are
fixed). These changes are adopted into the design; they override earlier sections where they conflict.

**R1. Output contract (architect, verified in adapter code).** A `tapis_job` step (e.g. the dislocation app) binds a
file input to the previous step's raw output string, so a JSON result would be passed as a URL and fail
(`tapis.py` `_app_piece_task`, `app_piece.py`). The `geo_toolkit` step emits the **bare `tapis://` location** as its
`result` and prints the report line `{"status":"ok","svo_flow_outputs":{"result":"tapis://..."}}` like app and gather
steps; counts and provenance go in a second output or stdout. Test: a `geo_toolkit` step feeding a `tapis_job` input.

**R2. Where outputs go (architect + security).** Into the run's existing staging folder on `ls6`
(`tapis://ls6/<user scratch>/dynamo-runs/<run_id>/<step>/`, created per run with the caller's token,
`main.py` 5192-5207). The adapter passes that location to the actor; the actor never chooses a system or path, refuses
`..` (also percent-encoded) and absolute paths, and writes only with the caller's token (no service write credential).
Set `graph_output_tapis_systems=ls6`.

**R3. Wiring (architect).** `get_code` gains `geo_toolkit`; the snippet reads `SOURCE_URI`, `OPERATION`,
`PARAMS_JSON`, `STUDY_AREA`, `OUTPUT_LOCATION` through `env_from_args`. The operation name needs a constant setting:
a small `runtime.constants` field on transform specs (the one adapter change beyond the snippet). The wait becomes a
setting with a ceiling, and the step gets a maximum run time. Registrations are generated from the catalog.

**R4. A second actor, not a replacement (architect).** Register a new actor `dso-geo-toolkit` with its own image; the
existing `dso-geo-gdal` (`sha-eac4ad0`) keeps serving groundwater runs and by-hand tools. Removes the risk of breaking
groundwater runs and the need to merge `fix/dfc-hds-gma-actor` first (still worth merging, separately). Baseline for
toolkit code: mcp-suite main.

**R5. Security blockers (all required before approval):**
1. Writes as in R2, per user and run folder; no free-form output path.
2. The user's token travels in the actor message, which the actor's owner account and Abaco admins can read. State
   this exposure; check token lifetime in the step; run token-stripping over all error text (geopandas, pyarrow,
   tracebacks); test that no token appears in logs, outputs or errors (gate).
3. Toolkit actor fails closed without a host allowlist (CKAN host + Tapis only); geopandas/pyarrow never open URLs
   themselves; reads go through the vetted path.
4. Redirects: re-check scheme and host on every hop, refuse private and link-local addresses, strip the token unless
   the next host is allowed (urllib copies headers across redirects). Test with a redirect fixture.
5. Set Abaco memory and CPU limits on the toolkit actor before enabling it; stream downloads to disk with a byte cap;
   check Parquet footer row count and uncompressed size before reading; caps on features, vertices, graph edges,
   output size and run time; a concurrency limit per user.
6. Filters: a parser producing a syntax tree applied with vectorised masks or `pyarrow.compute` expressions; never a
   string to pandas `query`/`eval` or a pyarrow SQL/expression string; bounded length, clauses, depth and `in` lists;
   fields checked against the file's columns; negative tests (backticks, `@var`, dunder names, `__import__`).
Also: pin versions with hashes and the base image by digest; `pip-audit` in CI; format allowlist (Parquet, GeoJSON,
GeoPackage, FlatGeobuf); no `/vsi*` or `file://` inputs; outputs private to the caller; never auto-publish to CKAN;
record provenance and written paths for cleanup.

**R6. Correctness guards (skeptic).** Every operation reports rows in and out, bounds, coordinate system and key type;
fails on zero input rows unless allowed, and on a missing coordinate system; the study area is EPSG:4326. Block ids
are 15-character strings everywhere (Colorado's state code is `08`; numeric ids lose the leading zero); test with a
leading-zero code. Cuts test geometry exactly after any bounding-box prefilter.

**R7. Probes before building (skeptic + security).** Three small checks, no toolkit code, each approved:
(a) Abaco memory and time limits for a test actor; (b) reading one area of a state-sized GeoParquet through a CKAN
download link (bytes read, time; with redirect handling per R5.4); (c) a Tapis Files round trip into a run staging
folder and out to a later step (checksum and feature count match). A failed probe switches that part to the fallback
(Tapis app job, or files pre-split by county) before any catalog code.

**R8. Housing units block Phase A independently (skeptic).** No inventory exists. **User decision:** generation is
its own registered step that the agent composes (pyncoda per county, output `housing_unit__inventory`). pyncoda is
third-party code (review its source and dependencies; approval before adding) and reads public Census tables from an
outside service, so its host goes on that step's allowlist and into the security review. Review (2026-12-12, read-only, pyncoda commit 546d176): run it as a
**Tapis app job** (own container, like the dislocation model), not an actor operation. Entry point
`generate_hui_functions(...).generate_hui_v2_for_incore()` with `use_incore=False` (the default `True` logs in to
IN-CORE interactively and **uploads** the result), figures and codebook off. Parameters: county FIPS (`08013`),
vintage (`2020`, matching TIGER 2020 blocks), seed (default 9876, recorded with the run). No data inputs; output CSV
with `huid, blockid (15-char text), bgid, numprec, ownershp, vacancy, ...` — covers what the dislocation model
needs. Outside service: `api.census.gov` (about a dozen requests per county, cached), which since 2026-05-12
requires a free `CENSUS_API_KEY`, injected as a secret, never a job argument. Not on PyPI: install from a pinned git
commit; many loose (minimum-only) dependencies to pin. MPL-2.0 (wrapping is fine). Active, single maintainer.
Unverified: whether ls6 compute nodes can reach `api.census.gov`. Whether IN-CORE already has a Boulder inventory
needs an IN-CORE login (unknown). **Superseded for Phase A (2026-12-14, user):** the inventory is built from Census
counts with `expand_counts` (section 11). The ls6 reach test was not answered: 3 jobs on 2026-12-14 could not run any
command in the borrowed `dynamo-scratch-setup` image (its busybox lacks `libdl.so.2`).

**R10. Scope (user decision).** networkx stays in v1 against the skeptic's advice. `network_paths` ships with
the R5.5 caps (nodes, edges, service-area radius, source points) and its own tests; it is not on the Phase A
critical path, so Phase A does not wait for it.

**R11. Token in actor messages (user decision).** Keep the existing pattern; the exposure is documented (R5.2) and
the lifetime check and no-token-in-logs test are gates.

**R9. Location choice in A8.** With the study area as a parameter and `/datasets/find` ignoring area filters, A8 shows
the agent composing the chain, not choosing files by location.

## Probe results (2026-12-12, Claude, user-approved)

**(b) Reading one area.** CKAN-uploaded files answer range requests directly: `206 Partial Content`, `Accept-Ranges:
bytes`, no redirect (tested on the uploaded `pre_surface.tif`). Colorado 2020 blocks (TIGER, 140,345 blocks, 218 MB
zip) converted to GeoParquet sorted along a Hilbert curve with a bbox column: 119 MB at any row-group size. Bytes
read for an area (local file, counted):

| Row group size | Marshall Fire survey area (8 blocks) | Boulder County (6,893 blocks) |
|---|---|---|
| 10,000 rows | 21.1 MB, 3 of 15 groups | 56.2 MB |
| 2,000 rows | 2.6 MB | 20.1 MB |
| 1,000 rows | 2.6 MB, 3 of 141 groups | 12.2 MB |

Decision from the probe: stored vector files use 1,000-row groups, Hilbert-sorted, with the bbox column. Not yet
done: the same read over HTTP from a CKAN-hosted copy (needs the Colorado file in CKAN; rollout step 8).
GEOID20 arrives as a 15-character string with the leading `08` (R6 confirmed).

**(c) Tapis Files round trip.** With the user's token, an 8-block GeoParquet was written to
`tapis://ls6/scratch/06659/wmobley/dynamo-runs/probe-geo-toolkit-20261212T093522/cut_blocks/blocks.parquet` (0.5 s)
and read back (0.1 s): same SHA-256, 8 features, EPSG:4326, block id still text. Not yet done: a `tapis_job` step
taking that location as a file input (needs a job; first end-to-end run).

**(a) Actor limits.** Abaco refused `mem_limit` and `max_cpus` for this account: "only admins and privileged users
can set mem limit / max CPUs". A throwaway actor without limits (deployed image `sha-eac4ad0`) reported no limits
(`mem_limit`, `max_cpus`, `max_workers` null; not privileged); `gdalinfo` on a 1.5 MB CKAN file took 7.1 s cold and
4.9 s warm (Abaco runtime 4 s and 1 s). The actor was deleted. **R5.5 cannot be met as written**: limits on the
actor need a TACC Abaco admin, or the actor must cap itself (see Open questions).

## Open questions

0. **Actor memory and CPU limits (blocks R5.5).** *2026-12-12: the user is asking TACC Abaco admins (a few days); the in-code caps are built meanwhile as a second layer; the toolkit actor is not enabled until limits are set.* Ask TACC Abaco admins to set limits on the toolkit actor (or make its owner privileged); and/or have the actor cap itself in code (process memory limit with `resource.setrlimit`, byte and feature caps before reading). Which?
1. **One registered step per (operation, variable, format)** until DYNAMO's matching rule changes (proposed by
   Claude from the code, section 2). Confirm, or ask for the matching change as a separate design.
2. **Tapis Files for actor outputs:** which system, folder layout per run and step, retention, and whether the
   caller's token can write there (else the actor needs its own credential — a security question).
3. **Reading only the study area from remote GeoParquet** through CKAN download URLs (which redirect). Test before
   approval: read one state's blocks by area from a CKAN-hosted file and record bytes read and time. Fallback if it
   fails: download within a size limit (to be set from the actor limits), or host the files on Tapis Files.
4. **Wait ceiling** for actor-backed steps (proposed 30 minutes).
5. **Actor limits on Abaco** (no memory or CPU limit is set today): who measures, and the acceptable state-sized read.
6. **Converting and hosting the national and state Census files once:** where, and published as CKAN resources?
7. ~~**Housing-unit inventory:** pyncoda per county — approved tool? who runs it?~~ Resolved 2026-12-14: Census counts and `expand_counts` (section 11).
8. **Location search fixes** (`/datasets/find` area filter, CKAN `spatial` field): here or separately?
9. **Publish run outputs to CKAN**, or keep them with the run only?
10. **The two built-in boundary steps** that call operations no actor has: fix them with toolkit operations, or remove?

## Decisions

| Date | Decision | Source |
|---|---|---|
| 2026-12-12 | One shared toolkit used by hand and inside DYNAMO runs. | User |
| 2026-12-12 | Scope: aim for most of geopandas; at minimum cut, reproject, join by location, sum by area. Existing raster operations stay. | User |
| 2026-12-12 | The library lives in `mcp-suite/servers/geo`. | User |
| 2026-12-12 | Phase A waits for the toolkit; no hand-made Census inputs. | User |
| 2026-12-12 | **The Geo Actor is the runner** for steps inside runs too, through a built-in adapter step, as the groundwater steps already do. Tapis app jobs only as a fallback. The earlier claim that an actor cannot be a step was wrong: built-in steps call it today. | User (Claude corrected the finding) |
| 2026-12-12 | geopandas approved; GeoParquet is the stored format. | User |
| 2026-12-12 | Approved: pyogrio, pyproj, pandas, pyarrow, networkx (in v1), momepy, libpysal, esda, scipy (added when first used). osmnx not included. | User |
| 2026-12-12 | Actor outputs from steps inside runs go to Tapis Files. | User |
| 2026-12-12 | networkx (`network_paths`) stays in v1, with caps; not on the Phase A critical path. Skeptic's narrower scope declined. | User |
| 2026-12-12 | Housing-unit inventory generation is its own composed step (pyncoda), not a hand-made file. | User |
| 2026-12-12 | Token in actor messages: keep the existing pattern, documented, with lifetime check and log test as gates. | User |
| 2026-12-14 | pyncoda approved (pinned commit 546d176, dependencies pinned); Census key: reuse the one from the population-projections research (`CENSUS_API_KEY`), injected as a secret. | User |
| 2026-12-14 | **Phase A builds the housing-unit inventory directly from Census counts (H12, H5) with a new `expand_counts` operation, and block-group shares from P9, instead of pyncoda.** The dislocation model reads no per-home race, Hispanic origin or income. pyncoda's approval stands for later models that need those fields. Adds CSV output for tables. | User (Claude proposed) |
| 2026-12-14 | **Register the toolkit actor now without Abaco memory/CPU limits**, relying on the in-code caps (6 GB `RLIMIT_AS`, row/byte/time caps); TACC limits are added when they arrive. Supersedes "not enabled until limits are set" (open question 0). | User |
| 2026-12-12 | Probes R7 (a)-(c) may run after the spec is approved, with a result reported before building. | User |
| 2026-12-12 | Adopted from reviews: bare `tapis://` output + report line; ls6 run staging folder; separate `dso-geo-toolkit` actor; security blockers R5.1-6; correctness guards R6; probes first. | Reviews, adopted by Claude |

## User feedback / decisions

- 2026-12-12: "why can't we update the geoactor?" — led to the rewrite around the actor.
- 2026-12-12: approved geopandas and GeoParquet; asked which other libraries spatial ETL and analysis (joins,
  network analysis) need — answered in section 4.
- 2026-12-12: "approve all, networkx now, outputs to Tapis Files".
- 2026-12-14: "can we do this through straight analysis instead of using the library?" — yes; section 11.
- 2026-12-12 (after reviews): keep networkx in v1; housing units as a composed step; accept the token pattern,
  documented; probes may run after approval.
