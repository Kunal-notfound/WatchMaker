"""Local HTTP API and web app.

The server is the same engine the CLI uses: every request mutates the shared
spec, then the deterministic solver, mesh builder and verifier run again.  The
browser never computes geometry and the LLM never computes geometry; the
canvas viewer only projects the triangles the server produced.

Run:

    python3 -m watchcad serve --port 8765

Endpoints (JSON unless noted):

    GET  /api/state           spec, checks, summary, derivation report
    GET  /api/schema          field registry, presets, complications, ideas
    GET  /api/components      component registry: parts, fields, checks, aliases
    GET  /api/scene           triangles for the software renderer
    GET  /api/model.glb       canonical GLB for the Three.js viewer
    GET  /api/builds          last build manifest
    POST /api/prompt          {prompt, use_llm} -> patches, questions, state
    POST /api/set             {path, value, force}
    POST /api/patch           {ops:[...]}
    POST /api/lock            {path, locked}
    POST /api/reset           {preset?, name?}
    POST /api/build           {per_part?} -> package files
    GET  /api/download/file   ?path=<relative path inside the build>
    GET  /api/download/zip    package as one archive

Conversation endpoints:

    GET  /api/conversations              ?q=<search>
    POST /api/conversations              {title?, design_session?}
    GET  /api/conversations/<id>         transcript, design snapshot, tool events
    POST /api/conversations/<id>/rename  {title}
    POST /api/conversations/<id>/delete
    POST /api/chat                       {conversation_id?, message, images?, stream?}
    POST /api/chat/stop                  {conversation_id?, run_id?}
    POST /api/chat/approve|reject        {conversation_id, token?}
    GET  /api/settings                   non-secret model/research settings
    POST /api/settings                   update non-secret settings

Phase 1 evidence endpoints (backend only; no canonical spec mutation):

    GET  /api/references                 list references for the session
    GET  /api/references/detail?id=...   reference, calibrations, measurements
    GET  /api/references/asset?id=...    raw stored reference asset bytes
    GET  /api/calibrations              list calibrations
    GET  /api/measurements              list measurements and evidence summary
    POST /api/references                create reference and optional data: asset
    POST /api/references/update|delete  edit or remove reference metadata
    POST /api/calibrations/scale        known length / pixel span calibration
    POST /api/calibrations/homography   four-point planar calibration
    POST /api/references/analyse        edge/contour/feature extraction report
    POST /api/measurements/manual       manual measured/documented/unknown value
    POST /api/measurements/from-calibration  conservative image measurement

Phase 2 reconstruction endpoints (reports are read-only until explicit commit):

    GET  /api/reconstruction/reports    list comparison/proposal/refinement reports
    GET  /api/reconstruction/report?id=...  one stored report
    POST /api/reconstruction/compare    reference silhouette + measurement diagnostic
    POST /api/reconstruction/proposal   review-only spec diff from measurements
    POST /api/reconstruction/refine     bounded deterministic candidate refinement
    POST /api/reconstruction/commit     explicit reviewed, revision-fenced commit

Phase 3 engineering endpoints (report-only):

    GET  /api/engineering/assembly      per-part assembly metadata
    GET  /api/engineering/reports       stored engineering reports
    GET  /api/engineering/kernel        honest STEP capability probe
    POST /api/engineering/interference  AABB + sampled triangle interference report
    POST /api/engineering/swept         sampled hand swept-volume report
    POST /api/engineering/calibre       sourced calibre geometry envelope

Reverse-engineering data foundation (additive reuse of the evidence system):

    GET  /api/re/projects               list reverse-engineering projects
    GET  /api/re/project                current session project, evidence and workflow
    GET  /api/re/canonical              canonical binding and component spec surface
    POST /api/re/projects               create a project for the current session
    POST /api/re/projects/update        edit project metadata or workflow status
    POST /api/re/assets                 ingest a raw asset with preserved metadata
    GET  /api/re/assets                 list asset metadata for the session
    POST /api/re/assets/update          correct asset units/transform/hierarchy/role
    POST /api/media/ingest              bounded image/video/PDF evidence ingestion
    POST /api/re/measurements/update    human correction of one measurement
    GET  /api/re/measurements/disagreements  unresolved measurement conflicts
    POST /api/re/components/link        associate evidence with known components

Version endpoints:

    GET  /api/agent/history              transcript, memory, versions, undo state
    GET  /api/agent/version?id=<id>      one version including its writable spec
    POST /api/agent/snapshot             {label?, expected_revision?} checkpoint only
    POST /api/agent/restore              {id, expected_revision?} new undoable revision

Intelligence endpoints (reports stay advisory until explicit approval):

    GET  /api/intelligence/catalogue     source-grounded model catalogue
    GET  /api/intelligence/research?q=   resolve and research a name/reference
    GET  /api/intelligence/ml/adapters   mechanical-intelligence adapter catalog
    GET  /api/intelligence/reports       stored research/ml/assembly reports
    GET  /api/intelligence/report?id=    one stored intelligence report
    POST /api/intelligence/research      persist a research report
    POST /api/intelligence/ml/analyse    run one reviewed ML adapter
    POST /api/intelligence/assembly/build  synthesise and validate an assembly
    POST /api/intelligence/assembly/review  review one hidden hypothesis
    POST /api/intelligence/apply         approved, revision-fenced canonical apply
    POST /api/intelligence/rollback      exact rollback to the saved pre-apply spec
"""

from __future__ import annotations

import copy
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import traceback
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import assembly as assembly_db
from . import exporters
from . import mesh as mesh_kernel
from . import ml as ml_db
from . import optimise as optimiser
from . import providers as provider_vault
from . import settings as app_settings
from . import watch_research as research_db
from .agent.chat import ConversationRuntime
from .agent.context import (
    AgentCancelled, AgentTimeout, RunControl, SessionManager,
    _clean_spec as _clean_spec_payload,
)
from .agent.evaluator import count_failures
from .agent.knowledge import categories as knowledge_categories
from .agent.knowledge import lookup as knowledge_lookup
from .agent.knowledge import summary as knowledge_summary
from .agent.orchestrator import AgentOrchestrator, apply_variant, normalize_mode
from .agent.planner import detect_intent, build_variants
from .agent.tools import tool_catalog
from .build import BuildResult, build, slugify
from .components import COMPONENTS, UnknownComponent, component_context
from .critic import critique
from .llm import LLMConfig
from .modules import MODULES, QUARTZ_MODULES
from . import calibration as calibration_db
from . import appearance as appearance_db
from . import image_build as image_build_db
from . import calibre_geometry
from . import interference as interference_db
from . import kernel as kernel_db
from . import measurements as measurement_db
from . import media_ingest as media_db
from . import mechanics as mechanics_db
from . import movements as movement_db
from . import reconstruction as reconstruction_db
from . import reverse_geometry as geo_db
from . import re_validation as re_validation_db
from . import references as reference_db
from . import readiness as readiness_db
from . import reverse_engineering as re_db
from . import reverse_jobs as re_jobs_db
from . import vision as vision_db
from .mesh import validate_meshes
from .nlp import describe, ideas, parse, preset_prompt
from .parts import build_scene
from .revision import RenderGenerationError, RevisionConflict
from .schema import ESSENTIAL, FIELDS, SCHEMA, Spec, new_spec
from .solver import solve
from .starters import (
    DEFAULT_STARTER, benchmark_catalog, build_starter, starter_catalog,
)
from .store import ConversationStore, default_db_path, new_id as new_store_id
from .verify import summary, verify

WEB_ROOT = Path(__file__).resolve().parent.parent / "web"
BUILD_ROOT = Path(os.environ.get("WATCHCAD_BUILD_DIR",
                                 Path(__file__).resolve().parent.parent / "out"))
MAX_BODY = 4 * 1024 * 1024

# The field groups the form editor shows.  `derived` is read-only.
FORM_GROUPS = [g for g in (
    "case", "dial", "hands", "movement", "quartz", "strap", "meta")]

RENDER_LOG = logging.getLogger("watchcad.render")
RENDER_LOG.addHandler(logging.NullHandler())

RENDER_STAGES = (
    "modification_pending", "validating", "solving", "generating_geometry",
    "exporting_model", "updating_viewport", "rendered", "failed",
)


def _render_log(event: str, **fields) -> None:
    """Emit one structured, secret-free render pipeline event."""
    payload = {"event": event}
    payload.update(fields)
    RENDER_LOG.info("%s", json.dumps(payload, sort_keys=True, default=str))


class Studio:
    """One canonical spec plus its solved scene, guarded by a re-entrant lock.

    ``revision`` is the ordering token for the render pipeline.  It is not the
    spec's ``meta.version`` and not ``derived.checksum``: both of those travel
    with a spec document and can regress when history is restored.  Every
    successful ``commit()`` increments it exactly once, after validation,
    solving, geometry generation and verification have all succeeded.
    """

    def __init__(self, spec: Spec | None = None):
        self.lock = threading.RLock()
        self.spec = spec or _starter_spec()
        self.solved: Spec = self.spec
        self.report: list[dict] = []
        self.scene: dict = {}
        self.checks: list[dict] = []
        self.summary: dict = {}
        self.mesh_issues: list[dict] = []
        self.last_build: BuildResult | None = None
        self._scenes: dict[str, dict] = {}
        self._models: dict[tuple[int, str], bytes] = {}
        self.revision = 1
        self.generation = 0
        self.modification_id = "initial"
        self.last_component = ""
        self.render_status: dict = {
            "status": "rendered",
            "stage": "rendered",
            "revision": self.revision,
            "modification_id": self.modification_id,
            "component": "",
            "label": "Initial design",
            "error": "",
        }
        self.on_commit = None
        self.rebuild()

    # -- status / observability -------------------------------------------
    def _status(self, stage: str, *, revision: int | None = None,
                modification_id: str | None = None, component: str | None = None,
                label: str | None = None, error: str = "") -> None:
        previous = self.render_status or {}
        self.render_status = {
            "status": "failed" if stage == "failed" else stage,
            "stage": stage,
            "revision": self.revision if revision is None else revision,
            "modification_id": modification_id or previous.get("modification_id", ""),
            "component": component or previous.get("component", ""),
            "label": label or previous.get("label", ""),
            "error": error,
        }
        _render_log("stage", stage=stage, revision=self.render_status["revision"],
                    modification_id=self.render_status["modification_id"],
                    component=self.render_status["component"],
                    error=error)

    # -- derivation -------------------------------------------------------
    def _derive(self, spec: Spec, *, modification_id: str | None = None,
                component: str = "", label: str = "") -> dict:
        """Build every derived artifact locally; never mutate live state."""
        context = dict(modification_id=modification_id, component=component,
                       label=label)
        self._status("validating", **context)
        issues = [issue for issue in spec.validate()
                  if issue.get("level") == "error"]
        if issues:
            raise RenderGenerationError(
                "spec validation failed: " + "; ".join(
                    f"{row.get('path')}: {row.get('message')}" for row in issues[:3]))
        self._status("solving", **context)
        solved, report = solve(spec)
        self._status("generating_geometry", **context)
        scene = build_scene(solved, "high")
        self._status("exporting_model", **context)
        mesh_issues = validate_meshes(list(scene.get("parts", [])))
        if mesh_issues:
            from .mesh import MeshValidationError
            raise MeshValidationError("; ".join(
                f"{row['mesh']}: {row['kind']}" for row in mesh_issues[:4]))
        checks = verify(solved, scene)
        summary_data = summary(checks)
        return {"solved": solved, "report": report, "scene": scene,
                "checks": checks, "summary": summary_data,
                "mesh_issues": mesh_issues}

    def _install(self, candidate: Spec, built: dict) -> None:
        """Atomically publish derived artifacts produced from ``candidate``."""
        self.spec = candidate
        self.solved = built["solved"]
        self.report = built["report"]
        self._scenes = {}
        self._models = {}
        self.scene = built["scene"]
        self.checks = built["checks"]
        self.summary = built["summary"]
        self.mesh_issues = built["mesh_issues"]

    def rebuild(self) -> None:
        """Re-derive the current spec without changing its revision.

        Used for initialisation and compatibility.  Design changes always go
        through :meth:`commit` so they get a new revision and a modification id.
        """
        with self.lock:
            built = self._derive(self.spec)
            self._install(self.spec, built)
            self._status("rendered")

    def restore_solved(self, solved: Spec, *, label: str = "") -> dict:
        """Install an already derived spec as a new undoable revision.

        History snapshots contain solved derived values.  Re-solving one would
        increment ``meta.version`` and change its checksum, so an exact rollback
        must install the snapshot's solved state directly.  The spec copy stored
        alongside it keeps its unsolved document shape.  Scene generation and
        verification are still repeated before publication.
        """
        if not isinstance(solved, Spec):
            raise TypeError("restore_solved expects a Spec")
        with self.lock:
            checks = [issue for issue in solved.validate()
                      if issue.get("level") == "error"]
            if checks:
                raise RenderGenerationError("; ".join(
                    f"{row.get('path')}: {row.get('message')}" for row in checks[:3]))
            scene = build_scene(solved, "high")
            mesh_issues = validate_meshes(list(scene.get("parts", [])))
            if mesh_issues:
                from .mesh import MeshValidationError
                raise MeshValidationError("; ".join(
                    f"{row['mesh']}: {row['kind']}" for row in mesh_issues[:4]))
            built_checks = verify(solved, scene)
            document = solved.copy()
            document.data.pop("derived", None)
            document.provenance = {
                key: value for key, value in document.provenance.items()
                if not key.startswith("derived.")
            }
            mid = secrets.token_hex(6)
            self._status("modification_pending", modification_id=mid,
                         component="re_rollback", label=label)
            self.spec = document
            self.solved = solved.copy()
            self.report = []
            self._scenes = {}
            self._models = {}
            self.scene = scene
            self.checks = built_checks
            self.summary = summary(built_checks)
            self.mesh_issues = mesh_issues
            self.revision += 1
            self.last_build = None
            self.modification_id = mid
            self.last_component = "re_rollback"
            self._status("rendered", modification_id=mid,
                         component="re_rollback", label=label)
            checksum = str(self.solved.get("derived.checksum") or "")
            result = {"revision": self.revision, "checksum": checksum,
                      "modification_id": mid, "component": "re_rollback",
                      "label": label, "committed": True, "persisted": False}
            callback = self.on_commit
            if callable(callback):
                try:
                    callback(result)
                    result["persisted"] = True
                except Exception as exc:
                    result["persist_error"] = f"{type(exc).__name__}: {exc}"
            return result

    def commit(self, candidate: Spec, *, expected_revision=None, label: str = "",
               component: str = "", modification_id: str | None = None) -> dict:
        """Validate, solve, build, verify and atomically install a new design.

        ``expected_revision`` is the fence for deferred work.  A stale agent run,
        approval or proposal never touches the live studio.  On any generation
        failure the previous valid spec, scene, checks and revision stay in
        place and the failure is recorded in ``render_status``.
        """
        if not isinstance(candidate, Spec):
            raise TypeError("commit expects a Spec")
        with self.lock:
            if expected_revision is not None:
                try:
                    expected = int(expected_revision)
                except (TypeError, ValueError) as exc:
                    raise RevisionConflict(expected_revision, self.revision) from exc
                if expected != self.revision:
                    self._status("failed", error="stale revision")
                    _render_log("revision_conflict", expected=expected,
                                current=self.revision, label=label)
                    raise RevisionConflict(expected, self.revision)

            mid = modification_id or secrets.token_hex(6)
            self._status("modification_pending", modification_id=mid,
                         component=component, label=label)
            _render_log("modification", revision=self.revision,
                        modification_id=mid, component=component, label=label)
            try:
                built = self._derive(candidate, modification_id=mid,
                                     component=component, label=label)
                self._status("updating_viewport", modification_id=mid,
                             component=component, label=label)
                self._install(candidate, built)
                # Only a successful generation may replace the live identity
                # carried by previously exported GLBs.
                self.modification_id = mid
                self.last_component = component or ""
            except Exception as exc:  # noqa: BLE001 - preserve last good model
                self._status("failed", modification_id=mid, component=component,
                             label=label, error=f"{type(exc).__name__}: {exc}")
                _render_log("generation_failed", revision=self.revision,
                            modification_id=mid, component=component,
                            error=f"{type(exc).__name__}: {exc}")
                if isinstance(exc, RenderGenerationError):
                    raise
                raise RenderGenerationError(str(exc)) from exc

            self.revision += 1
            self.last_build = None
            self._status("rendered", modification_id=mid, component=component,
                         label=label)
            checksum = str(self.solved.get("derived.checksum") or "")
            _render_log("rendered", revision=self.revision, checksum=checksum,
                        modification_id=mid, component=component, label=label)
            result = {
                "revision": self.revision,
                "checksum": checksum,
                "modification_id": mid,
                "component": component,
                "label": label,
                "committed": True,
                "persisted": False,
            }
            callback = self.on_commit
            if callable(callback):
                try:
                    callback(result)
                    result["persisted"] = True
                except Exception as exc:  # noqa: BLE001 - DB failure is not a render failure
                    result["persist_error"] = f"{type(exc).__name__}: {exc}"
                    _render_log("persist_failed", revision=self.revision,
                                modification_id=mid, error=result["persist_error"])
            return result

    def next_generation(self) -> int:
        """Return a monotonic token for one delivered model/scene payload."""
        with self.lock:
            self.generation += 1
            return self.generation

    def model_headers(self, generation: int, preview: bool = False, *,
                      session_id: str = "", checksum: str | None = None,
                      modification_id: str | None = None,
                      preview_id: str = "") -> dict:
        """Headers that bind an artifact to the design that produced it.

        A generation is only meaningful inside one design session, so the
        session id travels with every other identity field.  Previews carry
        their own checksum and token; they must never be mistaken for the live
        design at the same revision.
        """
        with self.lock:
            return {
                "X-Design-Revision": str(self.revision),
                "X-Design-Checksum": str(
                    checksum if checksum is not None
                    else self.solved.get("derived.checksum") or ""),
                "X-Model-Generation": str(generation),
                "X-Model-Preview": "true" if preview else "false",
                "X-Model-Preview-ID": str(preview_id or ""),
                "X-Modification-ID": str(modification_id or self.modification_id),
                "X-WatchCAD-Session": str(session_id or "default"),
            }

    def scene_for(self, quality: str = "high") -> dict:
        """Return the mesh scene for a render preset, cached by quality.

        Quality only changes triangle counts and texture detail.  Every
        dimension, mass and verification result is identical across presets, so
        the low preset is safe on an integrated GPU.
        """
        quality = str(quality or "high").lower()
        if quality not in ("low", "medium", "high", "ultra"):
            quality = "high"
        if quality == "high" and self.scene:
            return self.scene
        if quality not in self._scenes:
            self._scenes[quality] = build_scene(self.solved, quality)
        return self._scenes[quality]

    def set(self, path: str, value, force: bool = False, *,
            expected_revision=None, component: str = "", label: str = "") -> bool:
        with self.lock:
            candidate = self.spec.copy()
            ok = candidate.set(path, value, tag="user", note="edited in the app",
                               force=force)
            if not ok:
                return False
            self.commit(candidate, expected_revision=expected_revision,
                        component=component, label=label or f"Set {path}")
            return True

    def patch(self, ops: list[dict], *, expected_revision=None,
              component: str = "", label: str = "Manual patch") -> int:
        with self.lock:
            candidate = self.spec.copy()
            applied = 0
            for op in ops:
                kind = op.get("op", "replace")
                path = op.get("path", "")
                if not path:
                    continue
                if kind in ("add", "replace"):
                    if candidate.set(path, op.get("value"), tag="user",
                                     note="patch from the app"):
                        applied += 1
                elif kind == "lock":
                    candidate.lock(path, True)
                    applied += 1
                elif kind == "unlock":
                    candidate.lock(path, False)
                    applied += 1
                elif kind == "remove":
                    parent, leaf = candidate._parent(path)
                    parent.pop(leaf, None)
                    candidate.provenance.pop(path, None)
                    applied += 1
            if applied:
                self.commit(candidate, expected_revision=expected_revision,
                            component=component, label=label)
            return applied

    def snapshot(self, extra: dict | None = None) -> dict:
        with self.lock:
            data = {
                "revision": self.revision,
                "generation": self.generation,
                "checksum": str(self.solved.get("derived.checksum") or ""),
                "modification_id": self.modification_id,
                "render": dict(self.render_status),
                "spec": self.solved.to_dict(),
                "checks": self.checks,
                "summary": self.summary,
                "validation": self.solved.validate(),
                "mesh_issues": list(self.mesh_issues),
                "report": self.report,
                "description": describe(self.solved),
                "scene": {
                    "parts": len(self.scene.get("parts", [])),
                    "triangles": self.scene.get("triangles", 0),
                    "mass_g": self.scene.get("mass_g", 0),
                    "bounds": self.scene.get("bounds", {}),
                    "tree": self.scene.get("tree", {}),
                },
            }
            if self.last_build is not None:
                data["build"] = self.last_build.to_dict()
            if extra:
                data.update(extra)
            return data


def _starter_spec() -> Spec:
    """Open on a source-grounded watch rather than a generic starter."""
    return build_starter(DEFAULT_STARTER)


STUDIO = Studio()

# The default session binds to the module-level ``STUDIO`` on every lookup, so
# tests (and embedders) can replace it.  Other sessions get their own studio.
SESSIONS = SessionManager(lambda: STUDIO, lambda: Studio())

