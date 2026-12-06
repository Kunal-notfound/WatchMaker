"""Structured tools exposed to the reasoning layer.

The agent can inspect the deterministic design and request a small, explicit set
of mutations.  It cannot run Python, read the filesystem, or write arbitrary
mesh data.  Every mutating tool validates its arguments and operates on a
working copy; committing that copy to the live studio is the orchestrator's job.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
import math
import os
from typing import Any, Callable

from .. import brep, custom_geometry
from ..build import build, slugify
from ..components import (
    UnknownComponent, allows_path, component_context, component_for_path,
    resolve_component,
)
from ..critic import critique
from ..modules import MODULES
from ..nlp import describe
from ..schema import FIELDS, Spec
from ..verify import summary as verify_summary
from ..verify import verify


class ToolError(RuntimeError):
    """A tool rejected the request; the message is safe to show the user."""


class ToolDenied(ToolError):
    """Permission or policy refused the tool call."""


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict
    mutating: bool = False
    read_only: bool = True

    def to_openai(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def to_dict(self) -> dict:
        return {"name": self.name, "description": self.description,
                "parameters": self.parameters, "mutating": self.mutating,
                "read_only": self.read_only}


def _obj(properties: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties,
            "required": required or [], "additionalProperties": False}


_STRING = {"type": "string"}
_BOOL = {"type": "boolean"}
_NUMBER = {"type": "number"}
_INT = {"type": "integer"}
_ANY = {}


TOOL_SPECS: dict[str, ToolSpec] = {
    "get_current_spec": ToolSpec(
        "get_current_spec",
        "Read the complete current specification. Use full=true only when every "
        "field is needed; the compact form includes the user-facing design plus locks.",
        _obj({"full": _BOOL}),
    ),
    "get_verification_report": ToolSpec(
        "get_verification_report",
        "Read all deterministic verification checks, their verdicts, details and "
        "suggested fixes. Optionally filter by layer or to failures only.",
        _obj({"layer": _STRING, "failures_only": _BOOL}),
    ),
    "inspect_component": ToolSpec(
        "inspect_component",
        "Inspect one component or train arbor: dimensions, bounds, mass, material, "
        "role, tooth counts and related stages. Name matching is case-insensitive.",
        _obj({"name": _STRING}, ["name"]),
    ),
    "get_component_context": ToolSpec(
        "get_component_context",
        "Read the component focus: the fields it owns, values, locks, related "
        "verification checks, scene parts and bounds. Accepts a component id, "
        "alias, scene part name, role, viewer group or dotted field path. When a "
        "component is selected in the 3-D viewer, omitting the argument uses that "
        "focus.",
        _obj({"component": _STRING, "name": _STRING}),
    ),
    "critique_design": ToolSpec(
        "critique_design",
        "Run the deterministic five-axis design critic: proportions, dial "
        "legibility, aesthetic coherence, ergonomics and component consistency. "
        "Returns scores, calculated/estimated metrics, findings and safe fixes. "
        "No language model produces any number in this report.",
        _obj({"component": _STRING}),
    ),
    "get_field_dependencies": ToolSpec(
        "get_field_dependencies",
        "Explain which specification fields and verification checks depend on a "
        "given dotted path before changing it.",
        _obj({"path": _STRING}, ["path"]),
    ),
    "compare_specs": ToolSpec(
        "compare_specs",
        "Compare two design versions from history, or the previous version with "
        "the current one. Returns a path-level before/after diff.",
        _obj({"from_version": {"type": ["string", "integer"]},
              "to_version": {"type": ["string", "integer"]}}),
    ),
    "get_design_history": ToolSpec(
        "get_design_history",
        "Read recent versions, the design intent, locked fields and applied changes.",
        _obj({"limit": _INT}),
    ),
    "inspect_geometry": ToolSpec(
        "inspect_geometry",
        "Read the generated geometry tree, part bounds/masses, train layout, stack "
        "levels and assembly bounds. Optionally focus on one part name.",
        _obj({"part": _STRING, "include_bounds": _BOOL}),
    ),
    "list_custom_parts": ToolSpec(
        "list_custom_parts",
        "List the validated runtime-authored parts with primitive, placement, "
        "role, motion, provenance and measured scene bounds. Read-only.",
        _obj({"include_bounds": _BOOL}),
    ),
    "add_custom_part": ToolSpec(
        "add_custom_part",
        "Add one validated parametric part record to custom.parts. The primitive, "
        "size, placement, material, finish, provenance note and optional motion "
        "are all explicit. No raw mesh bytes or code are accepted.",
        _obj({"part": {"type": "object"}, "note": _STRING}, ["part"]),
        mutating=True, read_only=False,
    ),
    "update_custom_part": ToolSpec(
        "update_custom_part",
        "Change one authored part by merging validated fields into its record. "
        "Other parts and every starter part remain untouched.",
        _obj({"id": _STRING, "changes": {"type": "object"},
              "note": _STRING}, ["id", "changes"]),
        mutating=True, read_only=False,
    ),
    "remove_custom_part": ToolSpec(
        "remove_custom_part",
        "Remove one authored part from custom.parts by id without touching any "
        "other part.",
        _obj({"id": _STRING, "note": _STRING}, ["id"]),
        mutating=True, read_only=False,
    ),
    "pattern_custom_part": ToolSpec(
        "pattern_custom_part",
        "Create bounded circular or linear copies of an existing authored part. "
        "Each copy is a normal validated, editable part record with its own id.",
        _obj({"source": _STRING, "copies": _INT, "mode": _STRING,
              "radius_mm": _NUMBER, "step_mm": _NUMBER,
              "prefix": _STRING, "note": _STRING}, ["source"]),
        mutating=True, read_only=False,
    ),
    "list_brep_features": ToolSpec(
        "list_brep_features",
        "List the canonical analytic B-rep feature graph: primitives, booleans, "
        "fillets, chamfers, shells and holes, with dependency inputs. Read-only.",
        _obj({"include_report": _BOOL}),
    ),
    "add_brep_feature": ToolSpec(
        "add_brep_feature",
        "Add one real analytic CAD feature to custom.features. Primitive kinds "
        "include box, disc, tube, frustum, sphere, torus, extrude, revolve, "
        "gear, prism, cone, chamfered_disc, dome, lens, arc_ring, knurled_disc, "
        "perforated_disc and sweep_ribbon; modifiers are fillet, chamfer, shell "
        "and holes; booleans are union, difference and intersection. Inputs name "
        "existing feature ids. The solid is used for both the viewer and STEP.",
        _obj({"feature": {"type": "object"}, "note": _STRING}, ["feature"]),
        mutating=True, read_only=False,
    ),
    "update_brep_feature": ToolSpec(
        "update_brep_feature",
        "Merge validated changes into one B-rep feature record. Dependants are "
        "rebuilt automatically; unrelated features and scene parts are untouched.",
        _obj({"id": _STRING, "changes": {"type": "object"},
              "note": _STRING}, ["id", "changes"]),
        mutating=True, read_only=False,
    ),
    "remove_brep_feature": ToolSpec(
        "remove_brep_feature",
        "Remove one B-rep feature and every feature that depends on it. Refuses "
        "when an unrelated feature would be lost.",
        _obj({"id": _STRING, "note": _STRING}, ["id"]),
        mutating=True, read_only=False,
    ),
    "inspect_brep_features": ToolSpec(
        "inspect_brep_features",
        "Build the B-rep feature graph with the CAD kernel and report each root "
        "solid's validity, measured volume, bounds and feature count. Read-only.",
        _obj({}),
    ),
    "update_spec": ToolSpec(
        "update_spec",
        "Set one validated specification field. Rejects derived fields, locked "
        "fields, unknown paths and values outside the field registry.",
        _obj({"path": _STRING, "value": _ANY, "note": _STRING}, ["path", "value"]),
        mutating=True, read_only=False,
    ),
    "apply_patch": ToolSpec(
        "apply_patch",
        "Apply a small RFC-6902-like patch list to the specification. Allowed ops: "
        "add, replace, remove, lock, unlock. Every path is validated before anything "
        "is written, so a rejected patch leaves the spec untouched.",
        _obj({"ops": {"type": "array", "items": {"type": "object"}},
              "note": _STRING}, ["ops"]),
        mutating=True, read_only=False,
    ),
    "run_solver": ToolSpec(
        "run_solver",
        "Recompute every derived dimension, the movement train, stack, mass and "
        "the geometry scene from the current specification.",
        _obj({}),
        mutating=False, read_only=False,
    ),
    "run_verification": ToolSpec(
        "run_verification",
        "Run the complete deterministic verification suite against the current "
        "solved specification and geometry.",
        _obj({}),
        mutating=False, read_only=False,
    ),
    "build_package": ToolSpec(
        "build_package",
        "Generate the production package: meshes, drawings, BOM, assembly sheet, "
        "test plan, DFM, verification report and checksummed manifest.",
        _obj({"per_part": _BOOL, "force": _BOOL}),
        mutating=False, read_only=False,
    ),
    "lookup_reference": ToolSpec(
        "lookup_reference",
        "Look up reference material, crystal, movement, tolerance or process data. "
        "Results state whether a value is verified reference or an estimate.",
        _obj({"query": _STRING, "category": _STRING}, ["query"]),
    ),
    "research_topic": ToolSpec(
        "research_topic",
        "Research a watch-engineering topic. Returns curated reference entries "
        "with their evidence status, plus configured live web results with URLs "
        "and retrieval timestamps. Never invents a source.",
        _obj({"query": _STRING, "category": _STRING,
              "include_web": _BOOL, "limit": _INT}, ["query"]),
    ),
    "fetch_source": ToolSpec(
        "fetch_source",
        "Retrieve one public http(s) source and return its readable text, URL "
        "and retrieval timestamp. Use it before citing a web snippet as fact.",
        _obj({"url": _STRING}, ["url"]),
    ),
    "resolve_watch_model": ToolSpec(
        "resolve_watch_model",
        "Resolve a watch name, brand, reference or image description to exact "
        "publicly documented model candidates. Returns ranked candidates and "
        "explicit ambiguity; it never guesses an unpublished variant.",
        _obj({"query": _STRING, "images": {"type": "array", "items": _ANY}},
             ["query"]),
    ),
    "research_watch": ToolSpec(
        "research_watch",
        "Research a named watch or reference from the curated source-grounded "
        "catalogue. Every parameter carries its URL, quote, timestamp, confidence, "
        "status and uncertainty; conflicting claims stay visible and are never "
        "averaged or silently selected.",
        _obj({"query": _STRING, "include_web": _BOOL}, ["query"]),
    ),
    "analyse_watch_media": ToolSpec(
        "analyse_watch_media",
        "Run one replaceable mechanical-intelligence adapter on supplied image "
        "features, measurements or motion samples. Results are capped, evidenced "
        "and advisory; no adapter claims an exact watch identity or changes the spec.",
        _obj({"task": _STRING, "adapter": _STRING,
              "features": {"type": "array", "items": {"type": "object"}},
              "reference_ids": {"type": "array", "items": _STRING},
              "payload": {"type": "object"}}, ["task"]),
    ),
    "synthesise_mechanism": ToolSpec(
        "synthesise_mechanism",
        "Generate reviewable hidden-mechanism hypotheses, constraint solutions, "
        "an editable parametric assembly, kinematic samples and validation for the "
        "current design. Plausible layouts remain unconfirmed hypotheses until a "
        "human reviews discriminating evidence.",
        _obj({"query": _STRING, "observations": {
            "type": "array", "items": {"type": "object"}}}),
    ),
    "undo_design": ToolSpec(
        "undo_design",
        "Restore the previous verified design version. Use only when the user "
        "asks to undo or revert a design change.",
        _obj({}),
        mutating=False, read_only=False,
    ),
    "redo_design": ToolSpec(
        "redo_design",
        "Restore the next design version after an undo.",
        _obj({}),
        mutating=False, read_only=False,
    ),
}


READ_ONLY = {name for name, spec in TOOL_SPECS.items() if spec.read_only}


@dataclass
class ToolContext:
    studio: Any
    session: Any = None
    build_root: str | None = None
    emit: Callable[[dict], None] | None = None
    control: Any = None
    max_calls: int = 80
    # Optional component focus from the 3-D viewer.  When set, mutating tools
    # may only write fields owned by that component; reads still see everything
    # so the model can reason about cross-component consequences.
    focus: Any = None

    def check(self) -> None:
        if self.control is not None:
            self.control.check()

    @property
    def focused(self):
        if self.focus is None or self.focus == "":
            return None
        try:
            return resolve_component(self.focus)
        except UnknownComponent as exc:
            raise ToolError(str(exc)) from exc


def openai_tools() -> list[dict]:
    return [spec.to_openai() for spec in TOOL_SPECS.values()]


def tool_catalog() -> list[dict]:
    return [spec.to_dict() for spec in TOOL_SPECS.values()]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _allowed_path(path: str) -> bool:
    if not isinstance(path, str) or not path:
        return False
    if path.startswith("derived."):
        return False
    if path in ("movement.complications", "meta.name", "meta.notes"):
        return True
    if path.startswith("movement.complications."):
        return True
    if path == "custom.parts" or path.startswith("custom.parts."):
        return True
    if path == "custom.features" or path.startswith("custom.features."):
        return True
    return path in FIELDS


def _check_lock(studio, path: str) -> None:
    if path in studio.spec.locks:
        raise ToolDenied(f"{path} is locked by the user and cannot be changed")


def _check_focus(ctx: ToolContext, path: str) -> None:
    """Refuse a write that leaves the selected component, with a clear reason."""
    component = ctx.focused
    if component is None:
        return
    if allows_path(component, path):
        return
    owner = component_for_path(path)
    if owner is None:
        raise ToolDenied(
            f"{path} is outside the {component.label} focus; clear the component "
            "selection to edit the whole design")
    raise ToolDenied(
        f"{path} belongs to {owner.label}, but the focus is {component.label}; "
        f"select the {owner.label} component or clear the selection first")


def _validate_value(studio, path: str, value) -> None:
    if not _allowed_path(path):
        raise ToolError(f"{path} is not a writable specification field")
    if path == "custom.parts" or path.startswith("custom.parts."):
        candidate_parts = deepcopy(studio.spec.get("custom.parts") or {})
        if path == "custom.parts":
            candidate_parts = value
        else:
            part_id = path.split(".", 2)[2]
            row = deepcopy(value)
            if isinstance(row, dict) and "id" not in row:
                row["id"] = part_id
            candidate_parts[part_id] = row
        issues = custom_geometry.validate_parts(candidate_parts)
        errors = [item for item in issues if item.get("level") == "error"]
        if errors:
            raise ToolError("; ".join(item["message"] for item in errors))
    if path == "custom.features" or path.startswith("custom.features."):
        candidate_features = deepcopy(studio.spec.get("custom.features") or {})
        if path == "custom.features":
            candidate_features = value
        else:
            feature_id = path.split(".", 2)[2]
            row = deepcopy(value)
            if isinstance(row, dict) and "id" not in row:
                row["id"] = feature_id
            candidate_features[feature_id] = row
        issues = brep.validate_feature_document(candidate_features)
        errors = [item for item in issues if item.get("level") == "error"]
        if errors:
            raise ToolError("; ".join(item["message"] for item in errors))
    if path == "movement.complications":
        if not isinstance(value, dict):
            raise ToolError("movement.complications must be an object of module ids")
        unknown = [key for key in value if key not in MODULES]
        if unknown:
            raise ToolError("unknown complication(s): " + ", ".join(sorted(unknown)))
    candidate = studio.spec.copy()
    try:
        candidate.set(path, value, tag="agent", force=True)
    except Exception as exc:  # noqa: BLE001 - report the reason to the agent
        raise ToolError(f"could not set {path}: {exc}") from exc
    issues = candidate.validate()
    errors = [item for item in issues if item.get("level") == "error"
              and (item.get("path") == path or str(item.get("path", "")).startswith(path + "."))]
    if errors:
        raise ToolError(f"{path}: " + "; ".join(item["message"] for item in errors))


def _change_rows(before: Spec, after: Spec) -> list[dict]:
    rows = []
    for change in before.diff(after):
        path = change["path"]
        # Derived values follow from the spec; report only what the caller set.
        if path.startswith("derived.") or path == "meta.version":
            continue
        rows.append({"path": path, "from": change.get("from"),
                     "to": change.get("to")})
    return rows


def _summary_payload(studio) -> dict:
    return {
        "checksum": studio.solved.get("derived.checksum"),
        "summary": dict(studio.summary or {}),
        "failures": [c["id"] for c in (studio.checks or []) if c.get("passed") is False],
        "parts": len(studio.scene.get("parts", [])),
        "triangles": studio.scene.get("triangles", 0),
        "mass_g": studio.scene.get("mass_g", 0),
        "validation": studio.solved.validate(),
    }


def _clean_json(value):
    if isinstance(value, dict):
        return {str(k): _clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_json(v) for v in value]
    if isinstance(value, float):
        return round(value, 6) if math.isfinite(value) else None
    return value


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------

def get_current_spec(ctx: ToolContext, full: bool = False, **_) -> dict:
    ctx.check()
    spec = ctx.studio.solved
    data = spec.to_dict().get("data", {})
    if not full:
        data = {key: data.get(key, {}) for key in
                ("case", "dial", "hands", "movement", "quartz", "custom", "meta")}
        data["derived"] = {
            key: (spec.get("derived." + key) or {})
            for key in ("stack", "barrel", "torque", "checksum",
                        "effective_power_reserve_h")
        }
        data["derived"]["train"] = _compact_train(spec.get("derived.train") or {})
    return {
        "spec": _clean_json(data),
        "locks": sorted(spec.locks),
        "summary": describe(spec),
        "version": spec.get("meta.version"),
        "checksum": spec.get("derived.checksum"),
        "intent": (getattr(ctx.session, "memory", None).intent
                   if ctx.session is not None else ""),
        "constraints": (list(getattr(ctx.session, "memory", None).constraints)
                        if ctx.session is not None else []),
    }


def _compact_train(train: dict) -> dict:
    if not isinstance(train, dict):
        return {}
    return {
        "module_mm": train.get("module_mm"),
        "stages": train.get("stages", []),
        "layout": train.get("layout", []),
        "barrel_to_centre": train.get("barrel_to_centre"),
        "centre_to_fourth": train.get("centre_to_fourth"),
        "fourth_to_escape": train.get("fourth_to_escape"),
        "effective_power_reserve_h": train.get("effective_power_reserve_h"),
        "total_barrel_to_escape": train.get("total_barrel_to_escape"),
    }


def get_verification_report(ctx: ToolContext, layer: str = "",
                            failures_only: bool = False, **_) -> dict:
    ctx.check()
    checks = list(ctx.studio.checks or [])
    if layer:
        checks = [c for c in checks if c.get("layer") == layer]
    if failures_only:
        checks = [c for c in checks if c.get("passed") is False]
    summary = verify_summary(ctx.studio.checks or [])
    return {
        "checks": _clean_json(checks),
        "summary": summary,
        "failures": [c for c in ctx.studio.checks if c.get("passed") is False],
        "warnings": [c for c in ctx.studio.checks
                     if c.get("verdict") in ("estimated", "needs_test")],
        "validation": ctx.studio.solved.validate(),
    }


def inspect_component(ctx: ToolContext, name: str, **_) -> dict:
    ctx.check()
    needle = str(name or "").strip().lower()
    if not needle:
        raise ToolError("component name is required")
    scene = ctx.studio.scene or {}
    parts = []
    for part in scene.get("parts", []):
        if needle in part.name.lower() or part.name.lower() in needle:
            parts.append({
                "name": part.name,
                "role": part.role,
                "material": getattr(part, "material", ""),
                "color": part.color,
                "bounds": part.bounds(),
                "volume_mm3": round(abs(part.volume()), 3),
                "triangles": len(part.faces),
                "meta": getattr(part, "meta", {}),
            })
    train = ctx.studio.solved.get("derived.train") or {}
    layout = [node for node in train.get("layout", [])
              if needle in str(node.get("name", "")).lower()
              or str(node.get("name", "")).lower() in needle]
    stages = [stage for stage in train.get("stages", [])
              if needle in str(stage.get("driver", "")).lower()
              or needle in str(stage.get("driven", "")).lower()]
    if not parts and not layout and not stages:
        available = sorted({p.name for p in scene.get("parts", [])})[:60]
        raise ToolError("no component matched '" + name + "'. Available: "
                        + ", ".join(available))
    result = {"query": name, "parts": parts[:24], "train_nodes": layout,
              "stages": stages}
    if parts:
        result["bounds"] = parts[0].get("bounds")
        result["mass_g"] = round(parts[0]["volume_mm3"]
                                 * _density(parts[0].get("material")), 3)
    return _clean_json(result)


def get_component_context(ctx: ToolContext, component: str = "", name: str = "",
                         **_) -> dict:
    ctx.check()
    selection = component or name or ctx.focus
    if not selection:
        raise ToolError("component is required when nothing is selected in the viewer")
    try:
        return _clean_json(component_context(ctx.studio, selection))
    except UnknownComponent as exc:
        raise ToolError(str(exc)) from exc


def critique_design(ctx: ToolContext, component: str = "", **_) -> dict:
    ctx.check()
    selection = component or ctx.focus
    try:
        return _clean_json(critique(ctx.studio, selection))
    except UnknownComponent as exc:
        raise ToolError(str(exc)) from exc


def _density(material: str | None) -> float:
    return {"steel": 8.0, "brass": 8.5, "gold": 19.3, "jewel": 3.6,
            "crystal": 3.98, "dial": 2.7, "spring": 7.9,
            "titanium": 4.5, "rubber": 1.2}.get((material or "").lower(), 7.85)


DEPENDENCIES: dict[str, dict] = {
    "case.diameter_mm": {
        "affects": ["movement.width_mm", "dial.diameter_mm", "case.lug_to_lug_mm",
                    "hands.hour_length_mm", "hands.minute_length_mm",
                    "hands.second_length_mm", "derived.mass_g"],
        "checks": ["geometry.movement_fit", "geometry.dial_fit"],
        "why": "The bore is derived from the case diameter; movement, dial and hands follow it.",
    },
    "case.thickness_mm": {
        "affects": ["derived.stack.margin_mm", "derived.stack.z_case_top",
                    "derived.stack.z_crystal_bottom", "derived.mass_g"],
        "checks": ["geometry.stack", "geometry.hand_clearance",
                   "tolerance.stackup", "geometry.complication_stack"],
        "why": "The case must contain the caseback, movement, complications, dial, hands and crystal.",
    },
    "movement.height_mm": {
        "affects": ["derived.stack.required_case_thickness_mm",
                    "derived.stack.margin_mm"],
        "checks": ["geometry.stack", "tolerance.stackup"],
        "why": "Movement height is the largest fixed layer in the vertical stack.",
    },
    "movement.beat_rate_bph": {
        "affects": ["derived.train.fourth_to_escape", "derived.train.layout"],
        "checks": ["kinematics.fourth_wheel", "kinematics.beat_rate"],
        "why": "Escape wheel speed sets the fourth-to-escape tooth ratio.",
    },
    "movement.power_reserve_h": {
        "affects": ["derived.train.barrel_to_centre",
                    "derived.train.effective_power_reserve_h"],
        "checks": ["energy.power_reserve", "energy.power_budget"],
        "why": "Reserve divided by usable barrel turns sets the barrel-to-centre ratio.",
    },
    "movement.usable_barrel_turns": {
        "affects": ["derived.barrel", "derived.torque",
                    "derived.train.effective_power_reserve_h"],
        "checks": ["energy.power_budget", "energy.power_reserve", "energy.mainspring"],
        "why": "Turns change the mainspring energy budget and the first reduction.",
    },
    "movement.complications": {
        "affects": ["derived.stack.complications_mm",
                    "derived.stack.required_case_thickness_mm", "derived.torque",
                    "derived.mass_g"],
        "checks": ["spec.complication_conflicts", "physical.complications",
                   "geometry.complication_stack", "energy.power_budget"],
        "why": "Every module adds height, torque draw and geometry to the stack.",
    },
    "dial.diameter_mm": {
        "affects": ["hands.hour_length_mm", "hands.minute_length_mm",
                    "hands.second_length_mm"],
        "checks": ["geometry.dial_fit", "geometry.minute_length_mm",
                   "geometry.second_length_mm"],
        "why": "Hand lengths are fractions of the solved dial radius.",
    },
    "case.water_resistance_m": {
        "affects": ["case.caseback", "case.crown"],
        "checks": ["dfm.water_resistance"],
        "why": "Deep water resistance needs a screw-down caseback and crown.",
    },
    "case.lug_width_mm": {
        "affects": [],
        "checks": ["dfm.lug_width"],
        "why": "Strap makers support a small set of standard lug widths.",
    },
}


def get_field_dependencies(ctx: ToolContext, path: str, **_) -> dict:
    ctx.check()
    path = str(path or "")
    if not path:
        raise ToolError("path is required")
    info = DEPENDENCIES.get(path)
    if info is None:
        prefix = path.split(".")[0]
        related = [p for p in FIELDS if p.startswith(prefix + ".")]
        info = {"affects": [], "checks": [],
                "why": f"No explicit dependency edge is registered for {path}. "
                       f"It belongs to the {prefix} group; related fields are listed."}
        related = related[:40]
    else:
        related = []
    checks = [c for c in (ctx.studio.checks or [])
              if path == c["id"] or (c.get("fix") or {}).get("path") == path
              or c["id"] in info.get("checks", [])]
    return {
        "path": path,
        "depends_on": _depends_on(path),
        "affects": info.get("affects", []),
        "related_fields": related,
        "checks": [{"id": c["id"], "passed": c.get("passed"),
                    "detail": c.get("detail"), "fix": c.get("fix")}
                   for c in checks],
        "why": info.get("why", ""),
        "locked": path in ctx.studio.spec.locks,
    }


def _depends_on(path: str) -> list[str]:
    out = []
    for source, info in DEPENDENCIES.items():
        if path in info.get("affects", []):
            out.append(source)
    return out


def compare_specs(ctx: ToolContext, from_version=None, to_version=None, **_) -> dict:
    ctx.check()
    session = ctx.session
    if session is None:
        raise ToolError("compare_specs needs a design session with history")
    versions = list(session.versions)
    current = ctx.studio.spec
    if from_version in (None, "") and len(versions) >= 2:
        left = versions[-2]
    elif from_version in ("current", "now"):
        left = None
    elif from_version is None:
        left = versions[-1] if versions else None
    else:
        left = _find_version(versions, from_version)
    if to_version in (None, "", "current", "now"):
        right = None
    else:
        right = _find_version(versions, to_version)
    left_spec = Spec.from_dict(left.spec) if left else current.copy()
    right_spec = Spec.from_dict(right.spec) if right else current.copy()
    return {
        "from": left.to_dict() if left else {"label": "current", "checksum": None},
        "to": right.to_dict() if right else {"label": "current", "checksum": None},
        "changes": _clean_json(left_spec.diff(right_spec)),
    }


def _find_version(versions, key):
    for version in versions:
        if str(version.version_id) == str(key) or str(version.index) == str(key):
            return version
    raise ToolError(f"unknown version {key}")


def get_design_history(ctx: ToolContext, limit: int = 20, **_) -> dict:
    ctx.check()
    session = ctx.session
    if session is None:
        return {"history": [], "memory": {}, "can_undo": False, "can_redo": False}
    limit = max(1, min(50, int(limit or 20)))
    return {
        "history": session.history(limit),
        "memory": session.memory.to_dict(),
        "can_undo": session.can_undo(),
        "can_redo": session.can_redo(),
        "pending": bool(session.pending),
        "conversation": [m.to_dict() for m in session.conversation.recent(8)],
    }


def inspect_geometry(ctx: ToolContext, part: str = "", include_bounds: bool = True,
                     **_) -> dict:
    ctx.check()
    scene = ctx.studio.scene or {}
    spec = ctx.studio.solved
    tree = scene.get("tree", {})
    parts = []
    need = str(part or "").strip().lower()
    for item in scene.get("parts", []):
        if need and need not in item.name.lower():
            continue
        row = {"name": item.name, "role": item.role,
               "material": getattr(item, "material", ""),
               "color": item.color, "triangles": len(item.faces),
               "meta": _clean_json(getattr(item, "meta", {}))}
        if include_bounds:
            row["bounds"] = item.bounds()
        parts.append(row)
    train = spec.get("derived.train") or {}
    return {
        "tree": tree,
        "parts": parts[:120],
        "part_count": len(scene.get("parts", [])),
        "triangles": scene.get("triangles", 0),
        "mass_g": scene.get("mass_g", 0),
        "bounds": scene.get("bounds", {}),
        "train_layout": train.get("layout", []),
        "stages": train.get("stages", []),
        "stack": spec.get("derived.stack") or {},
        "summary": spec.summary(),
    }


# ---------------------------------------------------------------------------
# Structured custom geometry tools
# ---------------------------------------------------------------------------

def _deep_merge(base: dict, changes: dict) -> dict:
    out = deepcopy(base)
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = deepcopy(value)
    return out


def _check_custom_locks(ctx: ToolContext, ids) -> None:
    locks = set(ctx.studio.spec.locks or ())
    if "custom.parts" in locks:
        raise ToolDenied("custom.parts is locked by the user and cannot be changed")
    blocked = sorted(pid for pid in ids if f"custom.parts.{pid}" in locks)
    if blocked:
        raise ToolDenied("locked authored part(s): " + ", ".join(blocked))


def _write_custom_parts(ctx: ToolContext, parts: dict, note: str, message: str) -> dict:
    ctx.check()
    _check_focus(ctx, "custom.parts")
    _validate_value(ctx.studio, "custom.parts", parts)
    before = ctx.studio.spec.copy()
    if not ctx.studio.spec.set(
            "custom.parts", parts, tag="agent",
            note=note or "structured authored geometry; presentation only"):
        raise ToolDenied("custom.parts could not be written; it may be locked")
    ctx.studio.last_build = None
    ctx.studio.rebuild()
    changes = _change_rows(before, ctx.studio.spec)
    payload = _summary_payload(ctx.studio)
    scene_part_count = payload["parts"]
    payload.update({
        "changes": changes,
        "count": len(parts or {}),
        "message": message,
        "parts": list_custom_parts(ctx, include_bounds=False)["parts"],
        "custom_part_count": len(parts or {}),
        "scene_parts": scene_part_count,
    })
    return payload


def list_custom_parts(ctx: ToolContext, include_bounds: bool = True, **_) -> dict:
    ctx.check()
    rows = custom_geometry.describe_parts(
        ctx.studio.solved, scene=ctx.studio.scene)
    if not include_bounds:
        for row in rows:
            row.pop("bounds", None)
    return {"parts": rows, "count": len(rows),
            "message": f"{len(rows)} authored part(s)"}


def add_custom_part(ctx: ToolContext, part: dict, note: str = "", **_) -> dict:
    ctx.check()
    if not isinstance(part, dict):
        raise ToolError("part must be an object")
    try:
        record = custom_geometry.normalise_part(part)
    except custom_geometry.CustomGeometryError as exc:
        raise ToolError(str(exc)) from exc
    parts = deepcopy(ctx.studio.spec.get("custom.parts") or {})
    if record["id"] in parts:
        raise ToolError(f"custom part {record['id']!r} already exists; update it instead")
    _check_custom_locks(ctx, [record["id"]])
    parts[record["id"]] = record
    return _write_custom_parts(
        ctx, parts, note,
        f"added authored part {record['id']} ({record['primitive']})")


def update_custom_part(ctx: ToolContext, id: str, changes: dict,
                       note: str = "", **_) -> dict:
    ctx.check()
    part_id = str(id or "").strip().lower()
    if not part_id:
        raise ToolError("id is required")
    if not isinstance(changes, dict) or not changes:
        raise ToolError("changes must be a non-empty object")
    parts = deepcopy(ctx.studio.spec.get("custom.parts") or {})
    if part_id not in parts:
        raise ToolError(f"unknown custom part {part_id!r}")
    if "id" in changes and str(changes["id"]) != part_id:
        raise ToolError("a part's id cannot be changed; add a new part instead")
    _check_custom_locks(ctx, [part_id])
    try:
        merged = custom_geometry.normalise_part(
            _deep_merge(parts[part_id], changes), index=part_id)
    except custom_geometry.CustomGeometryError as exc:
        raise ToolError(str(exc)) from exc
    parts[part_id] = merged
    return _write_custom_parts(
        ctx, parts, note, f"updated authored part {part_id}")


def remove_custom_part(ctx: ToolContext, id: str, note: str = "", **_) -> dict:
    ctx.check()
    part_id = str(id or "").strip().lower()
    parts = deepcopy(ctx.studio.spec.get("custom.parts") or {})
    if part_id not in parts:
        raise ToolError(f"unknown custom part {part_id!r}")
    _check_custom_locks(ctx, [part_id])
    parts.pop(part_id, None)
    return _write_custom_parts(ctx, parts, note,
                               f"removed authored part {part_id}")


def pattern_custom_part(ctx: ToolContext, source: str, copies: int = 3,
                        mode: str = "circular", radius_mm: float = 12.0,
                        step_mm: float = 4.0, prefix: str = "",
                        note: str = "", **_) -> dict:
    ctx.check()
    args = {"source": source, "copies": copies, "mode": mode,
            "radius_mm": radius_mm, "step_mm": step_mm, "prefix": prefix}
    parts = deepcopy(ctx.studio.spec.get("custom.parts") or {})
    try:
        created = custom_geometry.pattern_parts(parts, args)
    except custom_geometry.CustomGeometryError as exc:
        raise ToolError(str(exc)) from exc
    clash = sorted(set(created) & set(parts))
    if clash:
        raise ToolError("pattern ids already exist: " + ", ".join(clash))
    if len(parts) + len(created) > custom_geometry.MAX_PARTS:
        raise ToolError(f"a design may contain at most {custom_geometry.MAX_PARTS} "
                        "authored parts")
    _check_custom_locks(ctx, created)
    parts.update(created)
    return _write_custom_parts(
        ctx, parts, note,
        f"created {len(created)} patterned copy/copies of {source}")


# ---------------------------------------------------------------------------
# Structured analytic B-rep feature tools (custom.features)
# ---------------------------------------------------------------------------

def _check_brep_locks(ctx: ToolContext, ids) -> None:
    locks = set(ctx.studio.spec.locks or ())
    if "custom.features" in locks:
        raise ToolDenied("custom.features is locked by the user and cannot be changed")
    blocked = sorted(fid for fid in ids if f"custom.features.{fid}" in locks)
    if blocked:
        raise ToolDenied("locked B-rep feature(s): " + ", ".join(blocked))


def _feature_rows(document: dict) -> list[dict]:
    rows = []
    roots = set(brep.feature_roots(document)) if document else set()
    for feature_id, raw in document.items():
        try:
            record = brep.normalise_feature_record(raw, index=str(feature_id))
        except brep.BRepDocumentError:
            continue
        rows.append({
            "id": record["id"],
            "kind": record["kind"],
            "inputs": record["inputs"],
            "root": record["id"] in roots,
            "role": record["role"],
            "material": record["material"],
            "color": record["color"],
            "note": record["note"],
            "transform": record["transform"],
            "parameters": _clean_json(record["parameters"]),
        })
    return rows


def _feature_root_report(document: dict) -> dict:
    """Build the document with the real CAD kernel and measure each root."""
    try:
        parts, report = brep.build_feature_document(document)
    except Exception as exc:  # noqa: BLE001 - surface the kernel error honestly
        return {"available": False, "error": f"{type(exc).__name__}: {exc}",
                "solids": [], **({"features": len(document)} if document else {})}
    solids = []
    for part in parts:
        box = part.solid.BoundingBox()
        solids.append({
            "id": part.name,
            "valid": bool(part.valid),
            "volume_mm3": round(float(part.volume_mm3), 6),
            "bounds_mm": {
                "min": [round(value, 4) for value in (box.xmin, box.ymin, box.zmin)],
                "max": [round(value, 4) for value in (box.xmax, box.ymax, box.zmax)],
            },
        })
    return {"available": True, "error": None, "solids": solids,
            "roots": report.get("roots", len(parts)),
            "features": report.get("features", len(document))}


def _write_brep_features(ctx: ToolContext, features: dict, note: str,
                         message: str) -> dict:
    ctx.check()
    _check_focus(ctx, "custom.features")
    _validate_value(ctx.studio, "custom.features", features)
    before = ctx.studio.spec.copy()
    if not ctx.studio.spec.set(
            "custom.features", features, tag="agent",
            note=note or "analytic B-rep feature document; exports as editable STEP"):
        raise ToolDenied("custom.features could not be written; it may be locked")
    ctx.studio.last_build = None
    ctx.studio.rebuild()
    changes = _change_rows(before, ctx.studio.spec)
    payload = _summary_payload(ctx.studio)
    payload.update({
        "changes": changes,
        "count": len(features or {}),
        "message": message,
        "features": _feature_rows(features or {}),
        "roots": brep.feature_roots(features or {}),
        "brep_feature_count": len(features or {}),
    })
    return payload


def list_brep_features(ctx: ToolContext, include_report: bool = False, **_) -> dict:
    ctx.check()
    document = ctx.studio.spec.get("custom.features") or {}
    issues = [row for row in brep.validate_feature_document(document)
              if row.get("level") == "error"]
    payload = {
        "features": _feature_rows(document),
        "roots": brep.feature_roots(document),
        "count": len(document),
        "issues": issues,
        "kinds": list(brep.FEATURE_KINDS),
        "message": f"{len(document)} B-rep feature(s)",
    }
    if include_report and document:
        payload["report"] = _feature_root_report(document)
    return payload


def add_brep_feature(ctx: ToolContext, feature: dict, note: str = "", **_) -> dict:
    ctx.check()
    if not isinstance(feature, dict):
        raise ToolError("feature must be an object")
    try:
        record = brep.normalise_feature_record(feature)
    except brep.BRepDocumentError as exc:
        raise ToolError(str(exc)) from exc
    document = deepcopy(ctx.studio.spec.get("custom.features") or {})
    if record["id"] in document:
        raise ToolError(
            f"B-rep feature {record['id']!r} already exists; update it instead")
    _check_brep_locks(ctx, [record["id"]])
    document[record["id"]] = record
    return _write_brep_features(
        ctx, document, note,
        f"added B-rep feature {record['id']} ({record['kind']})")


def update_brep_feature(ctx: ToolContext, id: str, changes: dict,
                        note: str = "", **_) -> dict:
    ctx.check()
    feature_id = str(id or "").strip().lower()
    if not feature_id:
        raise ToolError("id is required")
    if not isinstance(changes, dict) or not changes:
        raise ToolError("changes must be a non-empty object")
    document = deepcopy(ctx.studio.spec.get("custom.features") or {})
    if feature_id not in document:
        raise ToolError(f"unknown B-rep feature {feature_id!r}")
    if "id" in changes and str(changes["id"]).strip().lower() != feature_id:
        raise ToolError("a feature's id cannot be changed; add a new feature instead")
    _check_brep_locks(ctx, [feature_id])
    try:
        merged = brep.normalise_feature_record(
            _deep_merge(document[feature_id], changes), index=feature_id)
    except brep.BRepDocumentError as exc:
        raise ToolError(str(exc)) from exc
    document[feature_id] = merged
    return _write_brep_features(
        ctx, document, note, f"updated B-rep feature {feature_id}")


def _feature_dependents(document: dict, feature_id: str) -> set[str]:
    """The removed feature plus every feature that transitively consumes it."""
    doomed = {feature_id}
    changed = True
    while changed:
        changed = False
        for fid, raw in document.items():
            if fid in doomed:
                continue
            inputs = raw.get("inputs") or [] if isinstance(raw, dict) else []
            if any(str(parent) in doomed for parent in inputs):
                doomed.add(fid)
                changed = True
    return doomed


def remove_brep_feature(ctx: ToolContext, id: str, note: str = "", **_) -> dict:
    ctx.check()
    feature_id = str(id or "").strip().lower()
    document = deepcopy(ctx.studio.spec.get("custom.features") or {})
    if feature_id not in document:
        raise ToolError(f"unknown B-rep feature {feature_id!r}")
    doomed = _feature_dependents(document, feature_id)
    _check_brep_locks(ctx, doomed)
    for doomed_id in sorted(doomed):
        document.pop(doomed_id, None)
    removed = sorted(doomed)
    message = f"removed B-rep feature {feature_id}"
    if len(removed) > 1:
        message += " and its dependent feature(s): " + ", ".join(
            fid for fid in removed if fid != feature_id)
    return _write_brep_features(ctx, document, note, message)


def inspect_brep_features(ctx: ToolContext, **_) -> dict:
    ctx.check()
    document = ctx.studio.spec.get("custom.features") or {}
    report = _feature_root_report(document)
    return {
        "features": _feature_rows(document),
        "roots": brep.feature_roots(document),
        "count": len(document),
        "report": report,
        "message": ("no B-rep features authored" if not document else
                    f"built {len(report.get('solids', []))} root solid(s)"),
    }


# ---------------------------------------------------------------------------
# Action tools
# ---------------------------------------------------------------------------

def update_spec(ctx: ToolContext, path: str, value, note: str = "", **_) -> dict:
    ctx.check()
    path = str(path or "")
    if not path:
        raise ToolError("path is required")
    _check_lock(ctx.studio, path)
    _check_focus(ctx, path)
    _validate_value(ctx.studio, path, value)
    before = ctx.studio.spec.copy()
    if not ctx.studio.set(path, value, force=False):
        raise ToolDenied(f"{path} could not be written; it may be locked")
    changes = _change_rows(before, ctx.studio.spec)
    if not changes:
        return {"path": path, "value": value, "changes": [],
                "message": f"{path} already had that value", **_summary_payload(ctx.studio)}
    return {"path": path, "value": value, "changes": changes,
            "message": f"set {path}", **_summary_payload(ctx.studio)}


def apply_patch(ctx: ToolContext, ops: list[dict], note: str = "", **_) -> dict:
    ctx.check()
    if not isinstance(ops, list) or not ops:
        raise ToolError("ops must be a non-empty list")
    if len(ops) > 40:
        raise ToolError("a single patch may contain at most 40 operations")
    # Validate the whole batch before writing anything.
    cleaned: dict[str, dict] = {}
    lock_ops: list[dict] = []
    skipped: list[str] = []
    for op in ops:
        if not isinstance(op, dict):
            raise ToolError("every operation must be an object")
        kind = str(op.get("op", "replace"))
        path = str(op.get("path", ""))
        if not path:
            raise ToolError("every operation needs a path")
        _check_focus(ctx, path)
        if kind in ("lock", "unlock"):
            lock_ops.append({"op": kind, "path": path})
            continue
        if kind in ("add", "replace"):
            if path in ctx.studio.spec.locks:
                skipped.append(path)
                continue
            _validate_value(ctx.studio, path, op.get("value"))
            cleaned[path] = {"op": "replace", "path": path,
                             "value": op.get("value"),
                             "note": str(op.get("note") or note or "agent patch")}
        elif kind == "remove":
            if path in ctx.studio.spec.locks:
                skipped.append(path)
                continue
            cleaned[path] = {"op": "remove", "path": path,
                             "note": str(op.get("note") or note or "agent patch")}
        else:
            raise ToolError(f"unsupported patch op '{kind}'")
    patch_ops = list(cleaned.values()) + lock_ops
    if not patch_ops:
        return {"changes": [], "skipped_locked": sorted(set(skipped)),
                "message": "nothing to apply", **_summary_payload(ctx.studio)}
    before = ctx.studio.spec.copy()
    candidate = before.copy()
    for op in patch_ops:
        if op["op"] == "replace":
            candidate.set(op["path"], op.get("value"), tag="agent",
                          note=op.get("note", ""))
        elif op["op"] == "remove":
            parent, leaf = candidate._parent(op["path"])
            parent.pop(leaf, None)
            candidate.provenance.pop(op["path"], None)
        elif op["op"] == "lock":
            candidate.lock(op["path"], True)
        elif op["op"] == "unlock":
            candidate.lock(op["path"], False)
    ctx.studio.spec = candidate
    ctx.studio.last_build = None
    ctx.studio.rebuild()
    changes = _change_rows(before, ctx.studio.spec)
    return {"changes": changes, "ops": patch_ops,
            "skipped_locked": sorted(set(skipped)),
            "message": f"applied {len(changes)} change(s)",
            **_summary_payload(ctx.studio)}


def run_solver(ctx: ToolContext, **_) -> dict:
    ctx.check()
    ctx.studio.last_build = None
    ctx.studio.rebuild()
    train = ctx.studio.solved.get("derived.train") or {}
    stack = ctx.studio.solved.get("derived.stack") or {}
    return {
        "message": "solver completed",
        "checksum": ctx.studio.solved.get("derived.checksum"),
        "report": ctx.studio.report,
        "train": _compact_train(train),
        "stack": stack,
        "summary": dict(ctx.studio.summary or {}),
        "geometry": {"parts": len(ctx.studio.scene.get("parts", [])),
                     "triangles": ctx.studio.scene.get("triangles", 0),
                     "mass_g": ctx.studio.scene.get("mass_g", 0)},
    }


def run_verification(ctx: ToolContext, **_) -> dict:
    ctx.check()
    checks = verify(ctx.studio.solved, ctx.studio.scene)
    ctx.studio.checks = checks
    ctx.studio.summary = verify_summary(checks)
    failures = [c for c in checks if c.get("passed") is False]
    return {
        "message": f"{len(failures)} failing check(s)",
        "checks": _clean_json(checks),
        "failures": _clean_json(failures),
        "summary": dict(ctx.studio.summary),
        "validation": ctx.studio.solved.validate(),
    }


def build_package(ctx: ToolContext, per_part: bool = True, force: bool = False,
                  **_) -> dict:
    ctx.check()
    spec = ctx.studio.solved
    slug = slugify(spec.get("meta.name") or "watch")
    checksum = (spec.get("derived.checksum") or "")[:8]
    root = os.path.join(ctx.build_root or os.path.join("out"), f"{slug}-{checksum}")
    result = build(spec, out_dir=root, per_part=bool(per_part), force=bool(force),
                   scene=ctx.studio.scene, checks=ctx.studio.checks)
    result.files = [f for f in result.files if os.path.isfile(f)]
    return {
        "message": f"package generated with {len(result.files)} files",
        "build": result.to_dict(),
        "root": result.root,
        "files": [os.path.relpath(f, result.root) for f in result.files],
        "reused": result.reused,
    }


def lookup_reference(ctx: ToolContext, query: str, category: str = "", **_) -> dict:
    ctx.check()
    from .knowledge import lookup

    return lookup(query, category=category or None)


def research_topic(ctx: ToolContext, query: str, category: str = "",
                   include_web: bool = True, limit: int = 5, **_) -> dict:
    ctx.check()
    from .research import research

    return research(query, category=category or None,
                    include_web=bool(include_web), limit=int(limit or 5))


def fetch_source(ctx: ToolContext, url: str, **_) -> dict:
    ctx.check()
    from .research import fetch_source as retrieve

    return retrieve(url)


def resolve_watch_model(ctx: ToolContext, query: str, images=None, **_) -> dict:
    ctx.check()
    from ..watch_research import resolve_model

    candidates = resolve_model(query, images=images or ())
    return _clean_json({
        "query": str(query or ""),
        "candidates": candidates,
        "identity_status": "resolved" if len(candidates) == 1 else
                           "ambiguous" if candidates else "unknown",
        "note": "A candidate is not a confirmed identification; unresolved "
                "variants require more documentary or measured evidence.",
    })


def research_watch(ctx: ToolContext, query: str, include_web: bool = False,
                   **_) -> dict:
    ctx.check()
    from ..watch_research import ResearchError, research

    try:
        report = research(query, include_web=bool(include_web))
    except ResearchError as exc:
        raise ToolError(str(exc)) from exc
    report.setdefault("checksum", ctx.studio.solved.get("derived.checksum") or "")
    return _clean_json(report)


def analyse_watch_media(ctx: ToolContext, task: str, adapter: str = "",
                        features=None, reference_ids=None, payload=None, **_) -> dict:
    ctx.check()
    from .. import ml

    data = dict(payload or {})
    if features is not None:
        data["features"] = features
    if reference_ids is not None:
        data["reference_ids"] = reference_ids
    try:
        chosen = ml.get_adapter(task, adapter or None)
        raw = chosen.run(data)
        result = ml.normalise_result(
            task, raw, adapter=chosen.name,
            evidence=data.get("evidence") or data.get("reference_ids"))
    except ml.IntelligenceError as exc:
        raise ToolError(str(exc)) from exc
    return _clean_json(result)


def synthesise_mechanism(ctx: ToolContext, query: str = "",
                         observations=None, **_) -> dict:
    ctx.check()
    from .. import assembly, watch_research

    research = None
    if query:
        try:
            research = watch_research.research(query, include_web=False)
        except watch_research.ResearchError:
            research = None
    try:
        report = assembly.build_report(
            ctx.studio.solved, research=research,
            observations=observations or (),
            verification=ctx.studio.checks or [])
    except (assembly.AssemblyError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    return _clean_json(report)


def _history_move(ctx: ToolContext, action: str) -> dict:
    ctx.check()
    session = ctx.session
    if session is None:
        raise ToolError("design history needs a session")
    target = session.undo() if action == "undo" else session.redo()
    if target is None:
        raise ToolError(f"there is no version to {action}")
    return {
        "message": f"restored '{target.label}'",
        "version": target.to_dict(),
        "spec": _clean_json(ctx.studio.solved.to_dict().get("data", {})),
        "checksum": ctx.studio.solved.get("derived.checksum"),
        "summary": dict(ctx.studio.summary or {}),
        "can_undo": session.can_undo(),
        "can_redo": session.can_redo(),
    }


def undo_design(ctx: ToolContext, **_) -> dict:
    return _history_move(ctx, "undo")


def redo_design(ctx: ToolContext, **_) -> dict:
    return _history_move(ctx, "redo")


HANDLERS: dict[str, Callable[..., dict]] = {
    "get_current_spec": get_current_spec,
    "get_verification_report": get_verification_report,
    "inspect_component": inspect_component,
    "get_component_context": get_component_context,
    "critique_design": critique_design,
    "get_field_dependencies": get_field_dependencies,
    "compare_specs": compare_specs,
    "get_design_history": get_design_history,
    "inspect_geometry": inspect_geometry,
    "list_custom_parts": list_custom_parts,
    "add_custom_part": add_custom_part,
    "update_custom_part": update_custom_part,
    "remove_custom_part": remove_custom_part,
    "pattern_custom_part": pattern_custom_part,
    "list_brep_features": list_brep_features,
    "add_brep_feature": add_brep_feature,
    "update_brep_feature": update_brep_feature,
    "remove_brep_feature": remove_brep_feature,
    "inspect_brep_features": inspect_brep_features,
    "update_spec": update_spec,
    "apply_patch": apply_patch,
    "run_solver": run_solver,
    "run_verification": run_verification,
    "build_package": build_package,
    "lookup_reference": lookup_reference,
    "research_topic": research_topic,
    "fetch_source": fetch_source,
    "resolve_watch_model": resolve_watch_model,
    "research_watch": research_watch,
    "analyse_watch_media": analyse_watch_media,
    "synthesise_mechanism": synthesise_mechanism,
    "undo_design": undo_design,
    "redo_design": redo_design,
}
