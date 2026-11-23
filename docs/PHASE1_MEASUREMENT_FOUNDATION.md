# Phase 1 — measurement-driven foundation

Phase 1 adds the evidence layer needed before any geometry is reconstructed. It
does **not** add reconstruction geometry, reference-to-model comparison, or
iterative refinement. It deliberately stops at: references, image calibration,
feature extraction, provenance-aware measurements, uncertainty propagation,
persistence, and backend-only APIs.

## Files changed or added

### Added

- `watchcad/references.py` — reference records, view/projection/kind typing,
  source and capture metadata, known dimensions, component links, calibration
  and measurement links, and perspective/orthographic guards.
- `watchcad/measurements.py` — six evidence states, confidence caps, absolute
  uncertainty intervals, conservative propagation, unknown values, and
  spec-change proposals that always require explicit review.
- `watchcad/calibration.py` — pixel-to-mm scale calibration, four-point planar
  homography, conservative orientation hints, Sobel edge extraction, connected
  components, line/circle/ellipse fitting, and optional dependency-free image
  decoding.
- `tests/test_phase1_measurements.py` — synthetic known-dimension tests,
  uncertainty/provenance tests, perspective guards, persistence and API tests.
- This document.

### Extended

- `watchcad/store.py` — four additive SQLite tables and CRUD methods:
  `reference_assets`, `reference_records`, `calibrations`, `measurements`.
  Existing schemas, migrations, IDs, locks and session conventions are unchanged.
- `watchcad/api.py` — backend-only reference, asset, calibration, analysis and
  measurement routes. No file under `web/` was changed.
- `docs/FEATURE_GAP.md` — Phase 1 status note.

No canonical `Spec`, solver, mesh, verifier, render, revision or agent file was
modified.

## Architecture and data flow

```text
reference image / PDF / scan
        |
        v
POST /api/references ----> reference_records + reference_assets (SQLite)
        |
        +--> POST /api/calibrations/scale
        |        known dimension + pixel span
        |        -> ScaleCalibration (orthographic valid; perspective discounted)
        |
        +--> POST /api/calibrations/homography
                 four point pairs -> plane(mm) <-> image(px) Homography
                 -> orientation hint (local, conservative)
        |
        v
POST /api/references/analyse
        explicit grayscale raster / PGM / optional Pillow-decoded image
        -> Sobel edges -> 8-connected components -> line/circle/ellipse fits
        -> limitations report (never a metrology claim)
        |
        v
POST /api/measurements/from-calibration  or  /api/measurements/manual
        -> Measurement(value, unit, status, method, reference, calibration,
                       confidence, uncertainty interval, provenance)
        -> measurements table
        -> spec_proposal() = review-only, never applied
```

The canonical design path remains separate:

```text
Spec -> solve() -> build_scene() -> verify() -> Studio.commit() -> revision
```

Phase 1 evidence never writes to that path. `Studio.revision`,
`meta.version`, `derived.checksum`, GLB/session identity fences, locks and
rollback behaviour are unchanged.

## Measurement evidence model

| Status | Meaning | Confidence ceiling | Can enter spec silently? |
| --- | --- | ---: | --- |
| `measured` | Direct physical measurement | 0.98 | No; review required, but basic gates can pass |
| `image_extracted` | Derived from a calibrated image | 0.85 | Never |
| `documented` | Manufacturer/technical documentation | 0.95 | No; review required, but basic gates can pass |
| `inferred` | Derived from other measurements | 0.70 | Never |
| `assumed` | Visual/default assumption | 0.30 | Never |
| `unknown` | Insufficient information | 0.00 | Never; value is `None` |

Every non-unknown measurement has a canonical `mm` value and an absolute
`[lower_mm, upper_mm]` uncertainty interval. Operations propagate endpoint
bounds conservatively. A perspective-derived scale is capped at 0.35 confidence
and marked `linear_scale_valid: false`, so image measurements cannot become
orthographic engineering dimensions by omission.

## API routes (backend only)

### GET

- `/api/references` — list references for the resolved session; optional
  `component`, `view`.
- `/api/references/detail?id=...` — reference with linked calibrations and
  measurements.
- `/api/references/asset?id=...` — raw stored asset bytes with its MIME type.
- `/api/calibrations?reference_id=...` — calibrations.
- `/api/measurements?reference_id=...&target=...` — measurements plus summary.

### POST

- `/api/references` — create metadata and optionally store a `data:` asset.
- `/api/references/update`, `/api/references/delete`.
- `/api/calibrations/scale` — known length / pixel span calibration.
- `/api/calibrations/homography` — four-point projective calibration.
- `/api/references/analyse` — deterministic edge/feature extraction.
- `/api/measurements/manual` — measured, documented, inferred, assumed or
  unknown manual evidence.
