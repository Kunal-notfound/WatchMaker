"""Dependency-free STEP (ISO 10303-21) faceted exporter.

This module writes an AP214-style STEP file from the triangle meshes in
:mod:`watchcad.mesh`.  Every closed mesh becomes a ``MANIFOLD_SOLID_BREP``
whose boundary is a ``CLOSED_SHELL`` of planar ``ADVANCED_FACE`` entities,
each bounded by an ``EDGE_LOOP`` of ``ORIENTED_EDGE`` / ``EDGE_CURVE``
entities with explicit ``VERTEX_POINT`` references.  Open meshes (for example
a generated surface without end caps) can optionally be written as
``SHELL_BASED_SURFACE_MODEL`` / ``OPEN_SHELL`` so a package remains complete
without pretending that an open surface is a solid.

Everything is in millimetres.  The writer is deterministic: it uses a fixed
header timestamp, input order, and a first-seen coordinate deduplication map.

The file is *faceted*: planar triangles, not analytic or parametric surfaces.
It is not an editable feature tree and no external CAD kernel is involved in
creating or validating it.  :func:`read_step_summary` is a structural re-read
of the bytes WatchCAD just wrote; it is deliberately not described as a
third-party B-rep import.
"""

from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict

from .mesh import Mesh, validate_mesh

__all__ = [
    "STEP_SCHEMA",
    "StepExportError",
    "write_step",
    "read_step_summary",
]

# AP214 automotive_design is widely accepted for mechanical parts and is the
# same schema family used by the existing STEP capability probe.
STEP_SCHEMA = "AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }"
FIXED_TIMESTAMP = "1970-01-01T00:00:00"
READER_NOTE = (
    "structural re-read of WatchCAD's own STEP output; not a third-party CAD "
    "kernel import, parametric feature tree, or manufacturability proof"
)


class StepExportError(ValueError):
    """Raised when a mesh cannot be represented as a faceted STEP shell."""


# ---------------------------------------------------------------------------
# Text / number helpers
# ---------------------------------------------------------------------------

def _quote(value: object) -> str:
    text = str(value).replace("\r", " ").replace("\n", " ")
    return "'" + text.replace("'", "''") + "'"


def _num(value: float) -> str:
    number = float(value)
    if not math.isfinite(number):
        raise StepExportError(f"non-finite STEP coordinate {value!r}")
    if number == 0.0:
        return "0."
    text = format(number, ".12g")
    if "e" in text or "E" in text:
        mantissa, exponent = re.split("[eE]", text)
        if "." not in mantissa:
            mantissa += "."
        return mantissa + "E" + str(int(exponent))
    if "." not in text:
        text += "."
    return text


def _triple(values) -> str:
    return "(" + ",".join(_num(value) for value in values) + ")"


def _unit(vector) -> tuple[float, float, float]:
    length = math.sqrt(sum(float(component) ** 2 for component in vector))
    if not math.isfinite(length) or length <= 1e-15:
        raise StepExportError("cannot build a direction from a zero-length vector")
    return tuple(float(component) / length for component in vector)  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Mesh preparation and topology checks
# ---------------------------------------------------------------------------

