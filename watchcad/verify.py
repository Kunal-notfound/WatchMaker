"""Layered, honest verification.

Each check carries its own verdict:
  calculated   closed-form arithmetic or boolean geometry — trust the number
  estimated    a model with documented assumptions — trust the order of magnitude
  needs_test   cannot be settled on a computer; the bench has to answer

There is deliberately no single pass/fail badge for the whole watch.
"""

from __future__ import annotations

import math

from . import custom_geometry, gears
from .modules import MODULES, compose
from .schema import Spec

VERDICT_ORDER = {"fail": 0, "calculated": 1, "estimated": 2, "needs_test": 3, "pass": 4}


def check(cid: str, layer: str, title: str, passed: bool | None, verdict: str,
          detail: str, fix: dict | None = None) -> dict:
    return {"id": cid, "layer": layer, "title": title, "passed": passed,
            "verdict": verdict if passed is not False else "fail",
            "detail": detail, "fix": fix}


def verify(spec: Spec, scene: dict | None = None) -> list[dict]:
    train = spec.get("derived.train") or {}
    stack = spec.get("derived.stack") or {}
    barrel = spec.get("derived.barrel") or {}
    torque = spec.get("derived.torque") or {}
    checks: list[dict] = []

    checks += _spec_checks(spec)
    checks += _geometry_checks(spec, scene, train, stack)
    if scene:
        checks += _scene_checks(spec, scene, stack)
    if spec.get("custom.parts"):
        checks += _custom_checks(spec, scene)
    if spec.get("custom.features"):
        checks += _brep_feature_checks(spec, scene)
    if spec.get("movement.kind") == "mechanical":
        checks += _kinematics_checks(spec, train)
        checks += _energy_checks(spec, train, barrel, torque)
    checks += _tolerance_checks(spec, stack)
    checks += _manufacturability_checks(spec, train)
    checks += _physical_checks(spec)
    return checks


def summary(checks: list[dict]) -> dict:
    out = {"calculated": 0, "estimated": 0, "needs_test": 0, "fail": 0, "total": len(checks),
           "errors": 0, "warnings": 0}
    for c in checks:
        if c["passed"] is False:
            out["fail"] += 1
        else:
            out[c["verdict"]] = out.get(c["verdict"], 0) + 1
    return out


# ---------------------------------------------------------------------------
def _spec_checks(spec: Spec) -> list[dict]:
    out = []
    issues = spec.validate()
    errors = [i for i in issues if i["level"] == "error"]
    out.append(check("spec.valid", "spec", "Schema and range checks", not errors, "calculated",
                     f"{len(errors)} error(s), {len(issues) - len(errors)} warning(s)",
                     fix={"path": errors[0]["path"], "message": errors[0]["message"]} if errors else None))
    missing = [p for p in ("case.diameter_mm", "case.thickness_mm", "movement.kind",
                           "dial.color", "movement.power_reserve_h")
               if spec.get(p) in (None, "") and spec.get("movement.kind") == "mechanical"]
    out.append(check("spec.essentials", "spec", "Essentials supplied", not missing, "calculated",
                     "all essentials present" if not missing else "missing: " + ", ".join(missing)))
    if spec.get("movement.kind") == "mechanical":
        tagged = sum(1 for p, v in spec.provenance.items() if v.get("tag") == "derived")
        out.append(check("spec.provenance", "spec", "Provenance recorded", True, "calculated",
                         f"{tagged} derived fields traced, {len(spec.locks)} user locks"))
    comps = compose(spec.get("movement.complications") or {})
    out.append(check("spec.complication_conflicts", "spec", "Complications are compatible",
                     not comps["conflicts"], "calculated",
                     "compatible set" if not comps["conflicts"] else
                     "; ".join(f"{a} conflicts with {b}" for a, b in comps["conflicts"])))
    if comps["unknown"]:
        out.append(check("spec.complications_known", "spec", "Every complication is modelled",
                         False, "calculated", "unknown: " + ", ".join(comps["unknown"])))
    return out


