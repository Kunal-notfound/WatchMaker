"""Original starter designs built from the canonical parametric schema.

These are *not* frontend mock-ups.  Each starter is a complete :class:`Spec`
that goes through the same solver, geometry builders and verifier as any other
design.  They exist so the studio opens on a considered watch rather than a
bare default, and so the design library can offer a small curated collection.

The geometry kernel is deliberately honest about what it can express: the case
is a turned profile with applied bezel detail, so the "integrated" and
"geometric" starters use real bracelet links, faceted case flanks, bezel
ridges and applied dial furniture rather than pretending to build an arbitrary
octagonal solid.  The catalogue describes those approximations instead of
hiding them.
"""

from __future__ import annotations

from .schema import Spec, new_spec

# Shared, solver-friendly core.  The movement is a 28 mm automatic with a
# 48 h reserve; that combination clears the barrel-envelope and power-budget
# checks in ``verify`` for every starter below.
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
        spec.set(path, value, tag="user", note="starter design")
    if notes:
        spec.set("meta.notes", notes, tag="user", note="starter design")
    return spec


def integrated_luxury(name: str = "Aurelian 42") -> Spec:
    """The flagship: a blue-dial integrated-bracelet sports watch."""
    return _spec(name, {
        "case.thickness_mm": 10.8,
        "case.lug_to_lug_mm": 49.0,
        "case.lug_width_mm": 22.0,
        "case.finish": "brushed",
        "case.water_resistance_m": 100,
        "case.caseback": "screw-down exhibition",
        "case.crown": "push",
        "case.bezel": "plain",
        "dial.diameter_mm": 35.5,
        "dial.color": "#173a5e",
        "dial.index_style": "applied batons",
        "dial.lume_color": "cream",
        "dial.finish": "guilloche",
        "dial.index_material": "gold",
        "hands.style": "baton",
        "hands.hour_length_mm": 12.5,
        "hands.minute_length_mm": 17.0,
        "hands.second_length_mm": 17.4,
        "strap.material": "steel bracelet",
        "strap.width_mm": 22.0,
        "strap.taper_mm": 2.0,
    }, notes=("Integrated-bracelet sports watch. Deep blue guilloché dial, "
              "applied gold batons, polished baton hands, exhibition caseback "
              "and tapered steel bracelet with individual links."))


def geometric_luxury(name: str = "Meridian Geometric") -> Spec:
    """A bolder geometric sports watch with a ridged (coin-edge) bezel."""
    return _spec(name, {
        "case.thickness_mm": 11.2,
        "case.lug_to_lug_mm": 50.0,
        "case.lug_width_mm": 24.0,
        "case.finish": "brushed",
        "case.water_resistance_m": 100,
        "case.caseback": "screw-down exhibition",
        "case.crown": "push",
        "case.bezel": "coin-edge",
        "dial.diameter_mm": 35.5,
        "dial.color": "#1b1e24",
        "dial.index_style": "applied numerals",
        "dial.lume_color": "cream",
        "dial.finish": "guilloche",
        "dial.index_material": "gold",
        "hands.style": "baton",
        "hands.hour_length_mm": 12.0,
        "hands.minute_length_mm": 16.5,
        "hands.second_length_mm": 17.0,
        "strap.material": "steel bracelet",
        "strap.width_mm": 24.0,
        "strap.taper_mm": 2.0,
    }, notes=("Geometric luxury sports watch. Exposed ridged bezel, applied "
              "gold numerals on a dark textured dial, and a wide integrated "
              "steel bracelet. The kernel approximates the octagonal silhouette "
              "with a ridged turned bezel and faceted case flank."))


def professional_diver(name: str = "Abyss Professional") -> Spec:
    """A 300 m dive watch with a rotating bezel and a rubber strap."""
    return _spec(name, {
        "case.thickness_mm": 13.0,
        "case.lug_to_lug_mm": 48.0,
        "case.lug_width_mm": 20.0,
        "case.finish": "brushed",
        "case.water_resistance_m": 300,
        "case.caseback": "screw-down",
        "case.crown": "screw-down",
        "case.bezel": "dive",
        "dial.diameter_mm": 32.0,
        "dial.color": "black",
        "dial.index_style": "applied batons",
        "dial.lume_color": "blue",
        "dial.finish": "matte",
        "dial.index_material": "polished steel",
        "hands.style": "baton",
        "hands.hour_length_mm": 10.0,
        "hands.minute_length_mm": 14.5,
        "hands.second_length_mm": 15.0,
        "strap.material": "rubber",
        "strap.color": "#12161b",
        "strap.width_mm": 20.0,
        "strap.taper_mm": 2.0,
    }, notes=("Professional diver. Unidirectional dive bezel, high-contrast "
              "matte dial with blue lume, screw-down crown and caseback, and a "
              "sport rubber strap."))


BUILDERS = {
    "integrated-luxury": integrated_luxury,
    "geometric-luxury": geometric_luxury,
    "professional-diver": professional_diver,
}

DEFAULT_STARTER = "integrated-luxury"

# Human-facing catalogue.  The summaries are read from the built spec so the
# gallery cannot drift away from the real design.
_STARTER_META = {
    "integrated-luxury": {
        "name": "Aurelian 42",
        "tagline": "Integrated luxury sports",
        "description": "Blue guilloché dial, applied gold batons, exhibition "
                       "caseback and a tapered integrated steel bracelet.",
        "tags": ["Integrated bracelet", "Blue dial", "Automatic"],
        "prompt": "Start from an integrated-bracelet luxury sports watch with a "
                  "deep blue textured dial, applied gold indices and polished hands.",
    },
    "geometric-luxury": {
        "name": "Meridian Geometric",
        "tagline": "Geometric luxury sports",
        "description": "Ridged bezel, applied gold numerals and a wide "
                       "integrated bracelet with exposed geometric detailing.",
        "tags": ["Ridged bezel", "Applied numerals", "Automatic"],
        "prompt": "Start from a geometric luxury sports watch with a ridged bezel, "
                  "dark textured dial and applied gold numerals.",
    },
    "professional-diver": {
        "name": "Abyss Professional",
        "tagline": "Professional diver",
        "description": "300 m dive watch with a rotating bezel, blue lume and a "
                       "screw-down crown on a sport rubber strap.",
        "tags": ["300 m", "Dive bezel", "Rubber strap"],
        "prompt": "Start from a 300 m professional dive watch with a rotating "
                  "bezel, matte black dial and blue lume.",
    },
}


def starter_ids() -> list[str]:
    return list(BUILDERS)


def build_starter(starter_id: str, name: str | None = None) -> Spec:
    """Build one starter spec.  Raises ``KeyError`` for an unknown id."""
    key = str(starter_id or "").strip()
    builder = BUILDERS.get(key)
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
    """Lightweight catalogue for the gallery and the new-design flow."""
    out = []
    for starter_id in starter_ids():
        meta = _STARTER_META[starter_id]
        spec = build_starter(starter_id)
        out.append({
            "id": starter_id,
            "name": spec.get("meta.name") or meta["name"],
            "tagline": meta["tagline"],
            "description": meta["description"],
            "tags": list(meta["tags"]),
            "prompt": meta["prompt"],
            "default": starter_id == DEFAULT_STARTER,
            "summary": _summary(spec),
        })
    return out
