# WatchMaker 2.0 — feature-gap report

**Snapshot:** `4f53861` (local `main`, three commits ahead of `origin/main`;
nothing pushed), plus **Increment A, Phases 1–4, the frontend redesign, the
complete nine-stage reverse-engineering workbench, genuine B-rep CAD and the
advanced benchmark gallery** in the working tree (uncommitted). The Python
suite, the Node UI smoke suite and the real-browser integration suite pass on
this tree; nothing was committed, pushed or screenshotted.

**B-rep and benchmark layer added:** `watchcad/brep.py` builds a typed analytic
feature graph through CadQuery 2.8 / OpenCascade 7.9. It exports genuine AP214
and AP242 STEP, re-imports the result through the same kernel and validates
solid count, validity and volume before the package may claim B-rep. Typed
feature documents (`custom.features`) support primitives, extrusions,
revolutions, gears, sweeps, springs, booleans, fillets, chamfers, shells and
holes. `model.step` is now the B-rep assembly when the optional backend is
present; `model.faceted.step` remains the explicitly labelled triangle fallback.
The default Opera Vantara rebuilds 414 scene parts (analytic gears and
revolved/prismatic case parts where recoverable, with honest `bounds` fallback
for the sculpted automaton detail meshes) and re-imports the full assembly.
Its visible figurine on a carved gold throne, pale-gold elephant-head medallion crest, camo grand
piano with white tiger, tawny lion on a dense baguette plaque, spherical
rose-gold tourbillon cage, exposed skeleton movement details, pavé barrels,
camo-set white-metal lugs and fluted crown/violin crank are reference-guided
multi-part 3-D sculpted meshes (`watchcad/vantara/`, public facade
`vantara_models.py`): genuine volumetric geometry with multiple colours and
materials, bevelled baguette tiles (including the subdial camo border and
piano/plaque mosaics), lathed pavé barrels, toothed hardware, no pasted image
sprites and no embedded reference maps. They were refined against a local-only
bank of public web product images and video frames (official film, press stills
and clips) that is not committed or redistributed. They are recorded as
visual-only approximations without wordmarks. The My Designs gallery keeps
five source-grounded starters separate from three original advanced benchmarks,
including the independent Bugatti Chiron W16 study with four editable B-rep
suspension springs.

**Implementation log:** Increments A and Phases 1–4 are implemented in the
working tree. The scorecard rows for the affected areas are updated to ✅ or ◐
where an important limitation remains. The original gap analysis below is kept
for context; sections marked **Delivered** describe what is now present.

**Measurement foundation added (Phase 1 of the reverse-engineering roadmap):**
`references.py`, `measurements.py`, `calibration.py`, additive SQLite evidence
tables in `store.py`, and backend-only APIs in `api.py` now provide typed
references, pixel-to-mm and homography calibration, deterministic feature
extraction, provenance/confidence/uncertainty records, and explicit unknown
states. This is evidence management only: it does not by itself reconstruct
geometry. See `docs/PHASE1_MEASUREMENT_FOUNDATION.md` for the architecture, API,
limitations, tests and reproducible example.

**Reconstruction and engineering support added (Phases 2 and 3 of the reverse-
engineering roadmap):** `reconstruction.py` adds read-only silhouette comparison,
review-only spec proposals and bounded deterministic refinement;
`interference.py` adds assembly metadata, sampled mesh interference and swept-
volume reports; `kernel.py` is fail-closed about STEP; `calibre_geometry.py`
reports sourced-only calibre envelopes. All are backend-only and additive: no
canonical spec change occurs until an explicit, revision-fenced commit through
the existing `solve -> build_scene -> verify -> Studio.commit` pipeline, and no
`web/` file was changed. See `docs/PHASE2_RECONSTRUCTION.md` and
`docs/PHASE3_ENGINEERING.md` for details, limitations and reproducible examples.

**Reverse-engineering workbench added (all five phases of the dedicated
workbench):** `reverse_engineering.py`, `vision.py`, `reverse_jobs.py`,
`reverse_geometry.py`, `mechanics.py`, `re_validation.py`, additive
`re_projects` / `re_asset_metadata` tables, `/api/re/*` routes and a sixth
Reverse Engineering workspace group physical evidence inside one canonical
design session. Assets keep original bytes, provenance, units, transform and
hierarchy; meshes stay non-parametric; STEP stays fail-closed; conflicting
measurements are shown without selecting a value. The later phases add
deterministic features, capped and human-reviewed vision proposals,
process-local cancellable jobs, bounded alignment/plans with explicit approval,
revision-fenced apply and exact rollback, declared mechanism graphs, validation,
final commit and rollback. Canonical mutation still requires explicit reviewed
authorization. See `docs/REVERSE_ENGINEERING.md` for the full acceptance record,
API contracts, library evaluation, tests, benchmark and accuracy limits.

**Frontend redesign delivered (working tree, uncommitted):** `web/index.html`,
`web/style.css`, `web/app.js` and `web/viewer3d.js` were rebuilt around four
workspaces — Design Studio, Engineering Studio, Optimisation Lab and My Designs
— with Settings kept separate and the navigation rail collapsible. The shell
uses a compact dark industrial-luxury design system (near-black surfaces, one
champagne accent, Inter plus monospace labels, tabular numerals, square
corners) with no gradients, glassmorphism or nested cards. Every existing DOM id
and the `window.WatchCAD` / `window.WatchCAD3D` contracts are preserved, so the
fake-DOM smoke harness and the real Firefox suite still pass. Business logic
stays in the backend; the frontend only calls existing endpoints.

- **Starters and benchmarks:** five source-grounded parametric starters
  (`watchcad/starters.py`, `POST /api/designs`, `/api/reset {starter}`) with
  *Opera Vantara Green Camo* as the default; three original advanced benchmarks
  (W16 automaton, celestial orrery, Bugatti Chiron tourbillon) are listed
  separately in My Designs and the intelligence catalogue.
- **Design Studio:** viewport-dominant layout with a contextual inspector,
  orbit/zoom/pan, orthographic/perspective toggle, six named views, wireframe,
  screenshot, select/isolate/hide and explode; the AI assistant is a separate
  drawer rather than a permanent panel.
