"""Source-grounded watch identity and parameter research.

This module resolves a natural-language watch name, brand or reference into a
specific model and gathers parameters with explicit provenance.  It is a
research layer, not a geometry engine: every returned value keeps its source
URL, quote, retrieval timestamp, accuracy status and uncertainty.  Values that
are not published stay ``unknown``.  Conflicting publications stay visible and
are never averaged or silently selected.

The adapter boundary is replaceable.  The curated catalogue works offline; a
configured web-search adapter can add live results, and callers may register
another adapter without changing the API or the canonical document.
"""

from __future__ import annotations

import copy
import json
import re
import time
from typing import Any, Callable, Iterable

from .schema import FIELDS

RESEARCH_SCHEMA_VERSION = 1

DOCUMENTED = "documented"
OBSERVED = "observed"
ESTIMATED = "estimated"
INFERRED = "inferred"
UNKNOWN = "unknown"
ACCURACY_STATUSES = (DOCUMENTED, OBSERVED, ESTIMATED, INFERRED, UNKNOWN)

_EXACT_CLAIM_RE = re.compile(
    r"\b(exact(ly)?\s+(model|id|match)|definitely|guaranteed|certain(ly)?\s+is)\b",
    re.IGNORECASE,
)


class ResearchError(ValueError):
    """Raised when a research record is incomplete or unsafe."""


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _text(value: Any, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit]


def _confidence(value: Any, *, cap: float = 0.95) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = 0.5
    if number != number or number in (float("inf"), float("-inf")):
        number = 0.5
    return round(max(0.0, min(cap, number)), 4)


def source(source_id: str, title: str, url: str, publisher: str,
           *, quote: str = "", retrieved_at: str = "", kind: str = "publication",
           official: bool = False) -> dict:
    """Build one citable evidence record."""
    if not url.startswith(("http://", "https://")):
        raise ResearchError("a source needs a public http(s) URL")
    return {
        "id": source_id,
        "title": _text(title, 240),
        "url": url,
        "publisher": _text(publisher, 160),
        "kind": kind,
        "official": bool(official),
        "quote": _text(quote, 600),
        "retrieved_at": retrieved_at or _now(),
    }


def parameter(path: str, value: Any, status: str, sources: Iterable[str],
              *, confidence: float = 0.8, quote: str = "", uncertainty: str = "",
              conflicts: Iterable[dict] = ()) -> dict:
    """Build one provenance-bearing parameter record."""
    if status not in ACCURACY_STATUSES:
        raise ResearchError(f"unsupported accuracy status {status!r}")
    if path not in FIELDS:
        raise ResearchError(f"unknown canonical field {path!r}")
    refs = list(dict.fromkeys(str(item) for item in sources or []))
    if status in (DOCUMENTED, OBSERVED) and not refs:
        raise ResearchError("a documented value needs at least one source")
    return {
        "path": path,
        "value": value,
        "status": status,
        "confidence": _confidence(confidence, cap=0.95),
        "sources": refs,
        "quote": _text(quote, 600),
        "uncertainty": _text(uncertainty, 400),
        "conflicts": [dict(item) for item in conflicts or []],
        "can_mutate_spec": False,
    }


def conflict(values: list[Any], sources: Iterable[str], note: str) -> dict:
    return {
        "values": values,
        "sources": list(dict.fromkeys(str(item) for item in sources or [])),
        "note": _text(note, 400),
        "resolved": False,
    }


# ---------------------------------------------------------------------------
# Curated evidence.  Quotes below were read from the cited pages; no logo,
# artwork, endorsement or internal geometry is reproduced.
# ---------------------------------------------------------------------------
_RETRIEVED = "2026-11-28T00:00:00Z"