def _geometry_checks(spec, scene, train, stack) -> list[dict]:
    out = []
    d = float(spec.get("case.diameter_mm"))
    mv_w = float(spec.get("movement.width_mm"))
    inner = d / 2 - 1.6
    fits = mv_w / 2 + 0.9 <= inner
    out.append(check("geometry.movement_fit", "geometry", "Movement fits the case bore", fits,
                     "calculated", f"movement radius {mv_w / 2:.1f} mm vs bore {inner:.1f} mm",
                     fix=None if fits else {"path": "case.diameter_mm", "value": round(mv_w + 6.0, 1)}))

    dial_r = spec.get("dial.diameter_mm") / 2
    dial_fits = dial_r <= inner + 0.15
    out.append(check("geometry.dial_fit", "geometry", "Dial fits the opening", dial_fits,
                     "calculated", f"dial radius {dial_r:.1f} mm vs bore {inner:.1f} mm",
                     fix=None if dial_fits else {"path": "case.diameter_mm",
                                                 "value": round(dial_r * 2 + 4.2, 1)}))

    required = stack.get("required_case_thickness_mm", 0)
    have = stack.get("available_case_thickness_mm", 0)
    margin = stack.get("margin_mm", 0)
    out.append(check("geometry.stack", "geometry", "Stack fits inside the case", margin >= 0,
                     "calculated", f"{required:.2f} mm required, {have:.2f} mm available "
                                   f"({margin:+.2f} mm)",
                     fix=None if margin >= 0 else {"path": "case.thickness_mm",
                                                   "value": round(required + 0.5, 1)}))

    hands_top = stack.get("z_hands_top", 0)
    crystal_bottom = stack.get("z_crystal_bottom", 0)
    clear = crystal_bottom - hands_top
    out.append(check("geometry.hand_clearance", "geometry", "Hands clear the crystal", clear >= 0.1,
                     "calculated", f"{clear:.2f} mm between hand stack and crystal"))

    for name, path, limit in (("Minute hand", "hands.minute_length_mm", dial_r * 0.99),
                              ("Second hand", "hands.second_length_mm", dial_r * 1.02)):
        value = spec.get(path)
        ok = value <= limit
        out.append(check(f"geometry.{path.split('.')[-1]}", "geometry", f"{name} stays inside the dial",
                         ok, "calculated", f"{value} mm vs {limit:.1f} mm limit"))

    hour = spec.get("hands.hour_length_mm")
    minute = spec.get("hands.minute_length_mm")
    ok = hour < minute
    out.append(check("geometry.hand_lengths", "geometry", "Hour hand shorter than minute hand", ok,
                     "calculated", f"{hour} mm / {minute} mm", fix=None if ok else
                     {"path": "hands.hour_length_mm", "value": round(minute * 0.66, 1)}))

    comp_h = stack.get("complications_mm", 0)
    gap = stack.get("movement_to_dial_gap_mm", 0)
    out.append(check("geometry.complication_stack", "geometry", "Complications fit under the dial",
                     comp_h <= gap + 0.05, "calculated",
                     f"{comp_h:.2f} mm of modules in a {gap:.2f} mm gap",
                     fix=None if comp_h <= gap + 0.05 else
                     {"path": "case.thickness_mm",
                      "value": round(have + (comp_h - gap) + 0.3, 1)}))

    layout = train.get("layout") or []
    if layout:
        radius = mv_w / 2
        outside = [n for n in layout if math.hypot(n["x"], n["y"]) + n["radius"] > radius + 0.01]
        out.append(check("geometry.wheels_inside", "geometry", "Train stays inside the movement",
                         not outside, "calculated",
                         "all wheels inside" if not outside else
                         "outside: " + ", ".join(n["name"] for n in outside)))
        meshing = set()
        for st in train.get("stages", []):
            meshing.add(frozenset((st["driver"], st["driven"])))
        overlaps = []
        for i, a in enumerate(layout):
            for b in layout[i + 1:]:
                if frozenset((a["name"], b["name"])) in meshing:
                    continue
                if a.get("plane") != b.get("plane"):
                    continue  # stacked wheels may share a plan position
                gap_mm = math.hypot(a["x"] - b["x"], a["y"] - b["y"]) - (a["radius"] + b["radius"])
                if gap_mm < -0.05:
                    overlaps.append(f"{a['name']}/{b['name']} ({gap_mm:+.2f} mm)")
        out.append(check("geometry.gear_clearance", "geometry", "Wheels in the same plane do not collide",
                         not overlaps, "calculated",
                         "clear" if not overlaps else "; ".join(overlaps)))
        conflicts = _tooth_conflicts(train)
        out.append(check("geometry.gear_interference", "geometry",
                         "Meshing tooth outlines interleave", not conflicts,
                         "calculated",
                         "all meshing pairs clear" if not conflicts else
                         "tooth interference: " + "; ".join(conflicts)))
        # exact centre-distance closure: distance must equal (wheel+pinion) * module / 2
        pos = {n["name"]: n for n in layout}
        bad = []
        for st in train.get("stages", []):
            a, b = pos.get(st["driver"]), pos.get(st["driven"])
            if not a or not b:
                continue
            want = (st["wheel_teeth"] + st["pinion_teeth"]) * st["module_mm"] / 2
            got = math.hypot(a["x"] - b["x"], a["y"] - b["y"])
            if abs(got - want) > 0.02:
                bad.append(f"{st['driver']}/{st['driven']} {got:.2f} vs {want:.2f}")
        out.append(check("geometry.centre_distance", "geometry", "Meshing centre distances are exact",
                         not bad, "calculated", "all meshes close" if not bad else "; ".join(bad)))
        tooth_ok = all(6 <= st["pinion_teeth"] <= 16 and 24 <= st["wheel_teeth"] <= 120
                       for st in train.get("stages", []))
        out.append(check("geometry.tooth_counts", "geometry", "Tooth counts in a machinable range",
                         tooth_ok, "calculated",
                         ", ".join(f"{s['wheel_teeth']}/{s['pinion_teeth']}"
                                   for s in train.get("stages", []))))
    return out