- **Engineering Studio:** three-column hierarchy / viewport / properties layout
  with six tabs (dimensions, validation, materials, assembly, provenance,
  references) backed by the existing solver, verifier, interference and
  reconstruction APIs.
- **Engineering > Refs workbench:** upload a reference, edit metadata, calibrate
  scale, enter a manual measurement with uncertainty/confidence/provenance,
  compare the model and read the advisory report. Eligibility and comparison
  results come from `/api/measurements` and `/api/reconstruction/compare`; the
  UI does not re-implement those rules.
- **Optimisation Lab:** objective and constraints, one Pareto scatter,
  candidate comparison against the baseline, 3D preview and explicit
  apply/rollback.
- **My Designs:** real persisted designs and live sessions with spec-derived SVG
  thumbnails, version/validation metadata and create/duplicate/rename/delete/
  open/export; a separate Advanced benchmarks gallery creates the W16, orrery
  and Chiron studies; the server's factory `default` session is hidden unless it
  is the one currently open.

The redesign is frontend-only plus the additive starter/library endpoints; it
does not rewrite the solver, geometry or agent pipeline.

**Delivered in this working tree**

| Phase | What is now end-to-end |
| --- | --- |
| A | Component-aware editing and a deterministic five-axis critic (`components.py`, `critic.py`, `/api/component/context`, `/api/critic`, Critic tab) |
| 1 | Parametric geometry and rendering: central material/finish library, lens/chamfer/arc/knurl primitives, detailed case/dial/hand furniture, scene validation, low/medium/high/ultra quality presets, GLB UVs and PBR extras (`materials.py`, `mesh.py`, `parts.py`, `verify.py`) |
| 2 | Source-backed movement database: four manufacturer-published calibres, per-field provenance, append-only corrections, migration, search/catalog/detail/propose/compatibility API and Movement tab (`movements.py`, `schema.py`, `api.py`, `web/app.js`) |
| 3 | Real multi-objective optimisation engine: deterministic candidate field, hard constraints, mixed min/max objectives, Pareto dominance, NSGA-II non-dominated sorting, crowding distance and reproducibility metadata (`optimise.py`) |
| 4 | Optimisation Lab: selectable scatter axes, frontier/dominated/infeasible split, candidate inspection, baseline diff, constraints, 3D preview, explicit confirm-apply, new-version apply and undo/rollback (`api.py`, `web/app.js`, `web/index.html`, `web/viewer3d.js`) |
| 2 (reconstruction) | Read-only reference-to-model silhouette comparison, review-only measurement proposals, bounded deterministic refinement and explicit revision-fenced commit (`reconstruction.py`, backend-only `/api/reconstruction/*`, `analysis_reports`) |
| 3 (engineering) | Assembly metadata, sampled AABB/triangle interference with nested-part detection, swept-volume sampling, sourced-only calibre envelopes and a fail-closed STEP probe (`interference.py`, `kernel.py`, `calibre_geometry.py`, backend-only `/api/engineering/*`) |
| 1–5 (reverse workbench) | Session-bound evidence project, byte-preserving asset ingestion with provenance, non-parametric mesh roles, fail-closed STEP, measurement disagreement review and retirement, deterministic features, capped vision proposals with report-level review, cancellable jobs, bounded alignment/plans with approval, revision-fenced apply and exact rollback, declared mechanism graphs, validation, final commit and rollback (`reverse_engineering.py`, `vision.py`, `reverse_jobs.py`, `reverse_geometry.py`, `mechanics.py`, `re_validation.py`, `/api/re/*`, sixth workspace) |

**Method:** read the schema, solver, mesh/parts, verifier, optimiser, exporters,
store, agent tools/planner/chat/knowledge/research, HTTP API, and the web client
(`app.js`, `viewer3d.js`, `index.html`). Capabilities are only marked **exists**
when they are implemented end-to-end and covered by a test or documented UI
behaviour. Nothing was inferred from the product brief alone.

**Status legend**

| Mark | Meaning |
| --- | --- |
| ✅ | Implemented and exercised by the suite or documented UI behaviour |
| ◐ | Partly implemented; an important part of the requested feature is missing |
| ✗ | Not present in this repository |

---

## Summary scorecard