SOURCES: dict[str, dict] = {
    "jacob_vantara_outlook": source(
        "jacob_vantara_outlook",
        "Opera Vantara Green Camo Watch: A Closer Look",
        "https://luxe.outlookindia.com/watches-jewellery/watches/opera-vantara-green-camo-watch-a-closer-look-at-this-exclusive-timepiece-from-jacob-co",
        "Outlook Luxe", retrieved_at=_RETRIEVED,
        quote=("The new timepiece comes on an 49mm case ... 397 stones totaling "
               "21.98k ... Powering the watch is calibre JCFM0F, a hand-wound "
               "movement with a 50-hour power reserve.")),
    "jacob_vantara_luxurylaunches": source(
        "jacob_vantara_luxurylaunches",
        "Opera Vantara Green Camo",
        "https://luxurylaunches.com/watches/jacob-and-co-vantara-01222026.php",
        "Luxury Launches", retrieved_at=_RETRIEVED,
        quote=("The 49 mm rose gold case ... 397 stones, weighing 21.98 carats "
               "in all ... central triple-axis flying tourbillon ... twin music "
               "box barrels.")),
    "jacob_vantara_debonar": source(
        "jacob_vantara_debonar",
        "Jacob & Co. Unveils Opera Vantara",
        "https://debonarwatches.com/blogs/watches/a-timepiece-fit-for-legacy-the-watch-dedicated-to-anant-ambani",
        "Debonar Watches", retrieved_at=_RETRIEVED,
        quote=("Calibre JCFM04 (Manual winding); 18K White Gold (49mm); "
               "Triple-axis flying tourbillon; Music box mechanism; 50 Hours.")),
    "jacob_godfather_official": source(
        "jacob_godfather_official", "Opera Godfather",
        "https://jacobandco.com/timepieces/opera-godfather",
        "Jacob & Co.", retrieved_at=_RETRIEVED, official=True,
        quote=("Item number OP110.40.AG.AA.A. Caliber JCFM04, hand-wound, 658 "
               "components, 50-hour power reserve, 21'600 vph. Case 49 mm, "
               "height 20 mm, 18K rose gold, 30 m. Triple-axis flying tourbillon "
               "and music box. Alligator leather strap.")),
    "omega_speedmaster_pdf": source(
        "omega_speedmaster_pdf", "Speedmaster Moonwatch Professional product sheet",
        "https://www.omegawatches.com/media/pdf/watches/product-sheet/gb/en-gb/31030425001001-en-gb.pdf",
        "OMEGA", retrieved_at=_RETRIEVED, official=True, kind="product sheet",
        quote=("Reference 310.30.42.50.01.001. Calibre 3861, manual winding, "
               "50 hours. Case diameter 42 mm, thickness 13.54 mm, lug to lug "
               "47.50 mm, 5 bar. Steel bracelet, black dial.")),
    "patek_nautilus_2021": source(
        "patek_nautilus_2021", "New Nautilus models",
        "https://static.patek.com/pdf/pressreleases/en/2021_PatekPhilippe_New_Nautilus_Models.pdf",
        "Patek Philippe", retrieved_at=_RETRIEVED, official=True, kind="press release",
        quote=("Ref. 5711/1A-014 with an olive green sunburst dial. Water "
               "resistant to 120 metres, self-winding calibre 26-330 S C, "
               "sapphire-crystal case back, satin-brushed and polished steel.")),
    "patek_nautilus_anniversary": source(
        "patek_nautilus_anniversary", "Nautilus 40th Anniversary technical data",
        "https://static.patek.com/pdf/pressreleases/en/2016_PatekPhilippe_Nautilus_40th_Anniversary.pdf",
        "Patek Philippe", retrieved_at=_RETRIEVED, official=True, kind="press release",
        quote=("Nautilus Ref. 5711/1P: diameter 40.00 mm, lug to lug 44.00 mm, "
               "height 8.3 mm, calibre 324 S C, 28,800 semi-oscillations per hour, "
               "35 to 45 hours, water resistant to 120 m.")),
    "ap_royal_oak_official": source(
        "ap_royal_oak_official", "Royal Oak 15500ST.OO.1220ST.01",
        "https://www.audemarspiguet.com/us/en/watch-collection/royal-oak/15500ST.OO.1220ST.01",
        "Audemars Piguet", retrieved_at=_RETRIEVED, official=True,
        quote=("Ref. 15500ST.OO.1220ST.01. 41 mm, 10.5 mm, 50 m. Blue Grande "
               "Tapisserie dial, white gold applied hour-markers. Calibre 4302, "
               "32 jewels, selfwinding, 70 h, 28,800 vph, 257 parts, 4.9 mm.")),
}


def _profile(model_id: str, brand: str, name: str, reference: str,
             aliases: Iterable[str], source_ids: Iterable[str],
             parameters: list[dict], *, summary: str = "", limitations: str = "",
             mechanism: list[dict] | None = None, distinguisher: str = "") -> dict:
    return {
        "schema_version": RESEARCH_SCHEMA_VERSION,
        "model_id": model_id,
        "brand": brand,
        "name": name,
        "reference": reference,
        "aliases": list(dict.fromkeys(aliases)),
        "source_ids": list(dict.fromkeys(source_ids)),
        "summary": _text(summary, 600),
        "limitations": _text(limitations, 600) or (
            "This is a parametric design study, not manufacturer CAD. No logos, "
            "licensed artwork or brand endorsement are reproduced."),
        "distinguisher": _text(distinguisher, 400) or (
            "Generated geometry is an original, editable approximation. It must "
            "not be represented as an authentic or exact factory model."),
        "parameters": parameters,
        "mechanism_facts": list(mechanism or []),
    }