- `/api/measurements/from-calibration` — conservative image-derived dimension.

Session resolution uses the existing precedence: `X-WatchCAD-Session` header,
`session` query, `session_id` body, then `default`. Request bodies obey the
existing 4 MiB `MAX_BODY` limit; assets are additionally limited to 3 MiB.

## Reproducible example

This example uses a synthetic front reference with a known 40 mm case span. It
produces a reviewable measurement, not a geometry change.

```python
from watchcad import calibration, measurements, references

# A technical drawing is orthographic; a perspective photo must not be typed
# this way.
reference = references.create_reference(
    "demo-session",
    title="Case front drawing",
    view=references.VIEW_FRONT,
    projection=references.PROJECTION_ORTHOGRAPHIC,
    kind=references.KIND_TECHNICAL_DRAWING,
    resolution={"width": 1200, "height": 1200},
    source="synthetic known-dimension fixture",
    components=["case"],
    known_dimensions=[references.known_dimension(
        "case.diameter_mm", 40.0, source="fixture",
        uncertainty={"plus_minus_mm": 0.1})],
)

scale = calibration.calibrate_scale(
    known_length_mm=40.0,
    pixel_length=400.0,
    known_uncertainty_mm=0.1,
    pixel_uncertainty_px=1.0,
    reference_id=reference.id,
    projection=reference.projection,
    view=reference.view,
)

measurement = measurements.from_calibration(
    pixel_distance=400.0,
    calibration=scale.to_dict(),
    target="case.diameter_mm",
    pixel_uncertainty_px=1.0,
    reference_id=reference.id,
    component="case",
)

print(measurement.value)                  # 40.0
print(measurement.interval())             # conservative mm bounds
print(measurement.status)                 # image_extracted
print(measurement.spec_proposal())        # eligible_for_spec_review = False
assert measurement.spec_proposal()["eligible_for_spec_review"] is False
```

To keep the same evidence through the API, first POST the reference with an
orthographic `projection`, then POST `/api/calibrations/scale` with
`known_length_mm: 40`, `pixel_length: 400`, then POST
`/api/measurements/from-calibration` with the returned calibration id,
`pixel_distance: 400`, and `target: "case.diameter_mm"`. `GET /api/state` before
and after those calls returns the same `revision` and `checksum`.

A Phase 2 refinement step would take the returned measurement and create an
explicit spec diff; the existing `Spec` -> `solve()` -> `Studio.commit()` path
would validate and publish it. Phase 1 does not perform that step.

## Completed features

- Multiple references per session with front/rear/left/right/top/bottom/
  perspective/close-up views and projection typing.
- Technical drawings and dimensioned PDFs as reference kinds; perspective
  photos cannot be typed as orthographic drawings.
- Source, URL, capture conditions, resolution, known dimensions and component
  associations.
- Persistent assets, references, calibrations and measurements through the
  existing `ConversationStore` SQLite conventions.
- Linear calibration with uncertainty and orthographic-only validity.
- Four-point homography with normalized DLT, inverse mapping, RMS residual and
  orientation hint.
- Sobel edges, connected components, line/circle/ellipse fitting, and explicit
  metric limitations.
- Manual and calibrated image measurements with six evidence states, confidence
  caps, uncertainty intervals and provenance.
- Backend-only CRUD/analysis APIs without UI changes.

## Limitations

- Edge/feature detection is a deterministic raster heuristic, not sub-pixel
  metrology. It does not claim automatic component segmentation.
- Only grayscale explicit rasters, PGM/PPM data URLs, and (when Pillow happens
  to be installed) common image formats can be decoded. No hard dependency was
  added.
- PDFs can be registered as references/assets, but there is no PDF text or
  vector-dimension parser in Phase 1.
- There is no 3D scan ingestion, silhouette comparison, contour alignment,
  iterative reconstruction, interference checking, calibre-specific geometry,
  B-rep/STEP integration, or FEA.
- No image-derived measurement is accepted into the canonical spec. Even a
  direct/documented value yields a reviewable proposal only.
- No accuracy claim is made beyond tests on synthetic references with known
  dimensions.

## Validation

Run the focused suite:

```bash
python3 -m unittest tests.test_phase1_measurements -v
```

Run the full Python suite:

```bash
python3 -m unittest discover -s tests -v
```

The Phase 1 suite verifies calibration recovery against synthetic projective
transforms, geometric feature fits with known circle/ellipse dimensions,
uncertainty propagation, confidence caps, unknown preservation,
perspective/orthographic guards, SQLite persistence/session isolation, API flow,
400/409 error paths, and no change to spec revision or checksum.