def _prepare_mesh(mesh: Mesh) -> tuple[list[tuple[float, float, float]],
                                       list[tuple[int, int, int]], bool]:
    try:
        issues = validate_mesh(mesh)
    except Exception as exc:  # noqa: BLE001 - a malformed mesh may break validation
        raise StepExportError(
            f"{mesh.name}: mesh validation raised {type(exc).__name__}: {exc}"
        ) from exc
    if issues:
        detail = "; ".join(
            f"{row['kind']}: {row['detail']}" for row in issues[:6])
        raise StepExportError(f"{mesh.name}: mesh validation failed ({detail})")
    if not mesh.verts or not mesh.faces:
        raise StepExportError(f"{mesh.name}: empty meshes cannot be exported to STEP")

    index: dict[tuple[float, float, float], int] = {}
    verts: list[tuple[float, float, float]] = []
    remap: list[int] = []
    for vertex in mesh.verts:
        key = tuple(0.0 if float(c) == 0.0 else float(c) for c in vertex)
        if key not in index:
            index[key] = len(verts)
            verts.append(key)  # type: ignore[arg-type]
        remap.append(index[key])

    faces: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int, int]] = set()
    for face in mesh.faces:
        remapped = tuple(remap[index_] for index_ in face)
        if len(set(remapped)) != 3:
            raise StepExportError(
                f"{mesh.name}: coordinate deduplication produced a collapsed face")
        key = tuple(sorted(remapped))
        if key in seen:
            raise StepExportError(
                f"{mesh.name}: coordinate deduplication produced a duplicate face")
        seen.add(key)
        a, b, c = (verts[i] for i in remapped)
        ux, uy, uz = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        vx, vy, vz = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        nx, ny, nz = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
        if math.sqrt(nx * nx + ny * ny + nz * nz) <= 1e-12:
            raise StepExportError(
                f"{mesh.name}: coordinate deduplication produced a zero-area face")
        faces.append(remapped)

    edge_uses: dict[tuple[int, int], int] = Counter()
    directed: dict[tuple[int, int], int] = Counter()
    for face in faces:
        for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            edge_uses[(a, b) if a < b else (b, a)] += 1
            directed[(a, b)] += 1
    nonmanifold = [edge for edge, count in edge_uses.items() if count > 2]
    if nonmanifold:
        raise StepExportError(
            f"{mesh.name}: {len(nonmanifold)} edge(s) are used by more than two faces")
    misoriented = [
        edge for edge, count in edge_uses.items()
        if count == 2 and not (directed[(edge[0], edge[1])] == 1
                               and directed[(edge[1], edge[0])] == 1)
    ]
    if misoriented:
        raise StepExportError(
            f"{mesh.name}: {len(misoriented)} shared edge(s) have inconsistent winding")
    closed = all(count == 2 for count in edge_uses.values())
    return verts, faces, closed


# ---------------------------------------------------------------------------
# STEP entity writer
# ---------------------------------------------------------------------------

class _Builder:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.next_id = 1

    def add(self, body: str) -> int:
        entity_id = self.next_id
        self.next_id += 1
        self.lines.append(f"#{entity_id} = {body};")
        return entity_id


def _face_normal(verts, face) -> tuple[float, float, float]:
    a, b, c = (verts[index] for index in face)
    ux, uy, uz = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    vx, vy, vz = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    nx, ny, nz = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
    return _unit((nx, ny, nz))