PROFILES: dict[str, dict] = {
    "jacob-opera-vantara": _profile(
        "jacob-opera-vantara", "Jacob & Co.", "Opera Vantara Green Camo",
        "one-off; no public reference number",
        ["opera vantara", "vantara green camo", "opera vantara green camo"],
        ["jacob_vantara_outlook", "jacob_vantara_luxurylaunches",
         "jacob_vantara_debonar"],
        [
            parameter("case.diameter_mm", 49.0, DOCUMENTED,
                      ["jacob_vantara_outlook", "jacob_vantara_luxurylaunches",
                       "jacob_vantara_debonar"], confidence=0.9,
                      quote="49 mm case", uncertainty="Both publications agree."),
            parameter("case.material", "18k rose gold", DOCUMENTED,
                      ["jacob_vantara_luxurylaunches"], confidence=0.55,
                      quote="49 mm rose gold case",
                      uncertainty="A third source reports white gold.",
                      conflicts=[conflict(["18k rose gold", "white gold"],
                                          ["jacob_vantara_luxurylaunches",
                                           "jacob_vantara_debonar"],
                                          "Case metal conflicts; do not apply automatically.")]),
            parameter("dial.color", "green", DOCUMENTED,
                      ["jacob_vantara_outlook", "jacob_vantara_luxurylaunches"],
                      confidence=0.85, quote="green camouflage gemstone motif"),
            parameter("dial.finish", "lacquered", INFERRED,
                      ["jacob_vantara_luxurylaunches"], confidence=0.35,
                      uncertainty="Only the gem-set camouflage motif is documented; "
                                  "the canonical finish enum is an approximation."),
            parameter("movement.calibre_id", "JCFM0F", DOCUMENTED,
                      ["jacob_vantara_outlook"], confidence=0.55,
                      quote="Calibre JCFM0F, a hand-wound movement",
                      uncertainty="Another source reports JCFM04.",
                      conflicts=[conflict(["JCFM0F", "JCFM04"],
                                          ["jacob_vantara_outlook",
                                           "jacob_vantara_debonar"],
                                          "Calibre designation conflicts across publications.")]),
            parameter("movement.winding", "manual", DOCUMENTED,
                      ["jacob_vantara_outlook", "jacob_vantara_debonar"],
                      confidence=0.9, quote="hand-wound movement"),
            parameter("movement.power_reserve_h", 50.0, DOCUMENTED,
                      ["jacob_vantara_outlook", "jacob_vantara_debonar"],
                      confidence=0.9, quote="50-hour power reserve"),
            parameter("movement.beat_rate_bph", 21600, INFERRED,
                      ["jacob_godfather_official"], confidence=0.35,
                      uncertainty="Inherited as an Opera-platform hypothesis, not a "
                                  "published Vantara specification."),
            parameter("strap.material", "leather", DOCUMENTED,
                      ["jacob_vantara_outlook", "jacob_vantara_debonar"],
                      confidence=0.85, quote="green leather strap / green alligator leather"),
            parameter("meta.source_url", SOURCES["jacob_vantara_luxurylaunches"]["url"],
                      DOCUMENTED, ["jacob_vantara_luxurylaunches"], confidence=0.8),
        ],
        summary=("A one-off Opera-platform piece with a 49 mm gem-set green "
                 "camouflage case and dial, a central triple-axis flying tourbillon "
                 "and a music-box mechanism. Calibre and case-metal reporting conflicts "
                 "between reputable publications."),
        limitations=("The private figurine, animal sculpture and gem setting are not "
                     "reproduced. Internal movement geometry is not published; the "
                     "Opera Godfather calibre must not be assumed identical."),
        mechanism=[
            {"feature": "triple-axis flying tourbillon", "status": DOCUMENTED,
             "sources": ["jacob_vantara_luxurylaunches", "jacob_vantara_outlook"]},
            {"feature": "music box with twin barrels", "status": DOCUMENTED,
             "sources": ["jacob_vantara_luxurylaunches"]},
            {"feature": "rotating scene carrier", "status": DOCUMENTED,
             "sources": ["jacob_vantara_outlook"]},
            {"feature": "upright off-centre hour/minute dial via differential",
             "status": INFERRED, "sources": ["jacob_vantara_outlook"],
             "uncertainty": "Behaviour is described; the differential layout is not."},
        ],
        distinguisher=("Generated watch is a neutral research study with no figurine, "
                       "gem setting, brand marks or claimed movement identity.")),
    "jacob-opera-godfather": _profile(
        "jacob-opera-godfather", "Jacob & Co.", "Opera Godfather",
        "OP110.40.AG.AA.A", ["opera godfather", "godfather opera"],
        ["jacob_godfather_official"],
        [
            parameter("case.diameter_mm", 49.0, DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.95, quote="Size: 49 mm"),
            parameter("case.thickness_mm", 20.0, DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.95, quote="Height: 20 mm"),
            parameter("case.material", "18k rose gold", DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.95),
            parameter("case.water_resistance_m", 30, DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.95, quote="30 m (3 atm)"),
            parameter("dial.color", "black", DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.9),
            parameter("movement.calibre_id", "JCFM04", DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.95),
            parameter("movement.winding", "manual", DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.95),
            parameter("movement.power_reserve_h", 50.0, DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.95),
            parameter("movement.beat_rate_bph", 21600, DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.95),
            parameter("strap.material", "leather", DOCUMENTED,
                      ["jacob_godfather_official"], confidence=0.95),
            parameter("meta.source_url", SOURCES["jacob_godfather_official"]["url"],
                      DOCUMENTED, ["jacob_godfather_official"], confidence=0.95),
        ],
        summary=("Official specifications for the 49 mm rose-gold Opera Godfather: "
                 "JCFM04, hand-wound, 658 components, 50 h, 21,600 vph, triple-axis "
                 "flying tourbillon and music box."),
        limitations=("The manufacturer does not publish gear geometry. Only documented "
                     "exterior and high-level movement facts are applied."),
        mechanism=[
            {"feature": "triple-axis flying tourbillon", "status": DOCUMENTED,
             "sources": ["jacob_godfather_official"]},
            {"feature": "music box with two comb sets", "status": DOCUMENTED,
             "sources": ["jacob_godfather_official"]},
            {"feature": "rotating movement base with off-centre differential dial",
             "status": DOCUMENTED, "sources": ["jacob_godfather_official"]},
        ]),
    "omega-speedmaster-31030425001001": _profile(
        "omega-speedmaster-31030425001001", "OMEGA",
        "Speedmaster Moonwatch Professional", "310.30.42.50.01.001",
        ["speedmaster professional", "speedmaster moonwatch", "310.30.42.50.01.001",
         "31030425001001"],
        ["omega_speedmaster_pdf"],
        [
            parameter("case.diameter_mm", 42.0, DOCUMENTED, ["omega_speedmaster_pdf"],
                      confidence=0.95, quote="Case Diameter: 42 mm"),
            parameter("case.thickness_mm", 13.54, DOCUMENTED, ["omega_speedmaster_pdf"],
                      confidence=0.95),
            parameter("case.lug_to_lug_mm", 47.5, DOCUMENTED, ["omega_speedmaster_pdf"],
                      confidence=0.95),
            parameter("case.lug_width_mm", 20, DOCUMENTED, ["omega_speedmaster_pdf"],
                      confidence=0.95),
            parameter("case.material", "316L stainless steel", DOCUMENTED,
                      ["omega_speedmaster_pdf"], confidence=0.9, quote="Case: Steel"),
            parameter("case.water_resistance_m", 50, DOCUMENTED,
                      ["omega_speedmaster_pdf"], confidence=0.95, quote="5 bar (50 metres)"),
            parameter("case.crystal", "acrylic", DOCUMENTED, ["omega_speedmaster_pdf"],
                      confidence=0.9, quote="Hesalite crystal",
                      uncertainty="Hesalite is mapped to the canonical acrylic enum."),
            parameter("dial.color", "black", DOCUMENTED, ["omega_speedmaster_pdf"],
                      confidence=0.95),
            parameter("movement.calibre_id", "3861", DOCUMENTED, ["omega_speedmaster_pdf"],
                      confidence=0.95),
            parameter("movement.winding", "manual", DOCUMENTED, ["omega_speedmaster_pdf"],
                      confidence=0.95),
            parameter("movement.power_reserve_h", 50.0, DOCUMENTED,
                      ["omega_speedmaster_pdf"], confidence=0.95),
            parameter("strap.material", "steel bracelet", DOCUMENTED,
                      ["omega_speedmaster_pdf"], confidence=0.95),
            parameter("meta.source_url", SOURCES["omega_speedmaster_pdf"]["url"],
                      DOCUMENTED, ["omega_speedmaster_pdf"], confidence=0.95),
        ],
        summary=("Official product sheet for the 42 mm steel Moonwatch: calibre 3861 "
                 "manual chronograph, 50 h, 13.54 mm thick, 47.50 mm lug-to-lug, 5 bar."),
        mechanism=[
            {"feature": "column-wheel chronograph", "status": INFERRED,
             "sources": ["omega_speedmaster_pdf"],
             "uncertainty": "Chronograph function is documented; column-wheel layout is not."},
        ]),
    "patek-nautilus-5711": _profile(
        "patek-nautilus-5711", "Patek Philippe", "Nautilus",
        "5711/1A-014", ["nautilus 5711", "5711/1a-014", "5711/1a-010", "nautilus"],
        ["patek_nautilus_2021", "patek_nautilus_anniversary"],
        [
            parameter("case.diameter_mm", 40.0, DOCUMENTED,
                      ["patek_nautilus_anniversary"], confidence=0.75,
                      quote="Diameter (10 to 4 o'clock): 40.00 mm",
                      uncertainty="Measured on the 5711/1P anniversary reference; the "
                                  "5711/1A shares the reference family."),
            parameter("case.thickness_mm", 8.3, DOCUMENTED,
                      ["patek_nautilus_anniversary"], confidence=0.7,
                      uncertainty="Anniversary reference dimension, applied as family evidence."),
            parameter("case.lug_to_lug_mm", 44.0, DOCUMENTED,
                      ["patek_nautilus_anniversary"], confidence=0.7),
            parameter("case.material", "316L stainless steel", DOCUMENTED,
                      ["patek_nautilus_2021"], confidence=0.9, quote="steel case"),
            parameter("case.water_resistance_m", 120, DOCUMENTED,
                      ["patek_nautilus_2021"], confidence=0.95,
                      quote="water resistant to 120 metres"),
            parameter("dial.color", "#6b7045", DOCUMENTED,
                      ["patek_nautilus_2021"], confidence=0.85,
                      quote="olive green sunburst dial",
                      uncertainty="Hex is an approximation of the published colour name."),
            parameter("dial.finish", "sunburst", DOCUMENTED,
                      ["patek_nautilus_2021"], confidence=0.9),
            parameter("movement.calibre_id", "26-330 S C", DOCUMENTED,
                      ["patek_nautilus_2021"], confidence=0.95),
            parameter("movement.winding", "automatic", DOCUMENTED,
                      ["patek_nautilus_2021"], confidence=0.95),
            parameter("movement.beat_rate_bph", 28800, DOCUMENTED,
                      ["patek_nautilus_anniversary"], confidence=0.7,
                      uncertainty="Published for 324 S C family; 26-330 S C is a spin-off."),
            parameter("strap.material", "steel bracelet", DOCUMENTED,
                      ["patek_nautilus_2021"], confidence=0.9),
            parameter("meta.source_url", SOURCES["patek_nautilus_2021"]["url"],
                      DOCUMENTED, ["patek_nautilus_2021"], confidence=0.95),
        ],
        summary=("Official material on the final steel Nautilus 5711/1A-014: olive "
                 "green sunburst dial, 120 m steel case, calibre 26-330 S C, sapphire "
                 "case back and integrated steel bracelet."),
        mechanism=[
            {"feature": "central automatic rotor with stop-seconds", "status": DOCUMENTED,
             "sources": ["patek_nautilus_2021"]},
        ]),
    "ap-royal-oak-15500": _profile(
        "ap-royal-oak-15500", "Audemars Piguet", "Royal Oak Selfwinding",
        "15500ST.OO.1220ST.01", ["royal oak 15500", "15500st", "15500st.oo.1220st.01",
                                "royal oak"],
        ["ap_royal_oak_official"],
        [
            parameter("case.diameter_mm", 41.0, DOCUMENTED, ["ap_royal_oak_official"],
                      confidence=0.95, quote="Size 41 mm"),
            parameter("case.thickness_mm", 10.5, DOCUMENTED, ["ap_royal_oak_official"],
                      confidence=0.95),
            parameter("case.material", "316L stainless steel", DOCUMENTED,
                      ["ap_royal_oak_official"], confidence=0.9),
            parameter("case.water_resistance_m", 50, DOCUMENTED,
                      ["ap_royal_oak_official"], confidence=0.95),
            parameter("case.profile", "faceted", DOCUMENTED, ["ap_royal_oak_official"],
                      confidence=0.6,
                      uncertainty="The kernel uses a faceted revolution, not a true "
                                  "boolean-cut octagonal case."),
            parameter("case.facet_count", 8, INFERRED, ["ap_royal_oak_official"],
                      confidence=0.6, quote="octagonal bezel is implied by the model design"),
            parameter("case.bezel", "coin-edge", INFERRED, ["ap_royal_oak_official"],
                      confidence=0.35,
                      uncertainty="Visible bezel screws are not modelled by the kernel; "
                                  "coin-edge is only a silhouette stand-in."),
            parameter("dial.color", "#2f4d69", DOCUMENTED, ["ap_royal_oak_official"],
                      confidence=0.85, quote="blue dial with Grande Tapisserie pattern",
                      uncertainty="Hex approximates the published colour name."),
            parameter("dial.finish", "guilloche", INFERRED, ["ap_royal_oak_official"],
                      confidence=0.4,
                      uncertainty="Grande Tapisserie is not a guilloché process; the enum "
                                  "is a texture stand-in."),
            parameter("dial.index_style", "applied batons", DOCUMENTED,
                      ["ap_royal_oak_official"], confidence=0.85),
            parameter("movement.calibre_id", "4302", DOCUMENTED,
                      ["ap_royal_oak_official"], confidence=0.95),
            parameter("movement.winding", "automatic", DOCUMENTED,
                      ["ap_royal_oak_official"], confidence=0.95),
            parameter("movement.power_reserve_h", 70.0, DOCUMENTED,
                      ["ap_royal_oak_official"], confidence=0.95),
            parameter("movement.beat_rate_bph", 28800, DOCUMENTED,
                      ["ap_royal_oak_official"], confidence=0.95),
            parameter("movement.jewels", 32, DOCUMENTED,
                      ["ap_royal_oak_official"], confidence=0.95),
            parameter("strap.material", "steel bracelet", DOCUMENTED,
                      ["ap_royal_oak_official"], confidence=0.95),
            parameter("meta.source_url", SOURCES["ap_royal_oak_official"]["url"],
                      DOCUMENTED, ["ap_royal_oak_official"], confidence=0.95),
        ],
        summary=("Official 15500ST data: 41 mm, 10.5 mm, 50 m, blue Grande Tapisserie "
                 "dial, calibre 4302, 70 h, 28,800 vph, 32 jewels, steel bracelet."),
        limitations=("The kernel approximates the octagonal case with a faceted "
                     "revolution and does not reproduce tapisserie or bezel screws."),
        mechanism=[
            {"feature": "selfwinding central rotor", "status": DOCUMENTED,
             "sources": ["ap_royal_oak_official"]},
        ]),
}


