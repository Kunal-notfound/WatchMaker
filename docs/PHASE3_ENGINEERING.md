# Phase 3 — engineering support (report-only)

Phase 3 adds additive assembly, interference, swept-volume, calibre-envelope and
kernel-capability reports over the **existing** canonical mesh scene. It does
not invent a new solid kernel, does not change geometry, and does not claim
manufacturing-grade clearance. Every result is a persisted, reviewable report;
revision and checksum stay unchanged.

## Files changed or added

### Added

- `watchcad/interference.py` — assembly metadata, exact AABB broad phase, sampled
  triangle/segment interference with parity containment detection, expected
  interface classification, and sampled hand swept-volume reporting.
- `watchcad/kernel.py` — fail-closed STEP capability probe and a real
  CadQuery export/re-import validation harness.
- `watchcad/calibre_geometry.py` — sourced-only 2D calibre envelopes over the
  existing movement database; unknown values remain unknown.
- `tests/test_phase3_engineering.py` — 20 focused tests covering synthetic nested
  box containment, separated-box non-detection, expected-contact suppression,
  clearance validation, starter-scene reports, rotating-hand contact detection,
  calibre provenance, kernel honesty, report persistence/session isolation and
  the full backend-only API flow.

### Modified

- `watchcad/api.py` — additive routes for assembly, kernel, calibre,
  interference and swept reports. No `web/` file was touched.
- `watchcad/store.py` — the Phase 2 `analysis_reports` table is reused for
  engineering reports (`kind` values `assembly`, `interference`,
  `swept_volume`, `calibre_geometry`).

## Architecture / data flow

```
build_scene(spec, "high")  (canonical scene, unchanged)
        |
        +-> assembly_report()      part pose, bounds, material, functional parent
        |
        +-> interference_report()  AABB broad phase
        |                          -> sampled triangle narrow phase
        |                          -> parity containment for nested closed parts
        |                          -> expected vs review classification
        |
        +-> swept_volume_report()  rigid Z rotation of hand parts
        |                          -> sampled contact against obstacles
        |
        +-> calibre_geometry()     sourced-only calibre envelope (no mesh)
        |
        +-> probe_step()           real export/re-import before STEP is claimed
        v
   persisted report (session-isolated; no spec mutation)
```

## API routes

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/engineering/assembly` | per-part assembly metadata |
| GET | `/api/engineering/reports` | stored engineering reports (optional `kind`) |
| GET | `/api/engineering/kernel` | honest STEP capability probe |
| GET | `/api/engineering/calibre?id=...` | sourced calibre envelope (no persistence) |
| POST | `/api/engineering/interference` | AABB + sampled triangle report |
| POST | `/api/engineering/swept` | sampled hand swept-volume report |
| POST | `/api/engineering/calibre` | sourced calibre envelope (persisted) |

All POST routes accept an optional `expected_revision`; a mismatch returns `409`.
Report generation leaves `/api/state` `revision` and `checksum` unchanged.

## Interference semantics

- Broad phase uses exact mesh AABBs. Pairs farther apart than `clearance_mm`
  are dropped. AABB-overlapping pairs proceed to the narrow phase.
- Narrow phase samples at most `max_triangles_per_part` triangles and
  `max_triangle_pair_tests` pairs (defaults 48 and 4000). A parity ray test
  detects a small closed part nested entirely inside a larger closed one.
- Same-role pairs and explicit role pairs (e.g. case/gasket, crystal/dial,
  dial/movement) are classified as `expected_contact` and skipped unless
  `include_expected=true`. All other overlapping pairs are `review`.
- Results carry `provenance: calculated_sample` and a `truncated` flag. Sampling
  can miss a local collision; this is not a solid-kernel boolean, tolerance
  stack or certified clearance claim.

## Calibre envelopes

`calibre_geometry()` reads only `verified`/`secondary` sourced values from
`movements.py`. `estimated` and `unknown` values are reported but never used as
geometry. Unpublished hand, stem, dial and mounting details remain `null` /
`unknown` rather than zero. The function returns a **2D envelope and field
report only**; `mesh_generated` is always `false` and the generic movement mesh
is unchanged. When a spec is supplied, the existing `envelope()` and
`compatibility()` reports are included for context.

## STEP capability honesty

`probe_step()` reports `available` only when `cadquery_roundtrip()` actually
exports a known 10 × 8 × 2 mm solid to STEP and re-imports it with matching
dimensions and volume. Importing a package alone is never sufficient. The
current environment reports `status: unavailable`, `formats` without STEP,
`build_integration: false`, and a `consequence` stating packages contain mesh
formats only. `build.py:step_status()` is intentionally unchanged.

## Limitations

- Sampled interference can miss small local contacts; `truncated` is reported.
- Expected interfaces are assembly groupings, not tolerance validation.
- Swept volumes cover rigid Z rotation only, with a capped hand/obstacle set;
  no pivoting, flex, rotor dynamics or escapement motion.
- Calibre geometry is sourced-only and deliberately thin (four calibres).
- No FEA, stress, deflection, fatigue, supplier constraints or solid booleans.

## Tests

```
python3 -m unittest tests.test_phase3_engineering -v
# Ran 20 tests ... OK
```

## Reproducible example

```python
from watchcad.schema import Spec
from watchcad.solver import solve
from watchcad.parts import build_scene
from watchcad import interference, calibre_geometry, kernel

spec, _ = solve(Spec())
scene = build_scene(spec, "high")

assembly = interference.assembly_report(scene, spec=spec)
assert assembly["part_count"] == len(scene["parts"])

report = interference.interference_report(scene, spec=spec)
assert report["provenance"] == "calculated_sample"
assert report["checksum"] == spec.get("derived.checksum")

probe = kernel.probe_step()
assert probe["build_integration"] is False
if probe["status"] == "unavailable":
    assert "STEP" not in probe["formats"]

envelope = calibre_geometry.calibre_geometry("eta-2824-2", spec=spec)
assert envelope["mesh_generated"] is False
assert spec.get("derived.checksum") == solve(Spec())[0].get("derived.checksum")
```