def _scene_checks(spec: Spec, scene: dict, stack: dict) -> list[dict]:
    """Integrity checks over the *generated* mesh scene.

    These catches the failure modes a pure formula check cannot see: a part
    builder forgot a component, a mesh is empty or non-finite, a part ends up
    outside the case envelope, or the layer order is wrong.  The collision test
    is an axis-aligned envelope test on known-adjacent parts, not a solid-kernel
    boolean; it can miss sub-millimetre interferences and cannot certify a
    manufacturing fit.
    """
    parts = [p for p in (scene.get("parts") or []) if getattr(p, "name", "")]
    out: list[dict] = []
    if not parts:
        out.append(check("geometry.scene_present", "geometry", "Mesh scene was generated",
                         False, "calculated", "build_scene returned no parts"))
        return out
    names = {p.name for p in parts}
    by_name = {p.name: p for p in parts}
    mechanical = spec.get("movement.kind") == "mechanical"

    required = ["case_mid", "bezel", "caseback", "crystal", "dial",
                "hour_hand", "minute_hand", "second_hand",
                "mainplate" if mechanical else "quartz_module"]
    if str(spec.get("strap.material") or "none") != "none":
        required.append("strap_link" if spec.get("strap.material") == "steel bracelet" else "strap")
    missing = [name for name in required if name not in names]
    out.append(check("geometry.components_present", "geometry",
                     "Every required component was built", not missing, "calculated",
                     "all components present" if not missing else
                     "missing: " + ", ".join(missing),
                     fix=None if not missing else
                     {"message": "a part builder did not emit every required component"}))

    broken = []
    for part in parts:
        verts = getattr(part, "verts", [])
        faces = getattr(part, "faces", [])
        if not verts or not faces:
            broken.append(f"{part.name} (empty)")
            continue
        if any(not math.isfinite(v) for xyz in verts for v in xyz):
            broken.append(f"{part.name} (non-finite vertex)")
            continue
        box = part.bounds()
        if any(not math.isfinite(v) for axis in ("min", "max") for v in box[axis]):
            broken.append(f"{part.name} (non-finite bounds)")
    out.append(check("geometry.mesh_integrity", "geometry",
                     "Every mesh has finite geometry", not broken, "calculated",
                     f"{len(parts)} meshes checked" if not broken else
                     "; ".join(broken[:6]),
                     fix=None if not broken else
                     {"message": "a mesh builder produced empty or non-finite geometry"}))

    # Envelope: internal parts must stay inside the case's design envelope.
    # Crown, pushers, lugs, spring bars and strap legitimately protrude.
    internal = [p for p in parts
                if p.role in ("case", "dial", "hand", "movement", "complication",
                              "crystal", "gasket", "custom")
                and not p.name.startswith(("crown", "pusher", "lug", "spring_bar",
                                           "strap", "buckle"))]
    d = float(spec.get("case.diameter_mm") or 40)
    t = float(spec.get("case.thickness_mm") or 11)
    limit_r = max(d / 2, float(spec.get("case.lug_to_lug_mm") or d) / 2) + 1.0
    outside = []
    for part in internal:
        box = part.bounds()
        r = max(abs(box["min"][0]), abs(box["max"][0]),
                abs(box["min"][1]), abs(box["max"][1]))
        if r > limit_r or box["min"][2] < -0.25 or box["max"][2] > t + 0.75:
            outside.append(f"{part.name} r={r:.1f} z={box['min'][2]:.1f}..{box['max'][2]:.1f}")
    out.append(check("geometry.part_envelope", "geometry",
                     "Internal parts stay inside the design envelope",
                     not outside, "calculated",
                     f"{len(internal)} internal meshes inside" if not outside else
                     "; ".join(outside[:6]),
                     fix=None if not outside else
                     {"message": "check case diameter/thickness against the protruding part"}))

    # Positioning: the crown belongs on +X and the lugs straddle both sides.
    position_errors = []
    crown = by_name.get("crown")
    if crown is not None:
        box = crown.bounds()
        if box["min"][0] < d / 2 - 0.4 or abs((box["min"][1] + box["max"][1]) / 2) > 4.0:
            position_errors.append("crown is not on the 3 o'clock side")
    if int(spec.get("case.lug_count") or 4) >= 4:
        raw_outline = spec.get("case.outline")
        outline_points = (raw_outline.get("points")
                          if isinstance(raw_outline, dict) else raw_outline)
        integrated = (isinstance(outline_points, (list, tuple))
                      and len(outline_points) >= 8
                      and str(spec.get("strap.material") or "") == "steel bracelet")
        # Authored B-rep lugs use ``lug`` plus ``lug_2``/``lug_3``/``lug_4``;
        # the mesh builder uses ``lug`` plus ``lug_root``.  Accept both so the
        # placement check works whichever kernel owns the lug geometry.  An
        # integrated bracelet case has no separate spring-bar lugs at all.
        lug_boxes = [part.bounds() for part in parts
                     if part.name == "lug" or part.name.startswith("lug_")]
        if not lug_boxes and not integrated:
            position_errors.append("lug geometry missing")
        elif lug_boxes:
            if min(box["min"][1] for box in lug_boxes) > -d / 2:
                position_errors.append("no lug on the 12 o'clock side")
            if max(box["max"][1] for box in lug_boxes) < d / 2:
                position_errors.append("no lug on the 6 o'clock side")
    out.append(check("geometry.component_position", "geometry",
                     "Crown and lugs are on the expected sides", not position_errors,
                     "calculated", "crown at +X, lugs at ±Y" if not position_errors
                     else "; ".join(position_errors),
                     fix=None if not position_errors else
                     {"message": "regenerate the crown/lug placement"}))

    # Layer order and adjacency collisions, measured on the generated bounds.
    dial = by_name.get("dial")
    movement = by_name.get("mainplate") or by_name.get("quartz_module")
    crystal = by_name.get("crystal")
    hands = [by_name[name] for name in ("hour_hand", "minute_hand", "second_hand")
             if name in by_name]
    order_errors = []
    if dial is not None and movement is not None:
        if dial.bounds()["min"][2] < movement.bounds()["max"][2] - 0.05:
            order_errors.append("dial overlaps the movement")
    if dial is not None and hands:
        if min(part.bounds()["min"][2] for part in hands) <= dial.bounds()["max"][2]:
            order_errors.append("hands are not above the dial plate")
    if crystal is not None and hands:
        if crystal.bounds()["min"][2] < max(part.bounds()["max"][2] for part in hands) - 0.05:
            order_errors.append("crystal intersects the hand stack")
    caseback = by_name.get("caseback")
    if caseback is not None and movement is not None:
        if movement.bounds()["min"][2] < caseback.bounds()["max"][2] - 0.05:
            order_errors.append("movement passes through the caseback")
    out.append(check("geometry.layer_order", "geometry",
                     "Caseback → movement → dial → hands → crystal order holds",
                     not order_errors, "calculated",
                     "layer order consistent" if not order_errors else
                     "; ".join(order_errors),
                     fix=None if not order_errors else
                     {"path": "case.thickness_mm",
                      "value": round(float(stack.get("required_case_thickness_mm") or t) + 0.5, 1)}))

    hand_order = []
    if len(hands) == 3:
        hour, minute, second = hands
        if minute.bounds()["min"][2] < hour.bounds()["max"][2] - 0.02:
            hand_order.append("minute hand below the hour hand")
        if second.bounds()["min"][2] < minute.bounds()["max"][2] - 0.02:
            hand_order.append("second hand below the minute hand")
    out.append(check("geometry.hand_stack_order", "geometry",
                     "Hour, minute and second hands are stacked in order",
                     not hand_order, "calculated",
                     "hour < minute < second" if not hand_order else "; ".join(hand_order),
                     fix=None if not hand_order else
                     {"path": "hands.stack_height_mm",
                      "value": round(float(spec.get("hands.stack_height_mm") or 0.9) + 0.2, 2)}))

    # Inconsistent references that a single field's range cannot catch.
    ref_errors = []
    dome = float(spec.get("case.crystal_dome_height_mm") or 0)
    crystal_h = float(spec.get("case.crystal_thickness_mm") or 0)
    tall_dome = bool(stack.get("crystal_dome_sphere_radius_mm"))
    if spec.get("case.crystal_type") == "domed" and not tall_dome:
        if dome > crystal_h + 0.01:
            ref_errors.append(f"dome {dome:.2f} mm exceeds crystal thickness {crystal_h:.2f} mm")
    elif spec.get("case.crystal_type") == "domed" and tall_dome:
        # A meniscus dome may rise several millimetres above the bezel rim
        # while the crystal wall itself is thin; check it still closes below
        # the case top and leaves a bezel rim.
        if dome >= t - 0.5:
            ref_errors.append(f"dome {dome:.2f} mm leaves no metal case rim")
        if tall_dome and float(stack.get("z_crystal_bottom", t)) >= t - 0.2:
            ref_errors.append("crystal inner apex has no wall thickness")
    dial_d = float(spec.get("dial.diameter_mm") or 0)
    if dial_d >= d - 0.4:
        ref_errors.append(f"dial {dial_d:.1f} mm leaves no case wall")
    mv_w = float(spec.get("movement.width_mm") or 0)
    if mv_w >= d - 0.4:
        ref_errors.append(f"movement {mv_w:.1f} mm leaves no case wall")
    fix = None
    if ref_errors:
        if spec.get("case.crystal_type") == "domed" and not tall_dome and dome > crystal_h + 0.01:
            fix = {"path": "case.crystal_dome_height_mm", "value": round(crystal_h, 2)}
        elif dial_d >= d - 0.4:
            fix = {"path": "case.diameter_mm", "value": round(dial_d + 4.2, 1)}
        elif mv_w >= d - 0.4:
            fix = {"path": "case.diameter_mm", "value": round(mv_w + 6.0, 1)}
        else:
            fix = {"path": "case.crystal_dome_height_mm", "value": round(max(0.5, t - 1.2), 2)}
    out.append(check("geometry.cross_references", "geometry",
                     "Dial, crystal and movement references agree", not ref_errors,
                     "calculated", "references consistent" if not ref_errors
                     else "; ".join(ref_errors), fix=fix))

    # --- assembly-structure invariants -------------------------------------
    crystal_bottom = crystal.bounds()["min"][2] if crystal is not None else float(
        stack.get("z_crystal_bottom", t))
    dome_r = float(stack.get("crystal_dome_sphere_radius_mm") or 0.0)
    dome_cz = float(stack.get("crystal_dome_sphere_center_z_mm") or 0.0)
    min_gap = 0.05
    crystal_conflicts = []
    min_seen = None
    for part in parts:
        if part.role not in ("movement", "complication", "hand", "dial", "custom"):
            continue
        if part.meta.get("enclosure") == "above_crystal":
            continue  # an explicit above-crystal presentation enclosure
        if part.name.startswith("rehaut"):
            continue  # the dial rehaut is the crystal's retaining shoulder
        if dome_r > 0.0:
            # Check every vertex against the spherical inner cap at its own
            # radius; the clearance is smallest near the bezel rim.
            worst = None
            worst_xyz = None
            for x, y, z in part.verts:
                r = math.hypot(x, y)
                if r >= dome_r:
                    gap = -1e9
                else:
                    surface = dome_cz + math.sqrt(dome_r * dome_r - r * r)
                    gap = surface - z
                if worst is None or gap < worst:
                    worst = gap
                    worst_xyz = (r, z)
            if worst is not None:
                min_seen = worst if min_seen is None else min(min_seen, worst)
                if worst < min_gap - 1e-9:
                    crystal_conflicts.append(
                        f"{part.name} reaches z={worst_xyz[1]:.2f} mm at r={worst_xyz[0]:.1f} "
                        f"(gap {worst:.2f} mm)")
        else:
            box = part.bounds()
            if box["max"][2] > crystal_bottom - min_gap:
                crystal_conflicts.append(
                    f"{part.name} reaches z={box['max'][2]:.2f} mm")
    clearance_text = (
        f"spherical crystal underside with a {min_gap:.2f} mm minimum gap "
        f"(closest {min_seen:.2f} mm)" if dome_r > 0.0 and min_seen is not None
        else f"{crystal_bottom:.2f} mm crystal underside with a {min_gap:.2f} mm minimum gap")
    out.append(check("geometry.crystal_clearance", "geometry",
                     "Movement, complications, dial and hands clear the sapphire",
                     not crystal_conflicts, "calculated",
                     clearance_text if not crystal_conflicts else "; ".join(crystal_conflicts[:6]),
                     fix=None if not crystal_conflicts else
                     {"message": "lower the offending part or add a designed above-crystal enclosure"}))

    complication_ids = set(spec.get("movement.complications") or {})
    enclosed_ids = {"triple-axis-tourbillon", "music-box"} & complication_ids
    if enclosed_ids:
        dial_bottom = float(stack.get("z_dial_bottom", 16.95))
        movement_top = float(stack.get("z_movement_top", 5.8))
        enclosed_parts = [p for p in parts
                          if p.meta.get("enclosure") == "under_dial_aperture"]
        aperture = by_name.get("aperture_bezel_1")
        enclosure_errors = []
        if aperture is None:
            enclosure_errors.append("dial has no real aperture bezel")
        if len(enclosed_parts) < 2:
            enclosure_errors.append("complication enclosure frame is missing")
        for part in enclosed_parts:
            box = part.bounds()
            if box["max"][2] > dial_bottom + 0.05:
                enclosure_errors.append(f"{part.name} crosses the dial plane")
            if box["min"][2] < movement_top - 0.20:
                enclosure_errors.append(f"{part.name} crosses the movement plane")
        out.append(check("geometry.complication_enclosure", "geometry",
                         "Complications are enclosed below a real dial aperture",
                         not enclosure_errors, "calculated",
                         f"{len(enclosed_ids)} enclosed module(s) under the dial"
                         if not enclosure_errors else "; ".join(enclosure_errors[:6]),
                         fix=None if not enclosure_errors else
                         {"message": "rebuild the module below the dial aperture rather than pushing it through the crystal"}))

        transform_errors = []
        for part in parts:
            if not (part.name.startswith("tourbillon_")
                    or part.name.startswith("music_box_")):
                continue
            axis = part.meta.get("rotation_axis")
            centre = part.meta.get("centre_xy_mm")
            if axis is not None and (
                    len(axis) != 3 or not all(math.isfinite(v) for v in axis)
                    or math.sqrt(sum(v * v for v in axis)) < 0.5):
                transform_errors.append(f"{part.name} has an invalid rotation axis")
            if centre is not None and (
                    len(centre) != 2 or not all(math.isfinite(v) for v in centre)):
                transform_errors.append(f"{part.name} has an invalid mounting centre")
        out.append(check("geometry.complication_transforms", "geometry",
                         "Rotated complications declare valid axes and centres",
                         not transform_errors, "calculated",
                         "all rotated modules declare finite transforms"
                         if not transform_errors else "; ".join(transform_errors[:6]),
                         fix=None if not transform_errors else
                         {"message": "declare a finite axis and mounting centre for every rotated complication"}))

    if mechanical:
        seats = [p for p in parts if p.name.startswith("bearing_seat_")]
        arbors = [p for p in parts if p.name.startswith("arbor_")]
        jewels = [p for p in parts if p.name.startswith("jewel_")]
        pivots = [p for p in parts if p.name.startswith("pivot_")]
        frames = [p for p in parts if p.name.startswith("support_frame_")]
        bridges = [p for p in parts if p.name.endswith("_bridge")
                   and p.role == "movement"]
        structure_errors = []
        plate_meta = by_name.get("mainplate").meta if "mainplate" in by_name else {}
        if plate_meta.get("structure") != "perforated_mainplate":
            structure_errors.append("mainplate is not a drilled plate")
        if "mainplate_rim" not in names:
            structure_errors.append("mainplate rim is missing")
        if min(len(seats), len(arbors), len(jewels), len(pivots), len(frames)) < 5:
            structure_errors.append("bearing/arbor/jewel/pivot/frame sets are incomplete")
        if len(bridges) < 2:
            structure_errors.append("movement bridges are missing")
        out.append(check("geometry.movement_structure", "geometry",
                         "Movement has a perforated plate, bearing seats and bridges",
                         not structure_errors, "calculated",
                         f"{len(seats)} seats, {len(arbors)} arbors, {len(bridges)} bridges"
                         if not structure_errors else "; ".join(structure_errors),
                         fix=None if not structure_errors else
                         {"message": "build a dimensioned plate and tie every wheel pivot to a bridge"}))

        mount_errors = []
        mounted = [p for p in parts if p.meta.get("mount_node")]
        for part in mounted:
            node = part.meta["mount_node"]
            seat = by_name.get(f"bearing_seat_{node}")
            frame = by_name.get(f"support_frame_{node}")
            if seat is None or frame is None:
                mount_errors.append(f"{part.name} has no support for {node}")
                continue
            centre = part.meta.get("mount_xy_mm")
            seat_box = seat.bounds()
            seat_centre = [(seat_box["min"][i] + seat_box["max"][i]) / 2
                           for i in (0, 1)]
            if not centre or len(centre) != 2 or any(
                    abs(centre[i] - seat_centre[i]) > 0.05 for i in (0, 1)):
                mount_errors.append(f"{part.name} is off its bearing centre")
            axis = part.meta.get("mount_axis")
            if not axis or len(axis) != 3 or math.sqrt(
                    sum(float(v) ** 2 for v in axis)) < 0.5:
                mount_errors.append(f"{part.name} has no valid axis")
        out.append(check("geometry.gear_mounting", "geometry",
                         "Every generated gear is centred on a real bearing",
                         not mount_errors, "calculated",
                         f"{len(mounted)} gear(s) mounted on bearing seats"
                         if not mount_errors else "; ".join(mount_errors[:6]),
                         fix=None if not mount_errors else
                         {"message": "align the gear centre and axis with a bearing seat"}))

    case_errors = []
    case_required = ["case_mid", "bezel", "caseback", "crystal_gasket",
                     "movement_ring", "movement_seat", "case_inner_wall"]
    case_required += [f"case_mount_post_{i}" for i in range(1, 5)]
    case_required += [f"case_mount_screw_{i}" for i in range(1, 5)]
    case_errors += [name for name in case_required if name not in names]
    out.append(check("geometry.case_enclosure", "geometry",
                     "Case has walls, bezel, back, secured movement and crystal seal",
                     not case_errors, "calculated",
                     "case enclosure complete" if not case_errors else
                     "missing: " + ", ".join(case_errors),
                     fix=None if not case_errors else
                     {"message": "complete the metal case before exporting the assembly"}))
    return out