# ---------------------------------------------------------------------------
# Resolution and adapters
# ---------------------------------------------------------------------------
def _normalise(query: Any) -> str:
    text = _text(query, 400).lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def resolve_model(query: Any, *, images: Iterable[Any] | None = None) -> list[dict]:
    """Rank curated model candidates for a name, brand or reference.

    Images are accepted as evidence handles but never name a watch by appearance.
    """
    tokens = _normalise(query)
    if not tokens:
        return []
    scored: list[tuple[float, dict]] = []
    for model_id, profile in PROFILES.items():
        score = 0.0
        matches: list[str] = []
        for alias in [profile["name"], profile["reference"], *profile["aliases"]]:
            alias_tokens = _normalise(alias)
            if not alias_tokens:
                continue
            if alias_tokens == tokens:
                score = max(score, 1.0)
                matches.append(alias)
            elif alias_tokens in tokens:
                score = max(score, 0.82 + 0.05 * len(alias_tokens.split()))
                matches.append(alias)
            elif all(word in tokens for word in alias_tokens.split()):
                score = max(score, 0.68)
                matches.append(alias)
            elif all(word in alias_tokens.split() for word in tokens.split()):
                score = max(score, 0.64 + 0.04 * len(tokens.split()))
                matches.append(alias)
        brand = _normalise(profile["brand"])
        if brand and brand in tokens:
            score += 0.08
        if score <= 0:
            continue
        item = {
            "model_id": model_id,
            "brand": profile["brand"],
            "name": profile["name"],
            "reference": profile["reference"],
            "score": round(min(1.0, score), 4),
            "matched_terms": list(dict.fromkeys(matches)),
            "identification_claim": False,
            "basis": "text query only; images were not used for identification",
        }
        if images:
            item["images"] = [_text(value, 240) for value in images][:12]
        scored.append((item["score"], item))
    scored.sort(key=lambda row: (-row[0], row[1]["model_id"]))
    return [item for _, item in scored]


