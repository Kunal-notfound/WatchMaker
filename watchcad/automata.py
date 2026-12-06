"""Parametric W16-inspired automaton layout and consistency helpers.

This module is deliberately a *presentation* engineering study.  It describes a
four-bank, sixteen-cylinder crank-slider mechanism whose dimensions are read
from canonical :class:`~watchcad.schema.Spec` paths.  The same helpers are used
by the mesh builder in :mod:`watchcad.parts` and by the tests, so the geometry,
motion phases and validation cannot drift apart.

The name "W16" is used as a generic cylinder-layout descriptor.  Nothing here is
a replica of, or endorsed by, any vehicle or watch manufacturer.  All timing,
gas-flow, turbocharger and tourbillon values are inferred presentation data, not
factory specifications and not a manufacturing release.

Coordinate convention
---------------------
* Z is the watch axis (out of the dial).
* The crankshaft axis is parallel to X.
* A bank angle ``theta`` rotates the local +Z bank direction about X:
  ``u = (0, sin(theta), cos(theta))``.
* A crank phase ``phi`` places a crankpin at
  ``(x, R*sin(phi), crank_z + R*cos(phi))`` relative to the crank axis.
* The piston pin lies at ``s * u`` where the crank-slider closure is
  ``s = R*cos(phi-theta) + sqrt(L^2 - (R*sin(phi-theta))^2)``.
"""

from __future__ import annotations

import math
import re
from typing import Any

W16_COMPLICATION = "w16-automaton"
DEFAULT_BANK_ANGLES = (45.0, 135.0, 225.0, 315.0)
DEFAULT_FIRING_ORDER = "1-9-2-10-3-11-4-12-5-13-6-14-7-15-8-16"
EXPECTED_CYLINDERS = 16
PRESENTATION_NOTE = "presentation simulation; inferred kinematics, not factory timing"


def _number(spec, path: str, default: float) -> float:
    value = spec.get(path)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(default)
    return number if math.isfinite(number) else float(default)


def _integer(spec, path: str, default: int) -> int:
    return int(round(_number(spec, path, default)))


def bank_angles(spec) -> list[float]:
    """Return one finite bank angle per bank, with a canonical fallback."""
    raw = spec.get("automata.bank_angles_deg")
    values: list[float] = []
    if isinstance(raw, dict):
        raw = list(raw.values())
    if isinstance(raw, (list, tuple)):
        for item in raw:
            try:
                value = float(item)
            except (TypeError, ValueError):
                continue
            if math.isfinite(value):
                values.append(((value + 180.0) % 360.0) - 180.0)
    if not values:
        values = list(DEFAULT_BANK_ANGLES)
    return values


def parse_firing_order(text: Any, count: int) -> list[int]:
    """Parse a firing order such as ``"1-9-2-10-..."`` into cylinder ids.

    Missing or duplicate ids are filled deterministically so an incomplete user
    edit cannot make the model unbuildable.  The returned list is a permutation
    of ``1..count``.
    """
    count = max(1, int(count))
    numbers = [int(item) for item in re.findall(r"\d+", str(text or ""))]
    order: list[int] = []
    for number in numbers:
        if 1 <= number <= count and number not in order:
            order.append(number)
    for number in range(1, count + 1):
        if number not in order:
            order.append(number)
    return order


