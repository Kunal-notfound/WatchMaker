"""Intent detection and the deterministic local planner.

When no model is configured (and whenever the model fails) this module produces
a complete, bounded run: it reads the relevant state, derives validated patches
from the deterministic prompt parser, then solves and verifies.  The same intent
detection is used to label runs made by the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import copy
import re
from typing import Any

from .. import custom_geometry
from ..nlp import parse
from ..components import (
    allows_path, component_for_path, resolve_component, UnknownComponent,
)
from ..schema import FIELDS, Spec
from ..solver import solve
from ..verify import summary as verify_summary
from ..verify import verify
from .models import PlanStep


@dataclass
class Intent:
    name: str = "modify"
    objective: str = ""
    confidence: float = 0.7
    notes: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"name": self.name, "objective": self.objective,
                "confidence": self.confidence, "notes": self.notes,
                "params": self.params}


@dataclass
class LocalPlan:
    intent: Intent
    steps: list[PlanStep] = field(default_factory=list)
    patches: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    engine: str = "rules"


_REPAIR = re.compile(r"\b(fix|repair|resolve|correct|failing|failures?|"
                     r"issues?|errors?|problems?|fails?)\b", re.I)
_CRITIC = re.compile(r"\b(critique|critic|review|assess|weakness|weaknesses|"
                     r"what.s wrong|risks?|trade-?offs?)\b", re.I)
_EXPLAIN = re.compile(r"\b(explain|why|how does|how do|what does|what is|"
                      r"tell me about|walk me through|reason)\b", re.I)
_VARIATIONS = re.compile(r"\b(variations?|alternatives?|options?|versions?|"
                         r"different directions?|explore|what if)\b", re.I)
_BUILD = re.compile(r"\b(build|package|export|manufacture|production files?|"
                    r"download)\b", re.I)
_VERIFY = re.compile(r"\b(verify|verification|validate|check it|checks?|"
                     r"inspect the report)\b", re.I)
_INSPECT = re.compile(r"\b(inspect|show me|list|what components?|geometry|"
                      r"part count|mass|weight)\b", re.I)
_REFERENCE = re.compile(r"\b(reference|like a|similar to|homage|inspired by|"
                        r"based on)\b", re.I)
_UNDO = re.compile(r"\b(undo|revert|roll back|go back|previous version)\b", re.I)
_REDO = re.compile(r"\b(redo|restore|forward)\b", re.I)
_MODIFY = re.compile(r"\b(make|change|set|use|add|remove|swap|switch|"
                     r"should be|want|give it|design|build me)\b", re.I)
_CUSTOM_TARGET = re.compile(
    r"\b(custom|authored|orb|sphere|ball|planet|globe|torus|donut|annulus|"
    r"arc|sector|knurled|perforated|disc|disk|rounded slab|ribbon|bar|"
    r"bridge|bracket|gear|pinion|collar|hoop)\b", re.I)
_CUSTOM_ADD = re.compile(r"\b(add|create|insert|place|model)\b", re.I)
_CUSTOM_REMOVE = re.compile(r"\b(remove|delete|drop)\b", re.I)
_CUSTOM_PATTERN = re.compile(r"\b(pattern|repeat|array|duplicate|copy)\b", re.I)
_CUSTOM_UPDATE = re.compile(r"\b(make|change|set|turn|move|rotate|scale|colour|color)\b", re.I)
_BREP_TARGET = re.compile(
    r"\b(b-?rep|boolean|cad|solid|feature|features|fillet|chamfer|shell|"
    r"hollow|hole|cavity|extrude|extrusion|revolve|revolved|spring|coil|"
    r"flange|profile)\b", re.I)
_BREP_ACTION = re.compile(
    r"\b(add|create|insert|place|model|cut|cavity|hole|fillet|round|chamfer|"
    r"shell|hollow|extrude|revolve|author|update|remove|delete|change|resize)\b",
    re.I)


def _looks_like_brep_feature(request: str) -> bool:
    text = str(request or "")
    return bool(_BREP_TARGET.search(text) and _BREP_ACTION.search(text))


def _looks_like_custom_geometry(request: str) -> bool:
    text = str(request or "")
    if not _CUSTOM_TARGET.search(text):
        return False
    return bool(_CUSTOM_ADD.search(text) or _CUSTOM_REMOVE.search(text)
                or _CUSTOM_PATTERN.search(text) or _CUSTOM_UPDATE.search(text))


def detect_intent(request: str) -> Intent:
    text = (request or "").strip()
    low = " " + re.sub(r"\s+", " ", text.lower()) + " "
    objective = text[:240]

    if _UNDO.search(low):
        return Intent("undo", objective, 0.95)
    if _REDO.search(low):
        return Intent("redo", objective, 0.9)
    if _looks_like_brep_feature(text):
        return Intent("brep_features", objective, 0.88)
    if _looks_like_custom_geometry(text):
        return Intent("custom_geometry", objective, 0.86)
    if _VARIATIONS.search(low):
        return Intent("variations", objective, 0.9)
    if _CRITIC.search(low):
        return Intent("critic", objective, 0.9)
    if _REPAIR.search(low):
        return Intent("repair", objective, 0.85)
    if _VERIFY.search(low) and not _MODIFY.search(low):
        return Intent("verify", objective, 0.8)
    if _INSPECT.search(low) and not _MODIFY.search(low):
        return Intent("inspect", objective, 0.75)
    if _EXPLAIN.search(low):
        return Intent("explain", objective, 0.85)
    if _BUILD.search(low) and not _MODIFY.search(low):
        return Intent("build", objective, 0.85)
    if _REFERENCE.search(low):
        return Intent("reference", objective, 0.75)
    return Intent("modify", objective, 0.6)


# ---------------------------------------------------------------------------
# Patch derivation
# ---------------------------------------------------------------------------

def patches_from_request(request: str, studio, *, use_llm: bool = False,
                         name: str | None = None, focus=None) -> dict:
    """Run the deterministic parser (or its optional LLM assist) on a spec.

    When ``focus`` names a component, only patches owned by that component
    survive.  Out-of-scope patches are reported, never silently applied.
    """
    result = parse(request, base=studio.spec, use_llm=use_llm, name=name)
    component = resolve_component(focus) if focus else None
    ops = []
    notes = list(result.notes)
    questions = list(result.questions)
    skipped = list(result.skipped)
    scope_skipped: list[dict] = []
    locks = set(studio.spec.locks)
    for patch in result.patches:
        path = patch.get("path")
        if not path or path in locks:
            continue
        if path.startswith("derived."):
            continue
        if component is not None and not allows_path(component, path):
            owner = component_for_path(path)
            scope_skipped.append({
                "path": path,
                "component": owner.id if owner else None,
                "label": owner.label if owner else "another component",
            })
            continue
        ops.append({"op": "replace", "path": path, "value": patch.get("value"),
                    "note": patch.get("note", "request interpretation")})
    if scope_skipped:
        paths = ", ".join(sorted({row["path"] for row in scope_skipped}))
        labels = ", ".join(sorted({row["label"] for row in scope_skipped}))
        notes.append(
            f"focus is {component.label}; refused out-of-scope field(s) {paths} "
            f"owned by {labels}")
        questions.append(
            f"The request also changes {paths}, which belong to {labels}. Clear "
            f"the component selection or select that component to make those edits.")
    return {"ops": ops, "patches": result.patches, "questions": questions,
            "notes": notes, "engine": result.engine, "skipped": skipped,
            "scope_skipped": scope_skipped}


def _step(title: str, tool: str = "", arguments: dict | None = None,
          reason: str = "", iteration: int = 0) -> PlanStep:
    return PlanStep(title=title, tool=tool, arguments=arguments or {},
                    reason=reason, iteration=iteration)


def _find_custom_part(request: str, parts: dict) -> str | None:
    lowered = str(request or "").lower()
    best: tuple[int, str] | None = None
    for key, raw in (parts or {}).items():
        label = str(raw.get("label", key)).lower()
        for name in (str(key).lower(), label):
            if not name or len(name) < 3:
                continue
            if name in lowered and (best is None or len(name) > best[0]):
                best = (len(name), str(key))
    return best[1] if best else None


def _find_feature(request: str, document: dict) -> str | None:
    lowered = str(request or "").lower()
    best: tuple[int, str] | None = None
    for key in (document or {}):
        name = str(key).lower()
        if name and name in lowered and (best is None or len(name) > best[0]):
            best = (len(name), str(key))
    return best[1] if best else None


def _number_after(text: str, *words: str, default: float) -> float:
    joined = "|".join(re.escape(word) for word in words)
    match = re.search(
        rf"(?:{joined})\s*(?:of|is|=|:|at)?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:mm)?",
        text, re.I)
    return float(match.group(1)) if match else default


def _unique_feature_id(document: dict, base: str) -> str:
    candidate = re.sub(r"[^a-z0-9_-]+", "_", base.lower()).strip("_") or "feature"
    candidate = candidate[:52]
    if candidate not in document:
        return candidate
    index = 2
    while f"{candidate}_{index}" in document:
        index += 1
    return f"{candidate}_{index}"


def _feature_from_request(request: str, document: dict) -> dict | None:
    """Translate a bounded local request into one feature record."""
    text = str(request or "").lower()
    if "spring" in text or "coil" in text:
        base = "spring"
        kind = "spring"
        params = {
            "radius_mm": _number_after(text, "coil radius", "spring radius",
                                       "radius", default=1.4),
            "wire_radius_mm": _number_after(text, "wire radius", "wire",
                                            default=0.16),
            "height_mm": _number_after(text, "height", default=6.0),
            "turns": _number_after(text, "turns", default=5.0),
        }
    elif "tube" in text or "ring" in text:
        base = "tube"
        kind = "tube"
        outer = _number_after(text, "outer radius", "outer", "radius",
                              default=3.0)
        inner = _number_after(text, "inner radius", "inner",
                              default=max(0.05, outer * 0.6))
        params = {"outer_radius_mm": outer, "inner_radius_mm": inner,
                  "height_mm": _number_after(text, "height", default=1.0)}
    elif "disc" in text or "disk" in text or "cylinder" in text:
        base = "disc"
        kind = "disc"
        params = {
            "radius_mm": _number_after(text, "radius", default=5.0),
            "height_mm": _number_after(text, "height", default=1.0),
        }
    elif "box" in text or "slab" in text or "block" in text:
        base = "box"
        kind = "box"
        match = re.search(
            r"([0-9]+(?:\.[0-9]+)?)\s*(?:x|by)\s*([0-9]+(?:\.[0-9]+)?)"
            r"\s*(?:x|by)\s*([0-9]+(?:\.[0-9]+)?)", text)
        size = ([float(match.group(1)), float(match.group(2)),
                 float(match.group(3))] if match else [12.0, 8.0, 2.0])
        params = {"size_mm": size}
    else:
        return None
    return {
        "id": _unique_feature_id(document, base),
        "kind": kind,
        "parameters": params,
        "inputs": [],
        "role": "custom",
        "material": "steel",
        "color": "#b9c2cc",
        "note": "agent-authored analytic B-rep feature; inferred presentation CAD",
        "transform": {"position_mm": [0.0, 0.0, 0.0]},
    }


def _plan_brep_features(request: str, studio, plan: LocalPlan) -> LocalPlan:
    document = studio.spec.get("custom.features") or {}
    plan.notes.append(
        "B-rep features are analytic solids shared by the viewer and editable STEP")
    plan.steps.append(_step(
        "Read the current B-rep feature graph", "list_brep_features",
        {"include_report": False}, "edits are relative to the current CAD document"))
    text = str(request or "").lower()
    target = _find_feature(request, document)
    if _CUSTOM_REMOVE.search(request):
        if target is None:
            plan.questions.append("Which B-rep feature id should be removed?")
            plan.notes.append("remove request did not name a known B-rep feature")
            return plan
        plan.steps.append(_step(
            f"Remove B-rep feature {target}", "remove_brep_feature", {"id": target},
            "dependent features are rebuilt from the remaining graph"))
    elif re.search(r"\b(fillet|chamfer|shell|hollow)\b", text):
        if target is None:
            plan.questions.append(
                "Which B-rep feature should receive the fillet, chamfer or shell?")
            plan.notes.append("the modifier request did not name a known feature")
            return plan
        if re.search(r"\bfillet\b", text):
            kind, key = "fillet", "radius_mm"
        elif re.search(r"\bchamfer\b", text):
            kind, key = "chamfer", "length_mm"
        else:
            kind, key = "shell", "thickness_mm"
        feature_id = _unique_feature_id(document, f"{target}_{kind}")
        plan.steps.append(_step(
            f"{kind.capitalize()} B-rep feature {target}", "add_brep_feature",
            {"feature": {"id": feature_id, "kind": kind,
                         "parameters": {key: _number_after(text, "radius",
                                                          "distance", "thickness",
                                                          default=0.4)},
                         "inputs": [target]}},
            "add one explicit CAD modifier on the named input"))
    elif re.search(r"\b(hole|cavity|cut|pocket)\b", text):
        if target is None:
            plan.questions.append("Which B-rep feature should be cut or drilled?")
            plan.notes.append("the cut request did not name a known feature")
            return plan
        cutter_id = _unique_feature_id(document, f"{target}_cutter")
        cut_id = _unique_feature_id(document, f"{target}_cut")
        transform = (document.get(target) or {}).get("transform") or {}
        position = list(transform.get("position_mm") or [0.0, 0.0, 0.0])
        radius = _number_after(text, "radius", "hole", default=1.5)
        plan.steps.append(_step(
            f"Create a cutter for {target}", "add_brep_feature",
            {"feature": {"id": cutter_id, "kind": "disc",
                         "parameters": {"radius_mm": radius, "height_mm": 80.0},
                         "transform": {"position_mm": [position[0], position[1],
                                                       position[2] - 1.0]}}},
            "the cutter is a separate, editable analytic solid"))
        plan.steps.append(_step(
            f"Subtract the cutter from {target}", "add_brep_feature",
            {"feature": {"id": cut_id, "kind": "difference",
                         "inputs": [target, cutter_id]}},
            "the boolean is a real B-rep feature with explicit inputs"))
    elif _CUSTOM_ADD.search(request):
        feature = _feature_from_request(request, document)
        if feature is None:
            plan.questions.append(
                "Which B-rep primitive (box, disc, tube or spring) and dimensions?")
            plan.notes.append(
                "the add request did not map to a bounded analytic primitive")
            return plan
        plan.steps.append(_step(
            f"Add analytic B-rep feature {feature['id']}", "add_brep_feature",
            {"feature": feature}, "write a typed feature record, not a mesh"))
    elif target is not None:
        plan.steps.append(_step(
            f"Inspect B-rep feature {target}", "inspect_brep_features", {},
            "report the measured solid without changing it"))
        plan.notes.append("no bounded update was inferred; the target is unchanged")
        return plan
    else:
        plan.questions.append(
            "Which B-rep feature should change, and what parameter or boolean?")
        plan.notes.append("the request did not map to a bounded CAD edit")
        return plan
    plan.steps.append(_step("Recompute derived dimensions", "run_solver", {},
                            "geometry is a pure function of the spec"))
    plan.steps.append(_step("Verify the changed design", "run_verification", {},
                            "no success is claimed before verification"))
    return plan


def _plan_custom_geometry(request: str, studio, plan: LocalPlan) -> LocalPlan:
    parts = studio.spec.get("custom.parts") or {}
    plan.notes.append(
        "authored geometry is editable presentation geometry, not manufacturing CAD")
    plan.steps.append(_step(
        "Read the current authored parts", "get_current_spec", {"full": False},
        "changes are relative to the current design"))
    if _CUSTOM_PATTERN.search(request):
        args = custom_geometry.parse_pattern_request(request, parts)
        if args is None:
            plan.questions.append(
                "Which authored part should be patterned, and how many copies?")
            plan.notes.append("the pattern request did not name a known authored part")
            return plan
        plan.steps.append(_step(
            f"Pattern {args['source']} into {args['copies']} copy/copies",
            "pattern_custom_part", args,
            "each copy is an independently editable part record"))
    elif _CUSTOM_REMOVE.search(request):
        part_id = _find_custom_part(request, parts)
        if part_id is None:
            plan.questions.append("Which authored part id should be removed?")
            plan.notes.append("remove request did not name a known authored part")
            return plan
        plan.steps.append(_step(
            f"Remove authored part {part_id}", "remove_custom_part",
            {"id": part_id}, "remove only the named part"))
    elif _CUSTOM_ADD.search(request):
        part = custom_geometry.parse_custom_part_request(request)
        if part is None:
            plan.questions.append(
                "Which primitive, size and placement should the authored part have?")
            plan.notes.append(
                "the add request did not map to a bounded primitive and size")
            return plan
        plan.steps.append(_step(
            f"Add authored {part['primitive']} part {part['id']}",
            "add_custom_part", {"part": part},
            "write a validated part record, not raw mesh data"))
    else:
        parsed = custom_geometry.parse_custom_update_request(request, parts)
        if parsed is None or not parsed.get("changes"):
            plan.questions.append(
                "Which authored part and which presentation property should change?")
            plan.notes.append("the edit did not map to a validated authored field")
            return plan
        plan.steps.append(_step(
            f"Update authored part {parsed['id']}", "update_custom_part", parsed,
            "merge only the requested fields into that part"))
    plan.steps.append(_step("Recompute derived dimensions", "run_solver", {},
                            "geometry is a pure function of the spec"))
    plan.steps.append(_step("Verify the changed design", "run_verification", {},
                            "no success is claimed before verification"))
    return plan


def plan_local(request: str, studio, session=None, *, mode: str = "autonomous",
               use_llm: bool = False, focus=None) -> LocalPlan:
    """A complete local plan for the current request."""
    intent = detect_intent(request)
    plan = LocalPlan(intent=intent, notes=list(intent.notes))
    locks = sorted(studio.spec.locks)
    component = resolve_component(focus) if focus else None

    if intent.name == "undo":
        plan.steps.append(_step("Restore the previous design version", "undo",
                                reason="the user asked to revert"))
        return plan
    if intent.name == "redo":
        plan.steps.append(_step("Restore the next design version", "redo",
                                reason="the user asked to go forward"))
        return plan

    if intent.name == "custom_geometry":
        return _plan_custom_geometry(request, studio, plan)

    if intent.name == "brep_features":
        return _plan_brep_features(request, studio, plan)

    if intent.name == "variations":
        plan.steps.append(_step("Read the current design", "get_current_spec",
                                {"full": False}, "a base is needed for alternatives"))
        plan.notes.append("alternatives are proposals; none is applied automatically")
        return plan

    if intent.name == "verify":
        plan.steps.append(_step("Read the current verification report",
                                "get_verification_report", {},
                                "the user asked for the checks"))
        plan.steps.append(_step("Re-run the deterministic verification suite",
                                "run_verification", {},
                                "verification must be fresh"))
        return plan

    if intent.name == "build":
        plan.steps.append(_step("Solve the current specification", "run_solver",
                                {}, "the package must be built from a solved spec"))
        plan.steps.append(_step("Verify before packaging", "run_verification", {},
                                "never package an unverified design"))
        plan.steps.append(_step("Generate the production package", "build_package",
                                {"per_part": True}, "the user asked for the package"))
        return plan

    if intent.name in ("explain", "critic", "inspect"):
        plan.steps.append(_step("Read the current specification", "get_current_spec",
                                {"full": False}, "understand the current design"))
        if component is not None:
            plan.steps.append(_step(
                f"Read the {component.label} component context",
                "get_component_context", {"component": component.id},
                "the user focused this component in the viewer"))
        plan.steps.append(_step("Read the verification report",
                                "get_verification_report", {},
                                "separate calculated results from estimates and tests"))
        if intent.name in ("critic", "inspect"):
            plan.steps.append(_step(
                "Run the deterministic five-axis critic", "critique_design",
                {"component": component.id} if component else {},
                "scores and fixes must come from the rubric, not the model"))
            plan.steps.append(_step("Inspect the generated geometry",
                                    "inspect_geometry", {"include_bounds": False},
                                    "judge proportions, mass and train layout"))
        if intent.name == "inspect":
            plan.steps.append(_step("Read design history and memory",
                                    "get_design_history", {"limit": 10},
                                    "show what changed recently"))
        return plan

    if intent.name == "repair":
        plan.steps.append(_step("Read the failing checks", "get_verification_report",
                                {"failures_only": True},
                                "repair must start from the actual failure"))
        plan.notes.append("repair is bounded and will not touch locked fields")
        return plan

    # modify or reference
    parsed = patches_from_request(request, studio, use_llm=use_llm, focus=focus)
    plan.engine = parsed["engine"]
    plan.notes.extend(parsed["notes"])
    plan.patches = parsed["patches"]
    # Questions are useful when the request produced no change.  In an existing
    # session the essentials are already answered, so do not re-ask them after
    # every successful edit.
    if not parsed["ops"]:
        plan.questions.extend(parsed["questions"])
    plan.steps.append(_step("Read the current specification", "get_current_spec",
                            {"full": False}, "changes are relative to the current design"))
    if intent.name == "reference":
        plan.steps.append(_step("Look up reference material", "lookup_reference",
                                {"query": request[:160]},
                                "cite reference data instead of inventing numbers"))
    if parsed["ops"]:
        plan.steps.append(_step(
            f"Apply {len(parsed['ops'])} validated change(s)", "apply_patch",
            {"ops": parsed["ops"], "note": "agent interpretation of the request"},
            "only explicit, writable fields are changed"))
        plan.steps.append(_step("Recompute derived dimensions", "run_solver", {},
                                "geometry is a pure function of the spec"))
        plan.steps.append(_step("Verify the changed design", "run_verification", {},
                                "no success is claimed before verification"))
    else:
        plan.questions.append("Which specification field should change, and to what value?")
        plan.notes.append("the request did not map to a writable specification field")
    return plan


# ---------------------------------------------------------------------------
# Alternatives
# ---------------------------------------------------------------------------

_DIAL_COLORS = ["black", "blue", "silver", "white", "green", "burgundy", "salmon"]
_FINISHES = ["brushed", "polished", "bead-blasted", "two-tone"]
_BEZELS = ["plain", "dive", "fluted", "coin-edge"]


def _variant(base: Spec, label: str, rationale: str, changes: list[dict],
             visual: dict | None = None) -> dict:
    spec = base.copy()
    applied = []
    for change in changes:
        path = change.get("path")
        if not path or path in spec.locks or path not in FIELDS:
            continue
        before = spec.get(path)
        if before == change.get("value"):
            continue
        try:
            spec.set(path, change.get("value"), tag="agent", note="variant proposal")
            applied.append({"path": path, "from": before, "to": change.get("value")})
        except Exception:  # noqa: BLE001 - a bad alternative is simply skipped
            continue
    if not applied:
        return {}
    try:
        solved, _ = solve(spec)
        checks = verify(solved)
    except Exception:  # noqa: BLE001
        return {}
    return {
        "label": label,
        "rationale": rationale,
        "changes": applied,
        "checksum": solved.get("derived.checksum"),
        "summary": solved.summary(),
        "verification": verify_summary(checks),
        "failures": [c["id"] for c in checks if c.get("passed") is False],
        "spec": solved.to_dict(),
        "visual": visual or {},
    }


def build_variants(studio, limit: int = 3) -> list[dict]:
    """Three coherent, deterministic alternatives from the current design."""
    base = studio.solved
    diameter = float(base.get("case.diameter_mm") or 40)
    thickness = float(base.get("case.thickness_mm") or 12)
    color = base.get("dial.color") or "black"
    finish = base.get("case.finish") or "brushed"
    variants: list[dict] = []

    # 1. proportion study: slightly smaller/larger case with a corrected stack
    delta = -1.0 if diameter > 40 else 1.0
    variants.append(_variant(
        base, "Proportion study",
        f"Move the case {delta:+.0f} mm while keeping the movement and dial readable.",
        [{"path": "case.diameter_mm", "value": round(diameter + delta, 1)},
         {"path": "case.thickness_mm", "value": round(max(7.5, thickness - 0.4), 1)}],
        {"kind": "case-proportion", "emphasis": "silhouette"}))

    # 2. dial direction: a contrast colour that is not the current one
    alt_color = next((c for c in _DIAL_COLORS if c != color), "blue")
    variants.append(_variant(
        base, "Dial contrast",
        f"Keep the case but move the dial to {alt_color} for a different character.",
        [{"path": "dial.color", "value": alt_color}],
        {"kind": "dial-colour", "palette": [_colour_hex(alt_color),
                                            _colour_hex(base.get("case.material") or "steel")]}))

    # 3. finish and bezel direction
    alt_finish = next((f for f in _FINISHES if f != finish), "polished")
    bezel = base.get("case.bezel") or "plain"
    alt_bezel = next((b for b in _BEZELS if b != bezel), "flat")
    changes = [{"path": "case.finish", "value": alt_finish}]
    if alt_bezel in ("plain", "dive", "fluted", "coin-edge"):
        changes.append({"path": "case.bezel", "value": alt_bezel})
    variants.append(_variant(
        base, "Surface and bezel",
        f"{alt_finish.title()} case with a {alt_bezel.replace('-', ' ')} bezel.",
        changes,
        {"kind": "finish-bezel", "palette": [_colour_hex(alt_finish)]}))

    return [v for v in variants if v][:max(1, min(4, int(limit or 3)))]


def _colour_hex(value: str) -> str:
    return {
        "black": "#14171c", "blue": "#1c3f6e", "silver": "#c6c8cb",
        "white": "#e9e6dd", "green": "#204436", "burgundy": "#5a1f2a",
        "salmon": "#c98d72", "steel": "#c9ced6", "titanium": "#b4bcc2",
        "brushed": "#b9bec5", "polished": "#d7dbe0", "bead-blasted": "#9aa1a8",
        "two-tone": "#c8a24a", "dive": "#1d232b", "fluted": "#c9ced6",
        "coin-edge": "#b8bec6", "plain": "#c9ced6",
    }.get(str(value).lower(), "#9aa1a8")


# ---------------------------------------------------------------------------
# Deterministic prose
# ---------------------------------------------------------------------------

def _data_for(results: list, name: str) -> dict:
    for result in results:
        if getattr(result, "name", "") == name and getattr(result, "ok", False):
            return getattr(result, "data", {}) or {}
    return {}


def explain(studio, results: list, intent: Intent) -> str:
    spec = _data_for(results, "get_current_spec").get("spec", {})
    report = _data_for(results, "get_verification_report")
    summary = report.get("summary", {}) or (studio.summary or {})
    derived = spec.get("derived", {}) if isinstance(spec, dict) else {}
    train = derived.get("train", {}) if isinstance(derived, dict) else {}
    stack = derived.get("stack", {}) if isinstance(derived, dict) else {}
    torque = derived.get("torque", {}) if isinstance(derived, dict) else {}
    bits = ["Here is how the current design works, from the deterministic engine."]
    bits.append("Design: " + (spec.get("meta", {}).get("notes") or studio.solved.summary()
                              if isinstance(spec, dict) else studio.solved.summary()) + ".")
    if train:
        stages = train.get("stages") or []
        bits.append(
            "The going train has " + str(len(stages)) + " meshes with exact tooth counts; "
            "the barrel-to-centre ratio is " + str(train.get("barrel_to_centre"))
            + " and the direct centre-to-fourth ratio is "
            + str(train.get("centre_to_fourth")) + ".")
    if stack:
        bits.append("The vertical stack needs "
                    + str(stack.get("required_case_thickness_mm"))
                    + " mm inside " + str(stack.get("available_case_thickness_mm"))
                    + " mm, leaving " + str(stack.get("margin_mm")) + " mm.")
    if torque:
        bits.append("The power budget is " + str(torque.get("available_power_uw"))
                    + " uW available against " + str(torque.get("required_power_uw"))
                    + " uW required (margin " + str(torque.get("power_margin")) + "x).")
    if summary:
        bits.append("Verification: " + str(summary.get("fail", 0)) + " failing, "
                    + str(summary.get("calculated", 0)) + " calculated, "
                    + str(summary.get("estimated", 0)) + " estimated and "
                    + str(summary.get("needs_test", 0))
                    + " checks that still need a bench test.")
    bits.append("Dimensions marked derived are reproducible from the user fields; "
                "estimated values carry documented assumptions, and needs_test items "
                "are not passes.")
    return " ".join(bits)


def critique(studio, results: list, intent: Intent) -> str:
    spec = _data_for(results, "get_current_spec").get("spec", {})
    report = _data_for(results, "get_verification_report")
    geometry = _data_for(results, "inspect_geometry")
    checks = report.get("checks", [])
    failures = [c for c in checks if c.get("passed") is False]
    estimated = [c for c in checks if c.get("verdict") == "estimated"]
    needs = [c for c in checks if c.get("verdict") == "needs_test"]
    derived = spec.get("derived", {}) if isinstance(spec, dict) else {}
    stack = derived.get("stack", {}) if isinstance(derived, dict) else {}
    torque = derived.get("torque", {}) if isinstance(derived, dict) else {}

    strengths, risks = [], []
    if not failures:
        strengths.append("every deterministic check currently passes")
    if stack and isinstance(stack.get("margin_mm"), (int, float)):
        if stack["margin_mm"] >= 0.6:
            strengths.append(f"a healthy {stack['margin_mm']:.2f} mm stack margin")
        elif stack["margin_mm"] < 0.3:
            risks.append(f"the stack margin is tight at {stack['margin_mm']:.2f} mm")
    if torque and torque.get("power_margin"):
        margin = float(torque["power_margin"])
        if margin >= 1.5:
            strengths.append(f"a {margin:.2f}x power margin")
        elif margin < 1.15:
            risks.append(f"the power margin is only {margin:.2f}x")
    if geometry:
        count = geometry.get("part_count")
        mass = geometry.get("mass_g")
        if count:
            strengths.append(f"{count} modelled parts")
        if mass and mass > 90:
            risks.append(f"the estimated mass is high at {mass:.0f} g")
        stages = geometry.get("stages") or []
        if stages:
            strengths.append(f"{len(stages)} meshing stages with exact centre distances")
    for check in failures[:6]:
        risks.append(f"{check.get('id')}: {check.get('detail', '')}")
    if estimated:
        risks.append(f"{len(estimated)} checks are estimates, not measurements")
    if needs:
        risks.append(f"{len(needs)} items still need bench testing (the timegrapher, "
                     "water, shock and magnetic tests)")
    bits = ["Design critique."]
    bits.append("Strengths: " + ("; ".join(strengths) if strengths else "none established yet") + ".")
    bits.append("Risks: " + ("; ".join(risks) if risks else "no material risk found in the deterministic checks") + ".")
    bits.append("Direction: keep the brief fixed, resolve any failing check first, "
                "then adjust proportion or finish; do not trade a verified constraint "
                "for a cosmetic preference.")
    return " ".join(bits)


def inspect_summary(studio, results: list, intent: Intent) -> str:
    spec = _data_for(results, "get_current_spec").get("spec", {})
    geometry = _data_for(results, "inspect_geometry")
    history = _data_for(results, "get_design_history")
    bits = ["Current design state."]
    if isinstance(spec, dict):
        bits.append(studio.solved.summary() + ".")
    if geometry:
        bits.append(f"{geometry.get('part_count', 0)} parts, "
                    f"{geometry.get('triangles', 0)} triangles, "
                    f"{geometry.get('mass_g', 0)} g.")
        stack = geometry.get("stack") or {}
        if stack:
            bits.append(f"Stack margin {stack.get('margin_mm')} mm.")
    if history.get("history"):
        last = history["history"][-1]
        bits.append(f"{len(history['history'])} versions; newest is "
                    f"'{last.get('label')}' ({last.get('kind')}).")
    if history.get("can_undo"):
        bits.append("Undo is available.")
    return " ".join(bits)


def initial_message(intent: Intent, studio, results: list) -> str:
    if intent.name == "explain":
        return explain(studio, results, intent)
    if intent.name == "critic":
        return critique(studio, results, intent)
    if intent.name == "inspect":
        return inspect_summary(studio, results, intent)
    return ""