class ResearchAdapter:
    """Replaceable source of watch research candidates."""

    name = "base"
    description = "Abstract research adapter."

    def available(self) -> bool:
        return True

    def run(self, query: str, *, limit: int = 5,
            images: Iterable[Any] | None = None) -> dict:
        raise NotImplementedError


class CuratedCatalogAdapter(ResearchAdapter):
    name = "curated"
    description = "Offline, source-grounded model catalogue."

    def run(self, query: str, *, limit: int = 5,
            images: Iterable[Any] | None = None) -> dict:
        return {"adapter": self.name, "candidates": resolve_model(query, images=images)[:limit],
                "retrieved_at": _now()}


class WebSearchAdapter(ResearchAdapter):
    name = "web"
    description = "Configured JSON web search; results are unverified snippets."

    def available(self) -> bool:
        from .agent.research import _search_config
        return bool(_search_config()[0])

    def run(self, query: str, *, limit: int = 5,
            images: Iterable[Any] | None = None) -> dict:
        from .agent.research import web_search

        result = web_search(query, limit=limit)
        return {"adapter": self.name, "configured": result.get("configured", False),
                "results": result.get("results", []), "note": result.get("note", ""),
                "retrieved_at": result.get("retrieved_at") or _now()}


_ADAPTERS: dict[str, ResearchAdapter] = {
    CuratedCatalogAdapter.name: CuratedCatalogAdapter(),
    WebSearchAdapter.name: WebSearchAdapter(),
}