def parameters(spec) -> dict:
    """Read every W16 parameter from the canonical spec paths."""
    banks = max(1, _integer(spec, "automata.banks", 4))
    per_bank = max(1, _integer(spec, "automata.cylinders_per_bank", 4))
    count = banks * per_bank
    angles = bank_angles(spec)
    # Keep exactly one angle per bank.  Extra values are ignored, missing ones
    # repeat the last value rather than silently dropping a bank.
    if len(angles) >= banks:
        angles = angles[:banks]
    else:
        angles += [angles[-1]] * (banks - len(angles))
    order = parse_firing_order(
        spec.get("automata.firing_order") or DEFAULT_FIRING_ORDER, count)
    base_phase = _number(spec, "automata.crank_phase_deg", 0.0)
    phases = []
    for cylinder in range(1, count + 1):
        rank = order.index(cylinder)
        phases.append((base_phase + 720.0 * rank / count) % 360.0)
    crank_radius = max(0.05, _number(spec, "automata.crank_radius_mm", 1.8))
    cylinder_wall = max(0.05, _number(spec, "automata.cylinder_wall_mm", 0.45))
    return {
        "banks": banks,
        "cylinders_per_bank": per_bank,
        "count": count,
        "bank_angles_deg": angles,
        "bank_pitch_mm": max(1.0, _number(spec, "automata.bank_pitch_mm", 7.0)),
        "bore_mm": max(0.2, _number(spec, "automata.bore_mm", 2.4)),
        "stroke_mm": max(0.2, _number(spec, "automata.stroke_mm", 3.6)),
        "crank_radius_mm": crank_radius,
        "rod_length_mm": max(crank_radius + 0.1,
                             _number(spec, "automata.rod_length_mm", 5.0)),
        "crank_phase_deg": base_phase,
        "crank_speed_rpm": max(1.0, _number(spec, "automata.crank_speed_rpm", 900.0)),
        "firing_order": order,
        "cylinder_phases_deg": phases,
        "turbo_radius_mm": max(0.5, _number(spec, "automata.turbo_radius_mm", 3.2)),
        "turbo_speed_rpm": max(0.0, _number(spec, "automata.turbo_speed_rpm", 90000.0)),
        "tourbillon_incline_deg": max(0.0, min(80.0,
            _number(spec, "automata.tourbillon_incline_deg", 35.0))),
        "mounting_envelope_mm": max(10.0, _number(spec, "automata.mounting_envelope_mm", 38.0)),
        "cylinder_wall_mm": cylinder_wall,
        "piston_length_mm": max(0.3, _number(spec, "automata.piston_length_mm", 1.8)),
        "base_thickness_mm": max(0.2, _number(spec, "automata.base_thickness_mm", 0.8)),
        "bearing_count": max(3, _integer(spec, "automata.bearing_count", 5)),
        "bank_support_count": max(2, _integer(spec, "automata.bank_support_count", 4)),
    }


def aperture_radius(spec) -> float:
    """Radius of the dial opening that exposes the automaton."""
    dial_radius = float(spec.get("dial.diameter_mm") or 32.0) / 2.0
    envelope = parameters(spec)["mounting_envelope_mm"] / 2.0
    return max(6.0, min(dial_radius * 0.90, envelope + 2.0))


def crank_slider(phase_deg: float, bank_angle_deg: float,
                 crank_radius_mm: float, rod_length_mm: float) -> dict:
    """Closed-form crank-slider state in the bank plane."""
    phase = math.radians(float(phase_deg))
    bank = math.radians(float(bank_angle_deg))
    radius = max(0.0, float(crank_radius_mm))
    rod = max(radius + 1e-6, float(rod_length_mm))
    alpha = phase - bank
    perpendicular = radius * math.sin(alpha)
    root = rod * rod - perpendicular * perpendicular
    along = radius * math.cos(alpha) + math.sqrt(max(0.0, root))
    return {
        "alpha_deg": math.degrees(alpha),
        "perpendicular_mm": perpendicular,
        "s_mm": along,
        "travel_mm": 2.0 * radius,
        "crank_angle_deg": float(phase_deg) % 360.0,
        "bank_angle_deg": float(bank_angle_deg),
    }


def _stack_limits(stack: dict) -> tuple[float, float]:
    floor = float(stack.get("z_movement_top", 5.8)) + 0.10
    ceiling = min(float(stack.get("z_dial_bottom", 16.95)) - 0.15,
                  float(stack.get("z_crystal_bottom", 18.8)) - 0.35)
    if ceiling <= floor:
        ceiling = floor + 1.0
    return floor, ceiling


