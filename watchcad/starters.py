"""Source-grounded starter watches built from the canonical parametric schema.

Each starter is a complete :class:`Spec` that goes through the same solver,
mesh builder and verifier as any other design.  They are research studies of
publicly documented watches, not factory CAD, replicas or endorsements.  Only
documented, unambiguous parameters are applied; conflicts remain listed on the
catalogue record and absent from the canonical spec.

The geometric kernel is deliberately honest.  A faceted case is a
reduced-segment revolution, not a boolean-cut octagonal solid, and the Opera
complications are editable kinematic stand-ins rather than a manufacturer's
tooth geometry.  Those limits are part of every catalogue entry.
"""

from __future__ import annotations

import math

from . import shapes
from .schema import FIELDS, Spec, new_spec
from .watch_research import DOCUMENTED, PROFILES, SOURCES

# Shared, solver-friendly core for the compatibility designs retained below.
_CORE = {
    "case.diameter_mm": 42.0,
    "case.material": "316L stainless steel",
    "case.crystal": "sapphire",
    "case.crystal_type": "domed",
    "case.crown_guards": True,
    "case.crown_diameter_mm": 6.0,
    "case.lug_style": "straight",
    "dial.thickness_mm": 0.5,
    "dial.lume": True,
    "dial.date_window": True,
    "dial.date_window_position": "3",
    "dial.minute_track": True,
    "hands.thickness_mm": 0.3,
    "hands.material": "polished steel",
    "hands.lume": True,
    "movement.kind": "mechanical",
    "movement.width_mm": 28.0,
    "movement.height_mm": 5.0,
    "movement.beat_rate_bph": 28800,
    "movement.power_reserve_h": 48.0,
    "movement.jewels": 25,
    "movement.winding": "automatic",
    "movement.complications": {"date": {}},
}


def _spec(name: str, values: dict, notes: str = "") -> Spec:
    spec = new_spec(name)
    for path, value in {**_CORE, **values}.items():
        spec.set(path, value, tag="user", note="compatibility starter design")
    if notes:
        spec.set("meta.notes", notes, tag="user", note="compatibility starter design")
    return spec


# ---------------------------------------------------------------------------
# Source-grounded catalogue
# ---------------------------------------------------------------------------
_COMPLICATIONS = {
    "jacob-opera-vantara": {"triple-axis-tourbillon": {}, "music-box": {}},
    "jacob-opera-godfather": {"triple-axis-tourbillon": {}, "music-box": {}},
    "omega-speedmaster-31030425001001": {"chronograph": {}},
    "patek-nautilus-5711": {"date": {}},
    "ap-royal-oak-15500": {"date": {}},
}

# Envelope values the geometry kernel needs but the cited pages do not publish.
# They are tagged `inferred`, carry the source URL and are described in the
# catalogue; they are never presented as manufacturer specifications.
_INFERRED_EXTRAS = {
    "jacob-opera-vantara": {
        "case.thickness_mm": 20.0, "movement.width_mm": 37.0,
        "movement.beat_rate_bph": 21600,
        # Presentation envelope for the domed sapphire and deep dial stage.
        # The overall 20 mm thickness is the published datum; the split
        # between the metal case band and the high domed crystal is inferred
        # from public photographs and is not a factory drawing.
        "case.crystal_type": "domed",
        "case.crystal_thickness_mm": 1.2,
        "case.crystal_dome_height_mm": 5.5,
        "dial.thickness_mm": 0.45,
        "hands.stack_height_mm": 1.10,
        "hands.thickness_mm": 0.28,
    },
    "jacob-opera-godfather": {"movement.width_mm": 37.0},
    "omega-speedmaster-31030425001001": {"movement.width_mm": 33.0},
    "patek-nautilus-5711": {"movement.width_mm": 30.0, "movement.height_mm": 3.1},
    "ap-royal-oak-15500": {"movement.width_mm": 34.0},
}

# Presentation-only settings for models whose published metal or calibre
# reports conflict.  They are not material certifications and never become
# sourced values in the canonical document.
_VISUAL_ONLY = {
    "jacob-opera-vantara": {
        "case.material": (
            "18k rose gold",
            "visual fidelity choice; published case-metal reports conflict (rose gold vs white gold) and this is not a material certificate",
        ),
        "case.finish": (
            "polished",
            "visual fidelity choice for the gem-set Opera case; not a factory finish certificate",
        ),
        "case.caseback": (
            "screw-down exhibition",
            "visual fidelity choice to expose the movement/platform; caseback construction is not documented",
        ),
        "hands.material": (
            "gold",
            "visual fidelity choice for the reported gold/green elephant motif; hand sculpture is not reproduced",
        ),
        "hands.style": (
            "leaf",
            "visual fidelity choice for the emerald leaf hands over the green medallion; remains an ordinary editable hand-style field",
        ),
        "strap.color": (
            "#17603c",
            "visual fidelity choice; published photographs show the Vantara on a wide green alligator strap and the colour is not a material certificate",
        ),
        "strap.width_mm": (
            22.0,
            "visual fidelity choice for the wide integrated alligator strap between the short lugs; not a published dimension",
        ),
    },
    "omega-speedmaster-31030425001001": {
        "hands.material": (
            "white lacquer",
            "visual fidelity choice: the Moonwatch's baton hands are white with lume, not polished steel",
        ),
    },
    "patek-nautilus-5711": {
        "case.profile": (
            "faceted",
            "visual fidelity choice: a 16-sided revolution approximates the rounded porthole silhouette; the kernel has no true cushion profile",
        ),
        "case.facet_count": (
            16, "visual fidelity choice for the porthole silhouette"),
        "dial.date_window": (
            True,
            "visual fidelity choice: the 5711 carries a date aperture at 3 o'clock",
        ),
        "dial.lume_color": (
            "cream",
            "visual fidelity choice: the 5711 markers and hands carry warm white lume, not green",
        ),
        "case.caseback": (
            "screw-down exhibition",
            "visual fidelity choice: the 5711/1A has a sapphire exhibition caseback; construction is otherwise documented as screw-down",
        ),
    },
    "ap-royal-oak-15500": {
        "dial.date_window": (
            True,
            "visual fidelity choice: the 15500 carries a date aperture at 3 o'clock",
        ),
        "dial.lume_color": (
            "cream",
            "visual fidelity choice: the 15500 markers and hands carry white lume, not green",
        ),
        "case.caseback": (
            "screw-down exhibition",
            "visual fidelity choice: the 15500ST has a sapphire exhibition caseback; construction is otherwise documented as screw-down",
        ),
    },
}