# Short-lived, session-scoped candidate previews.  A preview holds a solved
# Spec copy only; it is never applied to the live studio.  Entries expire so an
# abandoned preview cannot hold a large scene in memory indefinitely.
OPTIMISE_PREVIEWS: dict[tuple[str, str], dict] = {}
OPTIMISE_PREVIEW_TTL_S = 900
_OPTIMISE_PREVIEW_LOCK = threading.RLock()

# Persistent conversations and designs.  The store is created lazily so that
# importing the API cannot create files as a side effect.  Tests may replace
# ``STORE`` with an isolated in-memory/temporary database.
STORE: ConversationStore | None = None
_STORE_LOCK = threading.RLock()

# Test/integration hooks: set these to a scripted client and config to run the
# conversational runtime without any network access.
LLM_CLIENT = None
LLM_CONFIG: LLMConfig | None = None


def get_store() -> ConversationStore:
    global STORE
    with _STORE_LOCK:
        if STORE is None:
            STORE = ConversationStore(default_db_path())
        return STORE


def _re_persist_job(snapshot: dict) -> None:
    """Mirror one job state transition into the shared report store."""
    store = get_store()
    record = dict(snapshot or {})
    record["kind"] = "re_job"
    record["revision"] = 0
    report_id = str(record.get("id") or "")
    if not report_id:
        return
    if store.get_report(report_id) is None:
        store.create_report(record.get("session_id") or "", "re_job", record)
    else:
        store.update_report(report_id, record)


RE_JOBS = re_jobs_db.JobManager(_re_persist_job)


def _re_version_for_checksum(session, checksum: str) -> str:
    """Find the saved history version matching a pre-commit checksum."""
    wanted = str(checksum or "")
    if not wanted:
        return ""
    with session._lock:
        matches = [version for version in session.versions
                   if str(version.checksum) == wanted]
    return str(matches[-1].version_id) if matches else ""


def _re_baseline_version(session, checksum: str, label: str, kind: str) -> str:
    """Return a rollback target for the current state, saving one if needed.

    Not every canonical commit creates a history version.  A reversible RE
    commit must still have an exact pre-commit snapshot, so save the current
    solved spec (including derived values) before the candidate is committed.
    """
    version_id = _re_version_for_checksum(session, checksum)
    if version_id:
        return version_id
    snapshot = session.checkpoint(label, kind, force=True)
    return str(snapshot.version_id) if snapshot else ""


def _provider_security() -> dict:
    return {
        "storage": "process memory, per browser session",
        "persisted": False,
        "sessions_with_keys": provider_vault.VAULT.count(),
    }


def _conversation_config(session_id: str | None = None) -> LLMConfig:
    if LLM_CONFIG is not None:
        return LLM_CONFIG
    config = LLMConfig.from_env()
    if session_id:
        session_key = provider_vault.VAULT.get(session_id)
        if session_key:
            # Session-only BYOK key; never persisted or returned.
            config.key = session_key
    if LLM_CLIENT is not None and not config.available:
        # Injected clients are usable even when no environment endpoint exists.
        return LLMConfig(url="mock://injected", model="scripted",
                         provider="injected")
    return config


def _restore_design(session, payload: dict, label: str = "Restored design") -> bool:
    """Install a persisted specification as a new committed revision."""
    try:
        spec = Spec.from_dict(payload)
    except (TypeError, ValueError, KeyError):
        return False
    with session._lock:
        session.studio.commit(spec, label=label, component="restore")
        session.versions.clear()
        session.redo_stack.clear()
        session.take_checkpoint(label, "restore", force=True)
    return True


def _session_for_conversation(conversation: dict):
    """Resolve (and if necessary restore) the design session of a conversation."""
    sid = SESSIONS.normalize_id(conversation.get("design_session") or "default")
    existed = SESSIONS.has(sid)
    session = SESSIONS.get(sid)
    _bind_commit(session)
    if not existed:
        stored = get_store().get_design(sid)
        spec = (stored or {}).get("spec") if isinstance(stored, dict) else None
        if isinstance(spec, dict) and spec.get("data"):
            _restore_design(session, spec, "Restored conversation design")
    return session


def _save_design(session, conversation_id: str = "", label: str = "",
                 revision=None, checksum: str | None = None) -> None:
    try:
        studio = session.studio
        get_store().save_design(
            session.session_id, _clean_spec_payload(studio.spec),
            revision=revision if revision is not None else studio.revision,
            checksum=(checksum if checksum is not None else
                      str(studio.solved.get("derived.checksum") or "")),
            label=label, conversation_id=conversation_id or None)
    except Exception:  # noqa: BLE001 - persistence must not break an API call
        pass


def _bind_commit(session) -> None:
    """Persist every successful studio commit for this session."""
    studio = session.studio

    def persist(result: dict) -> None:
        _save_design(session, label=str(result.get("label") or "design change"),
                     revision=result.get("revision"),
                     checksum=str(result.get("checksum") or ""))

    studio.on_commit = persist


# -- design library -------------------------------------------------------
def _design_data(payload) -> dict:
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def _design_summary(payload) -> dict:
    data = _design_data(payload)
    case = data.get("case") or {}
    dial = data.get("dial") or {}
    hands = data.get("hands") or {}
    movement = data.get("movement") or {}
    strap = data.get("strap") or {}
    derived = data.get("derived") or {}
    return {
        "diameter_mm": case.get("diameter_mm"),
        "thickness_mm": case.get("thickness_mm"),
        "lug_to_lug_mm": case.get("lug_to_lug_mm"),
        "material": case.get("material"),
        "finish": case.get("finish"),
        "bezel": case.get("bezel"),
        "water_resistance_m": case.get("water_resistance_m"),
        "dial_color": dial.get("color"),
        "dial_finish": dial.get("finish"),
        "index_style": dial.get("index_style"),
        "date_window": dial.get("date_window"),
        "hands_style": hands.get("style"),
        "strap": strap.get("material"),
        "movement": movement.get("kind"),
        "complications": sorted((movement.get("complications") or {}).keys()),
        "mass_g": derived.get("mass_g"),
    }


def _stored_validation(payload) -> dict:
    try:
        spec = Spec.from_dict(payload) if isinstance(payload, dict) and payload.get("data") else None
        issues = spec.validate() if spec else []
    except Exception:  # noqa: BLE001 - metadata must never break the gallery
        issues = []
    errors = [row for row in issues if row.get("level") == "error"]
    warnings = [row for row in issues if row.get("level") == "warning"]
    return {
        "status": "valid" if not errors else "review",
        "ok": not errors,
        "errors": len(errors),
        "warnings": len(warnings),
    }


def _design_metadata(session_id: str, payload, *, checksum: str = "",
                     revision: int = 0, updated_at: float = 0.0,
                     name: str = "", validation: dict | None = None,
                     live: bool = False, checks: dict | None = None) -> dict:
    data = _design_data(payload)
    meta = data.get("meta") or {}
    summary = _design_summary(payload)
    item = {
        "session_id": session_id,
        "name": str(name or meta.get("name") or "Untitled"),
        "checksum": str(checksum or ""),
        "revision": int(revision or 0),
        "version": int(meta.get("version") or revision or 0),
        "updated_at": float(updated_at or 0.0),
        "mass_g": summary.get("mass_g"),
        "summary": summary,
        "validation": validation or _stored_validation(payload),
        "live": bool(live),
    }
    if checks is not None:
        item["checks"] = checks
    return item


def _live_design_for(session) -> dict:
    studio = session.studio
    with studio.lock:
        payload = _clean_spec_payload(studio.spec)
        checksum = str(studio.solved.get("derived.checksum") or "")
        revision = int(studio.revision or 0)
        issues = [row for row in studio.solved.validate() if row.get("level") == "error"]
        checks = list(studio.checks or [])
        summary = dict(studio.summary or {})
    failed = sum(1 for row in checks if row.get("passed") is False)
    validation = {
        "status": "valid" if not issues and not failed else "review",
        "ok": not issues and not failed,
        "errors": len(issues),
        "warnings": sum(1 for row in checks if row.get("verdict") == "warn"),
        "checks_failed": failed,
        "checks_total": len(checks),
    }
    return _design_metadata(
        session.session_id, payload, checksum=checksum, revision=revision,
        updated_at=time.time(), name=session.title,
        validation=validation, live=True,
        checks={"failed": failed, "total": len(checks),
                "status": summary.get("status") or ""})


def _design_list(current_session) -> list[dict]:
    live = {}
    for item in SESSIONS.list():
        sid = str(item.get("session_id") or "")
        if not sid:
            continue
        try:
            live[sid] = _live_design_for(SESSIONS.get(sid))
        except Exception:  # noqa: BLE001 - one broken session must not hide the rest
            continue
    stored = []
    for row in get_store().list_designs():
        sid = str(row.get("session_id") or "")
        if not sid or sid in live:
            continue
        stored.append(_design_metadata(
            sid, row.get("spec") or {}, checksum=row.get("checksum") or "",
            revision=row.get("revision") or 0,
            updated_at=row.get("updated_at") or 0.0))
    items = list(live.values()) + stored
    items.sort(key=lambda item: item.get("updated_at") or 0.0, reverse=True)
    # The session the browser is looking at is always first so it is obvious.
    current = str(getattr(current_session, "session_id", "") or "")
    items.sort(key=lambda item: 0 if item.get("session_id") == current else 1)
    return items


def _ensure_design_session(session_id: str, *, create: bool = False):
    """Resolve a live session, restoring a persisted design when necessary."""
    sid = SESSIONS.normalize_id(session_id)
    existed = SESSIONS.has(sid)
    if not existed and not create and get_store().get_design(sid) is None:
        return None
    session = SESSIONS.get(sid)
    _bind_commit(session)
    if not existed and sid != "default":
        stored = get_store().get_design(sid)
        payload = (stored or {}).get("spec") if isinstance(stored, dict) else None
        if isinstance(payload, dict) and payload.get("data"):
            _restore_design(session, payload, "Opened design")
    return session


def _commit_created(session, spec, label: str = "Created design") -> None:
    _bind_commit(session)
    with session._lock:
        session.studio.commit(spec, label=label, component="design")
        session.versions.clear()
        session.redo_stack.clear()
        session.take_checkpoint(label, "initial", force=True)
    _save_design(session, label=label)



def _create_conversation(source_session, body: dict) -> tuple[dict, object]:
    """Create a conversation with its own design session.

    A new conversation clones the design the user is currently looking at (so
    it starts from real work), then diverges independently.  Supplying an
    explicit ``design_session`` reuses that design instead.
    """
    requested = str(body.get("design_session") or "").strip()
    sid = SESSIONS.normalize_id(requested or new_store_id("dsn"))
    existed = SESSIONS.has(sid)
    session = SESSIONS.get(sid)
    _bind_commit(session)
    if not existed:
        stored = get_store().get_design(sid) if requested else None
        spec = (stored or {}).get("spec") if isinstance(stored, dict) else None
        if isinstance(spec, dict) and spec.get("data"):
            _restore_design(session, spec, "Restored conversation design")
        else:
            try:
                # A cloned conversation starts from the design the browser is
                # already displaying.  Carry its revision forward so the new
                # studio cannot look older than the model still in the viewport.
                with source_session._lock:
                    clone = source_session.studio.spec.copy()
                    source_revision = int(source_session.studio.revision)
                with session._lock:
                    session.studio.revision = max(
                        int(session.studio.revision), source_revision)
                    # Model generations must move forward too: the viewer
                    # rejects a lower generation as an older model.
                    with source_session._lock:
                        source_generation = int(source_session.studio.generation)
                    session.studio.generation = max(
                        int(session.studio.generation), source_generation)
                    session.studio.commit(clone, label="Conversation started",
                                          component="conversation")
                    session.versions.clear()
                    session.redo_stack.clear()
                    session.take_checkpoint("Conversation started", "initial",
                                            force=True)
            except Exception:  # noqa: BLE001 - fall back to the starter design
                pass
    title = str(body.get("title") or "").strip()
    conversation = get_store().create_conversation(
        title=title or "New conversation", design_session=sid)
    _save_design(session, conversation["id"], "conversation start")
    return conversation, session


def _conversation_payload(conversation: dict, session, *,
                          include_snapshot: bool = False) -> dict:
    store = get_store()
    cid = conversation["id"]
    payload = {
        "conversation": conversation,
        "messages": store.messages(cid),
        "tool_events": store.tool_events(cid, 40),
        "design_refs": store.design_refs(cid, 20),
        "pending": session.pending,
        "session": session.conversation_payload(),
        "design": {
            "session_id": session.session_id,
            "checksum": str(session.studio.solved.get("derived.checksum") or ""),
        },
    }
    if include_snapshot:
        payload["snapshot"] = session.studio.snapshot()
    return payload


def _conversation_route_ids(route: str) -> tuple[str, list[str]]:
    parts = [part for part in route.split("/") if part]
    # ["api", "conversations", "<id>", ...]
    if len(parts) < 3:
        return "", []
    return urllib.parse.unquote(parts[2]), parts[3:]


# ---------------------------------------------------------------------------
# Reverse-engineering project helpers
# ---------------------------------------------------------------------------

def _re_asset_defaults(filename: str, *, kind: str = "",
                       geometry_role: str = "") -> tuple[str, str]:
    suffix = Path(str(filename or "")).suffix.lower()
    default_kind, default_role = re_db.ASSET_EXTENSIONS.get(
        suffix, (re_db.ASSET_OTHER, re_db.ROLE_UNKNOWN))
    return (str(kind or default_kind), str(geometry_role or default_role))


def _media_reference(store, session_id: str, asset_id: str, *, title: str,
                     kind: str, source: str, resolution: dict | None,
                     capture_conditions: dict) -> dict:
    record = reference_db.create_reference(
        session_id, title=title, view=reference_db.VIEW_OTHER,
        projection=reference_db.PROJECTION_UNKNOWN, kind=kind,
        asset_id=asset_id, source=source,
        resolution=resolution or {},
        capture_conditions=capture_conditions or {},
        notes="Derived from bounded media ingestion; evidence only.")
    return store.create_reference(record.to_dict())


def _store_media_ingest(store, session_id: str, body: dict,
                        ingested: dict) -> dict:
    """Persist original bytes plus bounded derived media as session evidence."""
    source = str(body.get("source") or "").strip()
    media_kind = str(ingested.get("media_kind") or "")
    filename = str(ingested.get("filename") or "media")
    blob = ingested.pop("blob")
    original = store.add_reference_asset(
        session_id, filename, str(ingested.get("mime_type") or ""), blob)
    metadata_kind = {
        media_db.MEDIA_IMAGE: re_db.ASSET_IMAGE,
        media_db.MEDIA_VIDEO: re_db.ASSET_OTHER,
        media_db.MEDIA_PDF: re_db.ASSET_DOCUMENT,
    }.get(media_kind, re_db.ASSET_OTHER)
    stored_meta = store.set_re_asset_metadata(
        session_id, original["id"],
        re_db.asset_metadata(
            filename, kind=metadata_kind,
            geometry_role=re_db.ROLE_REFERENCE_ONLY,
            source=source,
            notes=f"media ingest sha256={ingested.get('sha256') or ''}"))
    resolution = {}
    if media_kind in (media_db.MEDIA_IMAGE, media_db.MEDIA_VIDEO):
        media_metadata = ingested.get("metadata") or {}
        width = media_metadata.get("width")
        height = media_metadata.get("height")
        if width and height:
            resolution = {"width": int(width), "height": int(height)}
    capture_conditions = {
        "media_kind": media_kind,
        "source_sha256": str(ingested.get("sha256") or ""),
        "image_extracted": bool(ingested.get("image_extracted")),
        "image_extraction_status": str(
            ingested.get("image_extraction_status") or ""),
        "extraction_status": str(ingested.get("extraction_status") or ""),
        "frame_count": int(ingested.get("frame_count") or 0),
        "confidence_cap": float(ingested.get("confidence_cap") or 0.0),
    }
    if media_kind == media_db.MEDIA_VIDEO:
        capture_conditions["duration_s"] = (
            ingested.get("metadata") or {}).get("duration_s")
    reference_kind = {
        media_db.MEDIA_IMAGE: reference_db.KIND_IMAGE,
        media_db.MEDIA_VIDEO: reference_db.KIND_OTHER,
        media_db.MEDIA_PDF: reference_db.KIND_PDF,
    }.get(media_kind, reference_db.KIND_OTHER)
    reference = _media_reference(
        store, session_id, original["id"],
        title=filename, kind=reference_kind, source=source,
        resolution=resolution, capture_conditions=capture_conditions)

    frame_records = []
    for frame in ingested.get("frames") or []:
        frame_blob = frame.pop("blob", b"")
        frame_asset = store.add_reference_asset(
            session_id, str(frame.get("filename") or "frame.png"),
            str(frame.get("mime_type") or "image/png"), frame_blob)
        frame_meta = re_db.asset_metadata(
            str(frame.get("filename") or "frame.png"), kind=re_db.ASSET_IMAGE,
            geometry_role=re_db.ROLE_REFERENCE_ONLY, source=source,
            original_asset_reference=original["id"],
            notes=(f"video frame {frame.get('frame_id')} at "
                   f"{frame.get('timestamp_s')} s"))
        store.set_re_asset_metadata(session_id, frame_asset["id"], frame_meta)
        frame_reference = _media_reference(
            store, session_id, frame_asset["id"],
            title=(f"{filename} frame {int(frame.get('index') or 0) + 1} "
                   f"@ {frame.get('timestamp_s')} s"),
            kind=reference_db.KIND_IMAGE, source=source,
            resolution={"width": int(frame.get("width") or 0),
                        "height": int(frame.get("height") or 0)},
            capture_conditions={
                "media_kind": "video_frame",
                "frame_id": str(frame.get("frame_id") or ""),
                "timestamp_s": frame.get("timestamp_s"),
                "source_asset_id": original["id"],
                "source_sha256": str(ingested.get("sha256") or ""),
                "confidence_cap": float(ingested.get("confidence_cap") or 0.0),
            })
        frame["asset_id"] = frame_asset["id"]
        frame["reference_id"] = frame_reference["id"]
        frame_records.append(frame)

    thumbnail = ingested.get("thumbnail")
    thumbnail_asset_id = ""
    if isinstance(thumbnail, dict):
        thumbnail_blob = thumbnail.pop("blob", b"")
        if thumbnail_blob:
            thumbnail_asset = store.add_reference_asset(
                session_id,
                f"{Path(filename).stem or 'media'}-thumbnail.png",
                "image/png", thumbnail_blob)
            thumbnail_meta = re_db.asset_metadata(
                f"{Path(filename).stem or 'media'}-thumbnail.png",
                kind=re_db.ASSET_IMAGE,
                geometry_role=re_db.ROLE_REFERENCE_ONLY, source=source,
                original_asset_reference=original["id"],
                notes="bounded thumbnail derived by Pillow")
            store.set_re_asset_metadata(
                session_id, thumbnail_asset["id"], thumbnail_meta)
            thumbnail["asset_id"] = thumbnail_asset["id"]
            thumbnail_asset_id = thumbnail_asset["id"]

    report = dict(ingested)
    report["frames"] = frame_records
    report["asset_id"] = original["id"]
    report["reference_id"] = reference["id"]
    report["asset_metadata"] = stored_meta
    report["frame_asset_ids"] = [item["asset_id"] for item in frame_records]
    report["frame_reference_ids"] = [item["reference_id"]
                                     for item in frame_records]
    report["thumbnail_asset_id"] = thumbnail_asset_id
    report["source"] = source
    report["session_id"] = session_id
    stored = store.create_report(
        session_id, "media_ingest", report, reference_id=reference["id"])
    return {
        "asset": original,
        "metadata": stored_meta,
        "reference": reference,
        "frames": frame_records,
        "thumbnail": thumbnail,
        "text": ingested.get("text"),
        "provenance": stored,
        "image_extracted": bool(stored.get("image_extracted")),
        "session_id": session_id,
    }


def _re_project_payload(session, *, studio=None) -> dict:
    store = get_store()
    project = store.get_re_project_by_session(session.session_id)
    evidence = re_db.evidence_index(store, session.session_id)
    return {
        "project": project,
        "workflow": re_db.workflow(project or {}, evidence),
        "evidence": evidence,
        "disagreements": re_db.measurement_disagreements(
            evidence["measurements"]),
        "media_ingests": store.list_reports(
            session.session_id, kind="media_ingest"),
        "components": [item.to_dict() for item in COMPONENTS.values()],
        "session_id": session.session_id,
        "canonical": _re_canonical_payload(project, session, studio=studio),
    }


def _re_canonical_payload(project, session, *, studio=None) -> dict:
    studio = studio or session.studio
    with studio.lock:
        revision = int(studio.revision)
        checksum = str(studio.solved.get("derived.checksum") or "")
        values = {path: studio.solved.get(path) for component in COMPONENTS.values()
                  for path in component.fields}
    return {
        "schema_version": re_db.RE_SCHEMA_VERSION,
        "design_session": session.session_id,
        "project_id": str((project or {}).get("id") or ""),
        "revision": revision,
        "checksum": checksum,
        "component_scope": {
            component.id: list(component.fields)
            for component in COMPONENTS.values()
        },
        "current_values": values,
        "canonical_mutation_performed": False,
        "note": (
            "This is a read-only binding to the canonical design session. "
            "Reconstructed geometry becomes canonical only through an explicit, "
            "revision-fenced commit in a later phase."),
    }