def register_adapter(adapter: ResearchAdapter) -> None:
    if not isinstance(adapter, ResearchAdapter):
        raise ResearchError("a research adapter must subclass ResearchAdapter")
    _ADAPTERS[adapter.name] = adapter


def adapter_catalog() -> list[dict]:
    return [{"name": adapter.name, "description": adapter.description,
             "available": bool(adapter.available())}
            for adapter in sorted(_ADAPTERS.values(), key=lambda item: item.name)]


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------
def _fact(status: str, text: str, sources: Iterable[str]) -> dict:
    return {"status": status, "text": _text(text, 300),
            "sources": list(dict.fromkeys(sources or []))}


def _model_report(profile: dict, candidates: list[dict], *,
                  query: str, images: list[str], web: dict | None) -> dict:
    params = copy.deepcopy(profile["parameters"])
    conflicts = [row for row in params if row["conflicts"]]
    unknowns = [
        path for path in (
            "case.thickness_mm", "case.water_resistance_m", "movement.width_mm",
            "movement.beat_rate_bph", "movement.jewels",
        )
        if not any(row["path"] == path and row["value"] not in (None, "")
                   for row in params)
    ]
    # A source cited by an inferred parameter or conflict must be listed too.
    # For example, an Opera-platform beat-rate hypothesis cites the Godfather
    # product page; hiding that URL would make the inference look published.
    referenced_sources = list(profile["source_ids"])
    for row in params:
        referenced_sources.extend(row.get("sources") or [])
        for item in row.get("conflicts") or []:
            referenced_sources.extend(item.get("sources") or [])
    for fact in profile["mechanism_facts"]:
        referenced_sources.extend(fact.get("sources") or [])
    sources = [SOURCES[source_id] for source_id in dict.fromkeys(referenced_sources)
               if source_id in SOURCES]
    return {
        "schema_version": RESEARCH_SCHEMA_VERSION,
        "kind": "watch_research",
        "id": "",  # assigned by the store
        "query": _text(query, 400),
        "resolved": candidates[0] if candidates else None,
        "candidates": candidates,
        "identity_status": DOCUMENTED if candidates and candidates[0]["score"] >= 0.8
                           else INFERRED if candidates else UNKNOWN,
        "identity_note": ("A text query matched a curated reference identity. "
                          "Images were not used to identify the watch."),
        "parameters": params,
        "mechanism_facts": profile["mechanism_facts"],
        "sources": sources,
        "conflicts": conflicts,
        "unknowns": unknowns,
        "web": web or {"configured": False, "results": []},
        "images": [{"handle": value, "used_for_identification": False}
                   for value in images],
        "summary": profile["summary"],
        "limitations": profile["limitations"],
        "distinguisher": profile["distinguisher"],
        "accuracy_statuses": list(ACCURACY_STATUSES),
        "can_mutate_spec": False,
        "can_become_canonical": False,
        "created_at": round(time.time(), 3),
    }