# Presentation outline for cases whose silhouette is not a circle.  The
# geometry kernel revolves a profile, so a real plan shape is supplied as a
# normalised point loop and lofted.  It is a visual silhouette, not a licensed
# mould drawing.
_OUTLINE_SHAPES = {
    "patek-nautilus-5711": "nautilus",
    "ap-royal-oak-15500": "octagon",
}

# The reference Moonwatch is time-only (no date).  This variant adds the date
# aperture and quick-set date adjuster the brief asked for; it is flagged
# visual-only so it is never mistaken for a factory Moonwatch specification.
_DATE_VARIANTS = {
    "omega-speedmaster-31030425001001": {
        "position": "4.5",
        "note": ("visual-only variant: the cited Moonwatch reference has no "
                 "date; this study adds a 4:30 aperture and a 10 o'clock "
                 "quick-set date corrector as requested"),
    },
}


_UNKNOWN_NOTES = {
    "jacob-opera-vantara": (
        "One-off Jacob & Co. Opera Vantara research study. Published: 49 mm x 20 mm case, "
        "green gem-set camouflage motif (397 stones reported; 21.98 ct reported), "
        "central Anant figurine on a golden throne flanked by a lion and Bengal tiger, "
        "time subdial at 12 o'clock with elephant motif/\"Ventura\" text reported, "
        "piano left of the subdial with a Bengal tiger emerging, triple-axis flying "
        "tourbillon at 6 o'clock, twin 20° tilted diamond-set music barrels, ~30 s melody "
        "activated by a pusher at 10 o'clock, manual winding, 50 h reserve, and green "
        "leather strap. Calibre designation (JCFM04 vs JCFM0F) and case metal (rose gold vs "
        "white gold) conflict between publications. Rose gold is used here as a visual-"
        "fidelity choice only; it is not a material certificate. The dial tableau is a "
        "visual-only, fully volumetric 3-D reference-guided sculpt (throne figure, "
        "elephant-head medallion crest, camo grand piano with white tiger, tawny lion on "
        "a dense camo plaque, spherical rose-gold tourbillon cage, exposed skeleton "
        "movement details and twin pavé drums) with no logos/wordmarks, no certified gem "
        "setting and no likeness claim. The domed sapphire and dial-stage "
        "elevations are inferred from public photographs rather than a factory drawing. "
        "Thickness beyond the reported 20 mm, beat rate, jewels and internal tooth counts "
        "are not published; kernel defaults/schematic geometry must not be read as factory "
        "data. The Opera Godfather calibre is not assumed identical."
    ),
    "jacob-opera-godfather": (
        "Jacob & Co. Opera Godfather OP110.40.AG.AA.A research study from official "
        "published dimensions and calibre data. Internal gear geometry is not "
        "published; the nested carriers and pinned drum are schematic, editable "
        "mechanism stand-ins. No licensed imagery or endorsement is reproduced."
    ),
    "omega-speedmaster-31030425001001": (
        "OMEGA Speedmaster Moonwatch 310.30.42.50.01.001 research study from the "
        "official product sheet. Chronograph function is documented; column-wheel "
        "layout and individual tooth counts are not, and remain hypotheses. The "
        "cited Moonwatch reference has no date; this starter adds a visual-only "
        "date aperture at 4:30 and a 10 o'clock quick-set corrector because the "
        "brief asked for them."
    ),
    "patek-nautilus-5711": (
        "Patek Philippe Nautilus 5711/1A-014 research study. Case dimensions come "
        "from the public 5711/1P anniversary technical sheet and are marked as "
        "reference-family evidence in the research report. The cushion case is a "
        "lofted presentation silhouette from a normalised outline, not a licensed "
        "mould drawing; the integrated bracelet is two presentation arms, not one "
        "continuous pierced solid."
    ),
    "ap-royal-oak-15500": (
        "Audemars Piguet Royal Oak 15500ST research study from official dimensions "
        "and calibre data. The octagonal case/bezel is a lofted presentation "
        "outline with applied screws, not a boolean-cut block; the Grande "
        "Tapisserie texture and a one-piece integrated bracelet are not reproduced."
    ),
}


def _research_spec(model_id: str, name: str | None = None) -> Spec:
    profile = PROFILES[model_id]
    spec = new_spec(name or profile["name"])
    for row in profile["parameters"]:
        if row["status"] != DOCUMENTED or row["conflicts"]:
            continue
        path = row["path"]
        if path not in FIELDS:
            continue
        source_ids = row.get("sources") or []
        source = SOURCES[source_ids[0]]["url"] if source_ids else ""
        note = row.get("uncertainty") or row.get("quote") or "documented source value"
        spec.set(path, row["value"], tag="sourced", source=source, note=note[:400])
        if path == "meta.source_url":
            # The source URL already lives in provenance; keep the canonical
            # field for the exported document as well.
            spec.set(path, row["value"], tag="sourced", source=source, note=note[:400])
    for path, value in _INFERRED_EXTRAS.get(model_id, {}).items():
        spec.set(path, value, tag="inferred",
                 source=str(spec.get("meta.source_url") or ""),
                 note="schematic kernel envelope; not a published specification")
    for path, (value, note) in _VISUAL_ONLY.get(model_id, {}).items():
        spec.set(path, value, tag="visual_only",
                 source=str(spec.get("meta.source_url") or ""),
                 note=note)
    outline_shape = _OUTLINE_SHAPES.get(model_id)
    if outline_shape:
        points = [[round(x, 8), round(y, 8)]
                  for x, y in shapes.named(outline_shape)]
        spec.set("case.outline",
                 {"shape": outline_shape, "points": points},
                 tag="visual_only",
                 source=str(spec.get("meta.source_url") or ""),
                 note=("presentation silhouette lofted from a normalised outline; "
                       "not a licensed mould drawing"))
    comps = _COMPLICATIONS.get(model_id, {})
    if comps:
        spec.set("movement.complications", comps, tag="sourced",
                 source=str(spec.get("meta.source_url") or ""),
                 note="functional mapping only; internal geometry is not published")
    date_variant = _DATE_VARIANTS.get(model_id)
    if date_variant:
        merged = dict(spec.get("movement.complications") or {})
        merged["date"] = {}
        spec.set("movement.complications", merged, tag="visual_only",
                 source=str(spec.get("meta.source_url") or ""),
                 note=date_variant["note"])
        spec.set("dial.date_window", True, tag="visual_only",
                 source=str(spec.get("meta.source_url") or ""),
                 note=date_variant["note"])
        spec.set("dial.date_window_position", date_variant["position"],
                 tag="visual_only",
                 source=str(spec.get("meta.source_url") or ""),
                 note=date_variant["note"])
    spec.set("meta.notes", _UNKNOWN_NOTES[model_id], tag="sourced",
             source=str(spec.get("meta.source_url") or ""),
             note="explicit research limits")
    return spec