def _re_reference_image(session_id: str, body: dict):
    """Decode one reference raster from a request or a session-owned asset."""
    raster = body.get("raster")
    if isinstance(raster, dict):
        return calibration_db.GrayImage(
            raster.get("width"), raster.get("height"),
            raster.get("values") or [])
    if body.get("raster_data_url"):
        return calibration_db.GrayImage.from_data_url(str(body["raster_data_url"]))
    reference_id = str(body.get("reference_id") or "")
    reference = get_store().get_reference(reference_id) if reference_id else None
    if reference is None or reference.get("session_id") != str(session_id):
        raise ValueError("a reference with a decodable raster is required")
    asset = get_store().get_reference_asset(
        str(reference.get("asset_id") or ""), include_bytes=True)
    if asset is None:
        raise ValueError("reference asset not found")
    return calibration_db.GrayImage.from_data_url(calibration_db.encode_data_url(
        bytes(asset.get("content") or b""),
        str(asset.get("mime_type") or "application/octet-stream")))


def _re_feature_analysis(session_id: str, body: dict, image, *,
                         checksum: str = "", revision: int = 0) -> dict:
    """Run the existing deterministic analyser and persist its reviewable report."""
    calibration = body.get("calibration")
    if body.get("calibration_id"):
        calibration = get_store().get_calibration(str(body["calibration_id"]))
        if calibration is None or calibration.get("session_id") != str(session_id):
            raise ValueError("unknown calibration")
    report = calibration_db.analyse_image(image, calibration=calibration)
    reference_id = str(body.get("reference_id") or "")
    report.update({
        "kind": "feature",
        "session_id": str(session_id),
        "source_references": [reference_id] if reference_id else [],
        "accuracy_status": "inferred",
        "can_mutate_spec": False,
        "requires_human_review": True,
    })
    return get_store().create_report(
        str(session_id), "feature", report, reference_id=reference_id,
        checksum=str(checksum or ""), revision=revision)


def _re_vision_images(body: dict) -> list[str]:
    images: list[str] = []
    if body.get("raster_data_url"):
        images.append(str(body["raster_data_url"]))
    reference_id = str(body.get("reference_id") or "")
    if reference_id:
        reference = get_store().get_reference(reference_id)
        if reference is not None and reference.get("asset_id"):
            asset = get_store().get_reference_asset(
                str(reference.get("asset_id") or ""), include_bytes=True)
            if asset is not None:
                images.append(calibration_db.encode_data_url(
                    bytes(asset.get("content") or b""),
                    str(asset.get("mime_type") or "application/octet-stream")))
    for item in body.get("images") or []:
        if isinstance(item, str) and item.startswith("data:"):
            images.append(item)
    return list(dict.fromkeys(images))[:6]


def _re_run_feature_job(job, payload: dict) -> dict:
    job.progress(0.15, "loading reference", "decoding the stored raster")
    image = _re_reference_image(job.session_id, payload)
    job.progress(0.45, "extracting features", "running deterministic edge fits")
    report = _re_feature_analysis(job.session_id, payload, image)
    job.progress(0.85, "saving report", "feature report persisted")
    return {"report_id": report["id"], "feature_count": len(report.get("features") or [])}


def _re_run_vision_job(job, payload: dict) -> dict:
    job.progress(0.12, "loading reference", "decoding the stored raster")
    image = _re_reference_image(job.session_id, payload)
    job.progress(0.28, "extracting features", "building adapter context")
    features = calibration_db.analyse_image(image)
    job.progress(0.45, "running vision adapter", str(payload.get("adapter") or ""))
    adapter = vision_db.get_adapter(payload.get("adapter"))
    images = _re_vision_images(payload)
    refs = [str(payload.get("reference_id") or "")] if payload.get("reference_id") else []
    raw = adapter.propose(
        features, images=images, config=_conversation_config(job.session_id),
        progress=lambda value, stage: job.progress(
            0.45 + 0.35 * float(value), stage, "vision adapter progress"),
        cancel=lambda: job.checkpoint())
    report = vision_db.make_vision_report(
        adapter=adapter.name, proposals=raw, reference_ids=refs, image_ids=images,
        feature_report_id=str(payload.get("feature_report_id") or ""),
        limitations=features.get("limitations") or [])
    stored = get_store().create_report(
        job.session_id, "re_vision_proposal", report,
        reference_id=str(payload.get("reference_id") or ""))
    job.progress(0.95, "saving proposal", "review-only proposal persisted")
    return {"report_id": stored["id"], "proposal_count": len(report["proposals"])}


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def _decode_data_url_bytes(value: str) -> bytes:
    import base64
    text = str(value or "").strip()
    if not text:
        raise ValueError("image data URL is required")
    match = re.match(r"^data:([^;,]+)?(;base64)?,(.*)$", text, re.DOTALL)
    if match:
        payload = match.group(3) or ""
        if match.group(2):
            try:
                return base64.b64decode(payload, validate=False)
            except Exception as exc:
                raise ValueError(f"invalid base64 image data: {exc}") from exc
        return payload.encode("utf-8")
    # Raw base64 fallback (no data: prefix).
    try:
        return base64.b64decode(text, validate=True)
    except Exception as exc:
        raise ValueError(f"expected a data URL or base64 image: {exc}") from exc


def _jsonable(obj):
    return json.dumps(obj, default=str, allow_nan=False)