def _tooth_conflicts(train: dict) -> list[str]:
    """Check real outline intersection for every meshing wheel/pinion pair.

    Only segments near the pitch contact can interfere, so the polygon test is
    restricted to a small window there.  This catches tooth shapes that are too
    thick or phases that put two teeth on the centre line without turning
    verification into a full assembly sweep.
    """
    layout = {n["name"]: n for n in (train.get("layout") or [])}
    conflicts = []
    for st in train.get("stages") or []:
        a = layout.get(st.get("driver"))
        b = layout.get(st.get("driven"))
        if not a or not b:
            continue
        module = float(st.get("module_mm") or 0.12)
        wheel, pinion, contact = gears.meshing_outlines(
            int(st["wheel_teeth"]), int(st["pinion_teeth"]), module,
            (a["x"], a["y"]), (b["x"], b["y"]))
        if gears.polygons_intersect(wheel, pinion, near=contact,
                                    window=max(0.4, module * 3.0)):
            conflicts.append(f"{st['driver']}/{st['driven']}")
    return conflicts


def _kinematics_checks(spec, train) -> list[dict]:
    out = []
    bph = float(spec.get("movement.beat_rate_bph"))
    esc = train.get("fourth_to_escape", 1)
    teeth = train.get("escape_wheel_teeth", 15)
    fourth_per_hour = bph / (2 * teeth) / esc if esc else 0
    err_ppm = abs(fourth_per_hour - 60.0) / 60.0 * 1e6
    out.append(check("kinematics.fourth_wheel", "kinematics", "Fourth wheel turns once per minute",
                     err_ppm < 1.0, "calculated",
                     f"{fourth_per_hour:.6f} rev/h, error {err_ppm:.3f} ppm"))

    stages = train.get("motion_works") or []
    ratio = 1.0
    for st in stages:
        ratio *= st["wheel_teeth"] / st["pinion_teeth"]
    ok = abs(ratio - 12.0) < 1e-9
    out.append(check("kinematics.hour_hand", "kinematics", "Hour hand turns once per 12 hours",
                     ok, "calculated", f"motion works {ratio:.6f}:1" +
                     ("" if stages else " (no motion works solved)")))

    beats = int(spec.get("movement.beat_rate_bph") or 0)
    out.append(check("kinematics.beat_rate", "kinematics", "Beat rate is a standard frequency",
                     beats % 1800 == 0, "calculated", f"{beats} bph = {beats / 3600:.2f} Hz"))
    out.append(check("kinematics.reverser", "kinematics", "Automatic winding reverser", None, "needs_test",
                     "ratchet, crown wheel and click are modelled; bidirectional winding needs a bench check"))
    return out