| Requested area | Status | Short verdict |
| --- | --- | --- |
| Image-to-design | ◐ | Deterministic image→spec/package pipeline now measures the silhouette, case/dial/strap palette and salient dial regions, authors validated low-relief `custom.parts`, writes a canonical spec and can build/mesh/verify the package (`image_build.py`, CLI `from-image`, `/api/image-build`, Studio panel); no scale calibration, semantic identification, exact figurine likeness, logo/trade dress or hidden movement is inferred |
| Physical-watch reverse engineering | ◐ | Nine-stage workbench groups assets, calibrations, measurements, features, bounded geometry, declared mechanics, validation and reviewed commits in one canonical session; no photogrammetry, automatic solid reconstruction from meshes, complete kinematic proof or real multi-view benchmark yet |
| AI design critic | ✅ | Deterministic five-axis rubric with scores, evidence, findings and safe fixes (`critic.py`, `/api/critic`, Critic tab); no LLM-generated numbers |
| Design variations with explanations | ✅ | Existing variant pipeline, deterministic rationales, preview-before-apply |
| Conversational component editing | ✅ | Viewer selection resolves to a component scope; mutating tools and the planner refuse out-of-scope fields (`components.py`, focus threading) |
| Component isolation / visibility / selection | ✅ | Group visibility, isolate presets, per-part picking, hover and selection HUD |
| Section-plane inspection | ✅ | Live clipping-plane assembly view in the Three.js viewer, plus 2D section drawings |
| Distance / angle / clearance measurement | ✗ | No on-model measurement tools |
| Exploded views / highlighting | ✅ | Explode 0–250 %, per-part tint, gear and layer presets |
| Parametric geometry detail | ◐ | Case/bezel/lug/crown/crystal/caseback and dial/hand furniture are spec-driven mesh approximations; optional analytic B-rep exists for the scene and typed features, but 24 default parts fall back to bounding boxes and threads/drafts are absent |
| PBR rendering and quality presets | ✅ | UV/PBR GLB, IBL/shadows, low/medium/high/ultra tiers, dial-art normal maps, multi-material procedural 3-D scene sculpts, optional generic embedded alpha-cutout relief textures with sRGB/MASK handling and disposal, texture reuse and lazy on-demand render; no dynamic LOD |
| Geometry/scene validation | ✅ | Missing/disconnected parts, positions, collisions, invalid dimensions, references, generation failures and B-rep outputs; not a manufacturing release |
| Version history / snapshots / undo / redo | ✅ | Checkpoints, labelled versions, candidate apply as a new version, undo/rollback; no full side-by-side visual comparison UI |
| Render/engineering consistency | ◐ | One scene feeds glTF, the Three.js viewer and the canvas fallback; B-rep feature solids are triangulated from the same analytic geometry used for STEP; no pixel-equivalence test |
| Knowledge base: movements/calibres | ✅ | Four manufacturer-published calibres with per-field provenance; deliberately small source-gated set (`movements.py`, Movement tab) |
| Knowledge base: materials/processes/components | ◐ | Central PBR/density library plus 20 curated entries; process data and real material certificates remain thin |
| RAG / source-grounded retrieval | ◐ | Curated lookup plus optional live search with URL/timestamp; no chunked corpus or embeddings |
| Multi-objective optimisation | ✅ | Five deterministic objectives, hard constraints, reproducible seed/signature and real solver+mesh+verifier per candidate |
| Pareto frontier | ✅ | Pareto dominance, NSGA-II non-dominated sorting, crowding distance, selectable scatter axes and frontier/dominated split |
| Tolerance stack / DFM / interference | ◐ | Worst-case stack, DFM, tooth outlines plus sampled AABB/triangle interference and swept-volume reports (containment-aware, provenance-labelled); no assembly-wide solid-kernel interference or certified clearance |
| Structural constraints | ✗ | No FEA, stress, deflection or fatigue model |
| Movement compatibility | ✅ | Structured PASS/WARNING/FAIL/UNKNOWN checks for diameter, height, mounting, stem/crown, dial, hands, date and caseback; UNKNOWN never silently passes |
| True STEP export | ✅ | Optional CadQuery/OCP path emits AP214/AP242 B-rep assemblies and per-part solids, then re-imports and validates them; faceted STEP remains the labelled fallback when the kernel is absent |
| Solid booleans / fillets / chamfers / threads | ◐ | B-rep feature documents support union/difference/intersection, fillet, chamfer, shell and holes; drafts and true screw threads remain absent |
| True involute gears | ✗ | Exact ratios and centre distances, presentation-grade cycloidal profiles with meshing phase clearance |
| BOM / manufacturing docs | ✅ | BOM, process notes, test plan, drawings, manifest hashes |
| Versioned spec / migration | ✅ | `SCHEMA_VERSION = 4` with a pure additive migration chain and history entry |
| Background jobs | ◐ | Threaded HTTP server, agent cancel/timeout and token-guarded UI runs; optimisation is still synchronous in-request with no durable job record |
| Provider usage / cost | ◐ | Token usage is reported when the provider returns it; no price table, aggregation or persistence |
| Mesh LOD / simplification | ◐ | Low/medium/high geometry presets, capped texture sizes with reuse and per-quality scene cache; no distance-based decimation |
| Session / project isolation | ✅ | Per-session studio, conversation-scoped design sessions, session-scoped BYOK keys |
| Cross-layer regression tests | ◐ | Python tests plus the smoke suite and real-browser sections 1–25 covering spec→scene→GLB→API→UI, all workspaces, B-rep round trips, the benchmark gallery and the full reverse-engineering workflow including apply/rollback and final commit; no solid-CAD or pixel-equivalence assertion |

---

## 1. AI design intelligence

### 1.1 What already exists

- **Image upload and vision chat** — up to four images per turn, data-URL
  validation, size limits, re-sent only for recent turns, and a vision-model
  setting per provider (`web/app.js`, `watchcad/agent/chat.py`,
  `watchcad/llm.py`). The UI also has an explicit "analyse this reference"
  action.
- **Honest vision policy** — prompts forbid inferring exact dimensions from a
  photo and require visual impressions to be labelled as impressions
  (`watchcad/agent/prompts.py`).
- **Variations** — deterministic blueprints with labels, rationales, changed
  fields, per-candidate verification, preview before apply, and the existing
  validated variant pipeline (`watchcad/agent/planner.py`,
  `/api/agent/variants`, `/api/agent/variant`).
- **Searchable curated knowledge** — `/api/agent/knowledge` and the
  `lookup_reference` tool; the agent can cite curated entries and research
  results with provenance.
- **Component inspection** — `inspect_component` resolves a name to parts,
  bounds, volume, triangle count and train nodes; `inspect_geometry` returns the
  scene tree and mass; `get_field_dependencies` explains knock-on effects.
- **Selected-part context** — clicking a mesh selects it, shows a HUD with name,
  group and bounding-box size, and emits `watchcad:select-part`.
- **Delivered — structured critic** (`watchcad/critic.py`, `/api/critic`, Critic
  tab): five deterministic axes with scores, evidence, findings, schema-valid
  safe fixes and provenance. LLM output never supplies the numbers.
- **Delivered — selection-scoped editing** (`watchcad/components.py`): the
  selected part resolves to writable fields, locks, checks and scene parts;
  chat and agent mutation refuse out-of-scope fields and name the owning
  component in the refusal.

### 1.2 What is missing

- **Image → structured specification is delivered, but bounded.** The
  `image_build` pipeline measures a planar silhouette, classifies the visible
  palette and authors abstract relief parts, then writes a canonical spec and
  can build the full package. It still cannot infer absolute scale without a
  calibration, identify a movement, prove a gem count, reproduce a logo or
  decompose a scene into named figurines; those limits travel with every
  result and the reviewer can delete any authored part.