class Handler(BaseHTTPRequestHandler):
    server_version = "watchcad/1.0"
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------
    def log_message(self, fmt, *args):
        if os.environ.get("WATCHCAD_HTTP_LOG"):
            super().log_message(fmt, *args)

    def _send(self, status: int, body: bytes, ctype: str,
              headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, obj, headers: dict | None = None) -> None:
        try:
            body = _jsonable(obj).encode()
        except (ValueError, TypeError) as exc:
            status = 500
            body = _jsonable({"error": f"serialisation: {exc}"}).encode()
        self._send(status, body, "application/json; charset=utf-8", headers)

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"error": message})

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("request body too large")
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid JSON: {exc}")
        if not isinstance(obj, dict):
            raise ValueError("JSON body must be an object")
        return obj

    def _serve_file(self, path: Path, download_name: str | None = None) -> None:
        if not path.is_file():
            self._error(404, "file not found")
            return
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".gltf":
            ctype = "model/gltf+json"
        headers = {}
        if download_name:
            headers["Content-Disposition"] = f'attachment; filename="{download_name}"'
        self._send(200, path.read_bytes(), ctype, headers)

    # -- routes -----------------------------------------------------------
    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if route.startswith("/api/"):
                self._api_get(route, query)
            else:
                self._static(route)
        except RevisionConflict as exc:
            self._error(409, str(exc))
        except RenderGenerationError as exc:
            self._error(422, str(exc))
        except Exception as exc:  # noqa: BLE001 - report, do not kill the server
            traceback.print_exc()
            self._error(500, f"{type(exc).__name__}: {exc}")

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path
        try:
            if not route.startswith("/api/"):
                self._error(404, "not an API route")
                return
            body = self._body()
            self._api_post(route, body)
        except ValueError as exc:
            self._error(400, str(exc))
        except RevisionConflict as exc:
            self._error(409, str(exc))
        except RenderGenerationError as exc:
            self._error(422, str(exc))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._error(500, f"{type(exc).__name__}: {exc}")

    # -- sessions ---------------------------------------------------------
    def _session_id(self, query: dict | None = None, body: dict | None = None) -> str:
        value = self.headers.get("X-WatchCAD-Session") or ""
        if not value and query:
            value = (query.get("session") or [""])[0]
        if not value and body:
            value = str(body.get("session_id") or "")
        return value or "default"

    def _session(self, query: dict | None = None, body: dict | None = None):
        session = SESSIONS.get(self._session_id(query, body))
        _bind_commit(session)
        return session

    def _store_preview(self, session_id: str, spec, *, base_revision: int) -> str:
        token = secrets.token_hex(12)
        with _OPTIMISE_PREVIEW_LOCK:
            now = time.time()
            for key in list(OPTIMISE_PREVIEWS):
                if now - OPTIMISE_PREVIEWS[key]["at"] > OPTIMISE_PREVIEW_TTL_S:
                    OPTIMISE_PREVIEWS.pop(key, None)
            OPTIMISE_PREVIEWS[(session_id, token)] = {
                "spec": spec.copy(), "at": now,
                "base_revision": int(base_revision),
            }
        return token

    def _preview_entry(self, query: dict | None = None, body: dict | None = None):
        token = ""
        if query:
            token = str((query.get("preview") or [""])[0] or "")
        if not token and body:
            token = str(body.get("preview") or "")
        if not token:
            return None
        key = (self._session_id(query, body), token)
        with _OPTIMISE_PREVIEW_LOCK:
            entry = OPTIMISE_PREVIEWS.get(key)
            if entry is None:
                return None
            if time.time() - entry["at"] > OPTIMISE_PREVIEW_TTL_S:
                OPTIMISE_PREVIEWS.pop(key, None)
                return None
            return entry

    def _preview_spec(self, query: dict | None = None, body: dict | None = None):
        entry = self._preview_entry(query, body)
        return entry["spec"] if entry else None

    def _reference_image(self, session, body: dict):
        """Decode one reference raster from a body or a session-owned asset."""
        return _re_reference_image(session.session_id, body)

    def _evidence_measurements(self, session, body: dict) -> list[dict]:
        ids = body.get("measurement_ids")
        if isinstance(ids, list) and ids:
            items = []
            for value in ids:
                record = get_store().get_measurement(str(value))
                if record is None or record.get("session_id") != session.session_id:
                    raise ValueError(f"unknown measurement {value!r}")
                items.append(record)
            return items
        return get_store().list_measurements(session.session_id)

    def _expected_revision(self, body: dict, query: dict | None = None):
        raw = body.get("expected_revision")
        if raw in (None, ""):
            raw = None
        if raw is None and query:
            raw = (query.get("revision") or [""])[0]
        if raw in (None, ""):
            return None
        return raw

    def _api_get(self, route: str, query: dict) -> None:
        session = self._session(query)
        studio = session.studio
        if route == "/api/starters":
            self._json(200, {"starters": starter_catalog(),
                             "benchmarks": benchmark_catalog(),
                             "default": DEFAULT_STARTER})
            return
        if route == "/api/designs":
            self._json(200, {"designs": _design_list(session),
                             "current": session.session_id})
            return
        if route == "/api/conversations":
            search = (query.get("q") or [""])[0]
            self._json(200, {"conversations": get_store().list_conversations(search),
                             "current": session.session_id})
            return
        if route.startswith("/api/conversations/"):
            self._conversation_get(route)
            return
        if route == "/api/references":
            component = str((query.get("component") or [""])[0] or "")
            view = str((query.get("view") or [""])[0] or "")
            self._json(200, {
                "references": get_store().list_references(
                    session.session_id, component=component, view=view),
                "views": list(reference_db.VIEW_CHOICES),
                "projections": list(reference_db.PROJECTION_CHOICES),
                "kinds": list(reference_db.KIND_CHOICES),
                "session_id": session.session_id,
            })
            return
        if route == "/api/references/detail":
            reference_id = str((query.get("id") or [""])[0] or "")
            record = get_store().get_reference(reference_id)
            if record is None or record.get("session_id") != session.session_id:
                self._error(404, f"unknown reference {reference_id!r}")
                return
            payload = dict(record)
            payload["calibrations"] = get_store().list_calibrations(
                session.session_id, reference_id=reference_id)
            payload["measurements"] = get_store().list_measurements(
                session.session_id, reference_id=reference_id)
            self._json(200, payload)
            return
        if route == "/api/references/asset":
            reference_id = str((query.get("id") or [""])[0] or "")
            record = get_store().get_reference(reference_id)
            if record is None or record.get("session_id") != session.session_id:
                self._error(404, f"unknown reference {reference_id!r}")
                return
            asset_id = str(record.get("asset_id") or "")
            asset = get_store().get_reference_asset(asset_id, include_bytes=True)
            if asset is None or asset.get("session_id") != session.session_id:
                self._error(404, "reference asset not found")
                return
            self._send(200, bytes(asset.get("content") or b""),
                       asset.get("mime_type") or "application/octet-stream")
            return
        if route == "/api/calibrations":
            reference_id = str((query.get("reference_id") or [""])[0] or "")
            self._json(200, {"calibrations": get_store().list_calibrations(
                session.session_id, reference_id=reference_id)})
            return
        if route == "/api/measurements":
            reference_id = str((query.get("reference_id") or [""])[0] or "")
            target = str((query.get("target") or [""])[0] or "")
            items = get_store().list_measurements(
                session.session_id, reference_id=reference_id, target=target)
            payload = measurement_db.summary(items)
            payload["measurements"] = items
            self._json(200, payload)
            return
        if route == "/api/reconstruction/reports":
            self._json(200, {
                "reports": get_store().list_reports(
                    session.session_id, kind=(
                        (query.get("kind") or [""])[0] or "")),
                "session_id": session.session_id,
            })
            return
        if route == "/api/reconstruction/report":
            report_id = (query.get("id") or [""])[0]
            report = get_store().get_report(report_id)
            if report is None or report.get("session_id") != session.session_id:
                self._error(404, f"unknown report {report_id!r}")
                return
            self._json(200, {"report": report})
            return

        if route == "/api/appearance/capabilities":
            cfg = _conversation_config(session.session_id)
            self._json(200, {
                "available": appearance_db.vision_available(),
                "llm_available": bool(cfg.available),
                "llm_vision_configured": bool(cfg.vision_model or cfg.model),
                "paths": list(appearance_db.APPEARANCE_PATHS),
                "max_single_view_confidence": appearance_db.MAX_SINGLE_VIEW_CONFIDENCE,
                "max_llm_confidence": appearance_db.MAX_LLM_CONFIDENCE,
                "notes": [
                    "Deterministic appearance analysis is local and review-only.",
                    "No dimension, movement identity or gem count is inferred from pixels.",
                    "Accepted appearance patches still require explicit review and a revision fence.",
                ],
            })
            return
        if route == "/api/engineering/reports":
            self._json(200, {
                "reports": get_store().list_reports(
                    session.session_id, kind=(
                        (query.get("kind") or [""])[0] or "")),
                "session_id": session.session_id,
            })
            return
        # -- reverse-engineering phase 2: jobs and vision -------------------
        if route == "/api/re/jobs":
            job_id = str((query.get("id") or [""])[0] or "")
            if job_id:
                job = RE_JOBS.get(job_id, session.session_id)
                if job is None:
                    self._error(404, f"unknown job {job_id!r}")
                    return
                self._json(200, {"job": job.to_dict()})
                return
            self._json(200, {
                "jobs": [job.to_dict() for job in RE_JOBS.list(session.session_id)],
                "session_id": session.session_id,
            })
            return
        if route == "/api/re/vision/adapters":
            self._json(200, {"adapters": vision_db.adapter_catalog(),
                             "accuracy_statuses": list(vision_db.ACCURACY_STATUSES)})
            return
        if route == "/api/re/vision/proposals":
            self._json(200, {
                "proposals": get_store().list_reports(
                    session.session_id, kind="re_vision_proposal"),
                "session_id": session.session_id,
            })
            return
        # -- reverse-engineering phase 3: plans, commits and rollback -------
        if route == "/api/re/geometry/plans":
            kinds = ("re_alignment", "re_geometry_plan", "re_geometry_approval",
                     "re_geometry_commit", "re_rollback")
            self._json(200, {
                "plans": [row for row in get_store().list_reports(session.session_id)
                          if row.get("kind") in kinds],
                "session_id": session.session_id,
            })
            return
        if route == "/api/re/commits":
            kinds = ("re_geometry_commit", "re_commit", "re_rollback")
            self._json(200, {
                "commits": [row for row in get_store().list_reports(session.session_id)
                            if row.get("kind") in kinds],
                "session_id": session.session_id,
            })
            return
        if route == "/api/re/mechanisms":
            kinds = ("re_mechanism", "re_mechanism_review")
            self._json(200, {
                "mechanisms": [row for row in get_store().list_reports(session.session_id)
                               if row.get("kind") in kinds],
                "session_id": session.session_id,
            })
            return
        if route == "/api/re/mechanism/schema":
            self._json(200, {
                "component_classes": list(mechanics_db.COMPONENT_CLASSES),
                "relation_classes": list(mechanics_db.RELATION_CLASSES),
                "accuracy_statuses": list(mechanics_db.ACCURACY_STATUSES),
                "canonical_components": mechanics_db.canonical_component_ids(),
                "can_mutate_spec": False,
            })
            return
        if route == "/api/re/validation":
            kinds = ("re_validation", "re_review", "re_commit")
            self._json(200, {
                "reports": [row for row in get_store().list_reports(session.session_id)
                            if row.get("kind") in kinds],
                "session_id": session.session_id,
                "checksum": str(studio.solved.get("derived.checksum") or ""),
                "revision": studio.revision,
            })
            return
        # -- reverse-engineering data foundation ---------------------------
        if route == "/api/re/projects":
            current = get_store().get_re_project_by_session(session.session_id)
            projects = get_store().list_re_projects()
            for item in projects:
                item["current"] = item.get("id") == (current or {}).get("id")
            self._json(200, {"projects": projects,
                             "session_id": session.session_id})
            return
        if route == "/api/re/project":
            self._json(200, _re_project_payload(session, studio=studio))
            return
        if route == "/api/re/canonical":
            project = get_store().get_re_project_by_session(session.session_id)
            self._json(200, _re_canonical_payload(project, session, studio=studio))
            return
        if route == "/api/re/assets":
            assets = get_store().list_reference_assets(session.session_id)
            metadata = {row["asset_id"]: row
                        for row in get_store().list_re_asset_metadata(
                            session.session_id)}
            for asset in assets:
                asset["metadata"] = metadata.get(asset["id"], {})
            self._json(200, {"assets": assets, "session_id": session.session_id})
            return
        if route == "/api/re/asset":
            asset_id = str((query.get("id") or [""])[0] or "")
            asset = get_store().get_reference_asset(asset_id)
            if asset is None or asset.get("session_id") != session.session_id:
                self._error(404, f"unknown asset {asset_id!r}")
                return
            asset["metadata"] = get_store().get_re_asset_metadata(asset_id) or {}
            self._json(200, {"asset": asset})
            return
        if route == "/api/re/asset-bytes":
            asset_id = str((query.get("id") or [""])[0] or "")
            asset = get_store().get_reference_asset(asset_id, include_bytes=True)
            if asset is None or asset.get("session_id") != session.session_id:
                self._error(404, f"unknown asset {asset_id!r}")
                return
            self._send(200, bytes(asset.get("content") or b""),
                       asset.get("mime_type") or "application/octet-stream")
            return
        if route == "/api/re/measurements/disagreements":
            target = str((query.get("target") or [""])[0] or "")
            rows = get_store().list_measurements(session.session_id, target=target)
            self._json(200, re_db.measurement_disagreements(rows))
            return
        if route == "/api/engineering/kernel":
            self._json(200, kernel_db.probe_step())
            return
        if route == "/api/engineering/assembly":
            with studio.lock:
                report = interference_db.assembly_report(
                    studio.scene_for("high"), spec=studio.solved)
                report["revision"] = studio.revision
            self._json(200, report)
            return
        if route == "/api/engineering/tolerances":
            reports = get_store().list_reports(session.session_id, kind="tolerance")
            latest = reports[0] if reports else {}
            entries = list(latest.get("entries") or [])
            current_checksum = str(studio.solved.get("derived.checksum") or "")
            self._json(200, {
                "entries": entries,
                "nominals": {row.get("path"): studio.solved.get(row.get("path", ""))
                             for row in entries},
                "critical_paths": list(readiness_db.CRITICAL_TOLERANCE_PATHS),
                "report_id": str(latest.get("id") or ""),
                "checksum": str(latest.get("checksum") or ""),
                "stale": bool(latest and latest.get("checksum")
                              and latest.get("checksum") != current_checksum),
                "revision": studio.revision,
            })
            return
        if route == "/api/engineering/readiness":
            with studio.lock:
                report = readiness_db.derive_readiness(
                    spec=studio.solved, checks=studio.checks,
                    scene=studio.scene_for("high"),
                    reports=get_store().list_reports(session.session_id),
                    kernel=kernel_db.probe_step())
                report["revision"] = studio.revision
            self._json(200, {"readiness": report})
            return
        if route == "/api/engineering/calibre":
            movement_id = (query.get("id") or [""])[0]
            try:
                with studio.lock:
                    report = calibre_geometry.calibre_geometry(
                        movement_id, spec=studio.solved)
                    report["revision"] = studio.revision
            except KeyError as exc:
                self._error(404, str(exc))
                return
            self._json(200, report)
            return
        # -- source-grounded research, intelligence and assembly ------------
        if route == "/api/intelligence/catalogue":
            self._json(200, {
                "models": research_db.research_catalog(),
                "starters": starter_catalog(),
                "benchmarks": benchmark_catalog(),
                "default": DEFAULT_STARTER,
                "statuses": [research_db.DOCUMENTED, research_db.OBSERVED,
                             research_db.ESTIMATED, research_db.INFERRED,
                             research_db.UNKNOWN],
            })
            return
        if route == "/api/intelligence/research":
            search_text = (query.get("q") or query.get("query") or [""])[0]
            include_web = str((query.get("web") or [""])[0]).lower() in (
                "1", "true", "yes")
            try:
                report = research_db.research(search_text, include_web=include_web)
            except research_db.ResearchError as exc:
                self._error(400, str(exc))
                return
            report["checksum"] = str(studio.solved.get("derived.checksum") or "")
            self._json(200, {"research": report})
            return
        if route == "/api/intelligence/ml/adapters":
            task = str((query.get("task") or [""])[0] or "")
            try:
                adapters = ml_db.adapter_catalog(task)
            except ml_db.IntelligenceError as exc:
                self._error(400, str(exc))
                return
            self._json(200, {
                "adapters": adapters,
                "tasks": list(ml_db.TASKS),
                "accuracy_statuses": list(ml_db.ACCURACY_STATUSES),
                "confidence_cap": ml_db.MAX_CONFIDENCE,
                "can_mutate_spec": False,
            })
            return
        intelligence_kinds = ("watch_research", "ml_intelligence",
                              "assembly_intelligence")
        if route == "/api/intelligence/reports":
            kind = str((query.get("kind") or [""])[0] or "")
            rows = get_store().list_reports(session.session_id, kind=kind)
            if kind:
                rows = [row for row in rows if row.get("kind") == kind]
            else:
                rows = [row for row in rows if row.get("kind") in intelligence_kinds]
            self._json(200, {"reports": rows, "session_id": session.session_id,
                             "kinds": list(intelligence_kinds)})
            return
        if route == "/api/intelligence/report":
            report_id = str((query.get("id") or [""])[0] or "")
            report = get_store().get_report(report_id) if report_id else None
            if report is None or report.get("session_id") != session.session_id:
                self._error(404, f"unknown intelligence report {report_id!r}")
                return
            self._json(200, {"report": report})
            return
        if route == "/api/intelligence/assembly":
            report_id = str((query.get("id") or [""])[0] or "")
            if report_id:
                report = get_store().get_report(report_id)
                if (report is None
                        or report.get("session_id") != session.session_id
                        or report.get("kind") != "assembly_intelligence"):
                    self._error(404, f"unknown assembly report {report_id!r}")
                    return
                self._json(200, {"report": report})
                return
            with studio.lock:
                report = assembly_db.build_assembly(
                    studio.solved, scene=studio.scene_for("low"))
                report["revision"] = studio.revision
            self._json(200, {"report": report})
            return
        if route == "/api/settings":
            self._json(200, self._settings_payload(session.session_id))
            return
        if route == "/api/providers":
            config = _conversation_config(session.session_id)
            self._json(200, {
                "providers": provider_vault.catalog(),
                "settings": app_settings.public_settings(),
                "active": dict(config.public_dict(),
                               session_key=provider_vault.VAULT.has(
                                   session.session_id)),
                "capabilities": provider_vault.preset_capabilities(
                    config.provider, config.model),
                "security": _provider_security(),
            })
            return
        if route == "/api/state":
            payload = studio.snapshot({"session": session.conversation_payload(),
                                       "agent": session.last_agent})
            self._json(200, payload)
        elif route == "/api/render/status":
            with studio.lock:
                payload = dict(studio.render_status)
                payload.update({
                    "revision": studio.revision,
                    "generation": studio.generation,
                    "checksum": str(studio.solved.get("derived.checksum") or ""),
                    "modification_id": studio.modification_id,
                })
            self._json(200, payload)
        elif route == "/api/component/context":
            selection = (query.get("component") or query.get("part")
                         or query.get("name") or [""])[0]
            try:
                self._json(200, component_context(studio, selection))
            except UnknownComponent as exc:
                self._error(400, str(exc))
        elif route == "/api/critic":
            selection = (query.get("component") or query.get("part")
                         or query.get("name") or [""])[0]
            try:
                self._json(200, critique(studio, selection or None))
            except UnknownComponent as exc:
                self._error(400, str(exc))
        elif route == "/api/schema":
            self._json(200, _schema_payload(studio))
        elif route == "/api/movements":
            def number(name):
                raw = (query.get(name) or [""])[0]
                try:
                    return float(raw) if raw not in ("", None) else None
                except ValueError:
                    return None
            catalog = movement_db.catalog()
            catalog["movements"] = movement_db.search(
                (query.get("q") or [""])[0],
                maker=(query.get("maker") or [""])[0],
                type=(query.get("type") or [""])[0],
                min_diameter=number("min_diameter"),
                max_diameter=number("max_diameter"),
                min_thickness=number("min_thickness"),
                max_thickness=number("max_thickness"),
                include_unknown=bool((query.get("include_unknown") or [""])[0]))
            catalog["filters"] = {key: (query.get(key) or [""])[0]
                                  for key in ("q", "maker", "type", "min_diameter",
                                              "max_diameter", "min_thickness", "max_thickness")}
            self._json(200, catalog)
        elif route == "/api/movements/detail":
            movement_id = (query.get("id") or [""])[0]
            record = movement_db.get_record(movement_id)
            if record is None:
                self._error(404, f"unknown movement {movement_id!r}")
                return
            with studio.lock:
                solved = studio.solved
                self._json(200, {
                    "record": record,
                    "provenance": movement_db.field_provenance(record),
                    "missing": movement_db.missing_fields(record),
                    "compatibility": movement_db.compatibility(solved, record),
                    "envelope": movement_db.envelope(solved, record),
                    "current": {
                        "movement": solved.get("movement.base_calibre"),
                        "calibre_id": solved.get("movement.calibre_id"),
                        "case_diameter_mm": solved.get("case.diameter_mm"),
                        "case_thickness_mm": solved.get("case.thickness_mm"),
                        "checksum": solved.get("derived.checksum"),
                    },
                    "sources": record.get("sources_full", []),
                    "schema_version": movement_db.MOVEMENT_SCHEMA_VERSION,
                })
        elif route in ("/api/scene", "/api/model.glb"):
            quality = (query.get("quality") or ["high"])[0]
            requested_revision = (query.get("revision") or [""])[0]
            session_id = self._session_id(query)
            preview_token = str((query.get("preview") or [""])[0] or "")
            entry = self._preview_entry(query)
            preview = entry["spec"] if entry else None
            preview_id = preview_token if preview is not None else ""
            with studio.lock:
                if requested_revision not in ("", None):
                    try:
                        wanted = int(requested_revision)
                    except (TypeError, ValueError) as exc:
                        raise RevisionConflict(requested_revision, studio.revision) from exc
                    if wanted != studio.revision:
                        raise RevisionConflict(wanted, studio.revision)
                if entry and int(entry.get("base_revision") or 0) != studio.revision:
                    raise RevisionConflict(entry.get("base_revision"), studio.revision)
                if preview is not None:
                    scene = build_scene(preview, quality)
                    name = preview.get("meta.name") or "watch"
                    checksum = str(preview.get("derived.checksum") or "")
                else:
                    scene = studio.scene_for(quality)
                    name = studio.solved.get("meta.name") or "watch"
                    checksum = str(studio.solved.get("derived.checksum") or "")
                generation = studio.next_generation()
                headers = studio.model_headers(
                    generation, preview=preview is not None,
                    session_id=session_id, checksum=checksum,
                    preview_id=preview_id,
                )
                if route == "/api/scene":
                    parts = [p.to_viewer() for p in scene.get("parts", [])]
                    payload = {"parts": parts,
                               "tree": scene.get("tree", {}),
                               "mass_g": scene.get("mass_g", 0),
                               "bounds": scene.get("bounds", {}),
                               "triangles": scene.get("triangles", 0),
                               "quality": scene.get("quality", "high"),
                               "preview": preview is not None,
                               "revision": studio.revision,
                               "generation": generation,
                               "checksum": checksum,
                               "session_id": session_id,
                               "modification_id": studio.modification_id,
                               "preview_id": preview_id}
                    self._json(200, payload, headers)
                    return
                # Preview specs differ from the live spec at the same revision.
                # Including the token prevents a preview from reusing the
                # baseline GLB (or another preview's GLB) from the same cache.
                key = (studio.revision, quality, preview_token)
                data = studio._models.get(key)
                cached = data is not None
                if data is None:
                    model_extras = {"watchcad": {
                        "session_id": session_id,
                        "revision": studio.revision,
                        "checksum": checksum,
                        "modification_id": studio.modification_id,
                        "preview": preview is not None,
                        "preview_id": preview_id,
                    }}
                    data = mesh_kernel.to_glb(
                        list(scene.get("parts", [])), str(name), extras=model_extras)
                    studio._models[key] = data
            _render_log("model_exported", revision=studio.revision,
                        generation=generation, preview=preview is not None,
                        quality=quality, bytes=len(data), cached=cached)
            self._send(200, data, "model/gltf-binary", headers)
        elif route == "/api/builds":
            self._json(200, studio.last_build.to_dict() if studio.last_build else {"build": None})
        elif route == "/api/session":
            self._json(200, session.to_dict())
        elif route == "/api/sessions":
            self._json(200, {"sessions": SESSIONS.list(),
                             "current": session.session_id})
        elif route == "/api/agent/tools":
            self._json(200, {"tools": tool_catalog(),
                             "knowledge": knowledge_summary(),
                             "knowledge_categories": knowledge_categories()})
        elif route == "/api/agent/history":
            payload = session.conversation_payload()
            payload["memory"] = session.memory.to_dict()
            payload["history"] = session.history(40)
            payload["pending"] = session.pending
            self._json(200, payload)
        elif route == "/api/agent/nlp":
            self._json(200, detect_intent((query.get("q") or [""])[0]).to_dict())
        elif route == "/api/agent/knowledge":
            q = (query.get("q") or [""])[0]
            self._json(200, knowledge_lookup(q, category=(query.get("category") or [None])[0]))
        elif route == "/api/agent/version":
            key = (query.get("id") or [""])[0]
            target = next((v for v in session.versions
                           if str(v.version_id) == key or str(v.index) == key), None)
            if target is None:
                self._error(404, f"unknown version {key}")
                return
            self._json(200, target.to_dict(include_spec=True))
        elif route == "/api/components":
            self._json(200, {
                "components": [component.to_dict() for component in COMPONENTS.values()],
            })
        elif route == "/api/agent/variants":
            self._json(200, {"variants": build_variants(studio)})
        elif route == "/api/download/file":
            self._download_file(query)
        elif route == "/api/download/zip":
            self._download_zip(query)
        else:
            self._error(404, f"unknown endpoint {route}")

    def _api_post(self, route: str, body: dict) -> None:
        session = self._session(body=body)
        studio = session.studio

        if route in ("/api/chat", "/api/agent/run"):
            conversation_id = str(body.get("conversation_id") or "").strip()
            if conversation_id:
                conversation = get_store().get_conversation(conversation_id)
                if conversation is not None:
                    session = _session_for_conversation(conversation)
                    studio = session.studio
            expected = self._expected_revision(body)
            if expected is not None:
                with studio.lock:
                    try:
                        wanted = int(expected)
                    except (TypeError, ValueError) as exc:
                        raise RevisionConflict(expected, studio.revision) from exc
                    if wanted != studio.revision:
                        raise RevisionConflict(wanted, studio.revision)

        if route == "/api/designs":
            starter = str(body.get("starter") or DEFAULT_STARTER)
            name = str(body.get("name") or "").strip()
            try:
                spec = build_starter(starter, name or None)
            except KeyError:
                self._error(400, f"unknown starter {starter!r}")
                return
            created = SESSIONS.create(name or str(spec.get("meta.name") or ""))
            _commit_created(created, spec, "Created design")
            self._json(200, {"session_id": created.session_id,
                             "design": _live_design_for(created),
                             "state": created.studio.snapshot()})
            return
        if route == "/api/designs/duplicate":
            source_id = str(body.get("session_id") or session.session_id)
            source = _ensure_design_session(source_id)
            if source is None:
                self._error(404, f"unknown design {source_id!r}")
                return
            with source.studio.lock:
                spec = source.studio.spec.copy()
            base_name = str(spec.get("meta.name") or "Untitled")
            name = str(body.get("name") or f"{base_name} copy").strip()
            spec.data["meta"]["name"] = name
            created = SESSIONS.create(name)
            _commit_created(created, spec, "Duplicated design")
            self._json(200, {"session_id": created.session_id,
                             "design": _live_design_for(created),
                             "state": created.studio.snapshot()})
            return
        if route == "/api/designs/rename":
            sid = SESSIONS.normalize_id(str(body.get("session_id") or session.session_id))
            name = str(body.get("name") or "").strip()
            if not name:
                self._error(400, "name is required")
                return
            live = SESSIONS.get(sid) if SESSIONS.has(sid) else None
            stored = get_store().rename_design(sid, name)
            if live is not None:
                live.title = name
                # ``snapshot()`` reports the solved copy, so a rename must touch
                # both documents; otherwise the library card and the opened
                # design disagree until the next solve.
                for target in (live.studio.spec, live.studio.solved):
                    target.data.setdefault("meta", {})["name"] = name
                _save_design(live, label="Renamed design")
            if live is None and stored is None:
                self._error(404, f"unknown design {sid!r}")
                return
            item = (_live_design_for(live) if live is not None else
                    _design_metadata(sid, (stored or {}).get("spec") or {},
                                     checksum=(stored or {}).get("checksum") or "",
                                     revision=(stored or {}).get("revision") or 0,
                                     updated_at=(stored or {}).get("updated_at") or 0.0))
            self._json(200, {"design": item, "designs": _design_list(session)})
            return
        if route == "/api/designs/delete":
            sid = SESSIONS.normalize_id(str(body.get("session_id") or ""))
            if not sid or sid == "default":
                self._error(400, "the default design cannot be deleted")
                return
            dropped = SESSIONS.drop(sid)
            deleted = get_store().delete_design(sid)
            self._json(200, {"deleted": bool(dropped or deleted),
                             "designs": _design_list(session)})
            return
        if route == "/api/designs/open":
            sid = SESSIONS.normalize_id(str(body.get("session_id") or ""))
            target = _ensure_design_session(sid)
            if target is None:
                self._error(404, f"unknown design {sid!r}")
                return
            self._json(200, {"session_id": target.session_id,
                             "design": _live_design_for(target),
                             "state": target.studio.snapshot()})
            return
        if route == "/api/conversations":
            conversation, target = _create_conversation(session, body)
            payload = _conversation_payload(conversation, target,
                                            include_snapshot=True)
            self._json(200, payload)
            return
        if route.startswith("/api/conversations/"):
            self._conversation_post(route, body)
            return
        if route == "/api/chat":
            self._chat(body)
            return
        if route == "/api/chat/stop":
            self._chat_stop(body)
            return
        if route in ("/api/chat/approve", "/api/chat/reject"):
            self._chat_approval(body, route.endswith("approve"))
            return
        if route == "/api/settings":
            patch = body.get("settings") if isinstance(body.get("settings"), dict) else body
            app_settings.save_settings(patch)
            self._json(200, self._settings_payload(session.session_id))
            return
        if route == "/api/providers/save":
            provider = str(body.get("provider") or "openai-compatible").strip()
            preset = provider_vault.PROVIDERS.get(provider) \
                or provider_vault.PROVIDERS["openai-compatible"]
            endpoint = str(body.get("endpoint") or preset["url"]).strip()
            model = str(body.get("model") or preset["model"]).strip()
            vision = str(body.get("vision_model") or "").strip()
            if not provider_vault.endpoint_scheme_ok(endpoint):
                self._error(400, "endpoint must be http:// or https://")
                return
            app_settings.save_settings({
                "provider": provider,
                "url": endpoint,
                "model": model,
                "vision_model": vision,
            })
            key = str(body.get("key") or "").strip()
            if key:
                provider_vault.VAULT.set(session.session_id, key)
            payload = self._settings_payload(session.session_id)
            payload["providers"] = provider_vault.catalog()
            payload["active"] = dict(
                _conversation_config(session.session_id).public_dict(),
                session_key=provider_vault.VAULT.has(session.session_id))
            payload["capabilities"] = provider_vault.preset_capabilities(
                provider, model)
            payload["security"] = _provider_security()
            self._json(200, payload)
            return
        if route == "/api/providers/remove":
            provider_vault.VAULT.clear(session.session_id)
            payload = self._settings_payload(session.session_id)
            payload["active"] = dict(
                _conversation_config(session.session_id).public_dict(),
                session_key=False)
            payload["capabilities"] = provider_vault.preset_capabilities(
                _conversation_config(session.session_id).provider,
                _conversation_config(session.session_id).model)
            payload["security"] = _provider_security()
            self._json(200, payload)
            return
        if route == "/api/providers/test":
            result = provider_vault.probe(body, session.session_id)
            self._json(200, result)
            return

        # -- source-grounded research, intelligence and assembly -----------
        if route == "/api/intelligence/research":
            query = body.get("query") or body.get("q") or ""
            include_web = bool(body.get("web") or body.get("include_web"))
            try:
                report = research_db.research(query, include_web=include_web)
            except research_db.ResearchError as exc:
                self._error(400, str(exc))
                return
            report["id"] = new_store_id("rpt")
            report["checksum"] = str(studio.solved.get("derived.checksum") or "")
            stored = get_store().create_report(
                session.session_id, "watch_research", report,
                checksum=report["checksum"], revision=studio.revision)
            self._json(200, {"report": stored})
            return

        if route == "/api/intelligence/ml/analyse":
            task = str(body.get("task") or "")
            name = str(body.get("adapter") or "") or None
            payload = body.get("payload") if isinstance(body.get("payload"), dict) else {
                key: value for key, value in body.items()
                if key not in ("task", "adapter", "expected_revision", "note")}
            try:
                adapter = ml_db.get_adapter(task, name)
                result = adapter.run(payload)
                # normalise_result is the single gate that enforces the review
                # envelope, confidence cap and exact-claim rejection.
                result = ml_db.normalise_result(
                    task, result, adapter=adapter.name,
                    evidence=payload.get("evidence") or payload.get("reference_ids"))
            except ml_db.IntelligenceError as exc:
                self._error(400, str(exc))
                return
            result["id"] = new_store_id("rpt")
            result["checksum"] = str(studio.solved.get("derived.checksum") or "")
            stored = get_store().create_report(
                session.session_id, "ml_intelligence", result,
                checksum=result["checksum"], revision=studio.revision)
            self._json(200, {"report": stored})
            return

        if route == "/api/intelligence/assembly/build":
            query = body.get("query") or (studio.solved.get("meta.name") or "")
            self._check_studio_revision(studio, body)
            with studio.lock:
                research = None
                try:
                    research = research_db.research(
                        query, include_web=bool(body.get("web")))
                except research_db.ResearchError:
                    research = None
                observations = body.get("observations") or []
                if not isinstance(observations, list):
                    self._error(400, "observations must be a list")
                    return
                report = assembly_db.build_report(
                    studio.solved, research=research, observations=observations,
                    verification=studio.checks, scene=studio.scene_for("low"))
                report["id"] = new_store_id("rpt")
                report["revision"] = studio.revision
            stored = get_store().create_report(
                session.session_id, "assembly_intelligence", report,
                checksum=str(report.get("checksum") or ""), revision=studio.revision)
            self._json(200, {"report": stored})
            return

        if route == "/api/intelligence/assembly/review":
            report_id = str(body.get("id") or "")
            report = get_store().get_report(report_id) if report_id else None
            if (report is None or report.get("session_id") != session.session_id
                    or report.get("kind") != "assembly_intelligence"):
                self._error(404, f"unknown assembly report {report_id!r}")
                return
            decision = str(body.get("decision") or "").strip().lower()
            if decision not in ("accepted", "rejected", "needs_review"):
                self._error(400, "decision must be accepted, rejected or needs_review")
                return
            hypothesis_id = str(body.get("hypothesis_id") or "")
            hypotheses = (report.get("hypotheses") or {}).get("hypotheses") or []
            target = next((h for h in hypotheses
                           if str(h.get("id")) == hypothesis_id), None)
            if target is None:
                self._error(404, f"unknown hypothesis {hypothesis_id!r}")
                return
            if decision == "accepted":
                evidence = str(body.get("evidence") or "").strip()
                if len(evidence) < 8:
                    self._error(400, "accepting a hypothesis requires discriminating "
                                     "evidence of at least 8 characters")
                    return
                target["review"] = {
                    "status": "reviewed", "decision": "accepted",
                    "reviewer": str(body.get("reviewer") or "user")[:120],
                    "note": evidence[:600],
                }
                # A reviewed hypothesis is still an unconfirmed study layout:
                # accepting evidence upgrades its status, never its identity.
                target["status"] = "observed" if any(
                    str(row.get("accuracy_status") or "").lower() == "observed"
                    for row in (body.get("observations") or [])) else "inferred"
            else:
                target["review"] = {
                    "status": "reviewed" if decision != "needs_review" else "needs_review",
                    "decision": decision,
                    "reviewer": str(body.get("reviewer") or "user")[:120],
                    "note": str(body.get("note") or "")[:600],
                }
            accepted = sum(1 for h in hypotheses
                           if (h.get("review") or {}).get("decision") == "accepted")
            report.setdefault("review_summary", {}).update({
                "observed_count": accepted,
                "hypothesis_count": len(hypotheses),
                "updated_at": time.time(),
            })
            stored = get_store().update_report(report_id, report)
            self._json(200, {"report": stored, "hypothesis": target})
            return

        if route == "/api/intelligence/apply":
            report_id = str(body.get("id") or "")
            report = get_store().get_report(report_id) if report_id else None
            if (report is None or report.get("session_id") != session.session_id
                    or report.get("kind") != "assembly_intelligence"):
                self._error(404, f"unknown assembly report {report_id!r}")
                return
            if not body.get("reviewed") or not body.get("approved"):
                self._error(400, "explicit reviewed and approved flags are required")
                return
            note = " ".join(str(body.get("note") or "").split())[:600]
            if len(note) < 8:
                self._error(400, "an apply note of at least 8 characters is required")
                return
            ops = [row for row in (report.get("spec_ops") or [])
                   if row.get("review_required") and row.get("path") in FIELDS]
            requested = body.get("paths")
            if isinstance(requested, list) and requested:
                wanted = {str(path) for path in requested}
                ops = [row for row in ops if str(row.get("path")) in wanted]
            if not ops:
                self._error(400, "no reviewed documented operations to apply")
                return
            self._check_studio_revision(studio, body)
            with studio.lock:
                checksum = str(studio.solved.get("derived.checksum") or "")
                if str(report.get("checksum") or "") != checksum:
                    self._error(409, "design changed since this research report")
                    return
                before_revision = int(studio.revision)
                before_version = _re_baseline_version(
                    session, checksum, "Pre-intelligence baseline",
                    "intelligence_baseline")
                candidate = studio.solved.copy()
                applied = []
                for op in ops:
                    path = str(op["path"])
                    if candidate.locks and path in candidate.locks:
                        continue
                    candidate.set(path, op.get("value"), tag="sourced",
                                  source=str(op.get("sources") or [""])[:400],
                                  note=str(op.get("note") or "")[:400])
                    applied.append(path)
                if not applied:
                    self._error(400, "all requested fields are locked")
                    return
                result = studio.commit(
                    candidate, expected_revision=self._expected_revision(body),
                    component="intelligence_apply", label=note[:120])
                after_checksum = str(studio.solved.get("derived.checksum") or "")
                session.checkpoint("Applied researched parameters", "intelligence_apply")
            report["approval"] = {
                "requested": True, "reviewed": True, "approved": True,
                "note": note, "reviewer": str(body.get("reviewer") or "user")[:120],
            }
            report["applied"] = True
            report["rollback_version_id"] = before_version
            record = {
                "kind": "intelligence_commit",
                "report_id": report_id,
                "before_checksum": checksum,
                "after_checksum": after_checksum,
                "before_revision": before_revision,
                "after_revision": int(studio.revision),
                "before_version_id": before_version,
                "applied": applied,
                "skipped": [row.get("path") for row in ops
                            if row.get("path") not in applied],
                "note": note,
                "can_mutate_spec": True,
            }
            stored_report = get_store().update_report(report_id, report)
            stored = get_store().create_report(
                session.session_id, "intelligence_commit", record,
                checksum=after_checksum, revision=studio.revision)
            # ``report`` in a snapshot stays the derivation-report array that
            # applyState() consumes; audit rows use distinct keys.
            self._json(200, studio.snapshot({
                "commit": result, "intelligence_report": stored_report,
                "intelligence_commit": stored,
            }))
            return

        if route == "/api/intelligence/rollback":
            report_id = str(body.get("id") or "")
            commit = get_store().get_report(report_id) if report_id else None
            if commit is None or commit.get("session_id") != session.session_id:
                self._error(404, f"unknown intelligence report {report_id!r}")
                return
            if commit.get("kind") == "assembly_intelligence":
                commits = get_store().list_reports(
                    session.session_id, kind="intelligence_commit")
                commit = next((row for row in commits
                               if str(row.get("report_id")) == report_id), None)
                if commit is None:
                    self._error(404, "no canonical commit belongs to this report")
                    return
            if commit.get("kind") != "intelligence_commit":
                self._error(400, "report is not an intelligence commit")
                return
            if not body.get("approved"):
                self._error(400, "explicit approved flag is required")
                return
            note = " ".join(str(body.get("note") or "").split())[:400]
            if len(note) < 8:
                self._error(400, "a rollback note of at least 8 characters is required")
                return
            self._check_studio_revision(studio, body)
            with studio.lock:
                if str(commit.get("after_checksum") or "") \
                        != str(studio.solved.get("derived.checksum") or ""):
                    self._error(409, "design changed since this commit; rollback is stale")
                    return
                target_id = str(commit.get("before_version_id") or "") \
                    or _re_version_for_checksum(
                        session, str(commit.get("before_checksum") or ""))
                target = None
                with session._lock:
                    for snapshot in session.versions:
                        if str(snapshot.version_id) == target_id:
                            target = snapshot
                            break
                if target is None:
                    self._error(409, "no saved version matches the pre-apply checksum")
                    return
                restored = Spec.from_dict(copy.deepcopy(target.spec))
                result = studio.restore_solved(
                    restored, label="Reverted intelligence apply")
                with session._lock:
                    index = session.versions.index(target)
                    if index < len(session.versions) - 1:
                        session.redo_stack = list(
                            reversed(session.versions[index + 1:])) + session.redo_stack
                        session.versions = session.versions[:index + 1]
                after_checksum = str(studio.solved.get("derived.checksum") or "")
            rollback = {
                "kind": "intelligence_rollback",
                "report_id": report_id,
                "restored_version_id": str(target.version_id),
                "target_checksum": str(commit.get("before_checksum") or ""),
                "after_checksum": after_checksum,
                "checksum_restored": bool(
                    after_checksum == str(commit.get("before_checksum") or "")),
                "note": note,
                "revision": studio.revision,
            }
            stored = get_store().create_report(
                session.session_id, "intelligence_rollback", rollback,
                checksum=after_checksum, revision=studio.revision)
            self._json(200, studio.snapshot({
                "rollback": stored, "version": target.to_dict(),
                "restore_result": result,
            }))
            return

        # -- Phase 1: backend-only reference/measurement APIs --------------
        if route == "/api/references":
            asset_id = str(body.get("asset_id") or "")
            if body.get("asset"):
                blob, mime = calibration_db.decode_data_url(str(body["asset"]))
                errors = reference_db.validate_asset(
                    str(body.get("filename") or "reference"), mime, blob)
                if errors:
                    self._error(400, "; ".join(errors))
                    return
                asset = get_store().add_reference_asset(
                    session.session_id, str(body.get("filename") or "reference"),
                    mime, blob)
                asset_id = asset["id"]
            elif asset_id:
                asset = get_store().get_reference_asset(asset_id)
                if asset is None or asset.get("session_id") != session.session_id:
                    self._error(404, "unknown reference asset")
                    return
            fields = {key: body.get(key) for key in (
                "title", "view", "projection", "kind", "source", "source_url",
                "captured_at", "retrieved_at", "capture_conditions", "resolution",
                "known_dimensions", "components", "confidence", "notes",
            ) if body.get(key) is not None}
            try:
                reference = reference_db.create_reference(
                    session.session_id, asset_id=asset_id, **fields)
            except (reference_db.ReferenceError, ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_reference(reference.to_dict())
            self._json(200, {"reference": stored})
            return

        if route == "/api/references/update":
            reference_id = str(body.get("id") or "")
            current = get_store().get_reference(reference_id)
            if current is None or current.get("session_id") != session.session_id:
                self._error(404, f"unknown reference {reference_id!r}")
                return
            patch = dict(body.get("patch") if isinstance(body.get("patch"), dict) else body)
            patch.pop("id", None)
            if patch.get("asset"):
                blob, mime = calibration_db.decode_data_url(str(patch.pop("asset")))
                filename = str(patch.pop("filename", None) or "reference")
                errors = reference_db.validate_asset(filename, mime, blob)
                if errors:
                    self._error(400, "; ".join(errors))
                    return
                asset = get_store().add_reference_asset(
                    session.session_id, filename, mime, blob)
                patch["asset_id"] = asset["id"]
            else:
                patch.pop("filename", None)
            if patch.get("asset_id"):
                asset = get_store().get_reference_asset(str(patch["asset_id"]))
                if asset is None or asset.get("session_id") != session.session_id:
                    self._error(404, "unknown reference asset")
                    return
            try:
                updated = reference_db.update_reference(current, patch)
            except (reference_db.ReferenceError, ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().update_reference(reference_id, updated.to_dict())
            self._json(200, {"reference": stored})
            return

        if route == "/api/references/delete":
            reference_id = str(body.get("id") or "")
            current = get_store().get_reference(reference_id)
            if current is None or current.get("session_id") != session.session_id:
                self._error(404, f"unknown reference {reference_id!r}")
                return
            get_store().delete_reference(reference_id)
            self._json(200, {"deleted": True, "id": reference_id})
            return

        if route == "/api/calibrations/scale":
            reference_id = str(body.get("reference_id") or "")
            reference = get_store().get_reference(reference_id) if reference_id else None
            if reference_id and (reference is None
                                 or reference.get("session_id") != session.session_id):
                self._error(404, f"unknown reference {reference_id!r}")
                return
            projection = str(body.get("projection") or
                             (reference or {}).get("projection") or "unknown")
            view = str(body.get("view") or (reference or {}).get("view") or "other")
            try:
                calibration = calibration_db.calibrate_scale(
                    body.get("known_length_mm"), body.get("pixel_length"),
                    known_uncertainty_mm=body.get("known_uncertainty_mm", 0.0),
                    pixel_uncertainty_px=body.get("pixel_uncertainty_px", 0.5),
                    reference_id=reference_id, projection=projection, view=view,
                    method=str(body.get("method") or
                               "known dimension over pixel span"),
                    notes=str(body.get("notes") or ""))
            except (calibration_db.CalibrationError, ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_calibration(
                session.session_id, calibration.to_dict())
            if reference is not None:
                updated = reference_db.link_calibration(reference, stored["id"])
                get_store().update_reference(reference_id, updated.to_dict())
            self._json(200, {"calibration": stored})
            return

        if route == "/api/calibrations/homography":
            reference_id = str(body.get("reference_id") or "")
            reference = get_store().get_reference(reference_id) if reference_id else None
            if reference_id and (reference is None
                                 or reference.get("session_id") != session.session_id):
                self._error(404, f"unknown reference {reference_id!r}")
                return
            try:
                homography = calibration_db.fit_homography(
                    body.get("plane_points") or [],
                    body.get("image_points") or [],
                    reference_id=reference_id,
                    confidence=float(body.get("confidence") or 0.0))
            except (calibration_db.CalibrationError, ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_calibration(
                session.session_id, homography.to_dict())
            if reference is not None:
                updated = reference_db.link_calibration(reference, stored["id"])
                get_store().update_reference(reference_id, updated.to_dict())
            self._json(200, {
                "calibration": stored,
                "orientation_hint": calibration_db.orientation_from_homography(
                    homography),
            })
            return

        if route == "/api/references/analyse":
            image = None
            raster = body.get("raster")
            if isinstance(raster, dict):
                try:
                    image = calibration_db.GrayImage(
                        raster.get("width"), raster.get("height"),
                        raster.get("values") or [])
                except (calibration_db.CalibrationError, ValueError, TypeError) as exc:
                    self._error(400, str(exc))
                    return
            elif body.get("raster_data_url"):
                try:
                    image = calibration_db.GrayImage.from_data_url(
                        str(body["raster_data_url"]))
                except (calibration_db.CalibrationError, ValueError, TypeError) as exc:
                    self._error(400, str(exc))
                    return
            else:
                reference_id = str(body.get("reference_id") or "")
                reference = get_store().get_reference(reference_id) if reference_id else None
                if reference is None or reference.get("session_id") != session.session_id:
                    self._error(404, "reference with a decodable raster is required")
                    return
                asset = get_store().get_reference_asset(
                    str(reference.get("asset_id") or ""), include_bytes=True)
                if asset is None:
                    self._error(404, "reference asset not found")
                    return
                data_url = calibration_db.encode_data_url(
                    bytes(asset.get("content") or b""),
                    str(asset.get("mime_type") or "application/octet-stream"))
                try:
                    image = calibration_db.GrayImage.from_data_url(data_url)
                except (calibration_db.CalibrationError, ValueError, TypeError) as exc:
                    self._error(400, str(exc))
                    return
            try:
                report = _re_feature_analysis(
                    session.session_id, body, image,
                    checksum=str(studio.solved.get("derived.checksum") or ""),
                    revision=studio.revision)
            except ValueError as exc:
                self._error(400, str(exc))
                return
            self._json(200, {"analysis": report, "report": report,
                             "revision": studio.revision,
                             "checksum": studio.solved.get("derived.checksum")})
            return

        if route == "/api/appearance/analyse":
            import base64
            image_data_url = str(body.get("image_data_url") or "")
            blob = b""
            reference_id = str(body.get("reference_id") or "")
            if image_data_url:
                try:
                    blob = _decode_data_url_bytes(image_data_url)
                except ValueError as exc:
                    self._error(400, str(exc))
                    return
            else:
                reference = get_store().get_reference(reference_id) if reference_id else None
                if reference is None or reference.get("session_id") != session.session_id:
                    self._error(404, "image_data_url or a known reference is required")
                    return
                asset = get_store().get_reference_asset(
                    str(reference.get("asset_id") or ""), include_bytes=True)
                if asset is None:
                    self._error(404, "reference asset not found")
                    return
                blob = bytes(asset.get("content") or b"")
                mime = str(asset.get("mime_type") or "image/png")
                image_data_url = "data:" + mime + ";base64," + base64.b64encode(blob).decode("ascii")
            try:
                analysis = appearance_db.analyse_raster(blob)
            except appearance_db.AppearanceError as exc:
                self._error(400, str(exc))
                return
            proposal = appearance_db.propose_appearance(analysis, studio.solved)
            llm_result = {"available": False, "patches": [], "observations": []}
            if bool(body.get("use_llm") or body.get("use_vision")):
                llm_result = appearance_db.propose_with_llm(
                    blob, analysis, config=_conversation_config(session.session_id),
                    image_data_url=image_data_url)
                # Merge unique LLM patches after deterministic ones; keep review fence.
                seen = {(p.get("path"), str(p.get("value"))) for p in proposal.get("patches") or []}
                for patch in llm_result.get("patches") or []:
                    key = (patch.get("path"), str(patch.get("value")))
                    if key in seen or patch.get("path") not in appearance_db.APPEARANCE_PATHS:
                        continue
                    patch = dict(patch)
                    patch["id"] = "llm_" + str(len(proposal["patches"]) + 1)
                    patch["current"] = studio.solved.get(patch["path"])
                    patch["changed"] = patch["current"] != patch["value"]
                    proposal["patches"].append(patch)
                    seen.add(key)
            report = {
                "kind": "appearance",
                "schema_version": appearance_db.APPEARANCE_SCHEMA_VERSION,
                "reference_id": reference_id,
                "source_references": [reference_id] if reference_id else [],
                "analysis": analysis,
                "proposal": proposal,
                "llm": llm_result,
                "revision": studio.revision,
                "checksum": studio.solved.get("derived.checksum"),
                "can_mutate_spec": False,
                "requires_human_review": True,
                "accuracy_status": "measured",
            }
            stored = get_store().create_report(
                session.session_id, "appearance", report,
                reference_id=reference_id,
                checksum=str(studio.solved.get("derived.checksum") or ""),
                revision=studio.revision)
            self._json(200, {
                "analysis": analysis,
                "proposal": proposal,
                "llm": llm_result,
                "report": stored,
                "revision": studio.revision,
                "checksum": studio.solved.get("derived.checksum"),
            })
            return

        if route == "/api/image-build":
            image_data_url = str(body.get("image_data_url") or "")
            reference_id = str(body.get("reference_id") or "")
            label = "upload"
            blob = b""
            if image_data_url:
                try:
                    blob = _decode_data_url_bytes(image_data_url)
                except ValueError as exc:
                    self._error(400, str(exc))
                    return
            else:
                reference = get_store().get_reference(reference_id) if reference_id else None
                if reference is None or reference.get("session_id") != session.session_id:
                    self._error(404, "image_data_url or a known reference is required")
                    return
                asset = get_store().get_reference_asset(
                    str(reference.get("asset_id") or ""), include_bytes=True)
                if asset is None:
                    self._error(404, "reference asset not found")
                    return
                blob = bytes(asset.get("content") or b"")
                label = str(reference.get("title") or label)
            try:
                package = image_build_db.analyse_source(
                    blob, diameter_mm=float(body.get("diameter_mm") or 40.0),
                    max_parts=int(body.get("max_parts") or
                                  image_build_db.MAX_RELIEF_PARTS))
                spec = image_build_db.spec_from_image(
                    blob, str(body.get("name") or label),
                    diameter_mm=float(body.get("diameter_mm") or 40.0),
                    max_parts=int(body.get("max_parts") or
                                  image_build_db.MAX_RELIEF_PARTS))
            except (image_build_db.ImageBuildError, appearance_db.AppearanceError) as exc:
                self._error(400, str(exc))
                return
            payload = {
                "kind": "image-build",
                "schema_version": image_build_db.IMAGE_BUILD_SCHEMA_VERSION,
                "reference_id": reference_id,
                "analysis": package["analysis"],
                "outline": package["outline"],
                "parts": package["parts"],
                "spec": package["spec"],
                "requires_review": True,
                "revision": studio.revision,
                "checksum": studio.solved.get("derived.checksum"),
            }
            if body.get("apply"):
                try:
                    studio.commit(
                        spec,
                        expected_revision=self._expected_revision(body),
                        label="Image build: " + label[:50],
                        component="image")
                except Exception as exc:  # noqa: BLE001 - report a clean conflict
                    self._error(409, str(exc))
                    return
                session.checkpoint("Image build", "image", force=True)
                payload["state"] = studio.snapshot()
            self._json(200, payload)
            return

        if route == "/api/appearance/apply":
            report_id = str(body.get("report_id") or "")
            report = get_store().get_report(report_id) if report_id else None
            if report_id and (report is None or report.get("session_id") != session.session_id):
                self._error(404, f"unknown report {report_id!r}")
                return
            proposal = body.get("proposal")
            if proposal is None and isinstance(report, dict):
                proposal = report.get("proposal")
            if not isinstance(proposal, dict):
                self._error(400, "proposal or report_id is required")
                return
            accepted = body.get("accepted_ids") or body.get("accepted") or []
            if not isinstance(accepted, list):
                self._error(400, "accepted_ids must be a list")
                return
            try:
                ops = appearance_db.select_ops(proposal, accepted)
            except appearance_db.AppearanceError as exc:
                self._error(400, str(exc))
                return
            if not ops:
                self._error(400, "no accepted appearance patches selected")
                return
            expected = self._expected_revision(body)
            if expected is None:
                self._error(409, "expected_revision is required for appearance apply")
                return
            label = str(body.get("label") or "Apply reference appearance")
            try:
                with studio.lock:
                    candidate = studio.spec.copy()
                    for op in ops:
                        candidate.set(op["path"], op["value"], tag="user",
                                      note="appearance match from reference (reviewed)")
                    revision = studio.commit(candidate, expected_revision=expected,
                                             component="appearance", label=label)
            except RevisionConflict:
                raise
            except Exception as exc:
                self._error(400, str(exc))
                return
            session.checkpoint(label, "appearance")
            applied_record = {
                "kind": "appearance_apply",
                "report_id": report_id,
                "accepted_ids": [str(item) for item in accepted],
                "ops": ops,
                "revision": revision,
                "checksum": studio.solved.get("derived.checksum"),
                "can_mutate_spec": False,
                "requires_human_review": False,
                "accuracy_status": "user_confirmed",
            }
            stored = get_store().create_report(
                session.session_id, "appearance_apply", applied_record,
                reference_id=str((report or {}).get("reference_id") or ""),
                checksum=str(studio.solved.get("derived.checksum") or ""),
                revision=revision)
            self._json(200, studio.snapshot({
                "applied": True,
                "ops": ops,
                "report": stored,
                "revision": revision,
            }))
            return

        if route == "/api/appearance/compare":
            import base64
            ref_url = str(body.get("reference_data_url") or "")
            render_url = str(body.get("render_data_url") or "")
            if not ref_url or not render_url:
                self._error(400, "reference_data_url and render_data_url are required")
                return
            try:
                reference_blob = _decode_data_url_bytes(ref_url)
                render_blob = _decode_data_url_bytes(render_url)
            except ValueError as exc:
                self._error(400, str(exc))
                return
            try:
                comparison = appearance_db.compare_rasters(reference_blob, render_blob)
            except appearance_db.AppearanceError as exc:
                self._error(400, str(exc))
                return
            record = {
                "kind": "appearance_compare",
                "comparison": comparison,
                "revision": studio.revision,
                "checksum": studio.solved.get("derived.checksum"),
                "can_mutate_spec": False,
                "requires_human_review": True,
            }
            stored = get_store().create_report(
                session.session_id, "appearance_compare", record,
                checksum=str(studio.solved.get("derived.checksum") or ""),
                revision=studio.revision)
            self._json(200, {"comparison": comparison, "report": stored})
            return

        if route == "/api/measurements/manual":
            try:
                measurement = measurement_db.make_measurement(
                    str(body.get("target") or ""), body.get("value"),
                    status=str(body.get("status") or measurement_db.STATUS_UNKNOWN),
                    method=str(body.get("method") or "manual entry"),
                    reference_id=str(body.get("reference_id") or ""),
                    calibration_id=str(body.get("calibration_id") or ""),
                    component=str(body.get("component") or ""),
                    confidence=body.get("confidence", 0.0),
                    uncertainty=body.get("uncertainty"),
                    provenance=body.get("provenance"),
                    note=str(body.get("note") or ""),
                    measurement_id=body.get("id"))
            except (measurement_db.MeasurementError, ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            reference_id = measurement.reference_id
            if reference_id:
                reference = get_store().get_reference(reference_id)
                if reference is None or reference.get("session_id") != session.session_id:
                    self._error(404, f"unknown reference {reference_id!r}")
                    return
            stored = get_store().create_measurement(
                session.session_id, measurement.to_dict())
            if reference_id:
                updated = reference_db.link_measurement(reference, stored["id"])
                get_store().update_reference(reference_id, updated.to_dict())
            self._json(200, {"measurement": stored,
                             "spec_proposal": measurement.spec_proposal(),
                             "revision": studio.revision})
            return

        if route == "/api/measurements/from-calibration":
            calibration_id = str(body.get("calibration_id") or "")
            calibration = get_store().get_calibration(calibration_id)
            if calibration is None or calibration.get("session_id") != session.session_id:
                self._error(404, f"unknown calibration {calibration_id!r}")
                return
            try:
                measurement = measurement_db.from_calibration(
                    body.get("pixel_distance"), calibration,
                    str(body.get("target") or ""),
                    pixel_uncertainty_px=body.get("pixel_uncertainty_px", 0.5),
                    method=str(body.get("method") or "calibrated image distance"),
                    reference_id=str(calibration.get("reference_id") or ""),
                    component=str(body.get("component") or ""),
                    note=str(body.get("note") or ""))
            except (measurement_db.MeasurementError, ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_measurement(
                session.session_id, measurement.to_dict())
            reference_id = str(calibration.get("reference_id") or "")
            if reference_id:
                reference = get_store().get_reference(reference_id)
                if reference is not None \
                        and reference.get("session_id") == session.session_id:
                    updated = reference_db.link_measurement(reference, stored["id"])
                    get_store().update_reference(reference_id, updated.to_dict())
            self._json(200, {"measurement": stored,
                             "spec_proposal": measurement.spec_proposal(),
                             "revision": studio.revision})
            return

        # -- Reverse-engineering data foundation ---------------------------
        if route == "/api/re/projects":
            existing = get_store().get_re_project_by_session(session.session_id)
            if existing is not None:
                self._json(200, {"project": existing, "created": False,
                                 "note": "one project per canonical design session"})
                return
            try:
                record = re_db.create_project(
                    session.session_id,
                    title=body.get("title") or "Untitled reconstruction",
                    subject_scope=body.get("subject_scope") or re_db.SCOPE_COMBINED,
                    physical_subject=body.get("physical_subject") or "",
                    goal=body.get("goal") or "", stage=body.get("stage") or re_db.STAGE_PROJECT,
                    notes=body.get("notes") or "")
            except re_db.REError as exc:
                self._error(400, str(exc))
                return
            try:
                stored = get_store().create_re_project(record)
                created = True
            except Exception:  # a concurrent create may have won the race
                stored = get_store().get_re_project_by_session(session.session_id)
                created = stored is None
                if stored is None:
                    raise
            self._json(200, {"project": stored, "created": created})
            return

        if route == "/api/re/projects/update":
            project_id = str(body.get("id") or "")
            current = (get_store().get_re_project(project_id) if project_id
                       else get_store().get_re_project_by_session(session.session_id))
            if current is None or current.get("session_id") != session.session_id:
                self._error(404, f"unknown reverse-engineering project {project_id!r}")
                return
            patch = dict(body.get("patch") if isinstance(body.get("patch"), dict) else body)
            patch.pop("id", None)
            try:
                updated = re_db.update_project(current, patch)
            except re_db.REError as exc:
                self._error(400, str(exc))
                return
            self._json(200, {"project": get_store().update_re_project(
                current["id"], updated.to_dict() if hasattr(updated, "to_dict") else updated)})
            return

        if route == "/api/media/ingest":
            data_url = str(body.get("data_url") or body.get("asset") or "")
            if not data_url:
                self._error(400, "a media data_url is required")
                return
            try:
                ingested = media_db.ingest_media(
                    str(body.get("filename") or ""),
                    data_url,
                    str(body.get("kind") or ""),
                    max_frames=body.get("max_frames") or media_db.DEFAULT_VIDEO_FRAMES)
                payload = _store_media_ingest(
                    get_store(), session.session_id, body, ingested)
            except (media_db.MediaIngestError, reference_db.ReferenceError,
                    re_db.REError, ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            self._json(200, payload)
            return

        if route == "/api/re/assets":
            if not body.get("asset"):
                self._error(400, "an asset data URL is required")
                return
            filename = str(body.get("filename") or "asset")
            try:
                blob, mime = calibration_db.decode_data_url(str(body["asset"]))
            except (calibration_db.CalibrationError, ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            errors = reference_db.validate_asset(filename, mime, blob,
                                                 max_size=MAX_BODY)
            suffix = Path(filename).suffix.lower()
            if suffix in (".step", ".stp") and not kernel_db.probe_step()["available"]:
                errors.append(
                    "STEP ingestion is disabled: no validated CAD kernel is available")
            if errors:
                self._error(400, "; ".join(errors))
                return
            kind, role = _re_asset_defaults(filename, kind=str(body.get("kind") or ""),
                                            geometry_role=str(body.get("geometry_role") or ""))
            try:
                metadata = re_db.asset_metadata(
                    filename, kind=kind, geometry_role=role,
                    units=body.get("units") or "unknown",
                    coordinate_system=body.get("coordinate_system") or "unknown",
                    transform=body.get("transform"),
                    hierarchy=body.get("hierarchy") or [],
                    source=body.get("source") or "",
                    source_url=body.get("source_url") or "",
                    original_asset_reference=body.get("original_asset_reference") or "",
                    components=body.get("components") or [],
                    notes=body.get("notes") or "")
            except re_db.REError as exc:
                self._error(400, str(exc))
                return
            asset = get_store().add_reference_asset(session.session_id, filename,
                                                    mime, blob)
            stored_meta = get_store().set_re_asset_metadata(
                session.session_id, asset["id"], metadata)
            reference = None
            if body.get("create_reference", True):
                kind_map = {
                    re_db.ASSET_IMAGE: reference_db.KIND_IMAGE,
                    re_db.ASSET_DOCUMENT: reference_db.KIND_PDF,
                    re_db.ASSET_DRAWING: reference_db.KIND_TECHNICAL_DRAWING,
                    re_db.ASSET_MESH: reference_db.KIND_SCAN,
                    re_db.ASSET_POINT_CLOUD: reference_db.KIND_SCAN,
                    re_db.ASSET_MODEL: reference_db.KIND_SCAN,
                }
                fields = dict(body.get("reference") or {})
                fields.setdefault("title", filename)
                fields.setdefault("kind", kind_map.get(kind, reference_db.KIND_OTHER))
                fields.setdefault("components", metadata["components"])
                fields.setdefault("source", metadata["source"])
                fields.setdefault("source_url", metadata["source_url"])
                known = {
                    "title", "view", "projection", "kind", "source", "source_url",
                    "captured_at", "retrieved_at", "capture_conditions",
                    "resolution", "known_dimensions", "components", "confidence",
                    "notes",
                }
                fields = {key: value for key, value in fields.items() if key in known}
                try:
                    record = reference_db.create_reference(
                        session.session_id, asset_id=asset["id"], **fields)
                    reference = get_store().create_reference(record.to_dict())
                except (reference_db.ReferenceError, ValueError, TypeError) as exc:
                    self._error(400, str(exc))
                    return
            self._json(200, {"asset": asset, "metadata": stored_meta,
                             "reference": reference})
            return

        if route == "/api/re/assets/update":
            asset_id = str(body.get("id") or "")
            asset = get_store().get_reference_asset(asset_id)
            if asset is None or asset.get("session_id") != session.session_id:
                self._error(404, f"unknown asset {asset_id!r}")
                return
            current = get_store().get_re_asset_metadata(asset_id) or re_db.asset_metadata(
                asset.get("filename") or "asset", kind=re_db.ASSET_OTHER,
                geometry_role=re_db.ROLE_UNKNOWN)
            patch = dict(body.get("patch") if isinstance(body.get("patch"), dict) else body)
            patch.pop("id", None)
            try:
                updated = re_db.update_asset_metadata(current, patch)
            except re_db.REError as exc:
                self._error(400, str(exc))
                return
            self._json(200, {"metadata": get_store().set_re_asset_metadata(
                session.session_id, asset_id, updated)})
            return

        if route == "/api/re/measurements/update":
            measurement_id = str(body.get("id") or "")
            current = get_store().get_measurement(measurement_id)
            if current is None or current.get("session_id") != session.session_id:
                self._error(404, f"unknown measurement {measurement_id!r}")
                return
            patch = dict(body.get("patch") if isinstance(body.get("patch"), dict) else body)
            patch.pop("id", None)
            try:
                corrected = re_db.correct_measurement(current, patch)
            except re_db.REError as exc:
                self._error(400, str(exc))
                return
            stored = get_store().update_measurement(measurement_id, corrected.to_dict())
            self._json(200, {"measurement": stored,
                             "spec_proposal": corrected.spec_proposal(),
                             "revision": studio.revision})
            return

        if route == "/api/re/components/link":
            try:
                components = re_db.normalise_components(body.get("components") or [])
            except re_db.REError as exc:
                self._error(400, str(exc))
                return
            record_type = str(body.get("record_type") or "")
            record_id = str(body.get("id") or "")
            if record_type == "reference":
                current = get_store().get_reference(record_id)
                if current is None or current.get("session_id") != session.session_id:
                    self._error(404, f"unknown reference {record_id!r}")
                    return
                try:
                    updated = reference_db.update_reference(
                        current, {"components": components})
                except (reference_db.ReferenceError, ValueError, TypeError) as exc:
                    self._error(400, str(exc))
                    return
                result = get_store().update_reference(record_id, updated.to_dict())
            elif record_type == "measurement":
                current = get_store().get_measurement(record_id)
                if current is None or current.get("session_id") != session.session_id:
                    self._error(404, f"unknown measurement {record_id!r}")
                    return
                if len(components) > 1:
                    self._error(400, "one measurement belongs to one component")
                    return
                try:
                    corrected = re_db.correct_measurement(
                        current, {"component": components[0] if components else ""})
                except re_db.REError as exc:
                    self._error(400, str(exc))
                    return
                result = get_store().update_measurement(record_id, corrected.to_dict())
            elif record_type == "asset":
                asset = get_store().get_reference_asset(record_id)
                if asset is None or asset.get("session_id") != session.session_id:
                    self._error(404, f"unknown asset {record_id!r}")
                    return
                current = get_store().get_re_asset_metadata(record_id) or re_db.asset_metadata(
                    asset.get("filename") or "asset", kind=re_db.ASSET_OTHER,
                    geometry_role=re_db.ROLE_UNKNOWN)
                current = dict(current)
                current["components"] = components
                result = get_store().set_re_asset_metadata(
                    session.session_id, record_id, current)
            else:
                self._error(400, "record_type must be reference, measurement or asset")
                return
            self._json(200, {"record_type": record_type, "record": result,
                             "components": components})
            return

        # -- reverse-engineering phase 2: features, vision and jobs --------
        if route == "/api/re/features/extract":
            self._check_studio_revision(studio, body)
            try:
                image = _re_reference_image(session.session_id, body)
                report = _re_feature_analysis(
                    session.session_id, body, image,
                    checksum=str(studio.solved.get("derived.checksum") or ""),
                    revision=studio.revision)
            except (ValueError, TypeError, calibration_db.CalibrationError) as exc:
                self._error(400, str(exc))
                return
            self._json(200, {"report": report, "analysis": report})
            return

        if route == "/api/re/vision/propose":
            self._check_studio_revision(studio, body)
            try:
                image = _re_reference_image(session.session_id, body)
                feature_report = _re_feature_analysis(
                    session.session_id, body, image,
                    checksum=str(studio.solved.get("derived.checksum") or ""),
                    revision=studio.revision)
                adapter = vision_db.get_adapter(body.get("adapter"))
                refs: list[str] = []
                pending_refs = list(body.get("reference_ids") or [])
                if body.get("reference_id"):
                    pending_refs.insert(0, body["reference_id"])
                for value in pending_refs:
                    reference_id = str(value or "")
                    if not reference_id:
                        continue
                    reference = get_store().get_reference(reference_id)
                    if reference is None \
                            or reference.get("session_id") != session.session_id:
                        raise vision_db.VisionError(
                            f"unknown reference {reference_id!r}")
                    if reference_id not in refs:
                        refs.append(reference_id)
                images = _re_vision_images(body)
                raw = adapter.propose(
                    feature_report, images=images,
                    config=_conversation_config(session.session_id))
                report = vision_db.make_vision_report(
                    adapter=adapter.name, proposals=raw, reference_ids=refs,
                    image_ids=images, feature_report_id=feature_report["id"],
                    limitations=feature_report.get("limitations") or [])
                stored = get_store().create_report(
                    session.session_id, "re_vision_proposal", report,
                    reference_id=refs[0] if refs else "",
                    checksum=str(studio.solved.get("derived.checksum") or ""),
                    revision=studio.revision)
            except vision_db.VisionError as exc:
                self._error(400, str(exc))
                return
            except (ValueError, TypeError, calibration_db.CalibrationError) as exc:
                self._error(400, str(exc))
                return
            self._json(200, {"report": stored, "proposal": stored,
                             "feature_report": feature_report})
            return

        if route == "/api/re/vision/review":
            report_id = str(body.get("id") or body.get("proposal_id") or "")
            current = get_store().get_report(report_id) if report_id else None
            if current is None or current.get("session_id") != session.session_id:
                self._error(404, f"unknown proposal {report_id!r}")
                return
            if current.get("kind") != "re_vision_proposal":
                self._error(400, "report is not a vision proposal")
                return
            patch = dict(body.get("patch") if isinstance(body.get("patch"), dict)
                         else body)
            patch.pop("id", None)
            try:
                reviewed = vision_db.review_proposal(current, patch)
            except vision_db.VisionError as exc:
                self._error(400, str(exc))
                return
            stored = get_store().update_report(report_id, reviewed)
            review_report = {
                "kind": "re_vision_review",
                "proposal_id": report_id,
                "decision": reviewed["review"]["decision"],
                "reviewer": reviewed["review"]["reviewer"],
                "note": reviewed["review"]["note"],
                "accuracy_status": reviewed["accuracy_status"],
                "checksum": str(studio.solved.get("derived.checksum") or ""),
                "revision": studio.revision,
            }
            review = get_store().create_report(
                session.session_id, "re_vision_review", review_report,
                reference_id=str(current.get("reference_id") or ""),
                checksum=review_report["checksum"], revision=studio.revision)
            self._json(200, {"proposal": stored, "report": stored,
                             "review": review})
            return

        if route == "/api/re/jobs/start":
            kind = str(body.get("kind") or "")
            workers = {
                "feature_extraction": _re_run_feature_job,
                "vision_proposal": _re_run_vision_job,
            }
            if kind not in workers:
                self._error(400, f"unsupported reverse-engineering job {kind!r}")
                return
            payload = dict(body.get("payload") if isinstance(body.get("payload"), dict)
                           else {})
            # Reject cross-session reference IDs before starting background work.
            reference_id = str(payload.get("reference_id") or "")
            if reference_id:
                reference = get_store().get_reference(reference_id)
                if reference is None \
                        or reference.get("session_id") != session.session_id:
                    self._error(404, f"unknown reference {reference_id!r}")
                    return
            try:
                job = RE_JOBS.start(
                    session.session_id, kind, workers[kind], payload,
                    timeout_s=body.get("timeout_s", 300))
            except (ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            self._json(200, {"job": job.to_dict()})
            return

        if route == "/api/re/jobs/cancel":
            job_id = str(body.get("id") or "")
            try:
                job = RE_JOBS.cancel(job_id, session.session_id)
            except re_jobs_db.JobError as exc:
                self._error(409, str(exc))
                return
            if job is None:
                self._error(404, f"unknown job {job_id!r}")
                return
            self._json(200, {"job": job.to_dict()})
            return

        # -- reverse-engineering phase 3: alignment and geometry plans -----
        if route == "/api/re/geometry/align":
            views = body.get("views")
            if not isinstance(views, list) or not views:
                self._error(400, "views must be a non-empty array")
                return
            try:
                report = geo_db.alignment_report(views)
            except geo_db.GeometryError as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_report(
                session.session_id, "re_alignment", report)
            self._json(200, {"report": stored, "alignment": stored})
            return

        if route == "/api/re/geometry/plan":
            self._check_studio_revision(studio, body)
            alignment = None
            alignment_id = str(body.get("alignment_id") or "")
            if alignment_id:
                alignment = get_store().get_report(alignment_id)
                if alignment is None \
                        or alignment.get("session_id") != session.session_id \
                        or alignment.get("kind") != "re_alignment":
                    self._error(404, f"unknown alignment {alignment_id!r}")
                    return
            try:
                measurements = self._evidence_measurements(session, body)
                with studio.lock:
                    plan = geo_db.reconstruction_plan(
                        studio.solved, strategy=str(body.get("strategy") or "parametric"),
                        evidence=re_db.evidence_index(get_store(), session.session_id),
                        alignment=alignment, measurements=measurements,
                        component=str(body.get("component") or ""))
                    plan["revision"] = studio.revision
            except (geo_db.GeometryError, ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_report(
                session.session_id, "re_geometry_plan", plan,
                checksum=str(plan["baseline"]["checksum"]),
                revision=studio.revision)
            self._json(200, {"report": stored, "plan": stored})
            return

        if route == "/api/re/geometry/approve":
            plan_id = str(body.get("id") or body.get("plan_id") or "")
            current = get_store().get_report(plan_id) if plan_id else None
            if current is None or current.get("session_id") != session.session_id:
                self._error(404, f"unknown geometry plan {plan_id!r}")
                return
            patch = dict(body.get("patch") if isinstance(body.get("patch"), dict)
                         else body)
            patch.pop("id", None)
            try:
                approved = geo_db.approve_plan(
                    current, reviewed=bool(patch.get("reviewed", body.get("reviewed"))),
                    approved=bool(patch.get("approved", body.get("approved"))),
                    note=str(patch.get("note") or body.get("note") or ""),
                    reviewer=str(patch.get("reviewer") or body.get("reviewer") or "user"))
            except geo_db.GeometryError as exc:
                self._error(400, str(exc))
                return
            stored = get_store().update_report(plan_id, approved)
            approval = get_store().create_report(
                session.session_id, "re_geometry_approval", {
                    "kind": "re_geometry_approval",
                    "plan_id": plan_id,
                    "review": approved.get("review") or {},
                    "checksum": str(approved.get("baseline", {}).get("checksum") or ""),
                    "revision": studio.revision,
                }, checksum=str(approved.get("baseline", {}).get("checksum") or ""),
                revision=studio.revision)
            self._json(200, {"report": stored, "plan": stored, "approval": approval})
            return

        if route == "/api/re/geometry/compare":
            self._check_studio_revision(studio, body)
            reference_id = str(body.get("reference_id") or "")
            reference = get_store().get_reference(reference_id) if reference_id else None
            if reference_id and (reference is None
                                 or reference.get("session_id") != session.session_id):
                self._error(404, f"unknown reference {reference_id!r}")
                return
            reference = reference or {
                "id": "", "view": str(body.get("view") or "front"),
                "projection": str(body.get("projection") or "unknown"),
            }
            try:
                image = _re_reference_image(session.session_id, body)
                measurements = self._evidence_measurements(session, body)
                with studio.lock:
                    report = reconstruction_db.compare_reference(
                        studio.solved, reference=reference, image=image,
                        scene=studio.scene_for("high"),
                        calibration=body.get("calibration"),
                        measurements=measurements,
                        view=str(body.get("view") or ""),
                        component=str(body.get("component") or ""),
                        size=body.get("size", 96))
                    report["revision"] = studio.revision
            except (ValueError, TypeError, calibration_db.CalibrationError,
                    reconstruction_db.ReconstructionError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_report(
                session.session_id, "reference_comparison", report,
                reference_id=str(reference.get("id") or ""),
                checksum=str(report.get("checksum") or ""),
                revision=report.get("revision", 0))
            self._json(200, {"report": stored})
            return

        if route == "/api/re/geometry/refine":
            self._check_studio_revision(studio, body)
            try:
                measurements = self._evidence_measurements(session, body)
                with studio.lock:
                    report = reconstruction_db.refine(
                        studio.solved, measurements,
                        max_iterations=body.get("max_iterations", 4))
                    report["revision"] = studio.revision
            except (ValueError, TypeError,
                    reconstruction_db.ReconstructionError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_report(
                session.session_id, "refinement", report,
                checksum=str(report.get("baseline", {}).get("checksum") or ""),
                revision=report.get("revision", 0))
            self._json(200, {
                "report": stored, "refinement": stored,
                "diff": [{"path": item.get("path"), "from": item.get("from"),
                          "to": item.get("to")} for item in report.get("diff") or []],
            })
            return

        if route == "/api/re/geometry/apply":
            plan_id = str(body.get("id") or body.get("plan_id") or "")
            plan = get_store().get_report(plan_id) if plan_id else None
            if plan is None or plan.get("session_id") != session.session_id:
                self._error(404, f"unknown geometry plan {plan_id!r}")
                return
            if plan.get("kind") != "re_geometry_plan":
                self._error(400, "report is not a geometry plan")
                return
            if not body.get("reviewed") or not body.get("approved"):
                self._error(400, "explicit reviewed and approved flags are required")
                return
            self._check_studio_revision(studio, body)
            with studio.lock:
                current_checksum = str(studio.solved.get("derived.checksum") or "")
                before_checksum = str(
                    (plan.get("baseline") or {}).get("checksum") or "")
                if before_checksum != current_checksum:
                    self._error(409, "design changed since the plan was generated")
                    return
                before_revision = int(studio.revision)
                before_version = _re_baseline_version(
                    session, before_checksum, "Pre-RE geometry baseline",
                    "re_geometry_baseline")
                try:
                    candidate, applied, skipped = geo_db.candidate_from_plan(
                        studio.solved, plan)
                except geo_db.GeometryError as exc:
                    self._error(400, str(exc))
                    return
                if skipped or not applied:
                    self._error(400, "plan has no applicable reviewed operations: "
                                + "; ".join(str(item.get("reason") or item.get("path"))
                                            for item in skipped[:3]))
                    return
                result = studio.commit(
                    candidate, expected_revision=self._expected_revision(body),
                    component="re_geometry",
                    label=str(body.get("label") or "Reviewed RE geometry")[:120])
                after_checksum = str(studio.solved.get("derived.checksum") or "")
                after_version = session.checkpoint(
                    "Reviewed RE geometry", "re_geometry")
            commit_report = {
                "kind": "re_geometry_commit",
                "plan_id": plan_id,
                "before_checksum": before_checksum,
                "after_checksum": after_checksum,
                "before_revision": before_revision,
                "after_revision": int(studio.revision),
                "before_version_id": before_version,
                "after_version_id": str(after_version.version_id) if after_version else "",
                "applied": applied,
                "skipped": skipped,
                "review": dict(plan.get("review") or {}),
            }
            stored = get_store().create_report(
                session.session_id, "re_geometry_commit", commit_report,
                checksum=after_checksum, revision=studio.revision)
            # Keep the snapshot's derivation ``report`` array intact so the
            # shared UI can install this response like any other state update.
            # The RE audit row travels under its own key.
            self._json(200, studio.snapshot({
                "commit": result, "re_report": stored,
                "applied": applied, "skipped": skipped,
            }))
            return

        # -- reverse-engineering phase 4: mechanics ------------------------
        if route == "/api/re/mechanism/build":
            with studio.lock:
                report = mechanics_db.build_mechanism_report(
                    body.get("components") or [], body.get("relations") or [],
                    spec=studio.solved,
                    evidence=re_db.evidence_index(get_store(), session.session_id),
                    checksum=str(studio.solved.get("derived.checksum") or ""),
                    revision=studio.revision,
                    reviewer_note=str(body.get("note") or ""))
            stored = get_store().create_report(
                session.session_id, "re_mechanism", report,
                checksum=report["checksum"], revision=report["revision"])
            self._json(200, {"report": stored, "mechanism": stored})
            return

        if route == "/api/re/mechanism/review":
            report_id = str(body.get("id") or body.get("mechanism_id") or "")
            current = get_store().get_report(report_id) if report_id else None
            if current is None or current.get("session_id") != session.session_id:
                self._error(404, f"unknown mechanism graph {report_id!r}")
                return
            if current.get("kind") != "re_mechanism":
                self._error(400, "report is not a mechanism graph")
                return
            patch = dict(body.get("patch") if isinstance(body.get("patch"), dict)
                         else body)
            patch.pop("id", None)
            try:
                reviewed = mechanics_db.review_mechanism(
                    current, patch,
                    components=patch.get("components") or body.get("components"),
                    relations=patch.get("relations") or body.get("relations"))
            except mechanics_db.MechanicsError as exc:
                self._error(400, str(exc))
                return
            stored = get_store().update_report(report_id, reviewed)
            review_report = {
                "kind": "re_mechanism_review",
                "mechanism_id": report_id,
                "review": reviewed.get("review") or {},
                "approved": bool(reviewed.get("approved")),
                "checksum": str(reviewed.get("checksum") or ""),
                "revision": studio.revision,
            }
            review = get_store().create_report(
                session.session_id, "re_mechanism_review", review_report,
                checksum=review_report["checksum"], revision=studio.revision)
            self._json(200, {"report": stored, "mechanism": stored,
                             "review": review})
            return

        # -- reverse-engineering phase 5: validation and final commit -------
        if route == "/api/re/validation/run":
            self._check_studio_revision(studio, body)
            with studio.lock:
                report = re_validation_db.validate_re_session(
                    evidence=re_db.evidence_index(get_store(), session.session_id),
                    checksum=str(studio.solved.get("derived.checksum") or ""),
                    revision=studio.revision,
                    reports=get_store().list_reports(session.session_id),
                    kernel=kernel_db.probe_step())
            stored = get_store().create_report(
                session.session_id, "re_validation", report,
                checksum=report["checksum"], revision=report["revision"])
            self._json(200, {"report": stored, "validation": stored})
            return

        if route == "/api/re/validation/review":
            validation_id = str(body.get("id") or body.get("validation_id") or "")
            current = get_store().get_report(validation_id) if validation_id else None
            if current is None or current.get("session_id") != session.session_id:
                self._error(404, f"unknown validation report {validation_id!r}")
                return
            if current.get("kind") != "re_validation":
                self._error(400, "report is not a validation report")
                return
            if str(current.get("checksum") or "") \
                    != str(studio.solved.get("derived.checksum") or ""):
                self._error(409, "validation is stale; run validation again")
                return
            patch = dict(body.get("patch") if isinstance(body.get("patch"), dict)
                         else body)
            patch.pop("id", None)
            try:
                authorized = re_validation_db.prepare_final_commit(
                    current, reviewed=bool(patch.get("reviewed", body.get("reviewed"))),
                    approved=bool(patch.get("approved", body.get("approved"))),
                    note=str(patch.get("note") or body.get("note") or ""),
                    reviewer=str(patch.get("reviewer") or body.get("reviewer") or "user"))
            except re_validation_db.ValidationError as exc:
                self._error(400, str(exc))
                return
            authorized["validation_id"] = validation_id
            authorized["kind"] = "re_review"
            authorized["id"] = new_store_id("auth")
            stored = get_store().create_report(
                session.session_id, "re_review", authorized,
                checksum=str(authorized.get("checksum") or ""),
                revision=studio.revision)
            self._json(200, {"report": stored, "review": stored,
                             "authorization": stored})
            return

        if route == "/api/re/commit/final":
            auth_id = str(body.get("id") or body.get("authorization_id") or "")
            authorization = get_store().get_report(auth_id) if auth_id else None
            if authorization is None \
                    or authorization.get("session_id") != session.session_id:
                self._error(404, f"unknown authorization {auth_id!r}")
                return
            if authorization.get("kind") != "re_review" \
                    or not authorization.get("final_commit_authorized") \
                    or not (authorization.get("review") or {}).get("approved"):
                self._error(400, "explicit validation authorization is required")
                return
            if not body.get("reviewed") or not body.get("approved"):
                self._error(400, "explicit reviewed and approved flags are required")
                return
            note = " ".join(str(body.get("note") or "").split())[:600]
            if len(note) < re_validation_db.MIN_COMMIT_NOTE:
                self._error(400, "a final commit note of at least "
                            + str(re_validation_db.MIN_COMMIT_NOTE)
                            + " characters is required")
                return
            validation_id = str(authorization.get("validation_id") or "")
            validation = get_store().get_report(validation_id) if validation_id else None
            if validation is None or validation.get("kind") != "re_validation":
                self._error(404, f"unknown validation report {validation_id!r}")
                return
            if not validation.get("final_commit_allowed"):
                self._error(400, "validation does not allow a final commit")
                return
            plan_id = str(body.get("plan_id") or "")
            plan = get_store().get_report(plan_id) if plan_id else None
            if plan is None or plan.get("session_id") != session.session_id:
                self._error(404, f"unknown geometry plan {plan_id!r}")
                return
            if plan.get("kind") != "re_geometry_plan" \
                    or not plan.get("reviewed") or not plan.get("approved"):
                self._error(400, "a reviewed geometry plan is required")
                return
            self._check_studio_revision(studio, body)
            with studio.lock:
                current_checksum = str(studio.solved.get("derived.checksum") or "")
                if str(validation.get("checksum") or "") != current_checksum:
                    self._error(409, "design changed since validation")
                    return
                baseline = str((plan.get("baseline") or {}).get("checksum") or "")
                if baseline != current_checksum:
                    self._error(409, "design changed since the plan was generated")
                    return
                before_revision = int(studio.revision)
                before_version = _re_baseline_version(
                    session, current_checksum, "Pre-final RE baseline",
                    "re_final_baseline")
                try:
                    candidate, applied, skipped = geo_db.candidate_from_plan(
                        studio.solved, plan)
                except geo_db.GeometryError as exc:
                    self._error(400, str(exc))
                    return
                if skipped or not applied:
                    self._error(400, "plan has no applicable reviewed operations: "
                                + "; ".join(str(item.get("reason") or item.get("path"))
                                            for item in skipped[:3]))
                    return
                result = studio.commit(
                    candidate, expected_revision=self._expected_revision(body),
                    component="re_final", label=str(body.get("label") or note)[:120])
                after_checksum = str(studio.solved.get("derived.checksum") or "")
                after_version = session.checkpoint(
                    "Final RE commit", "re_final")
            final_report = {
                "kind": "re_commit",
                "stage": "final",
                "authorization_id": auth_id,
                "validation_id": validation_id,
                "plan_id": plan_id,
                "before_checksum": current_checksum,
                "after_checksum": after_checksum,
                "before_revision": before_revision,
                "after_revision": int(studio.revision),
                "before_version_id": before_version,
                "after_version_id": (
                    str(after_version.version_id) if after_version else ""),
                "applied": applied,
                "skipped": skipped,
                "note": note,
                "review": dict(authorization.get("review") or {}),
                "can_mutate_spec": True,
            }
            stored = get_store().create_report(
                session.session_id, "re_commit", final_report,
                checksum=after_checksum, revision=studio.revision)
            # See /api/re/geometry/apply: ``report`` in a snapshot is the
            # derivation report consumed by applyState(), not an audit report.
            self._json(200, studio.snapshot({
                "commit": result, "re_report": stored,
                "authorization": authorization, "applied": applied,
            }))
            return

        if route == "/api/re/rollback":
            commit_id = str(body.get("id") or body.get("commit_id") or "")
            commit = get_store().get_report(commit_id) if commit_id else None
            if commit is None or commit.get("session_id") != session.session_id:
                self._error(404, f"unknown commit {commit_id!r}")
                return
            if commit.get("kind") not in ("re_geometry_commit", "re_commit"):
                self._error(400, "report is not a reverse-engineering commit")
                return
            if not body.get("approved"):
                self._error(400, "explicit approved flag is required")
                return
            note = " ".join(str(body.get("note") or "").split())[:400]
            if len(note) < 8:
                self._error(400, "a rollback note of at least 8 characters is required")
                return
            self._check_studio_revision(studio, body)
            with studio.lock:
                if str(commit.get("after_checksum") or "") \
                        != str(studio.solved.get("derived.checksum") or ""):
                    self._error(409, "design changed since this commit; rollback is stale")
                    return
                target_id = str(commit.get("before_version_id") or "") \
                    or _re_version_for_checksum(
                        session, str(commit.get("before_checksum") or ""))
                target = None
                with session._lock:
                    for snapshot in session.versions:
                        if str(snapshot.version_id) == target_id:
                            target = snapshot
                            break
                if target is None:
                    self._error(409, "no saved version matches the pre-commit checksum")
                    return
                restored_solved = Spec.from_dict(copy.deepcopy(target.spec))
                expected = int(studio.revision)
                result = studio.restore_solved(
                    restored_solved, label="Reverted RE geometry")
                with session._lock:
                    index = session.versions.index(target)
                    if index < len(session.versions) - 1:
                        session.redo_stack = list(
                            reversed(session.versions[index + 1:])) \
                            + session.redo_stack
                        session.versions = session.versions[:index + 1]
                after_checksum = str(studio.solved.get("derived.checksum") or "")
            rollback = {
                "kind": "re_rollback",
                "commit_id": commit_id,
                "restored_version_id": str(target.version_id),
                "target_checksum": str(commit.get("before_checksum") or ""),
                "after_checksum": after_checksum,
                "checksum_restored": bool(
                    after_checksum == str(commit.get("before_checksum") or "")),
                "note": note,
                "revision": studio.revision,
            }
            stored = get_store().create_report(
                session.session_id, "re_rollback", rollback,
                checksum=after_checksum, revision=studio.revision)
            self._json(200, studio.snapshot({
                "rollback": stored, "version": target.to_dict(),
                "restore_result": result,
            }))
            return

        # -- Phase 2: read-only reconstruction reports ---------------------
        if route == "/api/reconstruction/compare":
            self._check_studio_revision(studio, body)
            reference_id = str(body.get("reference_id") or "")
            reference = get_store().get_reference(reference_id) if reference_id else None
            if reference_id and (reference is None
                                 or reference.get("session_id") != session.session_id):
                self._error(404, f"unknown reference {reference_id!r}")
                return
            reference = reference or {
                "id": "", "view": str(body.get("view") or "front"),
                "projection": str(body.get("projection") or "unknown"),
            }
            calibration = body.get("calibration")
            if body.get("calibration_id"):
                calibration = get_store().get_calibration(str(body["calibration_id"]))
                if calibration is None or calibration.get("session_id") != session.session_id:
                    self._error(404, "unknown calibration")
                    return
            try:
                image = self._reference_image(session, body)
                measurements = self._evidence_measurements(session, body)
                with studio.lock:
                    report = reconstruction_db.compare_reference(
                        studio.solved, reference=reference, image=image,
                        scene=studio.scene_for("high"), calibration=calibration,
                        measurements=measurements,
                        view=str(body.get("view") or ""),
                        component=str(body.get("component") or ""),
                        size=body.get("size", 96))
                    report["revision"] = studio.revision
            except (ValueError, TypeError, calibration_db.CalibrationError,
                    reconstruction_db.ReconstructionError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_report(
                session.session_id, "reference_comparison", report,
                reference_id=str(reference.get("id") or ""),
                checksum=str(report.get("checksum") or ""),
                revision=report.get("revision", 0))
            self._json(200, {"report": stored})
            return

        if route == "/api/reconstruction/proposal":
            self._check_studio_revision(studio, body)
            try:
                measurements = self._evidence_measurements(session, body)
            except ValueError as exc:
                self._error(400, str(exc))
                return
            with studio.lock:
                report = reconstruction_db.build_proposal(
                    studio.solved, measurements,
                    label=str(body.get("label") or "measurement review proposal"))
                report["revision"] = studio.revision
            stored = get_store().create_report(
                session.session_id, "spec_proposal", report,
                checksum=str(report.get("baseline", {}).get("checksum") or ""),
                revision=report.get("revision", 0))
            self._json(200, {"proposal": stored, "report": stored})
            return

        if route == "/api/reconstruction/refine":
            self._check_studio_revision(studio, body)
            try:
                measurements = self._evidence_measurements(session, body)
            except ValueError as exc:
                self._error(400, str(exc))
                return
            with studio.lock:
                report = reconstruction_db.refine(
                    studio.solved, measurements,
                    max_iterations=body.get("max_iterations", 4))
                report["revision"] = studio.revision
            stored = get_store().create_report(
                session.session_id, "refinement", report,
                checksum=str(report.get("baseline", {}).get("checksum") or ""),
                revision=report.get("revision", 0))
            self._json(200, {"refinement": stored, "report": stored})
            return

        if route == "/api/reconstruction/commit":
            proposal_id = str(body.get("proposal_id") or body.get("report_id")
                              or body.get("id") or "")
            proposal = get_store().get_report(proposal_id) if proposal_id else None
            if proposal is None or proposal.get("session_id") != session.session_id:
                self._error(404, f"unknown proposal {proposal_id!r}")
                return
            if proposal.get("kind") not in ("spec_proposal", "refinement"):
                self._error(400, "report is not a reconstruction proposal")
                return
            if not body.get("reviewed") or not body.get("approved"):
                self._error(400, "explicit reviewed and approved flags are required")
                return
            with studio.lock:
                current_checksum = str(studio.solved.get("derived.checksum") or "")
                baseline_checksum = str(
                    (proposal.get("baseline") or {}).get("checksum") or "")
                if baseline_checksum != current_checksum:
                    self._error(409, "design changed since the proposal was generated")
                    return
                candidate, applied, skipped = reconstruction_db.candidate_from_proposal(
                    studio.solved, proposal)
                if skipped or not applied:
                    self._error(400, "proposal has no applicable reviewed operations: "
                                + "; ".join(str(item.get("reason") or item.get("path"))
                                            for item in skipped[:3]))
                    return
                result = studio.commit(
                    candidate, expected_revision=self._expected_revision(body),
                    component="reconstruction",
                    label=str(body.get("label") or "Reviewed reconstruction"))
            session.checkpoint("Reviewed reconstruction", "reconstruction")
            self._json(200, studio.snapshot({
                "commit": result, "proposal_id": proposal_id,
                "applied": applied, "skipped": skipped}))
            return

        # -- Phase 3: engineering reports ----------------------------------
        if route == "/api/engineering/interference":
            self._check_studio_revision(studio, body)
            try:
                with studio.lock:
                    report = interference_db.interference_report(
                        studio.scene_for("high"),
                        clearance_mm=body.get("clearance_mm", 0.05),
                        max_triangles_per_part=body.get("max_triangles_per_part", 48),
                        max_triangle_pair_tests=body.get("max_triangle_pair_tests", 4000),
                        include_expected=bool(body.get("include_expected", False)),
                        spec=studio.solved)
                    report["revision"] = studio.revision
            except (ValueError, TypeError, interference_db.InterferenceError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_report(
                session.session_id, "interference", report,
                checksum=str(report.get("checksum") or ""),
                revision=report.get("revision", 0))
            self._json(200, {"report": stored})
            return

        if route == "/api/engineering/swept":
            self._check_studio_revision(studio, body)
            angles = body.get("angles_deg")
            if not isinstance(angles, list):
                angles = list(interference_db.DEFAULT_SWEPT_ANGLES)
            try:
                with studio.lock:
                    report = interference_db.swept_volume_report(
                        studio.scene_for("high"), angles_deg=angles,
                        clearance_mm=body.get("clearance_mm", 0.05),
                        max_triangles_per_part=body.get("max_triangles_per_part", 72),
                        max_triangle_pair_tests=body.get("max_triangle_pair_tests", 12000),
                        spec=studio.solved)
                    report["revision"] = studio.revision
            except (ValueError, TypeError, interference_db.InterferenceError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_report(
                session.session_id, "swept_volume", report,
                checksum=str(report.get("checksum") or ""),
                revision=report.get("revision", 0))
            self._json(200, {"report": stored})
            return

        if route == "/api/engineering/calibre":
            movement_id = str(body.get("id") or "")
            try:
                with studio.lock:
                    report = calibre_geometry.calibre_geometry(
                        movement_id, spec=studio.solved)
                    report["revision"] = studio.revision
            except KeyError as exc:
                self._error(404, str(exc))
                return
            stored = get_store().create_report(
                session.session_id, "calibre_geometry", report,
                checksum=str(report.get("checksum") or ""),
                revision=report.get("revision", 0))
            self._json(200, {"report": stored})
            return

        if route == "/api/engineering/tolerances":
            try:
                with studio.lock:
                    entries = readiness_db.validate_tolerance_entries(
                        body.get("entries", []), studio.solved)
                    report = readiness_db.tolerance_payload(entries, studio.solved)
                    report["revision"] = studio.revision
            except (ValueError, TypeError) as exc:
                self._error(400, str(exc))
                return
            stored = get_store().create_report(
                session.session_id, "tolerance", report,
                checksum=str(report.get("checksum") or ""),
                revision=report.get("revision", 0))
            self._json(200, {"report": stored})
            return

        if route == "/api/engineering/approval":
            level = body.get("level")
            try:
                level = int(level)
            except (TypeError, ValueError):
                self._error(400, "approval level must be an integer")
                return
            if level not in (3, 4, 5):
                self._error(400, "approval level must be 3, 4 or 5")
                return
            note = str(body.get("note") or "").strip()
            if len(note) < 8:
                self._error(400, "a review note of at least 8 characters is required")
                return
            report = {
                "schema_version": readiness_db.SCHEMA_VERSION,
                "kind": "manual_approval",
                "level": level,
                "note": note[:2000],
                "approver": str(body.get("approver") or "user")[:120],
                "checksum": str(studio.solved.get("derived.checksum") or ""),
                "revision": studio.revision,
            }
            stored = get_store().create_report(
                session.session_id, "manual_approval", report,
                checksum=str(report["checksum"]), revision=studio.revision)
            self._json(200, {"report": stored})
            return

        if route == "/api/movements/propose":
            movement_id = str(body.get("id") or "")
            record = movement_db.get_record(movement_id)
            if record is None:
                self._error(404, f"unknown movement {movement_id!r}")
                return
            with studio.lock:
                proposal = movement_db.propose(studio.solved, movement_id)
                proposal["baseline"] = {
                    "checksum": studio.solved.get("derived.checksum"),
                    "name": studio.solved.get("meta.name"),
                }
            self._json(200, proposal)
            return

        if route == "/api/optimise":
            try:
                budget = int(body.get("budget") or 9)
            except (TypeError, ValueError):
                budget = 9
            axes = body.get("axes")
            if not isinstance(axes, list):
                axes = None
            with studio.lock:
                result = optimiser.run(
                    studio.solved,
                    str(body.get("objective") or "weight"),
                    budget,
                    axes=axes)
            self._json(200, result)
            return

        if route == "/api/optimise/preview":
            changes = body.get("changes")
            if not isinstance(changes, list):
                self._error(400, "preview needs a change list")
                return
            baseline = str(body.get("baseline_checksum") or "")
            with studio.lock:
                current = str(studio.solved.get("derived.checksum") or "")
                if baseline and baseline != current:
                    self._error(409, "design changed; rerun optimisation before previewing")
                    return
                try:
                    preview = optimiser.build_candidate(
                        studio.solved, changes, label=str(body.get("label") or "preview"))
                    if preview["error"]:
                        raise ValueError(preview["error"])
                    token = self._store_preview(
                        session.session_id, preview["spec"],
                        base_revision=studio.revision)
                except (ValueError, TypeError) as exc:
                    self._error(400, f"candidate could not be previewed: {exc}")
                    return
            self._json(200, {
                "preview": token,
                "revision": studio.revision,
                "checksum": str(preview["spec"].get("derived.checksum") or ""),
                "mass_g": float((preview["spec"].get("derived") or {}).get("mass_g") or 0),
                "failing_checks": len([c for c in preview["checks"]
                                       if c.get("passed") is False]),
            })
            return

        if route == "/api/prompt":
            prompt = str(body.get("prompt", ""))
            if not prompt.strip():
                self._error(400, "prompt is empty")
                return
            with studio.lock:
                base = studio.solved
            result = parse(prompt, base=base,
                           use_llm=bool(body.get("use_llm", True)),
                           name=body.get("name") or None)
            studio.commit(result.spec, expected_revision=self._expected_revision(body),
                          label="Prompt: " + prompt[:60], component="prompt")
            session.checkpoint("Prompt: " + prompt[:60], "prompt")
            payload = studio.snapshot({
                    "patches": result.patches,
                    "questions": result.questions,
                    "notes": result.notes,
                    "engine": result.engine,
                    "applied": result.applied,
                    "skipped_locked": result.skipped,
                    "session": session.conversation_payload(),
                })
            self._json(200, payload)

        elif route == "/api/set":
            path = str(body.get("path", ""))
            if not path:
                self._error(400, "path is required")
                return
            if "value" not in body:
                self._error(400, "value is required")
                return
            expected = self._expected_revision(body)
            ok = studio.set(path, body["value"], force=bool(body.get("force", False)),
                            expected_revision=expected,
                            component=path.split(".")[0],
                            label=str(body.get("label") or f"Set {path}"))
            if not ok:
                self._error(409, f"{path} is locked")
                return
            session.checkpoint(f"Set {path}", "manual")
            self._json(200, studio.snapshot())

        elif route == "/api/patch":
            ops = body.get("ops") or []
            if not isinstance(ops, list):
                self._error(400, "ops must be a list")
                return
            applied = studio.patch(ops, expected_revision=self._expected_revision(body),
                                   component=str(body.get("component") or ""),
                                   label=str(body.get("label") or "Manual patch"))
            if applied:
                session.checkpoint("Manual patch", "manual")
            self._json(200, studio.snapshot({"applied": applied}))

        elif route == "/api/lock":
            path = str(body.get("path", ""))
            if not path:
                self._error(400, "path is required")
                return
            with studio.lock:
                candidate = studio.spec.copy()
            candidate.lock(path, bool(body.get("locked", True)))
            studio.commit(candidate, expected_revision=self._expected_revision(body),
                          label=f"Lock {path}", component=path.split(".")[0])
            session.checkpoint(f"Lock {path}", "lock")
            self._json(200, studio.snapshot())

        elif route == "/api/spec":
            payload = body.get("spec", body)
            try:
                spec = Spec.from_dict(payload) if isinstance(payload, dict) else Spec.from_json(str(payload))
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._error(400, f"invalid spec: {exc}")
                return
            studio.commit(spec, expected_revision=self._expected_revision(body),
                          label="Loaded a specification", component="spec")
            session.checkpoint("Loaded a specification", "manual")
            self._json(200, studio.snapshot())

        elif route == "/api/reset":
            preset = body.get("preset")
            starter = body.get("starter")
            name = body.get("name") or "Untitled"
            if starter:
                try:
                    spec = build_starter(str(starter),
                                         name if name != "Untitled" else None)
                except KeyError:
                    self._error(400, f"unknown starter {starter!r}")
                    return
            elif preset:
                prompt = preset_prompt(str(preset)) or f"{preset} watch"
                spec = parse(prompt, name=name).spec
            else:
                spec = new_spec(name)
            studio.commit(spec, expected_revision=self._expected_revision(body),
                          label="Reset the design", component="reset")
            session.checkpoint("Reset the design", "manual", force=True)
            self._json(200, studio.snapshot())

        elif route == "/api/build":
            self._build(session, bool(body.get("per_part", True)),
                        bool(body.get("force", False)))

        # -- agent --------------------------------------------------------
        elif route == "/api/agent/run":
            self._agent_run(session, body)
        elif route == "/api/agent/approve":
            self._agent_approve(session, body)
        elif route == "/api/agent/reject":
            self._agent_reject(session, body)
        elif route == "/api/agent/cancel":
            self._agent_cancel(session, body)
        elif route == "/api/agent/undo":
            self._agent_history(session, "undo")
        elif route == "/api/agent/redo":
            self._agent_history(session, "redo")
        elif route == "/api/agent/snapshot":
            self._agent_snapshot(session, body)
        elif route == "/api/agent/restore":
            self._agent_restore(session, body)
        elif route == "/api/agent/variant":
            self._agent_variant(session, body)
        elif route == "/api/session/new":
            created = SESSIONS.create(str(body.get("title") or ""))
            self._json(200, created.to_dict())
        elif route == "/api/session/drop":
            dropped = SESSIONS.drop(session.session_id)
            self._json(200, {"dropped": dropped,
                             "sessions": SESSIONS.list()})
        else:
            self._error(404, f"unknown endpoint {route}")

    # -- agent -----------------------------------------------------------
    def _agent_run(self, session, body: dict) -> None:
        prompt = str(body.get("prompt", "")).strip()
        if not prompt:
            self._error(400, "prompt is empty")
            return
        mode = normalize_mode(body.get("mode") or body.get("autonomy"))
        control = RunControl(timeout_s=float(body.get("timeout_s") or 150))
        session.runs[control.run_id] = control
        stream = bool(body.get("stream", False))
        write = self._start_sse(control) if stream else None
        if write:
            write({"type": "start", "run_id": control.run_id,
                   "session_id": session.session_id, "mode": mode,
                   "intent": detect_intent(prompt).name})
        try:
            orchestrator = AgentOrchestrator(
                session, build_root=str(BUILD_ROOT),
                llm_config=_conversation_config(session.session_id))
            result = orchestrator.run(
                prompt, mode=mode,
                use_llm=body.get("use_llm") if "use_llm" in body else None,
                max_iterations=int(body.get("max_iterations") or 3),
                max_tool_rounds=int(body.get("max_tool_rounds") or 8),
                emit=(lambda event: write({"type": "timeline", "event": event}))
                if write else None,
                control=control,
                focus=body.get("component") or body.get("part") or "")
            payload = result.to_dict()
            payload["snapshot"] = session.studio.snapshot()
            payload["session"] = session.conversation_payload()
            payload["pending"] = session.pending
            if write:
                write({"type": "result", "result": payload})
            else:
                self._json(200, payload)
        except AgentCancelled as exc:
            payload = {"status": "cancelled", "error": str(exc),
                       "response": "Stopped. No changes were committed."}
            if write:
                write({"type": "error", "error": payload})
            else:
                self._error(409, str(exc))
        except AgentTimeout as exc:
            payload = {"status": "timeout", "error": str(exc),
                       "response": "The run exceeded its time budget."}
            if write:
                write({"type": "error", "error": payload})
            else:
                self._error(504, str(exc))
        finally:
            session.runs.pop(control.run_id, None)
            if write:
                self._end_sse()

    def _agent_approve(self, session, body: dict) -> None:
        token = str(body.get("token") or "")
        try:
            pending = session.approve(token)
        except KeyError as exc:
            self._error(409, str(exc))
            return
        except ValueError as exc:
            self._error(409, str(exc))
            return
        payload = session.studio.snapshot({
            "approved": True,
            "request": pending.get("request"),
            "changes": pending.get("ops", []),
            "agent": pending.get("agent"),
            "session": session.conversation_payload(),
        })
        self._json(200, payload)

    def _agent_reject(self, session, body: dict) -> None:
        token = str(body.get("token") or "")
        try:
            pending = session.reject(token or None)
        except KeyError as exc:
            self._error(409, str(exc))
            return
        except ValueError as exc:
            self._error(409, str(exc))
            return
        payload = session.studio.snapshot({
            "rejected": True,
            "request": pending.get("request"),
            "session": session.conversation_payload(),
        })
        self._json(200, payload)

    def _agent_cancel(self, session, body: dict) -> None:
        run_id = str(body.get("run_id") or "")
        cancelled = []
        for key, control in list(session.runs.items()):
            if run_id and key != run_id:
                continue
            control.cancel()
            cancelled.append(key)
        self._json(200, {"cancelled": cancelled,
                         "session_id": session.session_id})

    def _agent_history(self, session, action: str) -> None:
        target = session.undo() if action == "undo" else session.redo()
        if target is None:
            self._error(409, f"nothing to {action}")
            return
        payload = session.studio.snapshot({
            "version": target.to_dict(),
            "session": session.conversation_payload(),
        })
        self._json(200, payload)

    def _check_studio_revision(self, studio, body: dict) -> None:
        expected = self._expected_revision(body)
        if expected is None:
            return
        with studio.lock:
            try:
                wanted = int(expected)
            except (TypeError, ValueError) as exc:
                raise RevisionConflict(expected, studio.revision) from exc
            if wanted != studio.revision:
                raise RevisionConflict(wanted, studio.revision)

    def _agent_snapshot(self, session, body: dict) -> None:
        """Capture a named manual version without changing the live design."""
        studio = session.studio
        self._check_studio_revision(studio, body)
        label = str(body.get("label") or "Manual snapshot").strip()[:120]
        target = session.take_checkpoint(label, "snapshot", force=True)
        payload = studio.snapshot({
            "version": target.to_dict(),
            "session": session.conversation_payload(),
        })
        self._json(200, payload)

    def _agent_restore(self, session, body: dict) -> None:
        """Commit a saved version as a new revision after an explicit request."""
        studio = session.studio
        self._check_studio_revision(studio, body)
        version_id = body.get("id") or body.get("version")
        if version_id in (None, ""):
            self._error(400, "version id is required")
            return
        try:
            target = session.restore(version_id)
        except KeyError as exc:
            self._error(404, str(exc))
            return
        payload = studio.snapshot({
            "version": target.to_dict(),
            "session": session.conversation_payload(),
        })
        self._json(200, payload)

    def _agent_variant(self, session, body: dict) -> None:
        variant = body.get("variant")
        if not isinstance(variant, dict):
            variant = {"label": body.get("label") or "Selected alternative",
                       "changes": body.get("changes") or []}
        if not variant.get("changes") and not variant.get("spec"):
            self._error(400, "variant needs changes or a spec")
            return
        mode = normalize_mode(body.get("mode") or "autonomous")
        result = apply_variant(session, variant, mode=mode,
                               emit=None)
        payload = result.to_dict()
        payload["snapshot"] = session.studio.snapshot()
        payload["session"] = session.conversation_payload()
        payload["pending"] = session.pending
        self._json(200, payload)

    # -- conversations ---------------------------------------------------
    def _settings_payload(self, session_id: str | None = None) -> dict:
        config = _conversation_config(session_id)
        return {
            "settings": app_settings.public_settings(),
            "llm": config.public_dict(),
            "session_key": provider_vault.VAULT.has(session_id) if session_id else False,
            "research": {"configured": bool(config.search_url),
                         "provider": config.search_provider},
            "database": str(get_store().path),
        }

    def _conversation_get(self, route: str) -> None:
        conversation_id, action = _conversation_route_ids(route)
        conversation = get_store().get_conversation(conversation_id)
        if conversation is None:
            self._error(404, f"unknown conversation {conversation_id}")
            return
        session = _session_for_conversation(conversation)
        if not action:
            self._json(200, _conversation_payload(conversation, session,
                                                  include_snapshot=True))
        elif action == ["messages"]:
            self._json(200, {"messages": get_store().messages(conversation_id)})
        elif action == ["tool-events"]:
            self._json(200, {"tool_events": get_store().tool_events(conversation_id)})
        else:
            self._error(404, f"unknown conversation endpoint {route}")

    def _conversation_post(self, route: str, body: dict) -> None:
        conversation_id, action = _conversation_route_ids(route)
        conversation = get_store().get_conversation(conversation_id)
        if conversation is None:
            self._error(404, f"unknown conversation {conversation_id}")
            return
        session = _session_for_conversation(conversation)

        if action == ["rename"]:
            title = str(body.get("title") or "").strip()
            if not title:
                self._error(400, "title is required")
                return
            conversation = get_store().rename_conversation(conversation_id, title) \
                or conversation
            self._json(200, {"conversation": conversation})
            return
        if action == ["delete"]:
            deleted = get_store().delete_conversation(conversation_id)
            self._json(200, {"deleted": deleted, "conversation_id": conversation_id})
            return
        if len(action) == 3 and action[0] == "messages" and action[2] == "delete":
            deleted = get_store().delete_message(action[1])
            self._json(200, {"deleted": deleted,
                             "messages": get_store().messages(conversation_id)})
            return
        self._error(404, f"unknown conversation endpoint {route}")

    def _chat(self, body: dict) -> None:
        conversation_id = str(body.get("conversation_id") or "").strip()
        source_session = self._session(body=body)
        if conversation_id:
            conversation = get_store().get_conversation(conversation_id)
            if conversation is None:
                self._error(404, f"unknown conversation {conversation_id}")
                return
            session = _session_for_conversation(conversation)
        else:
            conversation, session = _create_conversation(source_session, body)
            conversation_id = conversation["id"]

        message = str(body.get("message") or body.get("prompt") or "")
        images = body.get("images") or []
        if isinstance(images, str):
            images = [images]
        if not isinstance(images, list):
            images = []
        mode = normalize_mode(body.get("mode") or body.get("autonomy") or "safe")
        control = RunControl(timeout_s=float(body.get("timeout_s") or 180))
        session.runs[control.run_id] = control
        stream = bool(body.get("stream", False))
        write = self._start_sse(control) if stream else None
        try:
            runtime = ConversationRuntime(
                session, get_store(), conversation_id,
                llm_client=LLM_CLIENT,
                llm_config=_conversation_config(session.session_id),
                build_root=str(BUILD_ROOT))
            result = runtime.run(
                message, images=[str(item) for item in images],
                mode=mode,
                use_llm=(body.get("use_llm") if "use_llm" in body else None),
                max_tool_rounds=int(body.get("max_tool_rounds") or 12),
                emit=write, control=control,
                regenerate=bool(body.get("regenerate", False)),
                edit_message_id=str(body.get("edit_message_id") or ""),
                focus=body.get("component") or body.get("part") or "")
            conversation = get_store().get_conversation(conversation_id) or conversation
            payload = result.to_dict()
            # Keep the revisioned snapshot from the runtime.  Conversation
            # metadata is additive and must not replace the state payload the
            # browser uses to decide whether the design actually changed.
            snapshot = payload.get("snapshot") or session.studio.snapshot()
            payload.update({
                "snapshot": snapshot,
                "revision": snapshot.get("revision"),
                "checksum": snapshot.get("checksum"),
                "conversation": conversation,
            })
            payload["messages"] = get_store().messages(conversation_id)
            payload["tool_events"] = get_store().tool_events(conversation_id, 40)
            payload["session"] = session.conversation_payload()
            payload["design"] = {
                "session_id": session.session_id,
                "checksum": str(session.studio.solved.get("derived.checksum") or ""),
            }
            if write:
                write({"type": "result", "result": payload})
            else:
                self._json(200, payload)
        finally:
            session.runs.pop(control.run_id, None)
            if write:
                self._end_sse()

    def _chat_stop(self, body: dict) -> None:
        conversation_id = str(body.get("conversation_id") or "")
        run_id = str(body.get("run_id") or "")
        controls = []
        if conversation_id:
            conversation = get_store().get_conversation(conversation_id)
            if conversation:
                controls = SESSIONS.controls(conversation.get("design_session"))
        if not controls:
            controls = SESSIONS.controls(body.get("session_id")
                                         or self._session_id(body=body))
        cancelled = []
        for control in controls:
            if run_id and control.run_id != run_id:
                continue
            control.cancel()
            cancelled.append(control.run_id)
        self._json(200, {"cancelled": cancelled,
                         "conversation_id": conversation_id})

    def _chat_approval(self, body: dict, approve: bool) -> None:
        conversation_id = str(body.get("conversation_id") or "").strip()
        conversation = get_store().get_conversation(conversation_id)
        if conversation is None:
            self._error(404, f"unknown conversation {conversation_id}")
            return
        session = _session_for_conversation(conversation)
        token = str(body.get("token") or "")
        try:
            if approve:
                if not token and session.pending:
                    token = str(session.pending.get("token") or "")
                pending = session.approve(token)
                _save_design(session, conversation_id, "approved change")
                checks = session.studio.checks or []
                after = summary(checks)
                changes = pending.get("ops") or []
                text = (f"Applied {len(changes)} approved change(s) through the "
                        f"validated pipeline. Verification: "
                        f"{after.get('fail', 0)} failing check(s).")
                get_store().add_message(
                    conversation_id, "assistant", text, kind="assistant",
                    data={"engine": "local rules", "status": "complete",
                          "approved": True, "changes": changes,
                          "verification": after})
            else:
                pending = session.reject(token or None)
                get_store().add_message(
                    conversation_id, "assistant",
                    "I left the design unchanged; the staged change was discarded.",
                    kind="assistant",
                    data={"engine": "local rules", "status": "rejected"})
        except KeyError as exc:
            self._error(409, str(exc))
            return
        except ValueError as exc:
            self._error(409, str(exc))
            return
        conversation = get_store().get_conversation(conversation_id) or conversation
        payload = {
            "approved": approve,
            "request": pending.get("request"),
            "changes": pending.get("ops") or [],
            "snapshot": session.studio.snapshot(),
            "session": session.conversation_payload(),
            "conversation": conversation,
            "messages": get_store().messages(conversation_id),
        }
        self._json(200, payload)

    # -- streaming -------------------------------------------------------
    def _start_sse(self, control: RunControl):
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
        except (BrokenPipeError, ConnectionResetError):
            control.cancel()
            return None

        alive = {"ok": True}

        def write(event: dict) -> None:
            if not alive["ok"]:
                return
            try:
                data = _jsonable(event)
                self.wfile.write(f"data: {data}\n\n".encode())
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                alive["ok"] = False
                control.cancel()

        return write

    def _end_sse(self) -> None:
        try:
            self.wfile.write(b"event: end\ndata: {\"type\":\"end\"}\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    # -- build and download ----------------------------------------------
    def _build(self, session, per_part: bool, force: bool) -> None:
        studio = session.studio
        with studio.lock:
            spec = studio.solved
            slug = slugify(spec.get("meta.name") or "watch")
            checksum = (spec.get("derived.checksum") or "")[:8]
            out = BUILD_ROOT / session.session_id / f"{slug}-{checksum}"
            result = build(spec, out_dir=str(out), per_part=per_part, force=force,
                           scene=studio.scene, checks=studio.checks)
            result.files = [f for f in result.files if os.path.isfile(f)]
            studio.last_build = result
            # fresh archive for the download button
            archive = out / "package.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
                for path in result.files:
                    if os.path.abspath(path) == os.path.abspath(archive):
                        continue
                    zf.write(path, os.path.relpath(path, out))
            payload = studio.snapshot()
        self._json(200, payload)

    def _build_root(self, query: dict | None = None) -> Path | None:
        session = self._session(query)
        with session.studio.lock:
            if session.studio.last_build is None:
                return None
            return Path(session.studio.last_build.root).resolve()

    def _download_file(self, query: dict) -> None:
        root = self._build_root(query)
        if root is None:
            self._error(409, "build the package first")
            return
        rel = (query.get("path") or [""])[0]
        target = (root / rel).resolve()
        if root != target and root not in target.parents:
            self._error(403, "path escapes the build directory")
            return
        self._serve_file(target, target.name)

    def _download_zip(self, query: dict) -> None:
        root = self._build_root(query)
        if root is None:
            self._error(409, "build the package first")
            return
        archive = root / "package.zip"
        if not archive.is_file():
            self._error(404, "package.zip missing; rebuild")
            return
        self._serve_file(archive, f"{root.name}.zip")

    # -- static -----------------------------------------------------------
    def _static(self, route: str) -> None:
        if route in ("/", ""):
            route = "/index.html"
        target = (WEB_ROOT / route.lstrip("/")).resolve()
        if WEB_ROOT.resolve() not in target.parents and target != WEB_ROOT.resolve():
            self._error(403, "outside the web root")
            return
        if not target.is_file():
            self._error(404, f"{route} not found")
            return
        self._serve_file(target)


# ---------------------------------------------------------------------------
# Schema payload
# ---------------------------------------------------------------------------

def _schema_payload(studio=None) -> dict:
    studio = studio or STUDIO
    groups = {}
    for group in FORM_GROUPS:
        fields = SCHEMA.get(group, {})
        groups[group] = [
            {"path": f"{group}.{name}", "name": name, **meta}
            for name, meta in fields.items()
        ]
    return {
        "groups": groups,
        "essentials": ESSENTIAL,
        "presets": ideas(),
        "ideas": ideas(),
        "complications": [
            {"id": k, "name": v["name"], "height_mm": v["height_mm"],
             "torque_uW": v["torque_uW"], "envelope_r": v["envelope_r"],
             "description": v["description"], "conflicts": v.get("conflicts", [])}
            for k, v in MODULES.items()
        ],
        "quartz_modules": [
            {"id": k, "width_mm": v["width_mm"], "height_mm": v["height_mm"]}
            for k, v in QUARTZ_MODULES.items()
        ],
        "starter": studio.snapshot()["spec"],
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    server = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"
    print(f"watchcad studio on {url}")
    print("  API:  /api/state  /api/schema  /api/scene")
    print("  stop: Ctrl+C")
    if open_browser:
        import webbrowser
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping")
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="watchcad-api", description="local watchcad web studio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true")
    args = ap.parse_args(argv)
    run(args.host, args.port, args.open)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