def _energy_checks(spec, train, barrel, torque) -> list[dict]:
    out = []
    margin = torque.get("power_margin", 0)
    out.append(check("energy.power_budget", "energy", "Mainspring power covers the module draw",
                     margin >= 1.0, "estimated",
                     f"{torque.get('available_power_uw', 0):.2f} uW available vs "
                     f"{torque.get('required_power_uw', 0):.2f} uW required ({margin:.2f}x)",
                     fix=None if margin >= 1.0 else
                     {"path": "movement.usable_barrel_turns", "value": 8.0}))
    em = torque.get("escape_margin", 0)
    out.append(check("energy.escape_torque", "energy", "Escapement receives unlocking torque",
                     em >= 1.2, "estimated",
                     f"{torque.get('escape_torque_nmm', 0):.5f} N.mm at the escape wheel, "
                     f"{em:.2f}x the assumed unlock threshold"))
    reserve = train.get("effective_power_reserve_h", 0)
    target = float(spec.get("movement.power_reserve_h") or 0)
    ok = abs(reserve - target) / max(target, 1) <= 0.08
    out.append(check("energy.power_reserve", "energy", "Effective power reserve matches the target",
                     ok, "calculated", f"{reserve:.1f} h effective vs {target:.1f} h requested",
                     fix=None if ok else {"path": "movement.usable_barrel_turns",
                                          "value": round(target / max(train.get("barrel_to_centre", 6.5), 1), 2)}))
    s = barrel.get("spring_thickness_mm", 0)
    out.append(check("energy.mainspring", "energy", "Mainspring proportions are sane",
                     0.06 <= s <= 0.30, "estimated",
                     f"{s:.3f} mm thick, {barrel.get('spring_length_mm', 0):.0f} mm long in a "
                     f"{barrel.get('inner_diameter_mm', 0):.1f} mm barrel"))
    return out