def opera_vantara(name: str | None = None) -> Spec:
    return _research_spec("jacob-opera-vantara", name)


def opera_godfather(name: str | None = None) -> Spec:
    return _research_spec("jacob-opera-godfather", name)


def _capsule_points(length: float, width: float,
                    segments: int = 10) -> list[list[float]]:
    """Fixed-count rounded-rectangle loop for a lofted lug section."""
    radius = max(1e-4, width / 2.0)
    half = max(1e-4, length / 2.0 - radius)
    points: list[list[float]] = []
    for index in range(segments + 1):
        angle = -math.pi / 2.0 + math.pi * index / segments
        points.append([half + radius * math.cos(angle),
                       radius * math.sin(angle)])
    for index in range(segments + 1):
        angle = math.pi / 2.0 + math.pi * index / segments
        points.append([-half + radius * math.cos(angle),
                       radius * math.sin(angle)])
    return points


def _speedmaster_lug_features(spec: Spec) -> dict:
    """Author the Moonwatch's four lugs and spring bars as B-rep features.

    The public product sheet gives the 42 mm case, 47.5 mm lug-to-lug and
    20 mm lug width.  Each lug is a real loft through four measured-width
    sections with an arched centre-line, then rotated into place; the spring
    bars are analytic cylinders.  This is exact editable CAD, not the mesh
    kernel's swept presentation approximation, and it exercises the loft
    primitive through the same STEP path as every other feature document.
    """
    diameter = float(spec.get("case.diameter_mm") or 42.0)
    lug_to_lug = float(spec.get("case.lug_to_lug_mm") or 47.5)
    lug_width = float(spec.get("case.lug_width_mm") or 20.0)
    root_y = diameter / 2.0 - 1.0
    tip_y = lug_to_lug / 2.0 - 0.25
    length = max(1.0, tip_y - root_y)
    features: dict[str, dict] = {}
    lug_index = 0
    for side, suffix in ((1.0, "upper"), (-1.0, "lower")):
        for lx, hand in ((-1.0, "left"), (1.0, "right")):
            lug_index += 1
            # Keep the canonical ``lug`` name first: the verifier and the
            # component map look for that exact part, while the other three
            # lugs carry a stable suffix.
            feature_id = "lug" if lug_index == 1 else f"lug_{lug_index}"
            sections = []
            for fraction in (0.0, 0.35, 0.7, 1.0):
                width = 8.2 - 2.6 * fraction
                thickness = 3.1 - 0.85 * fraction
                arch = 0.40 * math.sin(math.pi * fraction) + 0.12 * fraction
                points = _capsule_points(width, thickness)
                # The local +Y axis becomes world +Z for the +Y lug and the
                # mirror of that for the -Y lug, so move each section by the
                # signed arch and let the loft describe the curved top.
                points = [[x, y - side * arch] for x, y in points]
                sections.append({"z_mm": round(length * fraction, 4),
                                 "points": [[round(x, 5), round(y, 5)]
                                            for x, y in points]})
            features[feature_id] = {
                "id": feature_id, "kind": "loft",
                "parameters": {"sections": sections, "ruled": False},
                "role": "case", "material": "steel", "color": "#c9ced6",
                "note": ("analytic Moonwatch lug lofted through four sections; "
                         "public 42 mm / 47.5 mm / 20 mm envelope"),
                "transform": {
                    "position_mm": [lx * lug_width / 4.0,
                                    side * root_y, 2.72],
                    "rotation_deg": [-90.0 * side, 0.0, 0.0],
                },
            }
        bar_id = "spring_bar" if suffix == "upper" else "spring_bar_2"
        features[bar_id] = {
            "id": bar_id, "kind": "disc",
            "parameters": {"radius_mm": 0.45,
                           "height_mm": lug_width + 0.4},
            "role": "case", "material": "spring", "color": "#8d949c",
            "note": "analytic spring bar spanning the lug width",
            "transform": {
                "position_mm": [-(lug_width + 0.4) / 2.0,
                                side * (lug_to_lug / 2.0 - 1.1), 3.0],
                "rotation_deg": [0.0, 90.0, 0.0],
            },
        }
    return features


def speedmaster_moonwatch(name: str | None = None) -> Spec:
    spec = _research_spec("omega-speedmaster-31030425001001", name)
    spec.set("custom.features", _speedmaster_lug_features(spec),
             tag="inferred",
             note=("analytic B-rep lugs/spring bars from the published 42 mm / "
                   "47.5 mm / 20 mm envelope; not factory CAD"))
    return spec


def nautilus_5711(name: str | None = None) -> Spec:
    return _research_spec("patek-nautilus-5711", name)


def royal_oak_15500(name: str | None = None) -> Spec:
    return _research_spec("ap-royal-oak-15500", name)