def _write_product(builder: _Builder, mesh: Mesh,
                   verts: list[tuple[float, float, float]],
                   faces: list[tuple[int, int, int]], closed: bool,
                   *, allow_open_shells: bool, context: int,
                   product_context: int, definition_context: int) -> dict:
    name = mesh.name or "part"
    product = builder.add(
        f"PRODUCT({_quote(name)},{_quote(name)},'',(#{product_context}))")
    formation = builder.add(f"PRODUCT_DEFINITION_FORMATION('','',#{product})")
    definition = builder.add(
        f"PRODUCT_DEFINITION('design','',#{formation},#{definition_context})")
    definition_shape = builder.add(f"PRODUCT_DEFINITION_SHAPE('','',#{definition})")
    builder.add(f"PRODUCT_RELATED_PRODUCT_CATEGORY('part',$,(#{product}))")

    origin_point = builder.add("CARTESIAN_POINT('',(0.,0.,0.))")
    origin_axis = builder.add("DIRECTION('',(0.,0.,1.))")
    origin_ref = builder.add("DIRECTION('',(1.,0.,0.))")
    placement = builder.add(
        f"AXIS2_PLACEMENT_3D('',#{origin_point},#{origin_axis},#{origin_ref})")

    direction_cache: dict[tuple[float, float, float], int] = {}

    def direction_id(vector) -> int:
        unit = _unit(vector)
        if unit not in direction_cache:
            direction_cache[unit] = builder.add(
                f"DIRECTION('',{_triple(unit)})")
        return direction_cache[unit]

    vertex_ids: list[int] = []
    vertex_cartesian_ids: list[int] = []
    for vertex in verts:
        point = builder.add(f"CARTESIAN_POINT('',{_triple(vertex)})")
        vertex_cartesian_ids.append(point)
        vertex_ids.append(builder.add(f"VERTEX_POINT('',#{point})"))

    edge_ids: dict[tuple[int, int], tuple[int, int, int]] = {}
    face_ids: list[int] = []
    for face in faces:
        oriented_edges: list[int] = []
        for start, end in ((face[0], face[1]), (face[1], face[2]),
                           (face[2], face[0])):
            key = (start, end) if start < end else (end, start)
            if key not in edge_ids:
                direction = direction_id(tuple(
                    verts[key[1]][axis] - verts[key[0]][axis]
                    for axis in range(3)))
                vector = builder.add(f"VECTOR('',#{direction},1.)")
                line = builder.add(
                    f"LINE('',#{vertex_cartesian_ids[key[0]]},#{vector})")
                edge = builder.add(
                    f"EDGE_CURVE('',#{vertex_ids[key[0]]},#{vertex_ids[key[1]]},"
                    f"#{line},.T.)")
                edge_ids[key] = (edge, key[0], key[1])
            edge, canonical_start, canonical_end = edge_ids[key]
            same_sense = (start == canonical_start and end == canonical_end)
            oriented_edges.append(builder.add(
                f"ORIENTED_EDGE('',*,*,#{edge},{'.T.' if same_sense else '.F.'})"))

        normal = _face_normal(verts, face)
        reference = tuple(
            verts[face[1]][axis] - verts[face[0]][axis] for axis in range(3))
        plane_axis = direction_id(normal)
        plane_ref = direction_id(reference)
        plane_placement = builder.add(
            f"AXIS2_PLACEMENT_3D('',#{vertex_cartesian_ids[face[0]]},"
            f"#{plane_axis},#{plane_ref})")
        plane = builder.add(f"PLANE('',#{plane_placement})")
        loop = builder.add(
            "EDGE_LOOP('',(" + ",".join(f"#{item}" for item in oriented_edges) + "))")
        bound = builder.add(f"FACE_OUTER_BOUND('',#{loop},.T.)")
        face_ids.append(builder.add(
            f"ADVANCED_FACE('',(#{plane}),#{bound},.T.)"))

    if closed:
        shell = builder.add(
            "CLOSED_SHELL('',(" + ",".join(f"#{item}" for item in face_ids) + "))")
        solid = builder.add(f"MANIFOLD_SOLID_BREP({_quote(name)},#{shell})")
        representation = builder.add(
            f"ADVANCED_BREP_SHAPE_REPRESENTATION({_quote(name)},"
            f"(#{placement},#{solid}),#{context})")
        representation_kind = "manifold_solid_brep"
    else:
        if not allow_open_shells:
            raise StepExportError(
                f"{name}: mesh is an open surface, not a closed shell "
                "(pass allow_open_shells=True to export an OPEN_SHELL)")
        shell = builder.add(
            "OPEN_SHELL('',(" + ",".join(f"#{item}" for item in face_ids) + "))")
        surface = builder.add(
            f"SHELL_BASED_SURFACE_MODEL({_quote(name)},(#{shell}))")
        representation = builder.add(
            f"MANIFOLD_SURFACE_SHAPE_REPRESENTATION({_quote(name)},"
            f"(#{placement},#{surface}),#{context})")
        representation_kind = "shell_based_surface_model"

    builder.add(
        f"SHAPE_DEFINITION_REPRESENTATION(#{definition_shape},#{representation})")
    return {
        "name": name,
        "closed": closed,
        "representation": representation_kind,
        "vertices": len(vertex_ids),
        "edges": len(edge_ids),
        "faces": len(face_ids),
    }


