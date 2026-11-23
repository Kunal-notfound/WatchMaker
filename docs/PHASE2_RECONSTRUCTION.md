# Phase 2 — reference-to-model reconstruction

Phase 2 consumes the Phase 1 evidence layer and adds **read-only** comparison,
**review-only** spec proposals, and **bounded deterministic** refinement. It does
not add a new geometry engine and does not let pixels, photographs or uncertain
measurements silently rewrite the canonical `Spec`. Every result is a persisted
report; publishing a change still requires an explicit, revision-fenced
`solve -> build_scene -> verify -> Studio.commit` call.

## Files changed or added

### Added

- `watchcad/reconstruction.py` — orthographic scene projection, coarse silhouette
  and edge comparison, measurement residuals, review-only proposal generation,
  `candidate_from_proposal()`, bounded `refine()` and `refinement_budget()`.
- `tests/test_phase2_reconstruction.py` — 11 focused tests covering projection,
  perspective guards, evidence gating, proposal review, read-only refinement,
  report persistence and the full API flow (including `409`/`422` fences).

### Modified

- `watchcad/store.py` — additive `analysis_reports` table and
  `create_report()` / `get_report()` / `list_reports()` persistence. Reports are
  session-isolated and never feed the solver or mesh builders.
- `watchcad/api.py` — additive backend-only reconstruction routes and a shared
  `_reference_image()` / `_evidence_measurements()` helper. No `web/` file was
  touched.

## Architecture / data flow

```
Phase 1 evidence (references, calibrations, measurements)
        |
        v
compare_reference(spec, reference, image, scene, calibration, measurements)
        |  project_scene() -> normalised silhouette/edge raster
        |  reference_edge_points() -> largest connected edge component
        |  silhouette IoU + mirror search + measurement residuals
        v
   persisted comparison report (read-only)

measurements -> build_proposal() -> review-only ops + blocked evidence
        v
   refine() -> bounded trials through optimise.build_candidate()
               (solver + mesh + verifier per trial)
        v
   persisted refinement report with explicit candidate_spec diff
        |
        |  human sets reviewed=true, approved=true
        v
POST /api/reconstruction/commit
        |  proposal checksum + revision fence + explicit flags
        |  candidate_from_proposal() -> Spec.set(tag="reviewed_evidence")
        v
Studio.commit() -> new revision, new checksum, session checkpoint
```

The canonical path is never bypassed. `compare_reference()` and `refine()` accept
a `Spec` and return a report; they do not mutate it. `candidate_from_proposal()`
returns a **copy**. The only mutating route calls `Studio.commit()`.

## API routes

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/reconstruction/reports` | list stored reports (optional `kind`) |
| GET | `/api/reconstruction/report?id=...` | one stored report |
| POST | `/api/reconstruction/compare` | silhouette + measurement diagnostic |
| POST | `/api/reconstruction/proposal` | review-only spec diff |
| POST | `/api/reconstruction/refine` | bounded deterministic candidate |
| POST | `/api/reconstruction/commit` | explicit reviewed, revision-fenced commit |

A stale `expected_revision` returns `409`. A proposal whose candidate fails
solver/verification returns `422`. Missing `reviewed`/`approved` returns `400`.

## Provenance and review gates

- `measurement_residuals()` reports each measurement's evidence class, interval,
  current canonical value and deviation. Only reviewed `measured` /
  `documented` values with a millimetre target are eligible. Image-extracted,
  estimated, assumed and unknown evidence is listed with a reason and never
  becomes a spec op.
- `build_proposal()` sorts eligible ops by path and records every blocked item
  with its reason. `requires_human_review` is always `true`.
- `candidate_from_proposal()` writes through `Spec.set(tag="reviewed_evidence")`
  so provenance is preserved, and refuses derived/locked/mm-invalid targets.
- Unknown values stay unknown; `status=unknown` measurements have `value=None`
  and are never converted to a convenient number.
- Perspective, close-up, macro and unrecognised views set
  `engineering_valid=false`. A perspective photograph is never promoted to an
  orthographic engineering comparison.

## Refinement

`refine()` searches at most `max_iterations` (clamped to 1–8) and only applies a
field when the trial's mean eligible measurement deviation strictly decreases
and verification has no failures. Every trial goes through
`optimise.build_candidate()`, so the canonical solver, mesh builder and verifier
evaluate it. The result includes the full trace, the candidate spec, an explicit
diff and `can_mutate_spec=false`.

## Limitations

- Coarse fixed-resolution (32–192 px) raster comparison, not sub-pixel metrology.
- Bounding-box normalisation and one horizontal mirror are the only alignment;
  internal reference edges can dominate the largest edge component.
- No image-derived value is ever exact; calibration uncertainty is propagated by
  Phase 1, and image measurements remain ineligible for silent spec changes.
- No LLM-generated geometry and no camera/pose optimisation from photographs.

## Tests

```
python3 -m unittest tests.test_phase2_reconstruction -v
# Ran 11 tests ... OK
```

## Reproducible example

```python
from watchcad.schema import Spec
from watchcad.solver import solve
from watchcad.parts import build_scene
from watchcad import calibration, measurements, reconstruction as rec

spec, _ = solve(Spec())
scene = build_scene(spec, "high")

# Build a synthetic orthographic raster from the current silhouette so the
# comparison is deterministic and needs no external image file.
projection = rec.project_scene(scene["parts"], view="front", component="case")
image = calibration.GrayImage(
    96, 96, [255 if value else 0 for value in projection["mask"]])
report = rec.compare_reference(
    spec,
    reference={"id": "drawing-1", "view": "front",
               "projection": "orthographic"},
    image=image, scene=scene, component="case")
assert report["engineering_valid"] is True
assert report["can_mutate_spec"] is False

# A direct, reviewed measurement can propose a change - but only a proposal.
m = measurements.make_measurement(
    "case.diameter_mm", 39.0, status=measurements.STATUS_MEASURED,
    confidence=0.95, uncertainty={"plus_minus_mm": 0.05})
proposal = rec.build_proposal(spec, [m])
assert proposal["ops"][0]["path"] == "case.diameter_mm"
assert proposal["requires_human_review"] is True

# Publishing requires the HTTP commit route with reviewed/approved flags and
# a matching expected_revision; the module call itself never mutates `spec`.
```