# ---------------------------------------------------------------------------
# Original benchmark study (not part of the source-grounded gallery)
# ---------------------------------------------------------------------------
_W16_NOTE = (
    "Original W16-inspired automaton benchmark. This is a presentation and "
    "kinematics study, not a replica of any vehicle or watch, and it is not "
    "affiliated with, authorised by or endorsed by any manufacturer. The "
    "four-bank/sixteen-cylinder layout, firing order, turbo speeds, tourbillon "
    "incline and all internal dimensions are inferred visual parameters. "
    "No logos, trademarks, badges or factory timing data are reproduced. "
    "The crank-slider closure is exact for the generated static pose, but the "
    "meshes are schematic and are not manufacturing, gas-flow or timing "
    "validation."
)


def original_w16_automaton(name: str = "W16 Atelier Automaton") -> Spec:
    """Original parametric W16-inspired automaton, exposed as a benchmark."""
    spec = new_spec(name)
    values = {
        "case.diameter_mm": 50.0,
        "case.thickness_mm": 24.0,
        "case.lug_to_lug_mm": 58.0,
        "case.lug_width_mm": 22.0,
        "case.profile": "round",
        "case.material": "titanium",
        "case.finish": "brushed",
        "case.water_resistance_m": 30,
        "case.crystal": "sapphire",
        "case.crystal_type": "domed",
        "case.crystal_thickness_mm": 1.8,
        "case.crystal_dome_height_mm": 1.0,
        "case.caseback": "screw-down exhibition",
        "case.crown": "screw-down",
        "case.crown_guards": False,
        "case.bezel": "plain",
        "case.crown_diameter_mm": 6.0,
        "case.lug_count": 4,
        "case.lug_style": "curved",
        "case.movement_mounting": "case clamps",
        "dial.diameter_mm": 43.0,
        "dial.thickness_mm": 0.45,
        "dial.color": "black",
        "dial.index_style": "applied batons",
        "dial.lume": True,
        "dial.lume_color": "green",
        "dial.date_window": False,
        "dial.small_seconds": False,
        "dial.minute_track": True,
        "dial.logo_text": "",
        "dial.finish": "guilloche",
        "dial.index_material": "gold",
        "hands.style": "skeleton",
        "hands.hour_length_mm": 13.5,
        "hands.minute_length_mm": 20.5,
        "hands.second_length_mm": 21.0,
        "hands.thickness_mm": 0.30,
        "hands.material": "polished steel",
        "hands.lume": True,
        "hands.stack_height_mm": 1.0,
        "movement.kind": "mechanical",
        "movement.manufacturer": "",
        "movement.base_calibre": "",
        "movement.calibre_id": "",
        "movement.width_mm": 36.0,
        "movement.height_mm": 4.8,
        "movement.beat_rate_bph": 21600,
        "movement.power_reserve_h": 60.0,
        "movement.jewels": 32,
        "movement.winding": "manual",
        "movement.complications": {"w16-automaton": {}},
        "strap.material": "rubber",
        "strap.color": "#12161b",
        "strap.width_mm": 22.0,
        "strap.taper_mm": 2.0,
        "automata.banks": 4,
        "automata.cylinders_per_bank": 4,
        "automata.bank_angles_deg": [45.0, 135.0, 225.0, 315.0],
        "automata.bank_pitch_mm": 7.5,
        "automata.bore_mm": 2.2,
        "automata.stroke_mm": 3.6,
        "automata.crank_radius_mm": 1.8,
        "automata.rod_length_mm": 5.4,
        "automata.crank_phase_deg": 0.0,
        "automata.crank_speed_rpm": 900.0,
        "automata.firing_order":
            "1-9-2-10-3-11-4-12-5-13-6-14-7-15-8-16",
        "automata.turbo_radius_mm": 3.0,
        "automata.turbo_speed_rpm": 120000.0,
        "automata.tourbillon_incline_deg": 35.0,
        "automata.mounting_envelope_mm": 38.0,
        "automata.cylinder_wall_mm": 0.45,
        "automata.piston_length_mm": 1.6,
        "automata.base_thickness_mm": 0.9,
        "automata.bearing_count": 5,
        "automata.bank_support_count": 4,
    }
    for path, value in values.items():
        spec.set(path, value, tag="inferred",
                 note="inferred presentation parameter; not manufacturer data")
    spec.set("meta.mode", "prompt-to-cad", tag="user")
    spec.set("meta.notes", _W16_NOTE, tag="visual_only",
             note="original inferred presentation study")
    spec.set("meta.source_url", "", tag="inferred",
             note="no external source or endorsement")
    return spec


_CHIRON_NOTE = (
    "Independent Bugatti Chiron Tourbillon benchmark. This is an original "
    "presentation study built from publicly published facts: calibre JCAM37, "
    "578 components, 51 jewels, 60-hour power reserve, 21,600 vph, a 30-degree "
    "flying tourbillon, a 55 x 44 mm case, 22 mm thickness, 30 m water "
    "resistance and a 72-piece limited series. The W16-inspired crank-slider "
    "block, twin turbo rotors and suspension springs are independent schematic "
    "geometry, not a replica of the manufacturer's engine or movement. No "
    "affiliation, sponsorship or endorsement is claimed. No "
    "logos, trademarks, badges or factory timing data are reproduced, and "
    "nothing here is manufacturing, gas-flow, combustion or timing validation. "
    "The 55 mm round faceted case is a presentation approximation of the "
    "rectangular Chiron case."
)