def layout(spec, stack: dict) -> dict:
    """Deterministic placement of the automaton inside its watch envelope.

    The crankshaft sits slightly below the vertical middle of the available
    complication cavity so the upper banks, turbochargers and inclined
    tourbillon all clear the dial and crystal.  Every value is derived from the
    canonical spec; no random placement is used.
    """
    params = parameters(spec)
    floor, ceiling = _stack_limits(stack)
    span = ceiling - floor
    envelope_r = params["mounting_envelope_mm"] / 2.0
    crank_z = floor + span * 0.49
    crank_half = min(10.5, max(5.0, envelope_r * 0.56))
    count = params["cylinders_per_bank"]
    x_min, x_max = -crank_half * 0.72, crank_half * 0.72
    if count > 1:
        stations = [x_min + (x_max - x_min) * index / (count - 1)
                    for index in range(count)]
    else:
        stations = [0.0]
    bank_offsets = [(bank - (params["banks"] - 1) / 2.0) * 0.55
                    for bank in range(params["banks"])]
    support_xs = [
        -crank_half * 0.90 + 1.80 * crank_half * index / max(1, params["bearing_count"] - 1)
        for index in range(params["bearing_count"])
    ]
    turbo_offset = min(envelope_r - params["turbo_radius_mm"] - 0.8,
                       crank_half + params["turbo_radius_mm"] + 1.0)
    turbo_offset = max(params["turbo_radius_mm"] + 1.0, turbo_offset)
    turntable_radius = min(3.2, max(1.6, envelope_r * 0.17))
    return {
        **params,
        "floor_z": floor,
        "ceiling_z": ceiling,
        "span_mm": span,
        "envelope_radius_mm": envelope_r,
        "base_z": floor + 0.02,
        "crank_z": crank_z,
        "crank_half_mm": crank_half,
        "crank_length_mm": crank_half * 2.0,
        "bank_x_stations_mm": stations,
        "bank_x_offsets_mm": bank_offsets,
        "crank_support_x_mm": support_xs,
        "turbo_x_mm": turbo_offset,
        "turbo_z": crank_z,
        "tourbillon_xy_mm": (0.0, -envelope_r * 0.60),
        "tourbillon_z": crank_z,
        "tourbillon_radius_mm": turntable_radius,
        "aperture_radius_mm": aperture_radius(spec),
        "presentation_note": PRESENTATION_NOTE,
    }


def cylinders(spec, stack: dict) -> list[dict]:
    """Return the sixteen crank-slider states used to place pistons and rods."""
    data = layout(spec, stack)
    radius = data["crank_radius_mm"]
    rod = data["rod_length_mm"]
    crank_z = data["crank_z"]
    states: list[dict] = []
    for bank in range(data["banks"]):
        angle = data["bank_angles_deg"][bank]
        theta = math.radians(angle)
        ux, uy, uz = 0.0, math.sin(theta), math.cos(theta)
        for row in range(data["cylinders_per_bank"]):
            index = bank * data["cylinders_per_bank"] + row
            x = data["bank_x_stations_mm"][row] + data["bank_x_offsets_mm"][bank]
            phase = data["cylinder_phases_deg"][index]
            slider = crank_slider(phase, angle, radius, rod)
            pin_y = radius * math.sin(math.radians(phase))
            pin_z = crank_z + radius * math.cos(math.radians(phase))
            along = slider["s_mm"]
            states.append({
                "index": index + 1,
                "bank": bank + 1,
                "row": row + 1,
                "bank_angle_deg": angle,
                "crank_phase_deg": phase,
                "crankpin_mm": (x, pin_y, pin_z),
                "axis_origin_mm": (x, 0.0, crank_z),
                "axis": (ux, uy, uz),
                "piston_pin_mm": (x, along * uy, crank_z + along * uz),
                "piston_center_mm": (x, along * uy, crank_z + along * uz),
                "guide_center_mm": (x, rod * uy, crank_z + rod * uz),
                "s_mm": along,
                "alpha_deg": slider["alpha_deg"],
                "travel_mm": slider["travel_mm"],
                "rod_length_mm": rod,
                "crank_radius_mm": radius,
                "piston_length_mm": data["piston_length_mm"],
                # Long enough to guide the piston stroke, short enough that the
                # lowest bank stays above the movement plane at 45 degrees.
                "guide_length_mm": 2.0 * radius + data["piston_length_mm"] * 0.95,
                "bore_mm": data["bore_mm"],
                "cylinder_wall_mm": data["cylinder_wall_mm"],
            })
    return states


def _motion(part):
    return (getattr(part, "meta", {}) or {}).get("motion") or {}


def _finite_vector(value, length: int) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == length
            and all(isinstance(item, (int, float)) and math.isfinite(float(item))
                    for item in value))