def research(query: Any, *, adapters: Iterable[str] | None = None,
             include_web: bool = True, limit: int = 5,
             images: Iterable[Any] | None = None,
             asset_ids: Iterable[Any] | None = None) -> dict:
    """Resolve and research a watch without changing the canonical spec."""
    text = _text(query, 400)
    image_list = [_text(value, 240) for value in (images or []) if str(value or "").strip()]
    image_list += [f"asset:{_text(value, 120)}" for value in (asset_ids or [])
                   if str(value or "").strip()]
    names = list(adapters) if adapters is not None else ["curated"]
    if include_web:
        names.append("web")
    candidates: list[dict] = []
    web: dict | None = None
    for name in dict.fromkeys(names):
        adapter = _ADAPTERS.get(str(name))
        if adapter is None:
            raise ResearchError(f"unknown research adapter {name!r}")
        if not adapter.available():
            continue
        result = adapter.run(text, limit=limit, images=image_list)
        if result.get("candidates") and adapter.name == "curated":
            candidates.extend(result["candidates"])
        if result.get("results") and adapter.name == "web":
            web = result
    if web is None:
        web = {"configured": False, "results": [],
               "note": "Live search is not configured; curated sources only."}
    if not candidates:
        return {
            "schema_version": RESEARCH_SCHEMA_VERSION,
            "kind": "watch_research",
            "query": text,
            "resolved": None,
            "candidates": [],
            "identity_status": UNKNOWN,
            "identity_note": ("No exact public model matched. Ask for the brand, "
                              "reference or a clearer photograph; do not guess."),
            "parameters": [],
            "mechanism_facts": [],
            "sources": [],
            "conflicts": [],
            "unknowns": ["all parameters"],
            "web": web,
            "images": [{"handle": value, "used_for_identification": False}
                       for value in image_list],
            "summary": "", "limitations": "",
            "distinguisher": "No identity was inferred from appearance.",
            "accuracy_statuses": list(ACCURACY_STATUSES),
            "can_mutate_spec": False,
            "can_become_canonical": False,
            "created_at": round(time.time(), 3),
        }
    candidates.sort(key=lambda row: -float(row.get("score") or 0))
    best = PROFILES.get(candidates[0]["model_id"])
    if best is None:  # defensive: a custom adapter may return an unknown id
        raise ResearchError("resolved model has no curated profile")
    return _model_report(best, candidates, query=text, images=image_list, web=web)