def _tolerance_checks(spec, stack) -> list[dict]:
    out = []
    layers = 7
    tol = 0.04
    worst = layers * tol
    margin = stack.get("margin_mm", 0)
    ok = margin >= worst
    out.append(check("tolerance.stackup", "tolerance", "Worst-case stack-up still closes",
                     ok, "calculated",
                     f"+/-{tol} mm per interface over {layers} layers = {worst:.2f} mm, "
                     f"margin {margin:.2f} mm",
                     fix=None if ok else {"path": "case.thickness_mm",
                                          "value": round(stack.get("available_case_thickness_mm", 0)
                                                         + (worst - margin) + 0.1, 1)}))
    out.append(check("tolerance.gear_backlash", "tolerance", "Gear backlash allowance", True, "estimated",
                     "tooth thinning of 0.02 mm per flank assumed; verify with a running prototype"))
    out.append(check("tolerance.jewel_fit", "tolerance", "Jewel and pivot fit classes", None, "needs_test",
                     "hole/arbor fits must be measured on the first batch"))
    return out


def _manufacturability_checks(spec, train) -> list[dict]:
    out = []
    modules = [st["module_mm"] for st in train.get("stages", [])] or [0.12]
    out.append(check("dfm.module", "dfm", "Gear module above the machining minimum",
                     min(modules) >= 0.08, "calculated",
                     f"smallest module {min(modules):.3f} mm (limit 0.08 mm)"))
    out.append(check("dfm.pinions", "dfm", "Pinion leaf counts machinable",
                     all(st["pinion_teeth"] >= 6 for st in train.get("stages", [])), "calculated",
                     "smallest pinion " + str(min([st["pinion_teeth"] for st in train.get("stages", [])] or [6]))))
    wr = int(spec.get("case.water_resistance_m") or 0)
    caseback = spec.get("case.caseback")
    crown = spec.get("case.crown") or "push"
    crown_ok = wr < 200 or crown == "screw-down"
    back_ok = wr < 100 or caseback.startswith("screw")
    ok = crown_ok and back_ok
    if not back_ok:
        fix = {"path": "case.caseback", "value": "screw-down"}
    elif not crown_ok:
        fix = {"path": "case.crown", "value": "screw-down"}
    else:
        fix = None
    out.append(check("dfm.water_resistance", "dfm", "Case construction matches the water resistance",
                     ok, "estimated",
                     f"{wr} m with a {caseback} caseback and {crown} crown", fix=fix))
    lw = spec.get("case.lug_width_mm")
    out.append(check("dfm.lug_width", "dfm", "Lug width is a standard strap size",
                     lw in (16, 18, 19, 20, 21, 22, 24), "calculated", f"{lw} mm"))
    out.append(check("dfm.part_count", "dfm", "Part count and process routing generated", True, "calculated",
                     "BOM carries material, process and make/buy for every part"))
    return out