def validate_automaton(spec, scene: dict) -> list[dict]:
    """Return deterministic checks for the generated W16 assembly.

    Each row has ``id``, ``passed`` and ``detail``.  The checks cover counts,
    topology, support, bank angles, crank-slider closure, crystal clearance and
    synchronous motion metadata.  They are presentation checks; they do not
    certify a manufacturable engine or real gas-flow/timing behaviour.
    """
    parts = [part for part in (scene.get("parts") or [])
             if getattr(part, "name", "").startswith("w16_")]
    by_name = {part.name: part for part in parts}
    params = parameters(spec)
    stack = spec.get("derived.stack") or {}
    floor, ceiling = _stack_limits(stack)
    crystal_bottom = float(stack.get("z_crystal_bottom", ceiling + 0.35))
    checks: list[dict] = []

    def add(check_id: str, passed: bool, detail: str) -> None:
        checks.append({"id": check_id, "passed": bool(passed), "detail": detail,
                       "status": "inferred"})

    pistons = [part for part in parts if part.name.startswith("w16_piston_")]
    rods = [part for part in parts if part.name.startswith("w16_connecting_rod_")]
    crankpins = [part for part in parts if part.name.startswith("w16_crankpin_")]
    guides = [part for part in parts if part.name.startswith("w16_cylinder_")]
    crankshaft = by_name.get("w16_crankshaft")
    expected = EXPECTED_CYLINDERS

    add("automaton.pistons", len(pistons) == expected,
        f"{len(pistons)} pistons (expected {expected})")
    add("automaton.rods", len(rods) == expected,
        f"{len(rods)} connecting rods (expected {expected})")
    add("automaton.crankpins", len(crankpins) == expected,
        f"{len(crankpins)} crankpins (expected {expected})")
    add("automaton.cylinders", len(guides) == expected,
        f"{len(guides)} cylinder guides (expected {expected})")
    add("automaton.crankshaft", crankshaft is not None,
        "single named crankshaft" if crankshaft else "crankshaft is missing")

    supports = [part for part in parts
                if part.name.startswith("w16_crank_support_")]
    bearings = [part for part in parts
                if part.name.startswith("w16_crank_bearing_")]
    jewels = [part for part in parts if part.name.startswith("w16_jewel_")]
    add("automaton.crank_support",
        len(supports) >= params["bearing_count"] and len(bearings) >= 4
        and len(jewels) >= 4,
        f"{len(supports)} supports, {len(bearings)} bearings, {len(jewels)} jewels")
    if crankshaft is not None:
        meta = crankshaft.meta or {}
        add("automaton.crankshaft_declaration",
            int(meta.get("crankpin_count", 0)) == expected
            and int(meta.get("journal_count", 0)) >= 4,
            f"declares {meta.get('crankpin_count', 0)} crankpins and "
            f"{meta.get('journal_count', 0)} journals")

    angles = params["bank_angles_deg"]
    add("automaton.bank_angles",
        len(angles) == params["banks"] and params["banks"] == 4
        and all(math.isfinite(value) for value in angles),
        f"{params['banks']} banks at {[round(value, 2) for value in angles]} deg")
    add("automaton.cylinder_total", params["count"] == expected,
        f"{params['banks']} x {params['cylinders_per_bank']} = {params['count']} cylinders")
    add("automaton.stroke_radius",
        abs(params["stroke_mm"] / 2.0 - params["crank_radius_mm"]) <= 0.02,
        f"stroke {params['stroke_mm']:.2f} mm, crank radius "
        f"{params['crank_radius_mm']:.2f} mm")
    add("automaton.rod_clearance",
        params["rod_length_mm"] > params["crank_radius_mm"],
        f"rod {params['rod_length_mm']:.2f} mm > crank radius "
        f"{params['crank_radius_mm']:.2f} mm")

    closure_errors: list[str] = []
    topology_errors: list[str] = []
    for piston in pistons:
        meta = piston.meta or {}
        try:
            phase = float(meta["crank_phase_deg"])
            bank = float(meta["bank_angle_deg"])
            radius = float(meta["crank_radius_mm"])
            rod = float(meta["rod_length_mm"])
            stored_s = float(meta["s_mm"])
            pin = tuple(float(value) for value in meta["piston_pin_mm"])
            crankpin = tuple(float(value) for value in meta["crankpin_centre_mm"])
            origin = tuple(float(value) for value in meta["axis_origin_mm"])
            axis = tuple(float(value) for value in meta["axis"])
        except (KeyError, TypeError, ValueError):
            closure_errors.append(f"{piston.name} has incomplete kinematics")
            continue
        state = crank_slider(phase, bank, radius, rod)
        if abs(state["s_mm"] - stored_s) > 1e-3:
            closure_errors.append(
                f"{piston.name} s={stored_s:.4f} vs {state['s_mm']:.4f}")
        expected_pin = tuple(origin[i] + stored_s * axis[i] for i in range(3))
        if any(abs(expected_pin[i] - pin[i]) > 1e-3 for i in range(3)):
            topology_errors.append(f"{piston.name} pin is off its bank axis")
        rod_part = by_name.get(piston.name.replace("w16_piston_",
                                                   "w16_connecting_rod_"))
        if rod_part is None:
            topology_errors.append(f"{piston.name} has no rod")
            continue
        rod_meta = rod_part.meta or {}
        try:
            start = tuple(float(value) for value in rod_meta["crankpin_centre_mm"])
            end = tuple(float(value) for value in rod_meta["piston_pin_mm"])
        except (KeyError, TypeError, ValueError):
            topology_errors.append(f"{rod_part.name} has no endpoints")
            continue
        if any(abs(start[i] - crankpin[i]) > 1e-3 for i in range(3)):
            topology_errors.append(f"{rod_part.name} misses its crankpin")
        if any(abs(end[i] - pin[i]) > 1e-3 for i in range(3)):
            topology_errors.append(f"{rod_part.name} misses its piston pin")

    add("automaton.crank_slider_closure", not closure_errors,
        "all 16 slider equations close" if not closure_errors
        else "; ".join(closure_errors[:6]))
    add("automaton.rod_topology", not topology_errors,
        "every rod joins its own crankpin to its piston pin"
        if not topology_errors else "; ".join(topology_errors[:6]))

    clearance_errors = []
    for part in parts:
        box = part.bounds()
        if box["max"][2] > crystal_bottom - 0.05:
            clearance_errors.append(
                f"{part.name} z={box['max'][2]:.2f} mm")
        if box["min"][2] < floor - 0.05:
            clearance_errors.append(
                f"{part.name} below enclosure z={box['min'][2]:.2f} mm")
    add("automaton.crystal_clearance", not clearance_errors,
        f"all {len(parts)} automaton meshes below the crystal and above the base"
        if not clearance_errors else "; ".join(clearance_errors[:6]))
    add("automaton.enclosure",
        "w16_enclosure_frame" in by_name and "w16_mainplate" in by_name,
        "metal base and enclosure frame present")

    phase_errors: list[str] = []
    crank_motion = _motion(crankshaft) if crankshaft is not None else {}
    crank_rate = float(crank_motion.get("rate_deg_s") or 0.0)
    if crank_motion.get("kind") != "rotate" or crank_rate <= 0:
        phase_errors.append("crankshaft is not rotating")
    for pin in crankpins:
        motion = _motion(pin)
        if (motion.get("kind") != "rotate"
                or abs(float(motion.get("rate_deg_s") or 0.0) - crank_rate) > 1e-6):
            phase_errors.append(f"{pin.name} is not on the shared crank rate")
    for piston in pistons:
        motion = _motion(piston)
        expected_frequency = crank_rate / 360.0
        if motion.get("kind") != "translate":
            phase_errors.append(f"{piston.name} is not translating")
        elif abs(float(motion.get("frequency_hz") or 0.0) - expected_frequency) > 1e-4:
            phase_errors.append(f"{piston.name} frequency is not crank-derived")
        piston_meta = piston.meta or {}
        if abs(float(piston_meta.get("crank_phase_deg", -1.0))
               - float(piston_meta.get("motion_crank_phase_deg", -2.0))) > 1e-6:
            phase_errors.append(f"{piston.name} motion phase is inconsistent")
    for rod in rods:
        motion = _motion(rod)
        if motion.get("kind") != "translate":
            phase_errors.append(f"{rod.name} is not translating")
    turbo_parts = [part for part in parts
                   if part.name.startswith("w16_turbo_")
                   and part.name.endswith("_rotor")]
    if len(turbo_parts) != 2:
        phase_errors.append(f"{len(turbo_parts)} turbo rotors instead of 2")
    elif len({(round(float(_motion(part).get("rate_deg_s") or 0.0), 6),
               tuple(_motion(part).get("axis") or [])) for part in turbo_parts}) != 1:
        phase_errors.append("turbo rotors are not synchronised")
    moving = [part for part in parts if _motion(part)]
    if any(str(_motion(part).get("status")) != "inferred" for part in moving):
        phase_errors.append("a moving part is not tagged inferred")
    if any("presentation" not in str(_motion(part).get("note", "")).lower()
           for part in moving):
        phase_errors.append("a moving part lacks a presentation note")
    add("automaton.motion_phase", not phase_errors,
        f"crank rate {crank_rate:.2f} deg/s shared by {len(crankpins)} crankpins "
        f"and {len(pistons)} pistons, twin turbos synchronised"
        if not phase_errors else "; ".join(phase_errors[:6]))

    return checks


def hard_failures(spec, scene: dict) -> list[str]:
    return [row["id"] for row in validate_automaton(spec, scene)
            if not row["passed"]]


def build_automaton(spec, stack: dict, quality: str = "high"):
    """Lazy bridge to the mesh builder so this module stays kernel-independent."""
    from .parts import w16_automaton_parts
    return w16_automaton_parts(spec, stack, quality)