def write_step(meshes, *, name: str = "model", file_name: str | None = None,
               allow_open_shells: bool = False,
               timestamp: str = FIXED_TIMESTAMP) -> str:
    """Return an ISO 10303-21 STEP string for one or more triangle meshes.

    ``allow_open_shells`` is opt-in.  A package builder may enable it so an
    open generated surface is still represented, but it is written as an
    ``OPEN_SHELL`` and never labelled as a solid.  Meshes that fail
    :func:`watchcad.mesh.validate_mesh` are always rejected.
    """
    if isinstance(meshes, Mesh):
        meshes = [meshes]
    mesh_list = list(meshes)
    if not mesh_list:
        raise StepExportError("no meshes supplied for STEP export")

    prepared = []
    for mesh in mesh_list:
        verts, faces, closed = _prepare_mesh(mesh)
        prepared.append((mesh, verts, faces, closed))

    builder = _Builder()
    application = builder.add(
        "APPLICATION_CONTEXT("
        "'core data for automotive mechanical design processes')")
    builder.add(
        "APPLICATION_PROTOCOL_DEFINITION('international standard',"
        f"'automotive_design',2000,#{application})")
    product_context = builder.add(
        f"PRODUCT_CONTEXT('',#{application},'mechanical')")
    definition_context = builder.add(
        f"PRODUCT_DEFINITION_CONTEXT('part definition',#{application},'design')")
    millimetre = builder.add(
        "( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) )")
    radian = builder.add(
        "( NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.) )")
    steradian = builder.add(
        "( NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT() )")
    uncertainty = builder.add(
        f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-07),#{millimetre},"
        "'distance_accuracy_value','confusion accuracy')")
    context = builder.add(
        "( GEOMETRIC_REPRESENTATION_CONTEXT(3) "
        f"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{uncertainty})) "
        f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{millimetre},#{radian},#{steradian})) "
        "REPRESENTATION_CONTEXT('WatchCAD','3D') )")

    products = []
    for mesh, verts, faces, closed in prepared:
        products.append(_write_product(
            builder, mesh, verts, faces, closed,
            allow_open_shells=allow_open_shells,
            context=context,
            product_context=product_context,
            definition_context=definition_context))

    step_name = file_name or f"{name or 'model'}.step"
    header = [
        "ISO-10303-21;",
        "HEADER;",
        "FILE_DESCRIPTION(("
        "'WatchCAD faceted STEP export',"
        "'Planar triangle facets; not a parametric B-rep feature tree'"
        "),'2;1');",
        f"FILE_NAME({_quote(step_name)},{_quote(timestamp)},('WatchCAD'),"
        "('WatchCAD'),'watchcad.step_export','watchcad','');",
        f"FILE_SCHEMA(({_quote(STEP_SCHEMA)}));",
        "ENDSEC;",
        "DATA;",
    ]
    return "\n".join(header + builder.lines + [
        "ENDSEC;",
        "END-ISO-10303-21;",
        "",
    ])


# ---------------------------------------------------------------------------
# Structural re-read validator
# ---------------------------------------------------------------------------

def _split_args(text: str) -> list[str]:
    """Split a STEP argument list at top-level commas, keeping nesting/quotes."""
    args: list[str] = []
    depth = 0
    quote = False
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            if char == "'":
                if index + 1 < len(text) and text[index + 1] == "'":
                    index += 2
                    continue
                quote = False
        elif char == "'":
            quote = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            args.append(text[start:index].strip())
            start = index + 1
        index += 1
    tail = text[start:].strip()
    if tail or args:
        args.append(tail)
    return args


_REF_RE = re.compile(r"#(\d+)")
_NUMBER_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[EeDd][-+]?\d+)?")


def _parse_entities(data: str) -> dict[int, dict]:
    """Parse one-entity-per-line output without splitting every argument list."""
    entities: dict[int, dict] = {}
    for line in data.splitlines():
        line = line.strip()
        if not line.startswith("#") or " = " not in line:
            continue
        head, _, body = line.partition(" = ")
        try:
            entity_id = int(head[1:])
        except ValueError:
            continue
        body = body.strip()
        if body.endswith(";"):
            body = body[:-1].rstrip()
        if body.startswith("("):
            entity_type = "COMPLEX"
        else:
            opened = body.find("(")
            if opened < 0:
                continue
            entity_type = body[:opened].strip().upper()
        # Argument lists are split lazily for the few types that need names or
        # orientation flags; reference extraction uses the raw body directly.
        entities[entity_id] = {
            "id": entity_id,
            "type": entity_type,
            "args": [],
            "_args_loaded": False,
            "body": body,
        }
    return entities


def _type_args(entity: dict) -> list[str]:
    if entity.get("_args_loaded"):
        return entity["args"]
    body = entity.get("body", "")
    opened = body.find("(")
    closed = body.rfind(")")
    args = _split_args(body[opened + 1:closed]) if 0 <= opened < closed else []
    entity["args"] = args
    entity["_args_loaded"] = True
    return args