def bugatti_chiron_tourbillon(name: str = "Bugatti Chiron Tourbillon") -> Spec:
    """Advanced W16-automaton benchmark with independent suspension detail.

    The engine block, sixteen pistons, crankshaft, connecting rods, twin turbo
    rotors and inclined tourbillon reuse the validated W16 automaton. Four
    analytic coil springs and their seats are authored as canonical B-rep
    feature solids so the suspension detail is real editable CAD, not a texture.
    """
    spec = original_w16_automaton(name)
    values = {
        "case.diameter_mm": 55.0,
        "case.thickness_mm": 22.0,
        "case.lug_to_lug_mm": 55.0,
        "case.lug_width_mm": 22.0,
        # A true rectangular Chiron case needs a non-revolved solid; this
        # benchmark uses the faceted approximation the current case builder
        # supports and states that limit explicitly.
        "case.profile": "faceted",
        "case.facet_count": 8,
        "case.material": "titanium",
        "case.finish": "brushed",
        "case.water_resistance_m": 30,
        "case.caseback": "screw-down exhibition",
        "case.crown": "screw-down",
        "case.bezel": "plain",
        "case.crown_diameter_mm": 6.0,
        "case.lug_style": "curved",
        "case.movement_mounting": "case clamps",
        "dial.diameter_mm": 45.0,
        "dial.thickness_mm": 0.45,
        "dial.color": "black",
        "dial.finish": "guilloche",
        "dial.index_style": "applied batons",
        "dial.index_material": "gold",
        "dial.lume": True,
        "dial.lume_color": "green",
        "hands.style": "skeleton",
        "hands.hour_length_mm": 14.0,
        "hands.minute_length_mm": 21.0,
        "hands.second_length_mm": 21.5,
        "hands.material": "polished steel",
        "movement.kind": "mechanical",
        "movement.manufacturer": "",
        "movement.base_calibre": "JCAM37",
        "movement.calibre_id": "JCAM37",
        "movement.width_mm": 36.0,
        "movement.height_mm": 2.5,
        "movement.beat_rate_bph": 21600,
        "movement.power_reserve_h": 60.0,
        "movement.jewels": 51,
        "movement.winding": "manual",
        "movement.complications": {"w16-automaton": {}},
        "strap.material": "rubber",
        "strap.color": "#12161b",
        "strap.width_mm": 22.0,
        "strap.taper_mm": 2.0,
        "automata.banks": 4,
        "automata.cylinders_per_bank": 4,
        "automata.bank_angles_deg": [45.0, 135.0, 225.0, 315.0],
        "automata.bank_pitch_mm": 8.0,
        "automata.bore_mm": 2.4,
        "automata.stroke_mm": 3.8,
        "automata.crank_radius_mm": 1.9,
        "automata.rod_length_mm": 5.8,
        "automata.crank_speed_rpm": 900.0,
        "automata.turbo_radius_mm": 3.3,
        "automata.turbo_speed_rpm": 140000.0,
        "automata.tourbillon_incline_deg": 30.0,
        "automata.mounting_envelope_mm": 44.0,
        "automata.cylinder_wall_mm": 0.45,
        "automata.piston_length_mm": 1.7,
        "automata.base_thickness_mm": 0.9,
        "automata.bearing_count": 5,
        "automata.bank_support_count": 4,
    }
    for path, value in values.items():
        spec.set(path, value, tag="inferred",
                 note="inferred presentation parameter; not manufacturer data")

    # Resolve the stack once so the springs sit on the real mainplate rather
    # than a hard-coded Z.  The returned spec stays unsolved; this is a probe.
    from .solver import solve as _solve  # noqa: PLC0415 - avoid import cycle

    probe, _ = _solve(spec)
    stack = probe.get("derived.stack") or {}
    spring_z = float(stack.get("z_movement_top") or 3.7) + 0.25
    features: dict[str, dict] = {}
    for suffix, x, y in (("fl", -15.0, 9.0), ("fr", 15.0, 9.0),
                         ("rl", -15.0, -9.0), ("rr", 15.0, -9.0)):
        seat = f"chiron_suspension_seat_{suffix}"
        spring = f"chiron_suspension_spring_{suffix}"
        features[seat] = {
            "id": seat, "kind": "tube",
            "parameters": {"inner_radius_mm": 1.05, "outer_radius_mm": 1.75,
                           "height_mm": 0.45},
            "role": "complication", "material": "steel",
            "color": "#8f959c",
            "note": "independent suspension spring seat; inferred presentation CAD",
            "transform": {"position_mm": [x, y, spring_z]},
        }
        features[spring] = {
            "id": spring, "kind": "spring",
            "parameters": {"radius_mm": 1.35, "wire_radius_mm": 0.16,
                           "height_mm": 7.2, "turns": 5.0},
            "role": "complication", "material": "steel",
            "color": "#c8a24a",
            "note": (f"analytic coil spring anchored to seat {seat}; "
                     "independent schematic suspension detail"),
            "transform": {"position_mm": [x, y, spring_z + 0.45]},
        }
    spec.set("custom.features", features, tag="inferred",
             note="independent analytic suspension CAD; not manufacturer geometry")
    spec.set("meta.mode", "prompt-to-cad", tag="user")
    spec.set("meta.notes", _CHIRON_NOTE, tag="visual_only",
             note="independent benchmark from public facts; no affiliation")
    spec.set("meta.source_url",
             "https://jacobandco.com/timepieces/bugatti-chiron-tourbillon",
             tag="sourced", note="public product page; dimensions and calibre")
    return spec


_ORRERY_NOTE = (
    "Original Celestial Orrery benchmark. This is an original presentation "
    "study authored through the structured custom.parts pipeline; it is not a "
    "replica of any existing watch, and it carries no manufacturer affiliation, "
    "endorsement or factory specification. Planet sizes, orbital radii, gear "
    "ratios and motion rates are inferred visual parameters. The authored "
    "meshes are deterministic presentation geometry, not manufacturing CAD, "
    "astronomical simulation or material certification."
)


