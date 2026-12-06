"""Persistent conversation and design storage.

The CAD document and the conversation are deliberately separate:

* ``designs`` holds the latest verified specification for a design session.
* ``conversations`` holds the visible chat transcript.
* ``messages`` and ``tool_events`` hold what was said and what the assistant did.
* ``design_refs`` links a conversation to the design versions it touched.

Everything is SQLite from the Python standard library.  The store is safe to use
from the threaded HTTP server: one connection guarded by a re-entrant lock.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable


def _now() -> float:
    return round(time.time(), 3)


def new_id(prefix: str = "conv") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _json(value: Any) -> str:
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError):
        return "{}"


def _loads(text: str | None, fallback: Any) -> Any:
    if not text:
        return fallback
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return fallback


def default_db_path() -> Path:
    raw = os.environ.get("WATCHCAD_DB", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path(__file__).resolve().parent.parent / "out" / "watchcad.sqlite3"


class ConversationStore:
    """SQLite-backed conversations, messages, tool calls and design snapshots."""

    def __init__(self, path: str | os.PathLike | None = None):
        self.path = str(path or default_db_path())
        self._lock = threading.RLock()
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    # -- plumbing ---------------------------------------------------------
    @contextmanager
    def _cursor(self):
        with self._lock:
            cur = self._conn.cursor()
            try:
                yield cur
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            finally:
                cur.close()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT 'New conversation',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    design_session TEXT NOT NULL DEFAULT 'default',
                    summary TEXT NOT NULL DEFAULT '',
                    summary_through INTEGER NOT NULL DEFAULT 0,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    meta TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL DEFAULT 'text',
                    data TEXT NOT NULL DEFAULT '{}',
                    visible INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES conversations(id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS messages_conversation
                    ON messages(conversation_id, position);
                CREATE TABLE IF NOT EXISTS tool_events (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    run_id TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL,
                    arguments TEXT NOT NULL DEFAULT '{}',
                    result TEXT NOT NULL DEFAULT '{}',
                    ok INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES conversations(id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS tool_events_conversation
                    ON tool_events(conversation_id, created_at);
                CREATE TABLE IF NOT EXISTS designs (
                    session_id TEXT PRIMARY KEY,
                    spec TEXT NOT NULL,
                    checksum TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS design_refs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    checksum TEXT NOT NULL DEFAULT '',
                    label TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES conversations(id)
                        ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS summaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    content TEXT NOT NULL,
                    through_position INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES conversations(id)
                        ON DELETE CASCADE
                );
                -- Additive Phase 1 evidence tables.  These records are never
                -- used as canonical geometry; they hold reference metadata,
                -- raw asset bytes, calibrations and provenance-aware
                -- measurements for a design session.
                CREATE TABLE IF NOT EXISTS reference_assets (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    content BLOB NOT NULL,
                    sha256 TEXT NOT NULL DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS reference_assets_session
                    ON reference_assets(session_id, created_at);
                CREATE TABLE IF NOT EXISTS reference_records (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    asset_id TEXT NOT NULL DEFAULT '',
                    view TEXT NOT NULL DEFAULT 'other',
                    projection TEXT NOT NULL DEFAULT 'unknown',
                    kind TEXT NOT NULL DEFAULT 'image',
                    data TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS reference_records_session
                    ON reference_records(session_id, updated_at);
                CREATE TABLE IF NOT EXISTS calibrations (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    reference_id TEXT NOT NULL DEFAULT '',
                    type TEXT NOT NULL DEFAULT 'scale',
                    data TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS calibrations_reference
                    ON calibrations(reference_id, created_at);
                CREATE TABLE IF NOT EXISTS measurements (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    reference_id TEXT NOT NULL DEFAULT '',
                    target TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'unknown',
                    data TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS measurements_reference
                    ON measurements(reference_id, created_at);
                CREATE INDEX IF NOT EXISTS measurements_target
                    ON measurements(session_id, target);
                -- Additive Phase 2/3 analysis reports.  These are reviewable
                -- artifacts only: they never feed the canonical spec, solver or
                -- mesh builders directly.
                CREATE TABLE IF NOT EXISTS analysis_reports (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'report',
                    reference_id TEXT NOT NULL DEFAULT '',
                    checksum TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 0,
                    data TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS analysis_reports_session
                    ON analysis_reports(session_id, kind, created_at);
                CREATE INDEX IF NOT EXISTS analysis_reports_reference
                    ON analysis_reports(reference_id, created_at);
                -- Reverse-engineering projects group existing evidence inside a
                -- canonical design session.  There is exactly one project per
                -- session so evidence and geometry never fork into a second
                -- source of truth.
                CREATE TABLE IF NOT EXISTS re_projects (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL DEFAULT 'Untitled reconstruction',
                    subject_scope TEXT NOT NULL DEFAULT 'combined',
                    stage TEXT NOT NULL DEFAULT 'project',
                    data TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS re_projects_updated
                    ON re_projects(updated_at);
                -- Raw bytes stay in reference_assets; this table only records
                -- units, transforms, hierarchy and provenance for those bytes.
                CREATE TABLE IF NOT EXISTS re_asset_metadata (
                    asset_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    data TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS re_asset_metadata_session
                    ON re_asset_metadata(session_id, updated_at);
                """
            )
            columns = {row[1] for row in
                       self._conn.execute("PRAGMA table_info(designs)")}
            if "revision" not in columns:
                self._conn.execute(
                    "ALTER TABLE designs ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- conversations ----------------------------------------------------
    def create_conversation(self, *, conversation_id: str | None = None,
                            title: str = "", design_session: str = "default",
                            meta: dict | None = None) -> dict:
        cid = conversation_id or new_id("conv")
        stamp = _now()
        with self._cursor() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO conversations "
                "(id,title,created_at,updated_at,design_session,meta) "
                "VALUES (?,?,?,?,?,?)",
                (cid, title or "New conversation", stamp, stamp,
                 design_session or "default", _json(meta or {})),
            )
            cur.execute("UPDATE conversations SET updated_at=? WHERE id=?",
                        (stamp, cid))
        return self.get_conversation(cid) or {}

    def get_conversation(self, conversation_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conversations WHERE id=?", (conversation_id,)
            ).fetchone()
        return self._conversation_row(row) if row else None

    def ensure_conversation(self, conversation_id: str, *,
                            design_session: str = "default",
                            title: str = "") -> dict:
        existing = self.get_conversation(conversation_id)
        if existing:
            return existing
        return self.create_conversation(conversation_id=conversation_id,
                                        title=title or "New conversation",
                                        design_session=design_session)

    def list_conversations(self, query: str = "", limit: int = 60) -> list[dict]:
        limit = max(1, min(200, int(limit or 60)))
        needle = f"%{(query or '').strip()}%"
        with self._lock:
            if (query or "").strip():
                rows = self._conn.execute(
                    "SELECT DISTINCT c.* FROM conversations c "
                    "LEFT JOIN messages m ON m.conversation_id=c.id "
                    "WHERE c.title LIKE ? OR m.content LIKE ? "
                    "ORDER BY c.updated_at DESC LIMIT ?",
                    (needle, needle, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM conversations ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._conversation_row(row) for row in rows]

    def rename_conversation(self, conversation_id: str, title: str) -> dict | None:
        title = (title or "").strip()[:160] or "Untitled conversation"
        with self._cursor() as cur:
            cur.execute("UPDATE conversations SET title=?, updated_at=? WHERE id=?",
                        (title, _now(), conversation_id))
        return self.get_conversation(conversation_id)

    def autotitle(self, conversation_id: str, text: str) -> dict | None:
        conversation = self.get_conversation(conversation_id)
        if not conversation:
            return None
        title = (conversation.get("title") or "").strip()
        if title and title not in ("New conversation", "Untitled conversation"):
            return conversation
        cleaned = " ".join((text or "").split()).strip()
        if not cleaned:
            return conversation
        if len(cleaned) > 58:
            cleaned = cleaned[:55].rstrip() + "…"
        return self.rename_conversation(conversation_id, cleaned)

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))
            deleted = cur.rowcount > 0
        return bool(deleted)

    def _conversation_row(self, row: sqlite3.Row) -> dict:
        data = dict(row)
        data["meta"] = _loads(data.get("meta"), {})
        with self._lock:
            count = self._conn.execute(
                "SELECT COUNT(*) AS n FROM messages "
                "WHERE conversation_id=? AND visible=1", (data["id"],)
            ).fetchone()
            last = self._conn.execute(
                "SELECT role, content, created_at FROM messages "
                "WHERE conversation_id=? AND visible=1 ORDER BY position DESC LIMIT 1",
                (data["id"],),
            ).fetchone()
        data["message_count"] = int(count["n"] if count else 0)
        data["last_message"] = dict(last) if last else None
        return data

    # -- messages ---------------------------------------------------------
    def add_message(self, conversation_id: str, role: str, content: str, *,
                    kind: str = "text", data: dict | None = None,
                    visible: bool = True, message_id: str | None = None) -> dict:
        mid = message_id or new_id("msg")
        stamp = _now()
        with self._cursor() as cur:
            row = cur.execute(
                "SELECT COALESCE(MAX(position),0)+1 AS p FROM messages "
                "WHERE conversation_id=?", (conversation_id,)
            ).fetchone()
            position = int(row["p"] if row else 1)
            cur.execute(
                "INSERT INTO messages "
                "(id,conversation_id,position,role,content,kind,data,visible,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (mid, conversation_id, position, role, content or "", kind,
                 _json(data or {}), 1 if visible else 0, stamp),
            )
            cur.execute("UPDATE conversations SET updated_at=? WHERE id=?",
                        (stamp, conversation_id))
        return self.get_message(mid) or {}

    def get_message(self, message_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM messages WHERE id=?",
                                     (message_id,)).fetchone()
        return self._message_row(row) if row else None

    def messages(self, conversation_id: str, *, visible_only: bool = True,
                 limit: int = 400) -> list[dict]:
        sql = "SELECT * FROM messages WHERE conversation_id=?"
        args: list[Any] = [conversation_id]
        if visible_only:
            sql += " AND visible=1"
        sql += " ORDER BY position ASC LIMIT ?"
        args.append(max(1, min(2000, int(limit or 400))))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [self._message_row(row) for row in rows]

    def update_message(self, message_id: str, content: str,
                       data: dict | None = None) -> dict | None:
        with self._cursor() as cur:
            if data is None:
                cur.execute("UPDATE messages SET content=? WHERE id=?",
                            (content or "", message_id))
            else:
                cur.execute("UPDATE messages SET content=?, data=? WHERE id=?",
                            (content or "", _json(data), message_id))
        return self.get_message(message_id)

    def delete_message(self, message_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("DELETE FROM messages WHERE id=?", (message_id,))
            return cur.rowcount > 0

    def delete_after(self, conversation_id: str, position: int,
                     *, inclusive: bool = False) -> int:
        op = ">=" if inclusive else ">"
        with self._cursor() as cur:
            cur.execute(
                f"DELETE FROM messages WHERE conversation_id=? AND position {op} ?",
                (conversation_id, int(position)),
            )
            return cur.rowcount

    def _message_row(self, row: sqlite3.Row) -> dict:
        data = dict(row)
        data["data"] = _loads(data.get("data"), {})
        data["visible"] = bool(data.get("visible"))
        return data

    # -- tool events ------------------------------------------------------
    def add_tool_event(self, conversation_id: str, name: str,
                       arguments: dict | None = None, result: dict | None = None,
                       *, ok: bool = False, run_id: str = "") -> dict:
        event_id = new_id("tool")
        stamp = _now()
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO tool_events "
                "(id,conversation_id,run_id,name,arguments,result,ok,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (event_id, conversation_id, run_id, name,
                 _json(arguments or {}), _json(result or {}), 1 if ok else 0, stamp),
            )
            cur.execute("UPDATE conversations SET updated_at=? WHERE id=?",
                        (stamp, conversation_id))
        return {"id": event_id, "conversation_id": conversation_id,
                "run_id": run_id, "name": name, "arguments": arguments or {},
                "result": result or {}, "ok": bool(ok), "created_at": stamp}

    def tool_events(self, conversation_id: str, limit: int = 80) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tool_events WHERE conversation_id=? "
                "ORDER BY created_at DESC LIMIT ?",
                (conversation_id, max(1, min(500, int(limit or 80)))),
            ).fetchall()
        out = []
        for row in reversed(rows):
            item = dict(row)
            item["arguments"] = _loads(item.get("arguments"), {})
            item["result"] = _loads(item.get("result"), {})
            item["ok"] = bool(item.get("ok"))
            out.append(item)
        return out

    # -- summaries --------------------------------------------------------
    def update_summary(self, conversation_id: str, summary: str,
                       through_position: int) -> None:
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO summaries (conversation_id,content,through_position,created_at) "
                "VALUES (?,?,?,?)",
                (conversation_id, summary or "", int(through_position), _now()),
            )
            cur.execute(
                "UPDATE conversations SET summary=?, summary_through=? WHERE id=?",
                (summary or "", int(through_position), conversation_id),
            )
            # Keep the summary table bounded; the conversations row is canonical.
            cur.execute(
                "DELETE FROM summaries WHERE conversation_id=? AND id NOT IN "
                "(SELECT id FROM summaries WHERE conversation_id=? "
                " ORDER BY created_at DESC LIMIT 12)",
                (conversation_id, conversation_id),
            )

    # -- designs ----------------------------------------------------------
    def save_design(self, session_id: str, spec: dict,
                    checksum: str = "", label: str = "",
                    conversation_id: str | None = None,
                    revision: int = 0) -> None:
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO designs (session_id,spec,checksum,revision,updated_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET "
                "spec=excluded.spec, checksum=excluded.checksum, "
                "revision=excluded.revision, updated_at=excluded.updated_at",
                (session_id, _json(spec), checksum or "", int(revision or 0), _now()),
            )
            if conversation_id:
                cur.execute(
                    "INSERT INTO design_refs "
                    "(conversation_id,session_id,checksum,label,created_at) "
                    "VALUES (?,?,?,?,?)",
                    (conversation_id, session_id, checksum or "", label or "", _now()),
                )
                cur.execute(
                    "DELETE FROM design_refs WHERE conversation_id=? AND id NOT IN "
                    "(SELECT id FROM design_refs WHERE conversation_id=? "
                    " ORDER BY created_at DESC LIMIT 40)",
                    (conversation_id, conversation_id),
                )

    def get_design(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM designs WHERE session_id=?", (session_id,)
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["spec"] = _loads(item.get("spec"), {})
        return item

    def list_designs(self, limit: int = 120) -> list[dict]:
        """Return persisted designs, newest first, with their parsed spec."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT session_id,spec,checksum,revision,updated_at "
                "FROM designs ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(500, int(limit or 120))),),
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["spec"] = _loads(item.get("spec"), {})
            out.append(item)
        return out

    def rename_design(self, session_id: str, name: str) -> dict | None:
        """Set ``meta.name`` on a persisted design without touching derived data."""
        record = self.get_design(session_id)
        if record is None:
            return None
        spec = record.get("spec") or {}
        data = spec.get("data") if isinstance(spec, dict) else None
        if not isinstance(data, dict):
            return None
        meta = data.setdefault("meta", {})
        meta["name"] = str(name or "").strip() or meta.get("name") or "Untitled"
        self.save_design(session_id, spec, checksum=record.get("checksum") or "",
                         revision=int(record.get("revision") or 0))
        return self.get_design(session_id)

    def delete_design(self, session_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("DELETE FROM designs WHERE session_id=?", (session_id,))
            return cur.rowcount > 0

    def design_refs(self, conversation_id: str, limit: int = 40) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM design_refs WHERE conversation_id=? "
                "ORDER BY created_at DESC LIMIT ?",
                (conversation_id, max(1, min(200, int(limit or 40)))),
            ).fetchall()
        return [dict(row) for row in rows]

    # -- Phase 1 evidence: assets -----------------------------------------
    def add_reference_asset(self, session_id: str, filename: str,
                            mime_type: str, content: bytes) -> dict:
        asset_id = new_id("asset")
        blob = bytes(content or b"")
        stamp = _now()
        digest = hashlib.sha256(blob).hexdigest()
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO reference_assets "
                "(id,session_id,filename,mime_type,content,sha256,size_bytes,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (asset_id, session_id, str(filename), str(mime_type), blob,
                 digest, len(blob), stamp),
            )
        return {
            "id": asset_id, "session_id": session_id, "filename": str(filename),
            "mime_type": str(mime_type), "sha256": digest,
            "size_bytes": len(blob), "created_at": stamp,
        }

    def get_reference_asset(self, asset_id: str, *,
                            include_bytes: bool = False) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM reference_assets WHERE id=?", (asset_id,)
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        if include_bytes:
            item["content"] = bytes(row["content"])
        else:
            item.pop("content", None)
        return item

    def list_reference_assets(self, session_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,session_id,filename,mime_type,sha256,size_bytes,created_at "
                "FROM reference_assets WHERE session_id=? ORDER BY created_at DESC",
                (session_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    # -- Phase 1 evidence: references -------------------------------------
    def create_reference(self, record: dict) -> dict:
        item = dict(record or {})
        reference_id = str(item.get("id") or new_id("ref"))
        stamp = _now()
        item["id"] = reference_id
        item["created_at"] = item.get("created_at") or stamp
        item["updated_at"] = item.get("updated_at") or stamp
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO reference_records "
                "(id,session_id,asset_id,view,projection,kind,data,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (reference_id, str(item.get("session_id") or ""),
                 str(item.get("asset_id") or ""), str(item.get("view") or "other"),
                 str(item.get("projection") or "unknown"),
                 str(item.get("kind") or "image"), _json(item),
                 float(item["created_at"]), float(item["updated_at"])),
            )
        return self.get_reference(reference_id) or item

    def update_reference(self, reference_id: str, patch: dict) -> dict | None:
        current = self.get_reference(reference_id)
        if current is None:
            return None
        item = dict(current)
        item.update(dict(patch or {}))
        item["id"] = reference_id
        item["session_id"] = current["session_id"]
        item["created_at"] = current.get("created_at")
        item["updated_at"] = _now()
        with self._cursor() as cur:
            cur.execute(
                "UPDATE reference_records SET asset_id=?, view=?, projection=?, "
                "kind=?, data=?, updated_at=? WHERE id=?",
                (str(item.get("asset_id") or ""), str(item.get("view") or "other"),
                 str(item.get("projection") or "unknown"),
                 str(item.get("kind") or "image"), _json(item),
                 float(item["updated_at"]), reference_id),
            )
        return self.get_reference(reference_id)

    def get_reference(self, reference_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM reference_records WHERE id=?", (reference_id,)
            ).fetchone()
        if row is None:
            return None
        data = _loads(row["data"], {})
        if not data.get("id"):
            data["id"] = reference_id
        return data

    def list_references(self, session_id: str, *, component: str = "",
                        view: str = "") -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM reference_records WHERE session_id=? "
                "AND (?='' OR view=?) ORDER BY updated_at DESC, created_at DESC",
                (session_id, str(view or ""), str(view or "")),
            ).fetchall()
        items = [_loads(row["data"], {}) for row in rows]
        if component:
            items = [item for item in items
                     if component in (item.get("components") or [])]
        return items

    def delete_reference(self, reference_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("DELETE FROM reference_records WHERE id=?", (reference_id,))
            return bool(cur.rowcount)

    # -- Phase 1 evidence: calibrations -----------------------------------
    def create_calibration(self, session_id: str, record: dict) -> dict:
        item = dict(record or {})
        calibration_id = str(item.get("id") or new_id("cal"))
        item["id"] = calibration_id
        item["session_id"] = session_id
        item["created_at"] = item.get("created_at") or _now()
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO calibrations "
                "(id,session_id,reference_id,type,data,created_at) "
                "VALUES (?,?,?,?,?,?)",
                (calibration_id, session_id,
                 str(item.get("reference_id") or ""),
                 str(item.get("type") or "scale"), _json(item),
                 float(item["created_at"])),
            )
        return self.get_calibration(calibration_id) or item

    def get_calibration(self, calibration_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM calibrations WHERE id=?", (calibration_id,)
            ).fetchone()
        return _loads(row["data"], {}) if row else None

    def list_calibrations(self, session_id: str, *, reference_id: str = "") -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM calibrations WHERE session_id=? "
                "AND (?='' OR reference_id=?) ORDER BY created_at DESC",
                (session_id, str(reference_id or ""), str(reference_id or "")),
            ).fetchall()
        return [_loads(row["data"], {}) for row in rows]

    # -- Phase 1 evidence: measurements -----------------------------------
    def create_measurement(self, session_id: str, record: dict) -> dict:
        item = dict(record or {})
        measurement_id = str(item.get("id") or new_id("meas"))
        item["id"] = measurement_id
        item["session_id"] = session_id
        item["created_at"] = item.get("created_at") or _now()
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO measurements "
                "(id,session_id,reference_id,target,status,data,created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (measurement_id, session_id,
                 str(item.get("reference_id") or ""), str(item.get("target") or ""),
                 str(item.get("status") or "unknown"), _json(item),
                 float(item["created_at"])),
            )
        return self.get_measurement(measurement_id) or item

    def get_measurement(self, measurement_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM measurements WHERE id=?", (measurement_id,)
            ).fetchone()
        return _loads(row["data"], {}) if row else None

    def list_measurements(self, session_id: str, *, reference_id: str = "",
                          target: str = "") -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM measurements WHERE session_id=? "
                "AND (?='' OR reference_id=?) AND (?='' OR target=?) "
                "ORDER BY created_at DESC",
                (session_id, str(reference_id or ""), str(reference_id or ""),
                 str(target or ""), str(target or "")),
            ).fetchall()
        return [_loads(row["data"], {}) for row in rows]

    # -- Phase 2/3 analysis reports ---------------------------------------
    def create_report(self, session_id: str, kind: str, record: dict, *,
                      reference_id: str = "", checksum: str = "",
                      revision: int = 0) -> dict:
        """Persist one reviewable comparison/proposal/engineering report."""
        item = dict(record or {})
        report_id = str(item.get("id") or new_id("rpt"))
        stamp = _now()
        item["id"] = report_id
        item["session_id"] = session_id
        item["kind"] = str(kind or "report")
        item["reference_id"] = str(reference_id or "")
        item["checksum"] = str(checksum or "")
        try:
            item["revision"] = int(revision)
        except (TypeError, ValueError):
            item["revision"] = 0
        item["created_at"] = item.get("created_at") or stamp
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO analysis_reports "
                "(id,session_id,kind,reference_id,checksum,revision,data,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (report_id, session_id, item["kind"], item["reference_id"],
                 item["checksum"], item["revision"], _json(item),
                 float(item["created_at"])),
            )
        return self.get_report(report_id) or item

    def get_report(self, report_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM analysis_reports WHERE id=?", (report_id,)
            ).fetchone()
        return _loads(row["data"], {}) if row else None

    def update_report(self, report_id: str, record: dict) -> dict | None:
        """Replace one reviewable report while preserving its identity.

        This is used for explicit review state, job progress and proposal
        corrections.  It does not change the canonical spec or the report kind.
        """
        current = self.get_report(report_id)
        if current is None:
            return None
        item = dict(current)
        item.update(dict(record or {}))
        item["id"] = report_id
        item["session_id"] = current["session_id"]
        item["kind"] = current["kind"]
        item["created_at"] = current.get("created_at") or _now()
        item["updated_at"] = _now()
        with self._cursor() as cur:
            cur.execute(
                "UPDATE analysis_reports SET reference_id=?, checksum=?, "
                "revision=?, data=? WHERE id=?",
                (str(item.get("reference_id") or ""),
                 str(item.get("checksum") or ""),
                 int(item.get("revision") or 0), _json(item), report_id),
            )
        return self.get_report(report_id)

    def list_reports(self, session_id: str, *, kind: str = "",
                     reference_id: str = "") -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM analysis_reports WHERE session_id=? "
                "AND (?='' OR kind=?) AND (?='' OR reference_id=?) "
                "ORDER BY created_at DESC",
                (session_id, str(kind or ""), str(kind or ""),
                 str(reference_id or ""), str(reference_id or "")),
            ).fetchall()
        return [_loads(row["data"], {}) for row in rows]

    # -- measurement corrections ------------------------------------------
    def update_measurement(self, measurement_id: str, record: dict) -> dict | None:
        """Replace one measurement's JSON record, preserving its identity."""
        current = self.get_measurement(measurement_id)
        if current is None:
            return None
        item = dict(record or {})
        item["id"] = measurement_id
        item["session_id"] = current["session_id"]
        item["created_at"] = current.get("created_at") or _now()
        with self._cursor() as cur:
            cur.execute(
                "UPDATE measurements SET reference_id=?, target=?, status=?, "
                "data=? WHERE id=?",
                (str(item.get("reference_id") or ""), str(item.get("target") or ""),
                 str(item.get("status") or "unknown"), _json(item), measurement_id),
            )
        return self.get_measurement(measurement_id)

    # -- reverse-engineering projects -------------------------------------
    def create_re_project(self, record: dict) -> dict:
        item = dict(record or {})
        project_id = str(item.get("id") or new_id("re"))
        stamp = _now()
        item["id"] = project_id
        item["created_at"] = item.get("created_at") or stamp
        item["updated_at"] = item.get("updated_at") or stamp
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO re_projects "
                "(id,session_id,title,subject_scope,stage,data,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (project_id, str(item.get("session_id") or ""),
                 str(item.get("title") or "Untitled reconstruction"),
                 str(item.get("subject_scope") or "combined"),
                 str(item.get("stage") or "project"), _json(item),
                 float(item["created_at"]), float(item["updated_at"])),
            )
        return self.get_re_project(project_id) or item

    def get_re_project(self, project_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM re_projects WHERE id=?", (project_id,)
            ).fetchone()
        return _loads(row["data"], {}) if row else None

    def get_re_project_by_session(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM re_projects WHERE session_id=?", (session_id,)
            ).fetchone()
        return _loads(row["data"], {}) if row else None

    def list_re_projects(self, limit: int = 120) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM re_projects ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(500, int(limit or 120))),),
            ).fetchall()
        return [_loads(row["data"], {}) for row in rows]

    def update_re_project(self, project_id: str, record: dict) -> dict | None:
        current = self.get_re_project(project_id)
        if current is None:
            return None
        item = dict(record or {})
        item["id"] = project_id
        item["session_id"] = current["session_id"]
        item["created_at"] = current.get("created_at")
        item["updated_at"] = _now()
        with self._cursor() as cur:
            cur.execute(
                "UPDATE re_projects SET title=?, subject_scope=?, stage=?, "
                "data=?, updated_at=? WHERE id=?",
                (str(item.get("title") or "Untitled reconstruction"),
                 str(item.get("subject_scope") or "combined"),
                 str(item.get("stage") or "project"), _json(item),
                 float(item["updated_at"]), project_id),
            )
        return self.get_re_project(project_id)

    def set_re_asset_metadata(self, session_id: str, asset_id: str,
                              record: dict) -> dict:
        item = dict(record or {})
        item["asset_id"] = asset_id
        item["session_id"] = session_id
        stamp = _now()
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO re_asset_metadata (asset_id,session_id,data,updated_at) "
                "VALUES (?,?,?,?) ON CONFLICT(asset_id) DO UPDATE SET "
                "session_id=excluded.session_id, data=excluded.data, "
                "updated_at=excluded.updated_at",
                (asset_id, session_id, _json(item), stamp),
            )
        return self.get_re_asset_metadata(asset_id) or item

    def get_re_asset_metadata(self, asset_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM re_asset_metadata WHERE asset_id=?", (asset_id,)
            ).fetchone()
        return _loads(row["data"], {}) if row else None

    def list_re_asset_metadata(self, session_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM re_asset_metadata WHERE session_id=? "
                "ORDER BY updated_at DESC", (session_id,),
            ).fetchall()
        return [_loads(row["data"], {}) for row in rows]


def visible_transcript(store: ConversationStore, conversation_id: str) -> list[dict]:
    """Messages the user actually saw, in order, without tool protocol noise."""
    return [row for row in store.messages(conversation_id, visible_only=True)
            if row.get("role") in ("user", "assistant")]


def transcript_text(rows: Iterable[dict]) -> str:
    lines = []
    for row in rows:
        role = "User" if row.get("role") == "user" else "Assistant"
        content = " ".join(str(row.get("content") or "").split())
        if content:
            lines.append(f"{role}: {content}")
    return "\n".join(lines)