def _refs(text: str) -> list[int]:
    return [int(value) for value in _REF_RE.findall(text)]


def _unquote(text: str) -> str:
    value = text.strip()
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _float_values(text: str) -> list[float]:
    return [float(value) for value in _NUMBER_RE.findall(text)]


def _entity_type(entities: dict[int, dict], entity_id: int) -> str:
    return str((entities.get(entity_id) or {}).get("type", ""))


def _build_index(entities: dict[int, dict]) -> dict[str, dict]:
    """Precompute the small topology maps used by all summary checks."""
    buckets: dict[str, list[dict]] = defaultdict(list)
    for entity in entities.values():
        buckets[entity["type"]].append(entity)

    vertex_point: dict[int, int] = {}
    for entity in buckets["VERTEX_POINT"]:
        refs = _refs(entity["body"])
        if refs:
            vertex_point[entity["id"]] = refs[0]

    edge_vertices: dict[int, tuple[int, int]] = {}
    for entity in buckets["EDGE_CURVE"]:
        refs = _refs(entity["body"])
        if len(refs) >= 2:
            edge_vertices[entity["id"]] = (refs[0], refs[1])

    oriented: dict[int, tuple[int, tuple[int, int]]] = {}
    for entity in buckets["ORIENTED_EDGE"]:
        refs = _refs(entity["body"])
        if not refs or refs[0] not in edge_vertices:
            continue
        start, end = edge_vertices[refs[0]]
        flag = entity.get("body", "").rstrip(")").rsplit(",", 1)[-1].strip().upper()
        directed = (start, end) if flag != ".F." else (end, start)
        oriented[entity["id"]] = (refs[0], directed)

    loop_oriented: dict[int, list[int]] = {}
    for entity in buckets["EDGE_LOOP"] + buckets["POLY_LOOP"]:
        loop_oriented[entity["id"]] = [
            ref for ref in _refs(entity["body"])
            if _entity_type(entities, ref) == "ORIENTED_EDGE"]

    bound_oriented: dict[int, list[int]] = {}
    for entity in buckets["FACE_OUTER_BOUND"] + buckets["FACE_BOUND"]:
        found: list[int] = []
        for ref in _refs(entity["body"]):
            if _entity_type(entities, ref) in ("EDGE_LOOP", "POLY_LOOP"):
                found.extend(loop_oriented.get(ref, []))
        bound_oriented[entity["id"]] = found

    face_oriented: dict[int, list[int]] = {}
    for entity in buckets["ADVANCED_FACE"] + buckets["FACE_SURFACE"]:
        found = []
        for ref in _refs(entity["body"]):
            if _entity_type(entities, ref) in ("FACE_OUTER_BOUND", "FACE_BOUND"):
                found.extend(bound_oriented.get(ref, []))
        face_oriented[entity["id"]] = found

    shell_faces: dict[int, list[int]] = {}
    for entity in buckets["CLOSED_SHELL"] + buckets["OPEN_SHELL"]:
        shell_faces[entity["id"]] = [
            ref for ref in _refs(entity["body"])
            if _entity_type(entities, ref) in ("ADVANCED_FACE", "FACE_SURFACE")]

    return {
        "vertex_point": vertex_point,
        "edge_vertices": edge_vertices,
        "oriented": oriented,
        "face_oriented": face_oriented,
        "shell_faces": shell_faces,
    }


def _collect_shell(shell_id: int, index: dict[str, dict]) -> tuple[
        set[int], set[int], set[int], set[int]]:
    faces: set[int] = set()
    edges: set[int] = set()
    vertices: set[int] = set()
    points: set[int] = set()
    for face_id in index["shell_faces"].get(shell_id, []):
        faces.add(face_id)
        for oriented_id in index["face_oriented"].get(face_id, []):
            edge_id, directed = index["oriented"].get(oriented_id, (None, None))
            if edge_id is None or directed is None:
                continue
            edges.add(edge_id)
            for vertex_id in directed:
                vertices.add(vertex_id)
                point_id = index["vertex_point"].get(vertex_id)
                if point_id is not None:
                    points.add(point_id)
    return faces, edges, vertices, points