def original_celestial_orrery(name: str = "Celestial Orrery") -> Spec:
    """Original complex watch benchmark using runtime-authored custom parts."""
    spec = new_spec(name)
    values = {
        "case.diameter_mm": 44.0,
        "case.thickness_mm": 15.5,
        "case.lug_to_lug_mm": 50.5,
        "case.lug_width_mm": 22.0,
        "case.profile": "round",
        "case.material": "18k rose gold",
        "case.finish": "polished",
        "case.water_resistance_m": 30,
        "case.crystal": "sapphire",
        "case.crystal_type": "domed",
        "case.crystal_thickness_mm": 1.5,
        "case.crystal_dome_height_mm": 1.0,
        "case.caseback": "screw-down exhibition",
        "case.crown": "screw-down",
        "case.crown_guards": False,
        "case.bezel": "plain",
        "case.crown_diameter_mm": 6.2,
        "case.lug_count": 4,
        "case.lug_style": "curved",
        "case.movement_mounting": "case clamps",
        "dial.diameter_mm": 38.0,
        "dial.thickness_mm": 0.40,
        "dial.color": "#0f1620",
        "dial.index_style": "applied batons",
        "dial.lume": True,
        "dial.lume_color": "blue",
        "dial.date_window": False,
        "dial.small_seconds": False,
        "dial.minute_track": True,
        "dial.logo_text": "",
        "dial.finish": "lacquered",
        "dial.index_material": "gold",
        "hands.style": "leaf",
        "hands.hour_length_mm": 11.5,
        "hands.minute_length_mm": 16.5,
        "hands.second_length_mm": 17.0,
        "hands.thickness_mm": 0.28,
        "hands.material": "gold",
        "hands.lume": True,
        "hands.stack_height_mm": 0.9,
        "movement.kind": "mechanical",
        "movement.width_mm": 33.0,
        "movement.height_mm": 5.2,
        "movement.beat_rate_bph": 21600,
        "movement.power_reserve_h": 72.0,
        "movement.jewels": 36,
        "movement.winding": "manual",
        "movement.complications": {},
        "strap.material": "leather",
        "strap.color": "#2b1a14",
        "strap.width_mm": 22.0,
        "strap.taper_mm": 2.0,
    }
    for path, value in values.items():
        spec.set(path, value, tag="inferred",
                 note="original inferred presentation parameter")
    custom_parts = {
        "orrery_sun": {
            "id": "orrery_sun", "label": "Sun", "primitive": "sphere",
            "role": "custom", "material": "gold", "color": "#e0c068",
            "finish": "polished", "position_mm": [0.0, 0.0, 0.0],
            "z_anchor": "z_dial_top", "z_offset_mm": 0.10,
            "parameters": {"radius_mm": 1.2},
            "motion": {"kind": "rotate", "axis": [0.0, 0.0, 1.0],
                       "rate_deg_s": 4.0},
            "provenance_tag": "inferred",
            "note": "Original inferred orrery sun; presentation only.",
        },
        "orrery_orbit_ring": {
            "id": "orrery_orbit_ring", "label": "Orbit Ring",
            "primitive": "tube", "role": "custom", "material": "brass",
            "color": "#d8bd6a", "finish": "polished",
            "position_mm": [0.0, 0.0, 0.0],
            "z_anchor": "z_dial_top", "z_offset_mm": 0.20,
            "parameters": {"inner_radius_mm": 8.8, "outer_radius_mm": 9.2,
                           "height_mm": 0.25},
            "provenance_tag": "inferred",
            "note": "Original inferred orbital track; presentation only.",
        },
        "orrery_planet_mercury": {
            "id": "orrery_planet_mercury", "label": "Mercury",
            "primitive": "sphere", "role": "custom", "material": "steel",
            "color": "#b8bec6", "finish": "polished",
            "position_mm": [9.0, 0.0, 0.0],
            "z_anchor": "z_dial_top", "z_offset_mm": 0.45,
            "parameters": {"radius_mm": 0.55},
            "motion": {"kind": "rotate", "axis": [0.0, 0.0, 1.0],
                       "rate_deg_s": 18.0, "phase_deg": 30.0},
            "provenance_tag": "inferred",
            "note": "Original inferred planet marker; presentation only.",
        },
        "orrery_planet_earth": {
            "id": "orrery_planet_earth", "label": "Earth",
            "primitive": "sphere", "role": "custom", "material": "ceramic",
            "color": "#2f6ea8", "finish": "polished",
            "position_mm": [0.0, 9.0, 0.0],
            "z_anchor": "z_dial_top", "z_offset_mm": 0.50,
            "parameters": {"radius_mm": 0.85},
            "motion": {"kind": "rotate", "axis": [0.0, 0.0, 1.0],
                       "rate_deg_s": 12.0, "phase_deg": 120.0},
            "provenance_tag": "inferred",
            "note": "Original inferred planet marker; presentation only.",
        },
        "orrery_planet_mars": {
            "id": "orrery_planet_mars", "label": "Mars",
            "primitive": "sphere", "role": "custom", "material": "bronze",
            "color": "#a05a3a", "finish": "polished",
            "position_mm": [-9.0, 0.0, 0.0],
            "z_anchor": "z_dial_top", "z_offset_mm": 0.45,
            "parameters": {"radius_mm": 0.70},
            "motion": {"kind": "rotate", "axis": [0.0, 0.0, 1.0],
                       "rate_deg_s": 9.0, "phase_deg": 220.0},
            "provenance_tag": "inferred",
            "note": "Original inferred planet marker; presentation only.",
        },
        "orrery_carrier": {
            "id": "orrery_carrier", "label": "Planet Carrier",
            "primitive": "disc", "role": "custom", "material": "brass",
            "color": "#c8a24a", "finish": "brushed",
            "position_mm": [0.0, 0.0, 0.0],
            "z_anchor": "z_dial_top", "z_offset_mm": 0.10,
            "parameters": {"radius_mm": 10.2, "height_mm": 0.18},
            "motion": {"kind": "rotate", "axis": [0.0, 0.0, 1.0],
                       "rate_deg_s": 6.0},
            "provenance_tag": "inferred",
            "note": "Original inferred carrier plate; presentation only.",
        },
    }
    spec.set("custom.parts", custom_parts, tag="inferred",
             note="original authored orrery parts; presentation only")
    spec.set("meta.mode", "prompt-to-cad", tag="user")
    spec.set("meta.notes", _ORRERY_NOTE, tag="visual_only",
             note="original inferred presentation study")
    spec.set("meta.source_url", "", tag="inferred",
             note="no external source or endorsement")
    return spec


BENCHMARK_BUILDERS = {
    "original-w16-automaton": original_w16_automaton,
    "original-celestial-orrery": original_celestial_orrery,
    "bugatti-chiron-tourbillon": bugatti_chiron_tourbillon,
}

BUILDERS = {
    "jacob-opera-vantara": opera_vantara,
    "jacob-opera-godfather": opera_godfather,
    "omega-speedmaster-31030425001001": speedmaster_moonwatch,
    "patek-nautilus-5711": nautilus_5711,
    "ap-royal-oak-15500": royal_oak_15500,
}

DEFAULT_STARTER = "jacob-opera-vantara"