- **No automatic sketch/photo semantic decomposition.** Case silhouette,
  palette and salient regions are measured; indices, hands and object identity
  are not yet classified from shape.
- **Delivered (was missing): image-derived design lineage.** Uploaded references
  are stored as session-scoped design evidence with source, units, transform,
  hierarchy and component scope; calibration and measurement records are shared
  with the Engineering workbench.
- **No per-component overrides.** Selection scopes *which global fields may be
  edited*, but a dial-specific colour that differs from the global dial colour
  is not modelled.
- **Delivered (was missing): structured critic.** Five explicit axes now return
  scores, evidence, issues, fixes and provenance from the solved spec, scene and
  verifier.
- **Delivered (was missing): selection-scoped editing.** The selected component
  is injected into chat/agent requests and mutating tools refuse out-of-scope
  fields.

### 1.3 Genuinely new / delivered here

- A deterministic **image-brief extractor** *(partly delivered as review-only
  evidence)*: the server validates raster features and vision proposals against
  explicit schemas, attaches confidence/caps/source references, rejects exact
  claims and asks the user to review them. Conversion to spec values happens
  only in bounded, checksum-fenced plans with explicit approval; an unconstrained
  vision-model-to-patch path is still not implemented.
- A **structured critic** *(delivered)* with named axes and deterministic
  evidence collectors, returning scores, issues, fixes and provenance. The LLM
  may explain the report; it must not invent the numbers.
- **Selection-scoped editing** *(delivered)*: selected component → allowed
  fields, current values, relevant checks, and a validated conversational edit
  path.

---

## 2. Advanced 3D workspace

### 2.1 What already exists

- Three.js viewer with IBL, shadows, orbit/pan/zoom-to-cursor, fit and named
  views (`three`, `dial`, `crown`, `gears`, `layers`) plus assembly views
  (`front`, `rear`, `left`, `right`, `top`, `bottom`, `section`, `exploded`).
- Group visibility toggles, isolate presets (`Movement`, `Complications`), dimmed
  excluded groups, **per-part** hide/show and isolation, hover/selection tint,
  and a selection HUD.
- **Live section clipping plane.** The section assembly view applies a real
  `THREE.Plane` to every part material, with axis/target control from the
  server's assembly manifest.
- Exploded assembly from 0–250 %, layer clustering and rigid-band offsets.
- Component highlighting on hover and selection; picking ignores hidden parts.
- Server-side history: checkpoints, labelled versions, undo/redo, version
  lookup, `compare_specs`, design references, persisted design snapshots.
- The same scene payload drives the glTF export, the Three.js viewer and the
  no-WebGL canvas fallback, so parts, colours, bounds and mass come from one
  source.
- **Delivered — render presets.** Low/medium/high tiers change tessellation,
  shadow-map size, device pixel ratio and procedural texture size. The server
  caches scenes per quality; the viewer caps pixel ratio, reuses generated
  textures and renders on demand. Dimensions and verification are identical
  across presets.
- **Delivered — candidate preview.** Session-scoped, short-lived preview tokens
  let `/api/model.glb` and `/api/scene` render a candidate without mutating the
  live studio.
- **Delivered — B-rep scene.** Optional analytic solids from the same scene feed
  both the viewer triangles and genuine STEP, without changing the live scene
  contract.

### 2.2 What is missing

- **Measurement tools.** No pick-pick distance, angle, radius, wall-thickness or
  clearance measurement; no snapping to vertices/edges/faces; no measurement
  list or unit readout.
- **Side-by-side visual comparison.** History is textual/spec-level. There is no
  split viewport, ghost overlay, difference highlighting or before/after camera
  sync.
- **Reliable undo/redo across UI and agent.** Undo/redo exists in the server
  session, but there is no unified client-side gesture history for camera,
  visibility, explode, selection and spec edits.
- **Automated render/geometry consistency test is still partial.** New tests
  assert quality-independent dimensions/verification, part presence, layer order,
  GLB UVs and PBR extras, and B-rep→STEP round trips; no pixel-level or
  solid-CAD equivalence test exists.
- **The software fallback lacks live clipping.** The WebGL viewer has the section
  plane; the canvas fallback is depth-sorted triangles without a clip pass.

### 2.3 Genuinely new / delivered here

- *Delivered:* live X/Y/Z clipping through the section assembly view, driven by
  the manifest and applied to the real Three.js materials.
- *Delivered:* per-part visibility and isolation layered on top of group state.
- *Delivered:* front/rear/side/top/bottom/section/exploded assembly views with
  camera/manifest support.
- *Not delivered:* measurement mode, cap geometry, side-by-side snapshot
  comparison and the software-renderer clip pass.

---

## 3. Horology knowledge base

### 3.1 What already exists

- `watchcad/agent/knowledge.py`: **20 curated entries** — 5 materials, 3
  crystals, 3 movement envelopes, 3 standards, 3 processes, 3 components.
- Every entry has a status (`reference`, `standard`, `estimate`) and a label;
  lookups are tiered (exact name/alias, prefix/substring, then summary text).
- `research.py`: optional live search and source fetch with SSRF protection,
  size caps, URL and retrieval timestamp, and a clear "unavailable" result.
- Spec provenance supports `sourced`, `source_url`, timestamps and `not_found`.
- Prompt guidance forbids inventing specifications and requires labelling
  estimates.
- **Delivered — source-backed movement database** (`watchcad/movements.py`):
  ETA 2824-2, Miyota 9015, Sellita SW200-1 and Seiko NH35A. Each field carries
  `verified`, `secondary`, `estimated` or `unknown` provenance; unpublished
  values stay `null`/UNKNOWN. Records are append-only corrected, migrated and
  validated, and live only on the server (`/api/movements*`, Movement tab).

### 3.2 What is missing

- **Movement coverage is deliberately small.** Four manufacturer-published
  records are enough to exercise sourcing, provenance and compatibility, not to
  serve as a general calibre catalogue. New records must cite a source.
- **Thin material properties.** Density and hardness only; no elastic modulus,
  yield strength, thermal expansion, machinability or supplier form data.
- **Thin process data.** No feeds/speeds, tolerances by process, minimum feature
  size, surface finish capability, or cost drivers.