def _representation_shells(rep_id: int,
                           entities: dict[int, dict]) -> list[int]:
    shells: list[int] = []
    rep = entities.get(rep_id) or {}
    for item_id in _refs(rep.get("body", "")):
        item = entities.get(item_id)
        if not item:
            continue
        if item["type"] in ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS",
                            "SHELL_BASED_SURFACE_MODEL"):
            for shell_id in _refs(item["body"]):
                if _entity_type(entities, shell_id) in ("CLOSED_SHELL", "OPEN_SHELL"):
                    shells.append(shell_id)
    return shells


def _point_coordinates(point: dict) -> list[float] | None:
    body = point.get("body", "")
    opened = body.find("(")
    if opened < 0:
        return None
    inner = body[opened + 1:body.rfind(")")]
    list_start = inner.find("(")
    if list_start < 0:
        return None
    try:
        return _float_values(inner[list_start:])
    except ValueError:
        return None


def read_step_summary(source) -> dict:
    """Structurally re-read a STEP document written by :func:`write_step`.

    ``source`` may be STEP text, encoded STEP bytes, or a filesystem path.
    The result reports header/schema, units, product names, entity counts,
    finite geometry and the bounding box.  For every closed shell it also
    checks that each undirected edge is used exactly twice in opposite
    directions.  This validates *our own output*, not an import through
    OpenCascade/CadQuery or another third-party CAD kernel.
    """
    if not isinstance(source, (str, bytes)) and hasattr(source, "__fspath__"):
        source = os.fspath(source)
    if isinstance(source, bytes):
        text = source.decode("utf-8", errors="replace")
    else:
        text = str(source)
        if "\n" not in text and len(text) < 4096 and os.path.isfile(text):
            with open(text, encoding="utf-8", errors="replace") as handle:
                text = handle.read()

    errors: list[str] = []
    warnings: list[str] = []
    header_ok = text.lstrip().startswith("ISO-10303-21;") and "HEADER;" in text
    if not header_ok:
        errors.append("missing ISO-10303-21 header")
    if "DATA;" not in text or "END-ISO-10303-21;" not in text:
        errors.append("missing DATA section or END-ISO-10303-21 terminator")

    schema_match = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']*)'", text, re.S)
    schema = schema_match.group(1) if schema_match else ""
    if not schema:
        errors.append("FILE_SCHEMA is missing")
    if "AUTOMOTIVE_DESIGN" in schema.upper():
        schema_family = "AP214"
    elif "CONFIG_CONTROL_DESIGN" in schema.upper():
        schema_family = "AP203"
    else:
        schema_family = "unknown"
        if schema:
            errors.append(f"unsupported schema {schema!r}")

    length_mm = bool(re.search(
        r"SI_UNIT\s*\(\s*\.MILLI\.\s*,\s*\.METRE\.\s*\)", text, re.I))
    angle_rad = bool(re.search(
        r"SI_UNIT\s*\(\s*\$\s*,\s*\.RADIAN\.\s*\)", text, re.I))
    solid_angle_sr = bool(re.search(
        r"SI_UNIT\s*\(\s*\$\s*,\s*\.STERADIAN\.\s*\)", text, re.I))
    units = {
        "length": "mm" if length_mm else None,
        "angle": "rad" if angle_rad else None,
        "solid_angle": "sr" if solid_angle_sr else None,
    }
    if not length_mm:
        errors.append("millimetre length unit is missing")
    if not angle_rad:
        warnings.append("radian angle unit is missing")
    if not solid_angle_sr:
        warnings.append("steradian solid angle unit is missing")

    data_match = re.search(r"\bDATA;\s*(.*?)\s*ENDSEC;", text, re.S)
    entities = _parse_entities(data_match.group(1) if data_match else "")
    if data_match is None:
        errors.append("DATA section could not be parsed")
    if not entities:
        errors.append("no STEP entities were parsed")

    types = Counter(entity["type"] for entity in entities.values())
    index = _build_index(entities)

    products_by_id: dict[int, str] = {}
    for entity_id, entity in entities.items():
        if entity["type"] != "PRODUCT":
            continue
        args = _type_args(entity)
        products_by_id[entity_id] = _unquote(args[0]) if args else ""
    product_names = [products_by_id[entity_id] for entity_id in sorted(products_by_id)]

    formation_product: dict[int, int] = {}
    for entity_id, entity in entities.items():
        if entity["type"] == "PRODUCT_DEFINITION_FORMATION":
            refs = _refs(entity["body"])
            if refs:
                formation_product[entity_id] = refs[0]
    definition_formation: dict[int, int] = {}
    for entity_id, entity in entities.items():
        if entity["type"] == "PRODUCT_DEFINITION":
            refs = _refs(entity["body"])
            if refs:
                definition_formation[entity_id] = refs[0]
    shape_definition: dict[int, int] = {}
    for entity_id, entity in entities.items():
        if entity["type"] == "PRODUCT_DEFINITION_SHAPE":
            refs = _refs(entity["body"])
            if refs:
                shape_definition[entity_id] = refs[0]

    rep_products: dict[int, int] = {}
    for entity in entities.values():
        if entity["type"] != "SHAPE_DEFINITION_REPRESENTATION":
            continue
        refs = _refs(entity["body"])
        if len(refs) < 2:
            continue
        product_definition = shape_definition.get(refs[0])
        formation = definition_formation.get(product_definition, -1)
        product = formation_product.get(formation)
        if product is not None:
            rep_products[refs[1]] = product

    # Check every coordinate is finite.
    invalid_points: list[int] = []
    all_points: dict[int, list[float]] = {}
    for entity_id, entity in entities.items():
        if entity["type"] != "CARTESIAN_POINT":
            continue
        coords = _point_coordinates(entity)
        if coords is None or len(coords) != 3 or not all(
                math.isfinite(value) for value in coords):
            invalid_points.append(entity_id)
        else:
            all_points[entity_id] = coords
    if invalid_points:
        errors.append(
            f"{len(invalid_points)} CARTESIAN_POINT entity/entities are not finite 3-D points")

    # Bounding box uses VERTEX_POINT geometry, not construction/placement points.
    geometry_points: set[int] = set()
    for entity in entities.values():
        if entity["type"] == "VERTEX_POINT":
            geometry_points.update(_refs(entity["body"]))
    geometry = [all_points[point_id] for point_id in geometry_points
                if point_id in all_points]
    if geometry:
        bounds = {
            "min": [round(min(point[axis] for point in geometry), 9)
                    for axis in range(3)],
            "max": [round(max(point[axis] for point in geometry), 9)
                    for axis in range(3)],
        }
        bounds["size"] = [round(bounds["max"][axis] - bounds["min"][axis], 9)
                          for axis in range(3)]
    else:
        bounds = {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0],
                  "size": [0.0, 0.0, 0.0]}
        errors.append("no VERTEX_POINT geometry was found")

    # Per-product entity counts and geometry bounds.
    per_product: list[dict] = []
    rep_types = ("ADVANCED_BREP_SHAPE_REPRESENTATION",
                 "MANIFOLD_SURFACE_SHAPE_REPRESENTATION",
                 "SHAPE_REPRESENTATION")
    for entity_id in sorted(entities):
        entity = entities[entity_id]
        if entity["type"] not in rep_types:
            continue
        shells = _representation_shells(entity_id, entities)
        if not shells:
            continue
        faces: set[int] = set()
        edges: set[int] = set()
        vertices: set[int] = set()
        points: set[int] = set()
        closed = False
        for shell_id in shells:
            closed = closed or _entity_type(entities, shell_id) == "CLOSED_SHELL"
            found_faces, found_edges, found_vertices, found_points = \
                _collect_shell(shell_id, index)
            faces.update(found_faces)
            edges.update(found_edges)
            vertices.update(found_vertices)
            points.update(found_points)
        product_id = rep_products.get(entity_id)
        rep_args = _type_args(entity)
        product_name = products_by_id.get(
            product_id, _unquote(rep_args[0]) if rep_args else "")
        product_points = [all_points[point_id] for point_id in points
                          if point_id in all_points]
        if product_points:
            product_bounds = {
                "min": [round(min(point[axis] for point in product_points), 9)
                        for axis in range(3)],
                "max": [round(max(point[axis] for point in product_points), 9)
                        for axis in range(3)],
            }
            product_bounds["size"] = [
                round(product_bounds["max"][axis] - product_bounds["min"][axis], 9)
                for axis in range(3)]
        else:
            product_bounds = {"min": [0.0, 0.0, 0.0],
                              "max": [0.0, 0.0, 0.0],
                              "size": [0.0, 0.0, 0.0]}
        per_product.append({
            "name": product_name,
            "closed_solid": closed,
            "faces": len(faces),
            "edges": len(edges),
            "vertices": len(vertices),
            "bounds_mm": product_bounds,
        })

    # Closed-shell edge-use consistency: every edge exactly twice, opposite sense.
    shell_errors: list[str] = []
    closed_shell_count = 0
    open_shell_count = 0
    open_boundary_edges = 0
    for shell_id in sorted(entities):
        shell = entities[shell_id]
        if shell["type"] not in ("CLOSED_SHELL", "OPEN_SHELL"):
            continue
        is_closed = shell["type"] == "CLOSED_SHELL"
        if is_closed:
            closed_shell_count += 1
        else:
            open_shell_count += 1
        uses: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
        for face_id in index["shell_faces"].get(shell_id, []):
            for oriented_id in index["face_oriented"].get(face_id, []):
                edge_id, directed = index["oriented"].get(oriented_id, (None, None))
                if edge_id is None or directed is None:
                    shell_errors.append(
                        f"shell #{shell_id}: oriented edge #{oriented_id} "
                        "does not resolve to an EDGE_CURVE")
                    continue
                key = tuple(sorted(directed))  # type: ignore[assignment]
                uses[key].append(directed)
        for edge, directions in uses.items():
            if is_closed and len(directions) != 2:
                shell_errors.append(
                    f"closed shell #{shell_id}: edge {edge} is used "
                    f"{len(directions)} time(s), expected 2")
            elif is_closed and directions[0] == directions[1]:
                shell_errors.append(
                    f"closed shell #{shell_id}: edge {edge} is not used in "
                    "opposite directions")
            elif not is_closed and len(directions) == 1:
                open_boundary_edges += 1
            elif len(directions) > 2:
                shell_errors.append(
                    f"shell #{shell_id}: edge {edge} is used more than twice")

    closed_shells_consistent = not shell_errors
    if open_shell_count:
        warnings.append(
            f"{open_shell_count} open shell(s) contain surfaces without end caps; "
            "they are not closed solids")
    if shell_errors:
        errors.extend(shell_errors[:12])

    face_count = types["ADVANCED_FACE"] + types["FACE_SURFACE"]
    edge_count = types["EDGE_CURVE"]
    vertex_count = types["VERTEX_POINT"]
    valid = (
        header_ok
        and bool(entities)
        and bool(products_by_id)
        and face_count > 0
        and not invalid_points
        and closed_shells_consistent
        and not errors
    )
    return {
        "kind": "watchcad_step_structural_summary",
        "reader_note": READER_NOTE,
        "external_kernel_import": False,
        "valid": valid,
        "header_ok": header_ok,
        "schema": schema,
        "schema_family": schema_family,
        "units": units,
        "product_count": len(products_by_id),
        "product_names": product_names,
        "representation_count": sum(
            types[name] for name in rep_types),
        "solid_brep_count": types["MANIFOLD_SOLID_BREP"],
        "surface_model_count": types["SHELL_BASED_SURFACE_MODEL"],
        "closed_shell_count": closed_shell_count,
        "open_shell_count": open_shell_count,
        "face_count": face_count,
        "edge_count": edge_count,
        "vertex_count": vertex_count,
        "faces": face_count,
        "edges": edge_count,
        "vertices": vertex_count,
        "point_count": types["CARTESIAN_POINT"],
        "infinite_or_invalid_point_count": len(invalid_points),
        "bounds_mm": bounds,
        "bbox_mm": bounds,
        "closed_shell_consistent": closed_shells_consistent,
        "closed_shell_errors": shell_errors[:12],
        "open_boundary_edge_count": open_boundary_edges,
        "products": per_product,
        "errors": errors,
        "warnings": warnings,
        "note": READER_NOTE,
    }