# Old user-facing names are retained as restore/build aliases so saved links and
# tests do not break, but they are no longer offered as generic starter designs.
LEGACY_BUILDERS = {}


def integrated_luxury(name: str = "Aurelian 42") -> Spec:
    """Compatibility design retained for saved links; not in the catalogue."""
    return _spec(name, {
        "case.thickness_mm": 10.8, "case.lug_to_lug_mm": 49.0,
        "case.lug_width_mm": 22.0, "case.finish": "brushed",
        "case.water_resistance_m": 100, "case.caseback": "screw-down exhibition",
        "dial.diameter_mm": 35.5, "dial.color": "#173a5e",
        "dial.finish": "guilloche", "dial.index_material": "gold",
        "strap.material": "steel bracelet", "strap.width_mm": 22.0,
    })


def geometric_luxury(name: str = "Meridian Geometric") -> Spec:
    """Compatibility design retained for saved links; not in the catalogue."""
    return _spec(name, {
        "case.thickness_mm": 11.2, "case.lug_to_lug_mm": 50.0,
        "case.lug_width_mm": 24.0, "case.finish": "brushed",
        "case.profile": "faceted", "case.facet_count": 8,
        "case.water_resistance_m": 100, "case.bezel": "coin-edge",
        "dial.diameter_mm": 35.5, "dial.color": "#1b1e24",
        "dial.finish": "guilloche", "dial.index_style": "applied numerals",
        "dial.index_material": "gold", "strap.material": "steel bracelet",
        "strap.width_mm": 24.0,
    })


def professional_diver(name: str = "Abyss Professional") -> Spec:
    """Compatibility design retained for saved links; not in the catalogue."""
    return _spec(name, {
        "case.thickness_mm": 13.0, "case.lug_to_lug_mm": 48.0,
        "case.water_resistance_m": 300, "case.caseback": "screw-down",
        "case.crown": "screw-down", "case.bezel": "dive",
        "dial.color": "black", "dial.lume_color": "blue",
        "strap.material": "rubber", "strap.color": "#12161b",
    })


LEGACY_BUILDERS = {
    "integrated-luxury": integrated_luxury,
    "geometric-luxury": geometric_luxury,
    "professional-diver": professional_diver,
}

# Every id `build_starter` accepts.  The source-grounded gallery and the
# original benchmark stay separately addressable so the five-starter gallery
# remains stable while the automaton is still a first-class buildable design.
ALL_BUILDERS = {**BUILDERS, **BENCHMARK_BUILDERS, **LEGACY_BUILDERS}

# Human-facing catalogue.  Summaries are read from the built specs so the gallery
# cannot drift away from the real design.
_STARTER_META = {
    "jacob-opera-vantara": {
        "tagline": "Jacob & Co. · research study",
        "description": ("49 mm Vantara study with a tall domed sapphire, camo-set case "
                        "flanks and bezel, 12 o'clock time subdial, 6 o'clock triple-axis "
                        "tourbillon, twin tilted music barrels and a volumetric throne/piano/"
                        "lion/tiger scene."),
        "tags": ["49 mm", "Green camo", "Tourbillon at 6", "Music box"],
        "prompt": ("Start from the publicly documented Jacob & Co. Opera Vantara: "
                   "49 mm green camo case/dial, 12 o'clock subdial, 6 o'clock triple-axis "
                   "flying tourbillon, twin 20° tilted music barrels, green strap. "
                   "Do not invent unpublished specifications."),
    },
    "jacob-opera-godfather": {
        "tagline": "Jacob & Co. · documented reference",
        "description": ("Official 49 mm rose-gold Opera Godfather data with a "
                        "schematic 658-component platform, tourbillon and music box."),
        "tags": ["OP110.40.AG.AA.A", "JCFM04", "49 mm", "Music box"],
        "prompt": ("Start from the official Jacob & Co. Opera Godfather "
                   "OP110.40.AG.AA.A specifications."),
    },
    "omega-speedmaster-31030425001001": {
        "tagline": "OMEGA · product sheet",
        "description": ("42 mm steel Moonwatch with Hesalite crystal, calibre 3861 "
                        "and a schematic chronograph module."),
        "tags": ["310.30.42.50.01.001", "3861", "Chronograph", "50 m"],
        "prompt": ("Start from OMEGA Speedmaster Moonwatch reference "
                   "310.30.42.50.01.001 using only the official product sheet."),
    },
    "patek-nautilus-5711": {
        "tagline": "Patek Philippe · reference family",
        "description": ("Olive-green Nautilus 5711/1A-014 study with 120 m steel "
                        "case and family-level case dimensions from the 5711/1P sheet."),
        "tags": ["5711/1A-014", "Olive green", "120 m", "Family evidence"],
        "prompt": ("Start from the Patek Philippe Nautilus 5711/1A-014 with an "
                   "olive green sunburst dial; mark family-derived dimensions."),
    },
    "ap-royal-oak-15500": {
        "tagline": "Audemars Piguet · official reference",
        "description": ("41 mm steel Royal Oak with blue dial, calibre 4302 and an "
                        "eight-facet case approximation of the octagonal silhouette."),
        "tags": ["15500ST", "4302", "41 mm", "Faceted approximation"],
        "prompt": ("Start from Audemars Piguet Royal Oak 15500ST.OO.1220ST.01 "
                   "using only official published dimensions."),
    },
}


def starter_ids() -> list[str]:
    return list(BUILDERS)


def benchmark_ids() -> list[str]:
    return list(BENCHMARK_BUILDERS)


def build_starter(starter_id: str, name: str | None = None) -> Spec:
    """Build one starter spec, including benchmarks and legacy aliases."""
    key = str(starter_id or "").strip()
    builder = (BUILDERS.get(key) or BENCHMARK_BUILDERS.get(key)
               or LEGACY_BUILDERS.get(key))
    if builder is None:
        raise KeyError(f"unknown starter {key!r}")
    return builder(name) if name else builder()