- **No standard fasteners/components catalogue.** No screw standards, spring
  bars, gaskets, O-ring sizes, crystals by diameter/thickness, crowns/tubes,
  caseback threads or sealing systems.
- **No complete assembly/engineering constraint model.** Movement compatibility
  now adds structured mounting, stem/crown, hand, date and caseback checks, but
  this is still not a general constraint solver or a physical release gate.
- **No RAG.** Lookup is keyword matching over a hand-written list. There is no
  document corpus, chunking, embedding/index, hybrid retrieval, reranking or
  citation-anchored answer construction.
- **General curated-entry provenance is still thin.** Most `knowledge.py`
  entries have no `source_url` or `retrieved_at`; the default note honestly says
  no datasheet was fetched. The movement database does not inherit that gap.

### 3.3 Genuinely new / delivered here

- A source-gated calibre dataset *(delivered, small set)* with explicit
  `verified | secondary | estimated | unknown` status, source URLs, retrieval
  date, and "unknown" fields that are never filled by guesswork.
- Expanded material/process/component tables with units and test methods
  *(not implemented here)*.
- A local, dependency-free retrieval layer (token index + BM25-style scoring)
  over curated documents and user-imported datasheets, returning passages with
  source spans *(not implemented here)*.
- A knowledge answer builder that refuses to answer when no source supports the
  claim *(not implemented here)*.

---

## 4. Advanced engineering optimisation

### 4.1 What already exists

- `watchcad/optimise.py`: five objectives — weight, cost, manufacturability,
  tolerance, assembly. Each candidate is a real set of spec changes; the solver,
  mesh builder and verifier run per candidate. Nothing is applied automatically.
- Metrics include mass, material/process cost, part and complication counts, DFM
  failures, tolerance failures, stack margin and failing checks, each with a
  provenance label (`calculated` / `estimated` / `needs_test`).
- Hard constraints (schema validity, locks, solver success, verification and a
  usable material density) are reported separately from objectives. The engine
  uses mixed min/max objective vectors, Pareto dominance, NSGA-II
  non-dominated sorting and crowding distance. The single-objective `winner`
  is a recommendation from the finite probe set, reported separately from the
  Pareto front; no global-optimality claim is made.
- A deterministic seed/signature records baseline checksum, objective, axes,
  budget and generator version. Every candidate reports baseline deltas,
  constraints, verification and provenance.
- Verifier already covers: movement/dial fit, stack and hand clearance, gear
  centre distances and outline interference, tooth conflicts, kinematics, power
  budget/reserve, worst-case tolerance stack, DFM (water resistance, lug width,
  hand/crystal clearance) and physical `needs_test` items.
- Variants are applied through the validated pipeline, with locks respected.

### 4.2 What is missing

- **Global or continuous search.** The field is a finite, deterministic probe
  set; there is no adaptive sampling, knee-point selection or guarantee that a
  better design lies outside the probes.
- **Structural constraints.** No stress, deflection, fatigue, impact or FEA.
  "Structural" is currently limited to geometric fit and interference.
- **Assembly-wide interference.** Phase 3 adds a bounded, sampled AABB/triangle
  interference report and a rigid-Z swept-volume report for hands, including
  nested-part containment detection. It is explicitly a `calculated_sample`
  diagnostic: sampling can miss a local contact, it does not perform an
  assembly-wide solid-kernel intersection, and it is not a certified clearance.
  Calibre-specific geometry is report-only and sourced-gated, not a generated
  solid.
- **Supplier/process constraints.** Cost tables are global constants; no supplier
  capability, minimum order, tolerance capability, lead time or process routing.
- **Tolerance stack sophistication.** Worst-case arithmetic only; no RSS/statistical
  stack, no sensitivity ranking, no Monte-Carlo, no measured distributions.
- **Movement rotor clearance and some hand-tube details.** The delivered
  compatibility report covers mounted, stem/crown, dial, hand-height, date and
  caseback checks where the source publishes the value, but not every calibre
  detail or swept rotor envelope.
- **Batch/background optimisation.** The endpoint runs synchronously and holds
  the studio lock; the UI guards against stale results with a request token, but
  there is no job queue, progress stream or resumable run.

### 4.3 Genuinely new / delivered here

- Pareto analysis *(delivered)* over the existing candidate metrics:
  non-dominated sorting, crowding distance, frontier/dominated split,
  per-objective deltas, explicit dominance links and selectable scatter axes.
- A constraint model *(delivered)* with blocking hard constraints and
  non-blocking caveats; unknown data stays UNKNOWN rather than passing.
- Assembly interference using deterministic mesh/AABB + triangle tests, reported
  as `calculated` with tolerance assumptions stated *(not implemented here)*.
- Supplier capability records and pass/fail evidence *(not implemented here)*.
- Optional Monte-Carlo tolerance study with a fixed seed and documented
  distributions *(not implemented here)*.

---

## 5. Manufacturing and CAD

### 5.1 What already exists

- Mesh kernel: revolve, tube, frustum, dome, torus, extrude, rounded slab, sweep,
  merge, outward winding and signed volume, plus delivered lens, chamfered disc,
  arc ring and knurled-disc primitives with UVs.
- Real STL (binary/ASCII), OBJ and glTF/GLB export; DXF/SVG/PDF drawing set;
  BOM, process notes, test plan, manifest hashes and build cache.
- Exact gear ratios and bounded meshing outlines; gear geometry feeds the scene
  and interference checks.
- Optional genuine B-rep through `watchcad/brep.py` and CadQuery/OCP: analytic
  scene solids, typed feature documents, booleans and modifiers, AP214/AP242
  export, OpenCascade re-import validation and `step_status.json` with the real
  backend/schema/method/volume facts.
- The faceted STEP writer remains explicitly labelled and is used only when the
  B-rep backend is missing or a build fails validation.
- Result provenance separates calculated, estimated, simulated and
  needs-test; the optimiser reports `simulated: false` and
  `physically_verified: false`.

### 5.2 What is missing

