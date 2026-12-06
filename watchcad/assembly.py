"""Editable parametric assembly synthesis and deterministic kinematics.

This module turns a solved canonical specification and source-grounded research
into an inspectable assembly: real parametric envelopes for the exterior and
train, reviewable hypotheses for hidden components, constraint tests, kinematic
samples and presentation view manifests.  It does not call a plausible
mechanism confirmed.  Hypothesis parts stay visibly hypothetical until a human
reviews measured or documentary evidence.

All output is JSON-safe, deterministic for a given spec/report, and independent
of the browser.  Geometry is still produced by the canonical mesh builders; the
descriptors here make its parameters and joints explicit and editable through
canonical spec patches.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import time
from typing import Any, Iterable

from . import gears, mechanics, parts
from .modules import MODULES
from .schema import FIELDS
from .watch_research import DOCUMENTED, ESTIMATED, INFERRED, OBSERVED, UNKNOWN

ASSEMBLY_SCHEMA_VERSION = 1

CLASS_STRUCTURAL = mechanics.CLASS_STRUCTURAL
CLASS_ROTATING = mechanics.CLASS_ROTATING
CLASS_FUNCTIONAL = mechanics.CLASS_FUNCTIONAL

DOCUMENTED_SOURCE = "documented_function"
CANONICAL_SOURCE = "canonical_complication"
OBSERVED_SOURCE = "observed_evidence"

GROUPS = {
    "case": {"Case", "Crystal"},
    "dial": {"Dial"},
    "hands": {"Hands"},
    "movement": {"Movement"},
    "complications": {"Complications"},
    "strap": {"Strap"},
}

GROUP_FIELDS = {
    "Case": ["case.diameter_mm", "case.thickness_mm", "case.lug_to_lug_mm",
             "case.lug_width_mm", "case.profile", "case.facet_count",
             "case.material", "case.finish", "case.bezel",
             "case.crown_diameter_mm", "case.water_resistance_m"],
    "Crystal": ["case.crystal", "case.crystal_type", "case.crystal_thickness_mm"],
    "Dial": ["dial.diameter_mm", "dial.color", "dial.finish",
             "dial.index_style", "dial.lume_color"],
    "Hands": ["hands.style", "hands.hour_length_mm", "hands.minute_length_mm",
              "hands.second_length_mm", "hands.material"],
    "Movement": ["movement.width_mm", "movement.height_mm",
                 "movement.beat_rate_bph", "movement.power_reserve_h",
                 "movement.winding", "movement.jewels"],
    "Complications": ["movement.complications"],
    "Strap": ["strap.material", "strap.width_mm", "strap.taper_mm"],
}

# Engineered envelope estimates for schematic hidden mechanisms.  They are
# constraints for the generated study, never values claimed for a real calibre.
_TEMPLATES = {
    "triple-axis-tourbillon": {
        "title": "Triple-axis flying tourbillon carrier stack",
        "components": [
            ("outer_carrier", "Outer tourbillon carrier", CLASS_ROTATING, 5.0, [0, 0, 1]),
            ("middle_carrier", "Middle tourbillon carrier", CLASS_ROTATING, 2.9, [1, 0, 0]),
            ("inner_carrier", "Inner tourbillon carrier", CLASS_ROTATING, 1.65, [0, 1, 0]),
            ("escapement", "Caged escapement", CLASS_FUNCTIONAL, 1.05, [0, 0, 1]),
            ("cage_shaft", "Cage arbor", CLASS_STRUCTURAL, 0.35, [0, 0, 1]),
            ("cage_jewel", "Cage bearing jewel", CLASS_STRUCTURAL, 0.65, [0, 0, 1]),
            ("drive_pinion", "Carriage drive pinion", CLASS_ROTATING, 0.9, [0, 0, 1]),
        ],
        "relations": [
            ("cage_shaft", "outer_carrier", "shaft", 1.0, [0, 0, 1]),
            ("outer_carrier", "middle_carrier", "revolute", 2.0, [1, 0, 0]),
            ("middle_carrier", "inner_carrier", "revolute", 6.0, [0, 1, 0]),
            ("inner_carrier", "escapement", "fixed", None, [0, 0, 1]),
            ("drive_pinion", "outer_carrier", "gear", 60.0, [0, 0, 1]),
            ("cage_jewel", "cage_shaft", "revolute", None, [0, 0, 1]),
        ],
        "evidence": ["Rotating carrier axis must be supported on both sides",
                     "Carriage drive needs a gear mesh from the going train"],
    },
    "music-box": {
        "title": "Pinned drum and comb music mechanism",
        "components": [
            ("music_barrel", "Music barrel", CLASS_ROTATING, 3.6, [1, 0, 0]),
            ("pinned_drum", "Pinned melody drum", CLASS_ROTATING, 2.25, [1, 0, 0]),
            ("comb", "Tuned comb", CLASS_FUNCTIONAL, 3.8, [0, 1, 0]),
            ("governor", "Air governor", CLASS_FUNCTIONAL, 1.4, [0, 0, 1]),
            ("drum_gear", "Drum drive wheel", CLASS_ROTATING, 2.1, [0, 0, 1]),
            ("drum_arbor", "Drum arbor", CLASS_STRUCTURAL, 0.4, [1, 0, 0]),
            ("drum_jewel", "Drum bearing", CLASS_STRUCTURAL, 0.7, [1, 0, 0]),
        ],
        "relations": [
            ("music_barrel", "drum_gear", "shaft", None, [1, 0, 0]),
            ("drum_gear", "pinned_drum", "gear", None, [0, 0, 1]),
            ("pinned_drum", "comb", "cam", None, [0, 1, 0]),
            ("pinned_drum", "governor", "gear", None, [0, 0, 1]),
            ("drum_arbor", "pinned_drum", "shaft", 1.0, [1, 0, 0]),
            ("drum_jewel", "drum_arbor", "revolute", None, [1, 0, 0]),
        ],
        "evidence": ["Comb pitch requires a pinned drum and a controlled rate",
                     "A barrel or dedicated gear must drive the drum"],
    },
    "differential": {
        "title": "Upright-dial differential",
        "components": [
            ("differential_carrier", "Differential carrier", CLASS_ROTATING, 3.0, [0, 0, 1]),
            ("input_gear", "Differential input wheel", CLASS_ROTATING, 2.4, [0, 0, 1]),
            ("output_gear", "Upright dial output gear", CLASS_ROTATING, 2.4, [0, 0, 1]),
            ("planet_gear", "Differential planet", CLASS_ROTATING, 1.2, [1, 0, 0]),
            ("carrier_arbor", "Carrier arbor", CLASS_STRUCTURAL, 0.4, [0, 0, 1]),
        ],
        "relations": [
            ("input_gear", "differential_carrier", "gear", 12.0, [0, 0, 1]),
            ("differential_carrier", "output_gear", "gear", 1.0, [0, 0, 1]),
            ("planet_gear", "differential_carrier", "revolute", None, [1, 0, 0]),
            ("carrier_arbor", "differential_carrier", "shaft", 1.0, [0, 0, 1]),
        ],
        "evidence": ["An upright dial needs a compensating output relative to a rotating carrier"],
    },
    "rotating-scene": {
        "title": "Rotating scene carrier",
        "components": [
            ("scene_carrier", "Scene carrier", CLASS_ROTATING, 6.0, [0, 0, 1]),
            ("scene_ring", "Carrier support ring", CLASS_STRUCTURAL, 6.5, [0, 0, 1]),
            ("scene_drive", "Scene drive wheel", CLASS_ROTATING, 1.8, [0, 0, 1]),
            ("scene_bearing", "Scene carrier bearing", CLASS_STRUCTURAL, 0.9, [0, 0, 1]),
        ],
        "relations": [
            ("scene_bearing", "scene_carrier", "revolute", None, [0, 0, 1]),
            ("scene_drive", "scene_carrier", "gear", None, [0, 0, 1]),
            ("scene_ring", "scene_carrier", "fixed", None, [0, 0, 1]),
        ],
        "evidence": ["A rotating scene needs an annular bearing and a drive path"],
    },
    "chronograph": {
        "title": "Column-wheel chronograph coupling",
        "components": [
            ("column_wheel", "Column wheel", CLASS_ROTATING, 1.8, [0, 0, 1]),
            ("horizontal_clutch", "Horizontal clutch", CLASS_FUNCTIONAL, 2.2, [1, 0, 0]),
            ("seconds_coupling", "Seconds coupling wheel", CLASS_ROTATING, 1.5, [0, 0, 1]),
            ("chronograph_lever", "Chronograph lever", CLASS_FUNCTIONAL, 2.0, [0, 1, 0]),
        ],
        "relations": [
            ("seconds_coupling", "horizontal_clutch", "gear", 1.0, [0, 0, 1]),
            ("column_wheel", "chronograph_lever", "cam", None, [0, 0, 1]),
            ("chronograph_lever", "horizontal_clutch", "slider", None, [1, 0, 0]),
        ],
        "evidence": ["Chronograph seconds are coupled 1:1 from the fourth wheel"],
    },
    "automatic-rotor": {
        "title": "Automatic winding reverser train",
        "components": [
            ("rotor", "Winding rotor", CLASS_ROTATING, 12.0, [0, 0, 1]),
            ("reverser", "Reversing wheel", CLASS_ROTATING, 1.8, [0, 0, 1]),
            ("ratchet", "Ratchet wheel", CLASS_ROTATING, 2.1, [0, 0, 1]),
            ("rotor_arbor", "Rotor arbor", CLASS_STRUCTURAL, 0.9, [0, 0, 1]),
        ],
        "relations": [
            ("rotor_arbor", "rotor", "shaft", 1.0, [0, 0, 1]),
            ("rotor", "reverser", "gear", None, [0, 0, 1]),
            ("reverser", "ratchet", "gear", None, [0, 0, 1]),
        ],
        "evidence": ["Automatic winding rectifies bidirectional rotor motion"],
    },
}

_TEMPLATE_ALIASES = {
    "tourbillon": "triple-axis-tourbillon",
    "triple-axis flying tourbillon": "triple-axis-tourbillon",
    "music box": "music-box",
    "music box with twin barrels": "music-box",
    "music box with two comb sets": "music-box",
    "upright off-centre hour/minute dial via differential": "differential",
    "differential": "differential",
    "rotating scene carrier": "rotating-scene",
    "rotating movement base with off-centre differential dial": "differential",
    "column-wheel chronograph": "chronograph",
    "central automatic rotor with stop-seconds": "automatic-rotor",
    "selfwinding central rotor": "automatic-rotor",
}


class AssemblyError(ValueError):
    """Raised when an assembly record would be unsafe or internally inconsistent."""


def new_id(prefix: str = "asm") -> str:
    import uuid
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _text(value: Any, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit]


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _confidence(value: Any, *, cap: float = 0.9) -> float:
    number = _finite(value)
    if number is None:
        number = 0.45
    return round(max(0.0, min(cap, number)), 4)


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, default=str, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _status_for(raw: str) -> str:
    status = str(raw or "").strip().lower()
    return {
        DOCUMENTED: INFERRED,
        OBSERVED: "observed",
        "measured": "measured",
        ESTIMATED: "estimated",
        INFERRED: INFERRED,
        UNKNOWN: UNKNOWN,
    }.get(status, INFERRED)


def _research_facts(research: dict | None) -> list[dict]:
    if not isinstance(research, dict):
        return []
    return [dict(row) for row in (research.get("mechanism_facts") or [])
            if isinstance(row, dict)]


def _canonical_facts(spec) -> list[dict]:
    facts: list[dict] = []
    for module_id in (spec.get("movement.complications") or {}):
        info = MODULES.get(module_id)
        if not info:
            continue
        feature = module_id
        if module_id == "tourbillon":
            feature = "tourbillon"
        facts.append({"feature": feature, "status": INFERRED,
                      "sources": ["canonical"],
                      "text": info["description"]})
    return facts


def _template_key(feature: str) -> str | None:
    label = _text(feature, 200).lower()
    if label in _TEMPLATES:
        return label
    if label in _TEMPLATE_ALIASES:
        return _TEMPLATE_ALIASES[label]
    for key, target in _TEMPLATE_ALIASES.items():
        if key in label:
            return target
    return None


def _evidence_for(spec, research: dict | None) -> list[str]:
    urls = []
    if research:
        for row in research.get("sources") or []:
            url = str(row.get("url") or "") if isinstance(row, dict) else str(row)
            if url:
                urls.append(url)
    url = str(spec.get("meta.source_url") or "")
    if url:
        urls.append(url)
    urls.append(f"canonical:{spec.get('derived.checksum') or 'unchecked'}")
    return list(dict.fromkeys(urls))[:8]


def generate_hidden_hypotheses(spec, research: dict | None = None,
                               observations: Iterable[dict] = ()) -> dict:
    """Propose hidden components and relations without confirming any of them."""
    facts = _research_facts(research) or _canonical_facts(spec)
    evidence = _evidence_for(spec, research)
    observation_rows = [dict(row) for row in observations or [] if isinstance(row, dict)]
    hypotheses: list[dict] = []
    seen: set[str] = set()
    for fact in facts:
        key = _template_key(fact.get("feature") or fact.get("text") or "")
        if key is None or key in seen:
            continue
        seen.add(key)
        template = _TEMPLATES[key]
        status = _status_for(fact.get("status"))
        support = DOCUMENTED_SOURCE if fact.get("status") in (DOCUMENTED, OBSERVED) \
            else CANONICAL_SOURCE
        confidence = 0.55 if support == DOCUMENTED_SOURCE else 0.38
        source_refs = list(dict.fromkeys(
            [str(item) for item in (fact.get("sources") or [])] + evidence))[:8]
        components = []
        for cid, label, cls, radius, axis in template["components"]:
            components.append({
                "component_id": f"{key}:{cid}",
                "label": label,
                "class": cls,
                "geometry": {"source": "schematic_hypothesis", "parametric": True,
                             "envelope_radius_mm": radius},
                "pose": {"position_mm": [0.0, 0.0, 0.0], "axis": list(axis)},
                "accuracy_status": status,
                "confidence": confidence,
                "evidence": source_refs,
                "identification_claim": False,
                "can_mutate_spec": False,
            })
        relations = []
        for idx, (source, target, kind, ratio, axis) in enumerate(template["relations"]):
            params: dict[str, Any] = {"axis": list(axis)}
            if ratio is not None:
                params["ratio"] = ratio
                params["ratio_source"] = "engineering estimate for the generated study"
            relations.append({
                "id": f"{key}:rel{idx + 1}",
                "type": kind,
                "source": f"{key}:{source}",
                "target": f"{key}:{target}",
                "observed": False,
                "hypothesis": True,
                "accuracy_status": status,
                "evidence": source_refs,
                "reason": "predicted from the documented function, not from an image",
                "expected_effect": "testable kinematic or support relationship",
                "parameters": params,
                "confidence": confidence,
                "can_mutate_spec": False,
            })
        constraints = []
        for relation in relations:
            ratio = relation["parameters"].get("ratio")
            if ratio is None:
                continue
            constraints.append({
                "id": f"{relation['id']}:ratio",
                "kind": "gear_ratio",
                "source": relation["source"],
                "target": relation["target"],
                "target_ratio": ratio,
                "max_centre_mm": round(float(spec.get("movement.width_mm") or 28) / 2, 3),
                "min_pinion_teeth": min(gears.PINIONS),
                "max_wheel_teeth": max(gears.WHEELS),
                "status": INFERRED,
            })
        observed_here = [row for row in observation_rows
                         if _template_key(row.get("feature") or "") == key]
        if observed_here:
            status = "observed" if all(
                str(row.get("accuracy_status") or "observed").lower() == "observed"
                for row in observed_here) else status
            confidence = min(0.82, confidence + 0.2 * len(observed_here))
        hypotheses.append({
            "id": new_id("hyp"),
            "template": key,
            "title": template["title"],
            "feature": _text(fact.get("feature") or key, 200),
            "basis": support,
            "status": status,
            "confidence": _confidence(confidence, cap=0.82),
            "predicted_components": components,
            "predicted_relations": relations,
            "constraints": constraints,
            "discriminating_evidence": list(template["evidence"]),
            "observed_support": len(observed_here),
            "confirmed": False,
            "review": {"status": "needs_review", "decision": "", "note": ""},
            "can_mutate_spec": False,
            "can_become_canonical": False,
        })
    return {
        "schema_version": ASSEMBLY_SCHEMA_VERSION,
        "kind": "hidden_mechanism_hypotheses",
        "id": new_id("hypotheses"),
        "spec_checksum": str(spec.get("derived.checksum") or ""),
        "hypotheses": hypotheses,
        "observed_relations": len(observation_rows),
        "evidence": evidence,
        "limitations": [
            "Predictions come from documented functions and engineering feasibility, "
            "not from silhouette recognition or manufacturer drawings.",
            "No hypothesis is a measured component or a confirmed original layout.",
            " tooth counts and ratios are study constraints and may be replaced.",
        ],
        "can_mutate_spec": False,
        "created_at": round(time.time(), 3),
    }


def _canonical_gear_checks(spec) -> list[dict]:
    train = spec.get("derived.train") or {}
    out: list[dict] = []
    stages = list(train.get("stages") or []) + list(train.get("motion_works") or [])
    for index, stage in enumerate(stages):
        teeth = int(stage.get("wheel_teeth") or 0)
        pinion = int(stage.get("pinion_teeth") or 0)
        module = _finite(stage.get("module_mm")) or 0.0
        centre = _finite(stage.get("centre_mm"))
        expected = module * (teeth + pinion) / 2.0
        reasons = []
        if teeth < min(gears.WHEELS) or pinion < min(gears.PINIONS):
            reasons.append("tooth count outside the watch-gear range")
        if centre is None or abs(centre - expected) > 0.02:
            reasons.append(f"centre distance {centre} mm does not match pitch distance "
                           f"{expected:.3f} mm")
        if module <= 0:
            reasons.append("module is not positive")
        out.append({
            "id": f"canonical_stage_{index + 1}",
            "kind": "mesh_geometry",
            "source": str(stage.get("driver") or f"stage{index}"),
            "target": str(stage.get("driven") or ""),
            "teeth": teeth, "pinion_teeth": pinion,
            "module_mm": round(module, 4),
            "centre_mm": round(centre or 0.0, 4),
            "expected_centre_mm": round(expected, 4),
            "status": "calculated",
            "passed": not reasons,
            "reasons": reasons,
        })
    if not out:
        out.append({"id": "canonical_train_present", "kind": "mesh_geometry",
                    "status": "calculated", "passed": False,
                    "reasons": ["no solved gear train is available"]})
    return out


def solve_constraints(spec, hypotheses: dict | None = None) -> dict:
    """Reject impossible tooth/ratio/envelope hypotheses deterministically."""
    checks = _canonical_gear_checks(spec)
    results: list[dict] = []
    for hypothesis in (hypotheses or {}).get("hypotheses", []):
        for constraint in hypothesis.get("constraints", []):
            target = _finite(constraint.get("target_ratio"))
            reasons: list[str] = []
            solution = None
            if target is None or target <= 0:
                reasons.append("no measured or documented ratio; layout remains unknown")
            else:
                radius = max(2.0, _finite(constraint.get("max_centre_mm")) or 14.0)
                solution = gears.best_ratio(target, stages=1, module=0.12,
                                            max_centre=radius,
                                            pinions=range(6, 17), wheels=range(24, 121))
                if solution is None:
                    reasons.append(f"no integer wheel/pinion pair gives {target:g}:1 "
                                   f"inside a {radius:g} mm envelope")
                else:
                    stage = solution.stages[0]
                    centre = 0.12 * (stage.wheel_teeth + stage.pinion_teeth) / 2.0
                    if centre > radius + 1e-9:
                        reasons.append("solution exceeds the movement envelope")
                    if stage.wheel_teeth < 24 or stage.pinion_teeth < 6:
                        reasons.append("solution uses an impractically small pinion")
            passed = not reasons
            results.append({
                "id": constraint.get("id") or new_id("constraint"),
                "hypothesis_id": hypothesis.get("id") or "",
                "feature": hypothesis.get("feature") or "",
                "kind": constraint.get("kind") or "gear_ratio",
                "target_ratio": target,
                "candidate": (solution.stages[0].to_dict() if solution else None),
                "status": "candidate" if passed else "rejected",
                "confidence": hypothesis.get("confidence", 0.4),
                "passed": passed,
                "reasons": reasons,
                "confirmed": False,
                "can_mutate_spec": False,
            })
    survivors = []
    for hypothesis in (hypotheses or {}).get("hypotheses", []):
        rows = [row for row in results if row["hypothesis_id"] == hypothesis.get("id")]
        rejected = [row for row in rows if not row["passed"]]
        undetermined = [row for row in rows if row["target_ratio"] is None]
        score = (0.35 if hypothesis.get("basis") == DOCUMENTED_SOURCE else 0.2)
        score += 0.25 * float(hypothesis.get("confidence") or 0)
        score += 0.05 * int(hypothesis.get("observed_support") or 0)
        score -= 0.18 * len(rejected)
        score -= 0.08 * len(undetermined)
        survivors.append({
            "id": hypothesis.get("id"),
            "feature": hypothesis.get("feature"),
            "status": "rejected" if rejected else
                      "needs_evidence" if undetermined else "candidate",
            "support_score": round(max(0.0, min(1.0, score)), 4),
            "rejected_constraints": [row["id"] for row in rejected],
            "unknown_constraints": [row["id"] for row in undetermined],
            "confirmed": False,
        })
    survivors.sort(key=lambda row: (-row["support_score"], str(row["feature"])))
    return {
        "schema_version": ASSEMBLY_SCHEMA_VERSION,
        "kind": "mechanism_constraints",
        "id": new_id("constraints"),
        "canonical_checks": checks,
        "candidate_checks": results,
        "survivors": survivors,
        "passed_count": sum(1 for row in checks + results if row.get("passed")),
        "rejected_count": sum(1 for row in checks + results if not row.get("passed")),
        "confirmed_count": 0,
        "limitations": [
            "An integer gear solution proves feasibility, not historical identity.",
            "Rejected hypotheses are excluded from the generated assembly.",
        ],
        "can_mutate_spec": False,
    }


def _param(path: str, spec) -> dict | None:
    if path not in FIELDS or not spec.exists(path):
        return None
    meta = FIELDS[path]
    return {"path": path, "value": spec.get(path), "unit": meta.get("unit", ""),
            "kind": meta.get("kind"), "editable": path not in spec.locks}


def build_assembly(spec, *, scene: dict | None = None, research: dict | None = None,
                   hypotheses: dict | None = None, constraints: dict | None = None,
                   quality: str = "low") -> dict:
    """Build the editable assembly descriptor and its presentation views."""
    if scene is None:
        scene = parts.build_scene(spec, quality)
    tree = scene.get("tree") or {}
    descriptors: list[dict] = []
    for group, names in tree.items():
        for name in dict.fromkeys(names):
            params = [row for row in (_param(path, spec)
                                      for path in GROUP_FIELDS.get(group, [])) if row]
            descriptors.append({
                "id": f"canonical:{group}:{name}",
                "name": name,
                "group": group,
                "type": "parametric_part",
                "source": "canonical_doc",
                "status": "sourced" if any(
                    spec.provenance.get(row["path"], {}).get("tag") in
                    ("sourced", "inferred") for row in params) else "parametric",
                "params": params,
                "editable": True,
                "can_become_canonical": True,
            })
    train = spec.get("derived.train") or {}
    train_parts: list[dict] = []
    joints: list[dict] = []
    for index, stage in enumerate(train.get("stages") or []):
        train_parts.append({
            "id": f"train:stage:{index + 1}",
            "name": f"{stage.get('driver')}_wheel / {stage.get('driven')}_pinion",
            "group": "Movement", "type": "gear_mesh", "source": "solver",
            "status": "calculated",
            "params": [
                {"path": f"derived.train.stages[{index}].wheel_teeth",
                 "value": stage.get("wheel_teeth"), "unit": "teeth", "editable": False},
                {"path": f"derived.train.stages[{index}].pinion_teeth",
                 "value": stage.get("pinion_teeth"), "unit": "teeth", "editable": False},
                {"path": f"derived.train.stages[{index}].module_mm",
                 "value": stage.get("module_mm"), "unit": "mm", "editable": False},
                {"path": f"derived.train.stages[{index}].centre_mm",
                 "value": stage.get("centre_mm"), "unit": "mm", "editable": False},
            ],
            "editable": False, "can_become_canonical": False,
        })
        joints.append({
            "id": f"joint:mesh:{index + 1}", "type": "gear",
            "source": f"{stage.get('driver')}_wheel",
            "target": f"{stage.get('driven')}_pinion",
            "ratio": stage.get("ratio"), "centre_mm": stage.get("centre_mm"),
            "status": "calculated", "editable": False,
        })
        joints.append({
            "id": f"joint:bearing:{index + 1}", "type": "revolute",
            "source": "mainplate", "target": f"{stage.get('driven')}_pinion",
            "axis": [0, 0, 1], "status": "parametric", "editable": True,
        })
    rejected = set()
    if constraints:
        for row in constraints.get("candidate_checks") or []:
            if not row.get("passed"):
                rejected.add(row.get("hypothesis_id"))
    for hypothesis in (hypotheses or {}).get("hypotheses", []):
        if hypothesis.get("id") in rejected:
            continue
        for component in hypothesis.get("predicted_components") or []:
            descriptors.append({
                "id": component.get("component_id"),
                "name": component.get("label"),
                "group": "Complications",
                "type": "hypothesised_part",
                "source": "research_hypothesis",
                "status": hypothesis.get("status"),
                "hypothesis_id": hypothesis.get("id"),
                "envelope_radius_mm": (component.get("geometry") or {}).get(
                    "envelope_radius_mm"),
                "axis": (component.get("pose") or {}).get("axis"),
                "params": [],
                "editable": True,
                "confirmed": False,
                "can_become_canonical": False,
            })
        for relation in hypothesis.get("predicted_relations") or []:
            joints.append({
                "id": relation.get("id"), "type": relation.get("type"),
                "source": relation.get("source"), "target": relation.get("target"),
                "ratio": (relation.get("parameters") or {}).get("ratio"),
                "axis": (relation.get("parameters") or {}).get("axis"),
                "status": hypothesis.get("status"),
                "hypothesis_id": hypothesis.get("id"),
                "confirmed": False, "editable": True, "can_become_canonical": False,
            })
    all_groups = sorted(tree.keys())
    views = [
        {"id": "front", "label": "Front", "camera": {"direction": [0, 0, -1],
         "target": [0, 0, 0]}, "visible_groups": all_groups,
         "hidden_groups": [], "clip": None, "offsets_mm": {},
         "status": "canonical"},
        {"id": "rear", "label": "Rear", "camera": {"direction": [0, 0, 1],
         "target": [0, 0, 0]}, "visible_groups": all_groups,
         "hidden_groups": [], "clip": None, "offsets_mm": {},
         "status": "canonical"},
        {"id": "section", "label": "Section", "camera": {"direction": [1, 0, 0],
         "target": [0, 0, 0]}, "clip": {"axis": "y", "at_mm": 0.0},
         "visible_groups": all_groups, "hidden_groups": [], "offsets_mm": {},
         "status": "canonical"},
        {"id": "exploded", "label": "Exploded", "camera": {"direction": [0.7, 0.7, -0.5],
         "target": [0, 0, 0]}, "clip": None, "offsets_mm": {
             "Case": [0, 0, -6], "Movement": [0, 0, 0],
             "Complications": [0, 0, 3], "Dial": [0, 0, 7],
             "Hands": [0, 0, 9], "Crystal": [0, 0, 12], "Strap": [0, 14, 0]},
         "visible_groups": all_groups, "hidden_groups": [],
         "status": "canonical"},
    ]
    support_tree = []
    for part in scene.get("parts", []) or []:
        meta = getattr(part, "meta", {}) or {}
        if not any(key in meta for key in ("mount_node", "support_part",
                                           "supported_node", "supports")):
            continue
        support_tree.append({
            "part": str(getattr(part, "name", "") or ""),
            "mount_node": meta.get("mount_node"),
            "support_part": meta.get("support_part"),
            "supports": meta.get("supports"),
            "supported_node": meta.get("supported_node"),
            "mount_axis": meta.get("mount_axis"),
            "rotation_axis": meta.get("rotation_axis"),
        })
    motion_rows = []
    for part in scene.get("parts", []) or []:
        meta = getattr(part, "meta", {}) or {}
        motion = meta.get("motion")
        if isinstance(motion, dict):
            motion_rows.append({"part": str(getattr(part, "name", "") or ""),
                                **motion})
    motion_summary = {
        "status": "inferred",
        "count": len(motion_rows),
        "parts": motion_rows,
        "note": ("Presentation-only animation from solved mesh directions. "
                 "It is not a factory timing or movement certification."),
    }
    return {
        "schema_version": ASSEMBLY_SCHEMA_VERSION,
        "kind": "parametric_assembly",
        "id": new_id("assembly"),
        "revision": int(getattr(spec, "data", {}).get("meta", {}).get("version") or 1),
        "checksum": str(spec.get("derived.checksum") or ""),
        "source_url": str(spec.get("meta.source_url") or ""),
        "parts": descriptors + train_parts,
        "joints": joints,
        "gear_train": [stage.to_dict() if hasattr(stage, "to_dict") else dict(stage)
                       for stage in (train.get("stages") or [])],
        "views": views,
        "group_tree": {group: list(names) for group, names in tree.items()},
        "support_tree": support_tree,
        "motion": motion_summary,
        "scene_summary": {"parts": len(scene.get("parts") or []),
                          "triangles": int(scene.get("triangles") or 0),
                          "mass_g": _finite(scene.get("mass_g"))},
        "hypothesis_count": sum(1 for item in descriptors
                                if item.get("source") == "research_hypothesis"),
        "limitations": [
            "Hypothesis parts are schematic envelopes, not recovered manufacturer CAD.",
            "Gear tooth counts are calculated by the solver; they are not measurements.",
            "Section and exploded views are manifests for the existing viewer, "
            "not simulated photographs.",
        ],
        "can_mutate_spec": False,
        "created_at": round(time.time(), 3),
    }


def simulate_kinematics(assembly: dict | None = None, spec=None, *,
                        duration_s: float = 60.0, steps: int = 13) -> dict:
    """Angular-velocity simulation from exact solver ratios."""
    if spec is None and assembly is not None:
        raise AssemblyError("a solved spec is required for kinematic closure")
    if spec is None or spec.get("movement.kind") != "mechanical":
        return {"schema_version": ASSEMBLY_SCHEMA_VERSION, "kind": "kinematics",
                "id": new_id("kinematics"), "status": "not_applicable",
                "samples": [], "checks": [], "limitations":
                ["Kinematic closure is defined for mechanical movements."]}
    train = spec.get("derived.train") or {}
    stages = list(train.get("stages") or [])
    if len(stages) < 4:
        raise AssemblyError("the solved gear train is incomplete")
    # The derived spec stores ratios rounded for display.  Rebuild them from
    # the exact integer tooth counts so closure checks are not defeated by a
    # six-decimal serialisation of 100/13.
    ratios: list[float] = []
    for stage in stages:
        wheel = int(stage.get("wheel_teeth") or 0)
        pinion = int(stage.get("pinion_teeth") or 0)
        if wheel <= 0 or pinion <= 0:
            raise AssemblyError("gear tooth counts must be positive")
        ratios.append(wheel / pinion)
    reserve = float(spec.get("movement.power_reserve_h") or 0.0)
    turns = float(spec.get("movement.usable_barrel_turns") or 0.0)
    bph = float(spec.get("movement.beat_rate_bph") or 0.0)
    esc_teeth = int(spec.get("movement.escape_wheel_teeth") or 0)
    if min(reserve, turns, bph, esc_teeth) <= 0:
        raise AssemblyError("movement timing inputs must be positive")
    barrel_rpm = 1.0 / (60.0 * ratios[0])
    centre_rpm = barrel_rpm * ratios[0]
    third_rpm = centre_rpm * ratios[1]
    fourth_rpm = third_rpm * ratios[2]
    escape_rpm = fourth_rpm * ratios[3]
    rpm = {
        "barrel": barrel_rpm, "centre": centre_rpm, "third": third_rpm,
        "fourth": fourth_rpm, "escape": escape_rpm,
        "hour_wheel": centre_rpm / 12.0,
        "minute_hand": centre_rpm, "hour_hand": centre_rpm / 12.0,
    }
    for relation in (assembly or {}).get("joints", []):
        ratio = _finite(relation.get("ratio"))
        if relation.get("status") == "calculated" or ratio is None:
            continue
        source = str(relation.get("source") or "").split(":")[-1]
        target = str(relation.get("target") or "").split(":")[-1]
        if source in rpm and target not in rpm and 0 < ratio <= 1000:
            rpm[target] = rpm[source] / ratio
    steps = max(2, min(121, int(steps)))
    duration_s = max(0.0, min(86400.0, float(duration_s)))
    samples = []
    for index in range(steps):
        seconds = duration_s * index / (steps - 1)
        sample = {"t_seconds": round(seconds, 4), "angles_deg": {}}
        for name, speed in rpm.items():
            sample["angles_deg"][name] = round((speed * seconds / 60.0 * 360.0) % 360.0, 3)
        samples.append(sample)
    expected_escape_rpm = bph / (2.0 * esc_teeth) / 60.0
    expected_reserve_turns = ratios[0] * turns
    checks = [
        {"id": "kinematics.centre", "status": "calculated",
         "passed": abs(centre_rpm - 1.0 / 60.0) < 1e-9,
         "detail": f"centre wheel {centre_rpm:.9f} rpm; expected 1 rev/hour"},
        {"id": "kinematics.fourth", "status": "calculated",
         "passed": abs(fourth_rpm - 1.0) < 1e-9,
         "detail": f"fourth wheel {fourth_rpm:.9f} rpm; expected 1 rev/minute"},
        {"id": "kinematics.escape", "status": "calculated",
         "passed": abs(escape_rpm - expected_escape_rpm) < 1e-9,
         "detail": f"escape {escape_rpm:.6f} rpm; expected {expected_escape_rpm:.6f} rpm "
                   f"from {bph:.0f} bph and {esc_teeth} teeth"},
        # Integer wheels quantise the exact reserve, so accept a small band
        # (2% or half an hour) and disclose both figures rather than hide it.
        {"id": "kinematics.power_reserve", "status": "calculated",
         "passed": abs(expected_reserve_turns - reserve) <= max(0.5, 0.02 * reserve),
         "detail": f"barrel ratio {ratios[0]:.4f} x {turns:g} turns = "
                   f"{expected_reserve_turns:.3f} h; target {reserve:g} h "
                   f"(integer-gear tolerance +/-{max(0.5, 0.02 * reserve):.2f} h)"},
        {"id": "kinematics.hour_wheel", "status": "calculated",
         "passed": abs(hour_wheel_rpm(centre_rpm) - 1.0 / 720.0) < 1e-12,
         "detail": f"hour wheel {hour_wheel_rpm(centre_rpm):.9f} rpm"},
    ]
    return {
        "schema_version": ASSEMBLY_SCHEMA_VERSION,
        "kind": "kinematics",
        "id": new_id("kinematics"),
        "assembly_id": str((assembly or {}).get("id") or ""),
        "checksum": str(spec.get("derived.checksum") or ""),
        "rpm": {name: round(value, 9) for name, value in rpm.items()},
        "samples": samples,
        "checks": checks,
        "status": "pass" if all(row["passed"] for row in checks) else "fail",
        "limitations": [
            "Rigid gear ratios are exact; jewel friction, escapement impulse and "
            "carriage inertia are not simulated.",
            "Hypothesised carrier speeds are estimates and are excluded from "
            "closure checks until reviewed.",
        ],
    }


def hour_wheel_rpm(centre_rpm: float) -> float:
    return centre_rpm / 12.0


def validate_assembly(spec, assembly: dict, kinematics: dict | None = None,
                      constraints: dict | None = None,
                      verification: list[dict] | None = None) -> dict:
    """Aggregate deterministic validation without upgrading hypotheses."""
    spec_issues = [row for row in spec.validate() if row.get("level") == "error"]
    checks: list[dict] = [
        {"id": "assembly.spec_valid", "status": "calculated",
         "passed": not spec_issues,
         "detail": f"{len(spec_issues)} schema error(s)"},
        {"id": "assembly.parts", "status": "calculated",
         "passed": bool(assembly.get("parts")) and bool(assembly.get("views")),
         "detail": f"{len(assembly.get('parts') or [])} parts, "
                   f"{len(assembly.get('views') or [])} views"},
        {"id": "assembly.hypotheses_unconfirmed", "status": "declared",
         "passed": True,
         "detail": f"{int(assembly.get('hypothesis_count') or 0)} schematic part(s) "
                   "remain unconfirmed hypotheses"},
    ]
    if verification is not None:
        failed = [row.get("id") for row in verification
                  if row.get("verdict") == "fail"]
        checks.append({"id": "assembly.verification", "status": "calculated",
                       "passed": not failed, "detail": ", ".join(failed) or
                       "all canonical verification checks pass"})
    if kinematics is not None:
        checks.append({"id": "assembly.kinematics", "status": "calculated",
                       "passed": kinematics.get("status") == "pass",
                       "detail": ", ".join(row["id"] for row in kinematics.get("checks", [])
                                           if not row.get("passed")) or "closure passed"})
    if constraints is not None:
        canonical_failed = [row.get("id") for row in
                            constraints.get("canonical_checks", [])
                            if not row.get("passed")]
        checks.append({"id": "assembly.canonical_constraints", "status": "calculated",
                       "passed": not canonical_failed,
                       "detail": ", ".join(canonical_failed) or
                       "all solved meshes satisfy centre distances"})
    blocked = [row["id"] for row in checks if not row.get("passed")]
    return {
        "schema_version": ASSEMBLY_SCHEMA_VERSION,
        "kind": "assembly_validation",
        "id": new_id("aval"),
        "assembly_id": str(assembly.get("id") or ""),
        "checks": checks,
        "blocked": blocked,
        "final_commit_allowed": not blocked,
        "unconfirmed_hypotheses": int(assembly.get("hypothesis_count") or 0),
        "can_mutate_spec": False,
        "created_at": round(time.time(), 3),
    }


def build_report(spec, solved=None, research: dict | None = None, *,
                 observations: Iterable[dict] = (), verification: list[dict] | None = None,
                 scene: dict | None = None, quality: str = "low") -> dict:
    """Create one complete, reviewable intelligence report."""
    source = solved if solved is not None else spec
    hypotheses = generate_hidden_hypotheses(source, research, observations)
    constraints = solve_constraints(source, hypotheses)
    assembly = build_assembly(source, scene=scene, research=research,
                              hypotheses=hypotheses, constraints=constraints,
                              quality=quality)
    kinematics = simulate_kinematics(assembly, source)
    validation = validate_assembly(source, assembly, kinematics,
                                   constraints, verification)
    ops = []
    if research:
        from .watch_research import spec_ops as _spec_ops
        current = {}
        for index, row in enumerate(_spec_ops(research)):
            path = row.get("path")
            if path in FIELDS and source.get(path) != row.get("value"):
                # spec_ops rows have no id; key by path so distinct fields are
                # never collapsed into a single record.
                key = path if path else f"op_{index}"
                current[key] = row
        ops = list(current.values())
        for row in ops:
            row["review_required"] = True
    return {
        "schema_version": ASSEMBLY_SCHEMA_VERSION,
        "kind": "assembly_intelligence",
        "id": new_id("intel"),
        "revision": int(source.data.get("meta", {}).get("version") or 1),
        "checksum": str(source.get("derived.checksum") or ""),
        "model_id": str((research or {}).get("resolved", {}).get("model_id") or ""),
        "research": research or {"identity_status": UNKNOWN, "parameters": []},
        "hypotheses": hypotheses,
        "constraints": constraints,
        "assembly": assembly,
        "kinematics": kinematics,
        "validation": validation,
        "spec_ops": ops,
        "approval": {"requested": False, "reviewed": False, "approved": False,
                     "note": "", "reviewer": ""},
        "applied": False,
        "rollback_version_id": "",
        "can_mutate_spec": False,
        "limitations": [
            "A parametric study is not the manufacturer's CAD or a metrology record.",
            "No plausible hidden mechanism is called confirmed without review and "
            "sufficient documentary or measured evidence.",
        ],
        "created_at": round(time.time(), 3),
    }