def research_catalog() -> list[dict]:
    return [{
        "model_id": profile["model_id"],
        "brand": profile["brand"],
        "name": profile["name"],
        "reference": profile["reference"],
        "source_ids": profile["source_ids"],
        "summary": profile["summary"],
    } for profile in PROFILES.values()]


def spec_ops(report: dict, *, paths: Iterable[str] | None = None,
             documented_only: bool = True) -> list[dict]:
    """Convert research parameters to reviewable canonical patch operations."""
    wanted = set(paths) if paths is not None else None
    ops: list[dict] = []
    for row in report.get("parameters", []):
        path = row.get("path")
        if wanted is not None and path not in wanted:
            continue
        if path not in FIELDS:
            continue
        if documented_only and row.get("status") != DOCUMENTED:
            continue
        if row.get("conflicts"):
            continue
        ops.append({
            "op": "replace",
            "path": path,
            "value": row.get("value"),
            "status": row.get("status"),
            "confidence": row.get("confidence"),
            "sources": list(row.get("sources") or []),
            "note": row.get("uncertainty") or row.get("quote") or "",
        })
    return ops


# ---------------------------------------------------------------------------
# Extraction from a fetched source
# ---------------------------------------------------------------------------
_PATTERNS: tuple[tuple[str, re.Pattern, Callable[[re.Match], Any]], ...] = (
    ("case.diameter_mm", re.compile(r"(\d{2}(?:\.\d+)?)\s*mm\s*(?:case|diameter)", re.I),
     lambda m: float(m.group(1))),
    ("case.thickness_mm", re.compile(r"(?:thickness|height)[^0-9]{0,20}(\d{1,2}(?:\.\d+)?)\s*mm", re.I),
     lambda m: float(m.group(1))),
    ("case.water_resistance_m", re.compile(r"(\d{2,3})\s*m(?:etres?)?\s*(?:water|WR)|water[^0-9]{0,30}(\d{2,3})\s*m", re.I),
     lambda m: float(m.group(1) or m.group(2))),
    ("movement.power_reserve_h", re.compile(r"(\d{1,3})[\s-]*(?:hour|h)\s*(?:power reserve|reserve)|power reserve[^0-9]{0,20}(\d{1,3})\s*h", re.I),
     lambda m: float(m.group(1) or m.group(2))),
    ("movement.beat_rate_bph", re.compile(r"(\d{2,3}(?:,\d{3})?|\d{4,5})\s*vph", re.I),
     lambda m: int(m.group(1).replace(",", ""))),
)


def extract_from_text(url: str, text: str, *, retrieved_at: str = "") -> dict:
    """Extract only explicit numeric claims, each with its quote and URL."""
    document = source("extracted", "Fetched source", url, "live source",
                      quote=text[:600] if text else "", retrieved_at=retrieved_at)
    document["quote"] = ""
    out = []
    for path, pattern, convert in _PATTERNS:
        match = pattern.search(text or "")
        if not match:
            continue
        start = max(0, match.start() - 70)
        end = min(len(text), match.end() + 70)
        try:
            value = convert(match)
        except (TypeError, ValueError):
            continue
        if path in FIELDS:
            out.append(parameter(path, value, DOCUMENTED, ["extracted"],
                                 confidence=0.65, quote=_text(text[start:end], 300),
                                 uncertainty="Automatically extracted from page text; "
                                             "review before applying."))
    return {"source": document, "parameters": out,
            "note": "Extraction is lexical only. It does not interpret images or tables."}


def fetch_sources(urls: Iterable[str], *, limit: int = 6) -> dict:
    """Fetch public pages through the existing, SSRF-guarded research tool."""
    from .agent.research import fetch_source

    results = []
    for url in list(dict.fromkeys(str(item).strip() for item in urls or []))[:limit]:
        result = fetch_source(url)
        if result.get("ok"):
            result["extraction"] = extract_from_text(
                result["url"], result.get("text", ""),
                retrieved_at=result.get("retrieved_at", ""))
        results.append(result)
    return {"results": results, "retrieved_at": _now()}