- **Full feature-history recovery.** The scene B-rep is analytic rather than a
  recovered manufacturer feature tree: most of the 414 Vantara parts (the
  sculpted automaton meshes) fall back to axis-aligned bounding boxes. There is
  no reverse-engineered sketch/constraint history from a mesh or photo.
- **Assembly mating and manufacturing features.** Booleans, fillets, chamfers,
  shells and holes exist in feature documents, but there are no assembly
  constraints, drafts, true screw threads, sheet-metal rules or CAM toolpaths.
- **True involute gears.** Ratios are exact, but profiles are presentation-grade
  cycloidal approximations with meshing phase clearance; no conjugate-action,
  contact-ratio, stress or wear study.
- **Manufacturing documentation depth.** No operation sheets with setup,
  fixtures, tooling, inspection gauges, tolerance capability or CAM toolpaths.
- **Validation evidence.** No material certificates, no first-article
  inspection, no bench data ingestion.

### 5.3 Genuinely new / delivered here

- *Delivered:* the CadQuery/OCP adapter, analytic scene reconstruction, typed
  feature graph, B-rep primitive/sweep/spring/boolean/modifier builders,
  AP214/AP242 STEP export, per-part STEP solids, kernel round-trip validation
  and honest `step_status.json` reporting.
- *Delivered:* the Chiron benchmark's four editable suspension springs and four
  seats as canonical feature documents, streamed to both the viewport and STEP.
- *Delivered:* mesh chamfer/lens/arc/knurl improvements, still labelled as mesh
  approximations where they are not B-rep features.
- *Not delivered:* true involute gear profiles and assembly-wide solid
  interference; the mesh sampling approach remains the interference method.

---

## 6. Project reliability

### 6.1 What already exists

- `meta.version` increments on writes; exports carry `SCHEMA_VERSION = 4`.
  `migrate_spec_dict()` is a pure additive migration that fills new fields from
  current defaults and records a history entry without guessing existing values.
- SQLite store: conversations, messages, tool events, summaries, latest design
  per session, conversation→design references. DB access stays in the server,
  not the frontend.
- Per-session studio and conversation-scoped design sessions; new conversations
  clone then diverge; session-scoped BYOK keys live only in process memory.
- Agent run control: cooperative cancellation, wall-clock budget, bounded
  repair iterations, streaming timeline events.
- Token usage is captured from provider responses and surfaced in run results.
- Spec, solver, geometry, B-rep, movements, exports, API, optimisation, agent and
  all five reverse-engineering phases are covered by the Python suite; the UI
  has a headless smoke suite and a real-browser integration suite with sections
  19–22 for the RE workflow and section 17b for the benchmark gallery.
- **Delivered — quality tiers.** Low/medium/high geometry presets, per-quality
  scene cache, capped/reused procedural textures and on-demand rendering. These
  are performance hints, not engineering-accuracy settings.

### 6.2 What is missing

- **Historical fixtures for every old schema version.** The additive migration
  chain is implemented and tested for legacy/current documents, but only the
  paths needed by this repository are covered.
- **Decision log.** Design references record checksums and labels, but not the
  rationale, alternatives considered, or who/what decided. Agent memory is
  conversation-scoped.
- **Background execution for optimisation/build.** Long work is synchronous in
  the HTTP request. The UI uses a request token to ignore stale results and the
  agent has cancellation/streaming, but there is no durable job record, progress,
  retry or resume for the optimisation lab.
- **Provider cost tracking.** No per-provider price table, per-run cost,
  monthly aggregation, budget guard, or persisted usage ledger.
- **Distance-based LOD.** Deterministic quality tiers exist, but there is no
  runtime decimation or camera-distance switching.
- **Full cross-layer regression tests.** Tests cover spec→solver→scene→GLB→API→UI
  behaviour, including quality invariance and movement provenance; no single
  test asserts agent prose, drawing labels and glTF node names all agree.
- **User isolation/authentication.** Session isolation is not security; the
  server is localhost-only and unauthenticated by design.

### 6.3 Genuinely new / delivered here

- Versioned spec migrations with additive behaviour and a recorded migration
  history *(delivered; exhaustive historical fixtures not added)*.
- A job runner (in-process, dependency-free) with status, progress, cancel and
  result retrieval, used by optimisation and package builds *(not implemented
  here)*.
- A provider usage ledger: tokens, model, endpoint, estimated cost, timestamp;
  keys never persisted. Cost tables are explicit and editable *(not implemented
  here)*.
- Mesh quality tiers generated deterministically from the same geometry, with a
  UI quality control and triangle-count readout *(delivered; no dynamic LOD)*.
- A "consistency contract" test: one solved spec → agent summary fields, scene
  parts/bounds, glTF node names and drawing labels must agree *(partial)*.

---

## 7. Genuinely new work, ranked by the requested priority

| Rank | Feature | Why it is new | Status here | Dependency |
| --- | --- | --- | --- | --- |
| 1 | Selection-scoped component editing | Selected part is not an edit target; no per-component overrides | Delivered (global fields only) | Existing picking + tools |
| 2 | Structured design critic | Only prose today; no axes, scores or evidence model | Delivered | Solver/verifier metrics |
| 3 | Image → structured spec extraction | No extraction schema or confirmation flow | Not implemented | Vision provider (optional) + field registry |
| 4 | Source-gated calibre database | 20 thin entries, no calibre records | Delivered (four calibres) | Curated data + provenance schema |
| 5 | Local RAG over curated/imported documents | Keyword lookup only | Not implemented | Knowledge base |
| 6 | Pareto frontier + multi-objective search | Single scalar ranking only | Delivered (finite probe field) | Optimiser |
| 7 | Assembly-wide interference + tolerance study | Tooth outlines only; worst-case only | Partial (sampled AABB/triangle interference, swept volumes, worst-case stack; no solid assembly boolean) | Mesh/B-rep kernel |
| 8 | Section plane + measurement tools | No 3D clipping or measurement | Partial (live clipping plane delivered; no on-model measurement) | Viewer |
| 9 | Version comparison view + decision log | Text/spec history only | Partial (candidate diff/undo) | Store + viewer |
| 10 | Spec migration + background jobs + usage ledger | No migration chain, durable jobs or cost model | Migration delivered; jobs/ledger not | Store/API |
| 11 | Real STEP / solid kernel | Not present; explicitly unavailable | Delivered (optional CadQuery/OCP, AP214/AP242, validated round trip) | Optional OCC install |
| 12 | True involute gears | Presentation profiles only | Not implemented | Gear module + tests |
| 13 | Mesh quality tiers / LOD | Fixed tessellation | Delivered (quality tiers); no dynamic LOD | Viewer/mesh |