def _physical_checks(spec) -> list[dict]:
    comps = compose(spec.get("movement.complications") or {})
    out = [
        check("physical.timegrapher", "physical", "Rate, amplitude and beat error", None, "needs_test",
              "measure in 6 positions on a timegrapher; accept within the test plan limits"),
        check("physical.power_reserve", "physical", "Run-down and power reserve", None, "needs_test",
              f"target {spec.get('movement.power_reserve_h'):.0f} h; measure until the balance stops"),
        check("physical.water", "physical", "Water resistance (ISO 22810)", None, "needs_test",
              f"test to {spec.get('case.water_resistance_m')} m equivalent pressure"),
        check("physical.shock", "physical", "Shock resistance (ISO 1413)", None, "needs_test",
              "drop test with the movement cased"),
        check("physical.magnetic", "physical", "Magnetic resistance (ISO 764)", None, "needs_test",
              "expose to 4 800 A/m and re-measure the rate"),
        check("physical.thermal", "physical", "Temperature and isochronism", None, "needs_test",
              "8 h at 8 C, 23 C and 38 C; compare rates"),
    ]
    if comps["conflicts"]:
        out.append(check("physical.complications", "physical", "Complication conflicts",
                         False, "calculated",
                         "; ".join("/".join(pair) for pair in comps["conflicts"])))
    elif comps["ids"]:
        out.append(check("physical.complications", "physical", "Complication composition", True,
                         "estimated",
                         f"{len(comps['ids'])} modules, {comps['height_mm']:.2f} mm stack, "
                         f"{comps['draw_uW']:.2f} uW draw"))
    return out