def _summary(spec: Spec) -> dict:
    return {
        "diameter_mm": spec.get("case.diameter_mm"),
        "thickness_mm": spec.get("case.thickness_mm"),
        "lug_to_lug_mm": spec.get("case.lug_to_lug_mm"),
        "material": spec.get("case.material"),
        "finish": spec.get("case.finish"),
        "profile": spec.get("case.profile"),
        "facet_count": spec.get("case.facet_count"),
        "bezel": spec.get("case.bezel"),
        "water_resistance_m": spec.get("case.water_resistance_m"),
        "dial_color": spec.get("dial.color"),
        "dial_finish": spec.get("dial.finish"),
        "index_style": spec.get("dial.index_style"),
        "hands_style": spec.get("hands.style"),
        "strap": spec.get("strap.material"),
        "movement": spec.get("movement.kind"),
        "complications": sorted((spec.get("movement.complications") or {}).keys()),
    }


def starter_catalog() -> list[dict]:
    """Lightweight, source-grounded catalogue for the gallery and new designs."""
    out = []
    for starter_id in starter_ids():
        meta = _STARTER_META[starter_id]
        profile = PROFILES[starter_id]
        spec = build_starter(starter_id)
        out.append({
            "id": starter_id,
            "model_id": starter_id,
            "brand": profile["brand"],
            "reference": profile["reference"],
            "name": spec.get("meta.name") or profile["name"],
            "tagline": meta["tagline"],
            "description": meta["description"],
            "tags": list(meta["tags"]),
            "prompt": meta["prompt"],
            "default": starter_id == DEFAULT_STARTER,
            "source_ids": profile["source_ids"],
            "source_url": spec.get("meta.source_url") or "",
            "limitations": profile["limitations"],
            "distinguisher": profile["distinguisher"],
            "conflicts": [
                row for row in profile["parameters"] if row.get("conflicts")],
            "inferred_fields": list(_INFERRED_EXTRAS.get(starter_id, {})),
            "summary": _summary(spec),
        })
    return out


_BENCHMARK_META = {
    "original-w16-automaton": {
        "description": (
            "Parametric W16-inspired automaton with sixteen crank-slider "
            "pistons, twin turbo rotors and an inclined tourbillon."),
        "tags": ["W16", "16 cylinders", "Twin turbo", "Inclined tourbillon"],
        "prompt": (
            "Build the original parametric W16-inspired automaton benchmark "
            "from canonical automata.* parameters. Treat every dimension and "
            "motion as inferred presentation data, not manufacturer data."),
        "limitations": [
            "Original presentation study; no manufacturer affiliation, "
            "sponsorship or endorsement.",
            "Schematic crank-slider, turbo and tourbillon kinematics; no "
            "gas-flow, combustion, timing or manufacturing validation.",
            "No logos, trademarks or badges are reproduced.",
        ],
        "distinguisher": "Parametric four-bank W16 crank-slider assembly",
    },
    "original-celestial-orrery": {
        "description": (
            "Original celestial orrery authored entirely through the structured "
            "custom.parts pipeline: orbiting planets, brass carrier and geared "
            "rings with presentation-only motion."),
        "tags": ["Orrery", "Custom parts", "Orbital motion", "Original"],
        "prompt": (
            "Build the original Celestial Orrery benchmark from validated "
            "custom.parts records. Treat all geometry and motion as inferred "
            "presentation data, not factory or astronomical specifications."),
        "limitations": [
            "Original presentation study; no manufacturer affiliation or endorsement.",
            "Authored deterministic meshes are not boolean CAD or manufacturing data.",
            "Orbital rates are visual inference, not astronomical or mechanical timing.",
            "No logos, trademarks or badges are reproduced.",
        ],
        "distinguisher": "Structured custom.parts orrery assembly",
    },
    "bugatti-chiron-tourbillon": {
        "brand": "Bugatti",
        "reference": "Chiron Tourbillon",
        "description": (
            "Advanced automaton benchmark built on the W16 crank-slider block: "
            "sixteen pistons, crankshaft and rods, twin turbo rotors, a "
            "30-degree inclined tourbillon and four analytic suspension coil "
            "springs authored as editable B-rep features."),
        "tags": ["JCAM37", "W16", "578 components", "30° tourbillon",
                 "Suspension springs"],
        "prompt": (
            "Build the Bugatti Chiron Tourbillon benchmark from the publicly "
            "documented JCAM37 facts: 55 x 44 mm case, 22 mm thickness, 30 m, "
            "578 components, 51 jewels, 60-hour reserve, 21,600 vph and a "
            "30-degree flying tourbillon. Use independent schematic engine, "
            "turbo and suspension geometry only."),
        "limitations": [
            "Independent presentation study; no manufacturer affiliation, "
            "sponsorship or endorsement.",
            "W16 engine, turbo and suspension geometry are schematic and are "
            "not manufacturing, gas-flow, combustion or timing validation.",
            "The round faceted 55 mm case approximates the rectangular Chiron "
            "case; the true case shape needs a non-revolved solid.",
            "No logos, trademarks, badges or factory timing data are reproduced.",
        ],
        "distinguisher": "Chiron benchmark with analytic suspension springs",
        "source_url": "https://jacobandco.com/timepieces/bugatti-chiron-tourbillon",
    },
}


def benchmark_catalog() -> list[dict]:
    """Catalogue rows for original benchmark studies, separate from sources."""
    out = []
    for starter_id in benchmark_ids():
        spec = build_starter(starter_id)
        meta = _BENCHMARK_META[starter_id]
        inferred = sorted(
            path for path, row in spec.provenance.items()
            if row.get("tag") in ("inferred", "visual_only"))
        out.append({
            "id": starter_id,
            "model_id": starter_id,
            "brand": meta.get("brand", "Original benchmark"),
            "reference": meta.get("reference", "presentation study"),
            "name": spec.get("meta.name"),
            "tagline": meta.get("tagline", "Original · inference study"),
            "description": meta["description"],
            "tags": list(meta["tags"]),
            "prompt": meta["prompt"],
            "default": False,
            "source_ids": list(meta.get("source_ids", [])),
            "source_url": meta.get("source_url", ""),
            "limitations": list(meta["limitations"]),
            "distinguisher": meta["distinguisher"],
            "conflicts": [],
            "inferred_fields": inferred,
            "summary": _summary(spec),
        })
    return out