---

## 8. Proposed increments (each independently testable)

### Increment A — Component-aware editing + structured critic (priority 1)

**Scope**

1. Add a component-context endpoint/tool: given a selected part/group, return
   the editable spec paths, current values, related checks and locks.
2. Make the chat/client pass the selected component and scope conversational
   edits to it. Reject out-of-scope paths with a clear message.
3. Introduce a deterministic critic module with axes:
   - proportions (case/dial/hand ratios, lug-to-lug vs diameter),
   - dial legibility (index style, contrast, hand/index overlap, date window),
   - aesthetics (finish/material/colour coherence, era consistency),
   - ergonomics (thickness, crown size, lug width, mass band),
   - component consistency (crystal/water resistance, caseback/crown, hands/movement).
4. Each axis returns a score, evidence items with units, issues with severity,
   deterministic fixes, and a provenance label. No LLM-generated numbers.
5. Add `/api/critic` (or extend the agent tool) and a UI critic panel.
6. Tests: scoped edit acceptance/rejection, every axis with known specs,
   determinism, and no mutation from critique.

**Explicit non-goals:** no aesthetic "AI taste" claims, no automatic image-to-spec
patch, no unconstrained geometry or export mutation from vision evidence.

**Status — implemented (uncommitted, awaiting user testing).**

| Scope item | Where | Verified by |
| --- | --- | --- |
| Component context endpoint/tool | `watchcad/components.py`, `GET /api/component/context`, `get_component_context` | `ComponentResolutionTests`, `CriticApiTests.test_component_context_endpoint` |
| Selection-scoped conversational edits | `ToolContext.focus`, `_check_focus`, planner focus filtering, focus threading through chat/orchestrator, `component` body field | `ScopedEditTests`, `test_agent_route_passes_the_component_focus` |
| Five-axis deterministic critic | `watchcad/critic.py` (proportions, dial legibility, aesthetics, ergonomics, component consistency) | `CriticTests` (ordering, determinism, no mutation, fixes, locks, focus) |
| Per-axis score, evidence, issues, fixes, provenance | `critique()` report schema | `test_five_axes_are_ordered_and_labelled`, `test_inconsistencies_produce_findings_and_schema_valid_fixes` |
| `/api/critic` + Critic tab | `watchcad/api.py`, `web/index.html`, `web/app.js`, `web/style.css` | `CriticApiTests`, UI smoke `critic` section |
| Tests | `tests/test_increment_a.py` (21 tests), `tests/ui_smoke.js` | `python3 -m unittest discover -s tests` → 222 OK across the whole suite; `node tests/ui_smoke.js` → all checks passed |

**Implementation limitations (must stay documented):**

- The critic is a rubric, not a certificate: it scores modelled data, not a
  physical watch, and it is not a production release gate. Its overall score is
  an equal-weight average of the five axes and is not comparable across
  unrelated design briefs.
- `aesthetics` and `dial_legibility` are explicitly `estimated` heuristics; WCAG
  contrast is computed on modelled colours and does not describe real lighting,
  printing, or applied-index reflectance.
- Mass and ergonomics bands use envelope estimates; they are not measured.
- Component ownership is a curated mapping. A field owned by two plausible
  components resolves to one specific owner, so a focused edit can be refused
  even when it is intuitively related; the refusal always names the owner and
  clearing the selection restores full-design editing.
- Component focus annotates critic findings (`in_focus`); it does not change the
  scores, because every axis still evaluates the whole design.
- Fixes are single-field, schema-valid and deduplicated. They do not explore
  multi-field trade-offs; that is deferred to the optimisation increment.
- Focus is a UX guardrail, not a security boundary: the session API remains
  local and unauthenticated.

### Increment B — Image-to-design workflow (priority 2)

**Status — partly implemented by the RE workbench.** Images are evidence with
deterministic features, capped reviewable proposals and bounded reconstruction
plans, but no vision model output becomes a spec patch automatically. Items 1–3
below are delivered in an explicit, review-only form; items 4–5 remain the
remaining scope for a scripted vision-model integration.

1. Define an `ImageObservation` JSON contract: palette, case shape family, bezel,
   lug style, dial layout, index style, hand style, finish, complications
   visible, confidence per item, and explicit "not determinable".
2. Vision model proposes observations; the server validates enums/ranges and
   converts only defensible observations to candidate patches with
   `source: image` and confidence.
3. A confirmation UI lists proposed fields, before/after values, confidence and
   why each was chosen. Nothing applies until accepted.
4. Tests use a scripted vision response (no network, no real LLM): valid,
   malformed, out-of-range, low-confidence and "unsupported dimension" cases.
5. Document that pixel measurements are not calibrated and are never presented
   as dimensions.

### Increment C — Knowledge base and local RAG (priority 3)

**Status — partial.** The source-gated calibre database is delivered;
BM25-style local retrieval, `/api/knowledge/search` and a citation UI are not.

1. Expand the curated dataset with source URLs, retrieval dates and explicit
   unknown fields. Calibre records are only added where a source is supplied.
2. Add a dependency-free BM25-style index over curated documents and imported
   text datasheets; return passages with document IDs, source and offsets.
3. Add `/api/knowledge/search` and a UI search panel with citations.
4. Tests: retrieval ranking, unknown-claim refusal, provenance completeness,
   and no network access.

### Increment D — Pareto optimisation + constraints (priority 4)

**Status — partly implemented (uncommitted).** Pareto sorting, hard constraints,
candidate inspection/diff/preview/apply/undo, determinism tests and the finite
objective grid are delivered. Assembly-wide interference, supplier capability
records and Monte-Carlo tolerance studies are not.