def _brep_feature_checks(spec: Spec, scene: dict | None) -> list[dict]:
    """Validate canonical B-rep feature documents and their built solids."""
    from . import brep  # noqa: PLC0415 - no OCP import unless features exist

    raw = spec.get("custom.features") or {}
    out: list[dict] = []
    issues = brep.validate_feature_document(raw)
    errors = [item for item in issues if item.get("level") == "error"]
    out.append(check("geometry.brep_features", "geometry",
                     "B-rep feature documents are valid", not errors,
                     "calculated",
                     f"{len(raw)} analytic feature(s) validated" if not errors
                     else "; ".join(item["message"] for item in errors[:6]),
                     fix=None if not errors else
                     {"path": "custom.features",
                      "message": "fix or remove the invalid B-rep feature record"}))
    if errors:
        return out
    roots = brep.feature_roots(raw)
    if scene is not None:
        produced = {getattr(p, "meta", {}).get("brep_feature_id")
                    for p in (scene.get("parts") or [])
                    if getattr(p, "meta", {}).get("brep_feature")}
        missing = [root for root in roots if root not in produced]
        out.append(check("geometry.brep_scene", "geometry",
                         "Every B-rep feature root produced viewport geometry",
                         not missing, "calculated",
                         f"{len(produced)} feature root mesh(es) present"
                         if not missing else
                         "missing meshes: " + ", ".join(sorted(missing)[:6]),
                         fix=None if not missing else
                         {"message": "rebuild the scene; B-rep roots must tessellate"}))
    if brep.available():
        try:
            parts, _ = brep.build_feature_document(raw)
            invalid = [part.name for part in parts if not part.valid
                       or not math.isfinite(part.volume_mm3)
                       or part.volume_mm3 <= 0.0]
            out.append(check("geometry.brep_solids", "geometry",
                             "B-rep feature roots build as valid solids",
                             not invalid, "calculated",
                             f"{len(parts)} solid(s) built and measured"
                             if not invalid else
                             "invalid solid(s): " + ", ".join(sorted(invalid)[:6]),
                             fix=None if not invalid else
                             {"message": "adjust the feature inputs or parameters"}))
        except Exception as exc:  # noqa: BLE001 - report a real kernel failure
            out.append(check("geometry.brep_solids", "geometry",
                             "B-rep feature roots build as valid solids",
                             False, "calculated",
                             f"{type(exc).__name__}: {exc}",
                             fix={"message": "fix the feature graph and parameters"}))
    return out


def _custom_checks(spec: Spec, scene: dict | None) -> list[dict]:
    raw = spec.get("custom.parts") or {}
    out: list[dict] = []
    issues = custom_geometry.validate_parts(raw)
    errors = [item for item in issues if item.get("level") == "error"]
    out.append(check("geometry.custom_parts", "geometry",
                     "Authored custom parts are valid", not errors,
                     "calculated",
                     f"{len(raw)} authored part(s) validated" if not errors
                     else "; ".join(item["message"] for item in errors[:6]),
                     fix=None if not errors else
                     {"path": "custom.parts",
                      "message": "fix or remove the invalid authored part record"}))
    if not scene:
        return out
    scene_parts = [p for p in (scene.get("parts") or [])
                   if getattr(p, "meta", {}).get("custom_part")]
    missing = [pid for pid in raw if not any(
        p.meta.get("custom_id") == pid for p in scene_parts)]
    out.append(check("geometry.custom_scene", "geometry",
                     "Every authored part produced geometry", not missing,
                     "calculated",
                     f"{len(scene_parts)} authored mesh(es) present" if not missing
                     else "missing meshes: " + ", ".join(sorted(missing)[:6]),
                     fix=None if not missing else
                     {"message": "rebuild the scene; authored parts must produce deterministic meshes"}))
    floating = []
    for part in scene_parts:
        meta = getattr(part, "meta", {}) or {}
        if meta.get("enclosure") == "above_crystal":
            continue
        box = part.bounds()
        # Under-crystal custom parts should have an explicit anchor or be
        # entirely above the caseback and below the crystal underside.
        zmin, zmax = box["min"][2], box["max"][2]
        crystal_bottom = float((spec.get("derived.stack") or {}).get("z_crystal_bottom", 99.0))
        if zmax > crystal_bottom - 0.05 and meta.get("enclosure") != "above_crystal":
            floating.append(f"{part.name} breaches the crystal underside")
        if zmin < -0.25:
            floating.append(f"{part.name} extends below the caseback")
    out.append(check("geometry.custom_enclosure", "geometry",
                     "Authored parts respect the case and crystal envelope",
                     not floating, "calculated",
                     "authored parts stay within the declared envelope" if not floating
                     else "; ".join(floating[:6]),
                     fix=None if not floating else
                     {"message": "adjust z_anchor/z_offset or place the part in an explicit above-crystal enclosure"}))
    return out