1. Evaluate a candidate grid spanning weight, cost, DFM and tolerance changes.
2. Non-dominated sorting with a frontier table, dominated-by links and
   per-objective deltas.
3. Add assembly interference and a seeded tolerance study, labelled `calculated`
   or `simulated`.
4. Hard/soft constraint model; supplier records remain optional and visibly
   unknown when absent.
5. Tests: known frontier fixtures, constraint violation handling, determinism,
   and no automatic application.

### Increment E — Inspection and measurement (priority 5)

**Status — not implemented here.** Candidate inspection is delivered in the
optimisation lab, but 3-D sectioning and measurement tools are not.

1. Section plane with axis/offset/flip and a software-renderer clip fallback.
2. Measurement mode with snapping, distance, angle and clearance; labels and a
   measurement list.
3. Side-by-side version comparison using stored specs.
4. Tests: plane clipping math, measurement math on known geometry, and
   selection/visibility regression.

### Increment F — CAD kernel and manufacturing (priority 6)

**Status — largely delivered; manufacturing depth remains partial.** The
optional CadQuery/OCP kernel, analytic B-rep scene, typed feature graph,
booleans/modifiers and validated AP214/AP242 STEP are implemented. True
involute gears, drafts, threads, assembly mating and CAM remain absent.

1. ~~Kernel adapter interface; keep the mesh backend as the default.~~ **Done.**
2. ~~Optional OCC backend for STEP/IGES and booleans, only when installed.~~
   **Done for STEP and booleans; IGES is not emitted.**
3. ~~Deterministic mesh fillet/chamfer approximations where safe; document
   limits.~~ **Both mesh approximations and real B-rep modifiers are present.**
4. True involute gear profile option with conjugate-contact tests. **Still open.**
5. BOM/manufacturing docs gain operation, inspection and validation sections.
   **Still open.**

### Increment G — Reliability (cross-cutting)

**Status — partial.** Schema v3 additive migration and deterministic quality tiers
are delivered; durable jobs, provider usage ledger and an exhaustive consistency
contract are not.

- Spec migrations with version fixtures.
- Durable in-process job runner for optimisation/build.
- Provider usage ledger and cost estimates (keys never persisted).
- Deterministic LOD tiers.
- Cross-layer consistency contract tests.

---

## 9. Limitations that will remain after this work

- No claim of production readiness. Mesh geometry, scene validation, analytic
  B-rep and quality tiers do not constitute a validated manufactured design;
  bench properties remain `needs_test`.
- Visual approximation, mesh geometry, analytic B-rep and recovered
  manufacturer CAD are distinct. The default scene B-rep is analytic, not a
  recovered feature history, and 103 Vantara parts fall back to bounding boxes.
  The Vantara scene sculptures (figure/throne, elephant crest, piano/tiger,
  lion/plaque, tourbillon cage, stage details, lugs and pavé barrels) are
  reference-guided multi-part 3-D approximations derived from local-only public
  web reference observations, not recovered sculpture, calibrated multi-view
  scans or certified gem settings. Brand wordmarks, trade dress and third-party
  reference media or crops are not bundled or reproduced. Drafts, true screw
  threads, assembly mating and CAM remain absent.
- The optimisation field is finite and deterministic. Pareto ranking and the
  recommendation are correct for the probed candidates only; no global
  optimality, continuous search or physical validation is claimed.
- Movement coverage is four source-backed calibres with per-field provenance.
  Missing calibre data stays UNKNOWN, and compatibility results are geometric
  checks with stated assumptions, not a manufacturing release.
- No assembly-wide solid interference, dynamic distance-based LOD, durable
  background job queue/cancellation, FEA/Monte-Carlo/general tolerance study,
  supplier capability data or local RAG corpus is present. Interference remains
  sampled mesh AABB/triangle analysis.
- A vision model's observations are advisory. Without calibration, photographs
  cannot yield trustworthy dimensions; automatic image-to-solid extraction is
  not implemented.
- Material densities/finishes are presentation/estimate data, not certificates;
  structural/FEA, fatigue, escapement dynamics, lubrication, CAM toolpaths and
  material certification remain out of scope unless separately validated.
- The server is a local, unauthenticated studio; session isolation is not
  multi-user security. BYOK keys stay in process memory and never enter logs.
- The redesigned frontend is presentation and workflow. It now has a real live
  section clipping plane and assembly views, but still no on-model distance or
  angle measurement overlay.
- The five source-grounded starters and three advanced benchmarks are
  parametric approximations, not manufacturing models. The default Opera
  Vantara and the independent W16, orrery and Chiron automata are original
  schematic studies; the Chiron's round faceted case approximates a 55 × 44 mm
  rectangular watch and the automata are not manufacturer CAD.
- Reference comparison stays advisory unless the reference is an orthographic,
  calibrated image; raster comparison needs an optional image decoder and is a
  diagnostic, not an engineering measurement.
- Gallery thumbnails are 2D SVG previews derived from the spec, not rendered
  captures of the GLB; the 3D viewport is the authoritative view.

---

## 10. Decisions needed before implementation

1. ~~**First increment:** proceed with A (component-aware editing + structured
   critic) as proposed?~~ **Decided: yes. Increment A is implemented and awaiting
   user testing in the working tree.** Remaining questions apply to later
   increments.
2. **Knowledge sources:** four manufacturer-sourced calibres are now included.
   Should expansion keep the same source-gated rule (recommended), and which
   additional calibres or datasheets should be prioritised?
3. **Vision behaviour:** should image extraction require a configured vision
   provider, or also offer a deterministic "palette/proportion only" fallback?
4. ~~**OCC:** is installing OpenCASCADE acceptable as an optional extra, or must
   the project stay strictly zero-dependency?~~ **Decided: optional extra.** The
   core and tests stay standard-library; `watchcad[brep]` installs CadQuery/OCP
   and enables genuine STEP. The package falls back honestly when it is absent.
5. **Background jobs:** is an in-process job runner sufficient, or do you want a
   separate worker process?
