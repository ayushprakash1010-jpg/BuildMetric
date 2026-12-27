"""The project store: projects and estimates, kept as named objects (``objects.py``).

    projects/<project id>/
        meta.json              name, timestamps, drawings
        model.yaml             the building model (may be an incomplete draft)
        ruleset.yaml           the project's own rule set, when it has one
        drawings/<id>.pdf      uploaded drawing (pages of one PDF share the first page's file)
        drawings/<id>.dxf      uploaded DXF (the .pdf is generated from it)
        drawings/<id>.json     what the drawing reader found
        drawings/<id>.png      rendered page (cache)
        drawings/revisions/<id>/r<n>.pdf|.dxf|.json   earlier revisions of a drawing
        history/*.yaml         earlier versions of model.yaml
        history/*.json         what each version's entries were read from: their evidence, and how
                               each drawing was applied then
        audit.jsonl            what was done, when (no drawing content)
        evidence.json          model entity id -> where on which drawing it was read
        review.json            measurement lines a human has verified
        baselines/<id>.json    frozen takeoffs (written once, never changed)
        ai/answers/<sha>.json  what the AI answered, by question (asked once, never again)
        ai/runs/<id>.json      what each run read and proposed
        ai/checks/<id>.json    what each AI check before issue doubted
        ai/decisions.json      the proposals a person accepted or rejected
        ai/log/<day>.json      every request sent to the AI service, without its content
        check/seen.json        findings of the check before issue a person set aside
        exports/               generated workbooks

    estimates/<estimate id>/
        meta.json              name, timestamps, number of blocks
        estimate.yaml          the estimate: its information and its blocks (app projects)
        audit.jsonl            what was done, when
        baselines/<id>.json    frozen takeoffs of all its blocks (written once)
        exports/               generated workbooks

    auth/                  accounts, sessions and access when sign-in is used (``auth.py``)

``Store(data)`` keeps them as files under the data folder, as always. ``Store(docs=..., blobs=...)``
takes two object stores: the drawings, what is made from them and the exported workbooks go to
``blobs`` (files), the rest to ``docs`` (records); ``_BLOB_KEY`` is the one place that says so.
No caller sees a path into the data folder: a drawing is given as bytes, or as a file for the
length of a ``with`` block (``drawing_file``) to the reader that needs one.

Drafts are stored as plain data so an incomplete model can be saved and finished later; the
takeoff validates strictly. An estimate is small and is stored only when it is valid
(``Estimate``): its blocks name projects, whose models may still be drafts.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from buildmetric import yamlio
from buildmetric.app.objects import LocalObjects, ObjectInfo, ObjectStore
from buildmetric.drawing.models import DrawingExtraction
from buildmetric.model import memory as memory_model
from buildmetric.model.changes import Baseline
from buildmetric.model.enums import Status
from buildmetric.model.estimate import Estimate
from buildmetric.model.migrations import (
    CURRENT_ESTIMATE_SCHEMA,
    CURRENT_MODEL_SCHEMA,
    check_schema_version,
    upgrade_estimate_data,
    upgrade_model_data,
)
from buildmetric.rules import RuleSet, load_ruleset

_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,80}")
_DRAWING_RE = re.compile(r"[A-Za-z0-9_-]{1,60}")
_HISTORY_RE = re.compile(r"\d{8}T\d{6}-\d{3}-[a-z0-9-]{1,40}")
_BASELINE_RE = re.compile(r"\d{8}T\d{6}-[a-z0-9-]{1,48}")
_EXPORT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,120}")
#: Where the runs of each purpose of the AI helper are kept.
_RUN_FOLDERS = {"prepare": "runs", "check": "checks"}
#: A copilot conversation's id: when it was started, and a few random letters.
_CONVERSATION = re.compile(r"\d{8}T\d{12}-[0-9a-f]{6}")
#: Keys kept in ``blobs``: drawings, what is made from them, and exported workbooks.
_BLOB_KEY = re.compile(r"(?:projects/[^/]+/(?:drawings|exports)|estimates/[^/]+/exports)/")
#: What a drawing's entry says of the levels it was applied to (``reading.applications``).
_APPLIED = ("level", "applied", "applied_also")
#: Snapshots kept per project; the oldest are removed beyond this.
MAX_SNAPSHOTS = 200
#: Autosaves within this many seconds of the last snapshot do not take a new one.
SNAPSHOT_INTERVAL_S = 600
#: Audit entries for edits within this many seconds of each other are shown as one (``_log``).
AUDIT_MERGE_S = 120


#: The login of the signed-in person a request acts for (set by the app's sign-in guard,
#: ``auth.Guard``); audit lines record it as ``by``. None with sign-in off: lines stay as before.
ACTOR: ContextVar[str | None] = ContextVar("buildmetric_actor", default=None)


class NotFound(LookupError):
    pass


class Stale(ValueError):
    """A save made from another version than the one stored: something was saved in between, and
    writing over it would take it away. ``changes``: what the save would have changed."""

    def __init__(
        self, what: str, version: str, saved: dict[str, Any] | None, changes: list[str]
    ) -> None:
        super().__init__(
            f"The {what} was changed since this window last saved or opened it. Nothing was saved."
        )
        self.version = version
        self.saved = saved or {"at": None, "by": None}
        self.changes = changes

    def detail(self) -> dict[str, Any]:
        """What the answer (409) says, for a person to decide which of the two to keep."""
        return {
            "message": str(self),
            "version": self.version,
            "at": self.saved["at"],
            "by": self.saved["by"],
            "changes": self.changes,
        }


def version_of(data: bytes) -> str:
    """The version of a stored file: a short hash of what it holds. Given with a model or an
    estimate, and named by the save made from it."""
    return hashlib.sha256(data).hexdigest()[:16]


def starter_model(name: str, building: str | None = None) -> dict[str, Any]:
    return {
        "schema_version": "0.1",
        "project": {"name_of_work": name, "building": building or name},
        "ruleset": "india_pwd_default",
        "levels": [],
        "opening_types": [],
        "rooms": [],
        "openings": [],
        "walls": [],
        "boq_items": [],
    }


class Store:
    def __init__(
        self,
        root: str | Path | None = None,
        *,
        docs: ObjectStore | None = None,
        blobs: ObjectStore | None = None,
    ) -> None:
        if root is not None:
            local = LocalObjects(root)
            docs, blobs = docs or local, blobs or local
        if docs is None or blobs is None:
            raise ValueError("a Store needs a data folder, or both a docs and a blobs store")
        self.docs: ObjectStore = docs
        self.blobs: ObjectStore = blobs
        self._locks: dict[str, threading.RLock] = {}
        self._locks_lock = threading.Lock()

    def ready(self) -> bool:
        """Whether every underlying object store answers."""
        stores = (self.docs, self.blobs) if self.blobs is not self.docs else (self.docs,)
        for backend in stores:
            check = getattr(backend, "ready", None)
            if check is not None and not check():
                return False
        return True

    # -- one change at a time ------------------------------------------------------------------

    @contextmanager
    def changing(self, pid: str) -> Iterator[None]:
        """One change of a project at a time. Its records are read, changed and written whole: of
        two changes at once, each would write back what the other had just changed, and the one
        written first would be gone without a word. So whatever reads something of a project to
        write it back does both in one ``with`` block; blocks may be nested, and another
        project's never wait.

        What takes seconds (reading a drawing, measuring) stays outside: everyone else's change of
        the project waits for the block. It is a lock of this server's: a second server on the same
        store would not see it."""
        with self._one_at_a_time(self._project(pid)):
            yield

    @contextmanager
    def changing_estimate(self, eid: str) -> Iterator[None]:
        """``changing``, for an estimate."""
        with self._one_at_a_time(self._estimate(eid)):
            yield

    def _one_at_a_time(self, prefix: str) -> threading.RLock:
        with self._locks_lock:
            return self._locks.setdefault(prefix, threading.RLock())

    # -- projects ------------------------------------------------------------------------------

    def list_projects(self) -> list[dict[str, Any]]:
        return _metas(self.docs, "projects")

    def create_project(self, name: str, building: str | None = None) -> dict[str, Any]:
        name = name.strip()
        if not name:
            raise ValueError("project name is required")
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "project"
        pid = f"{slug}-{secrets.token_hex(3)}"
        now = _now()
        meta = {"id": pid, "name": name, "created": now, "updated": now, "drawings": []}
        if not self.docs.create(f"projects/{pid}/meta.json", _json_bytes(meta)):
            raise RuntimeError(f"project id {pid} is taken")  # pragma: no cover
        self._write_model(pid, starter_model(name, building))
        return meta

    def meta(self, pid: str) -> dict[str, Any]:
        return json.loads(self._need(f"{self._project(pid)}/meta.json"))

    @contextmanager
    def _changing_meta(self, pid: str) -> Iterator[dict[str, Any]]:
        """The project's record (name, drawings, what its owner decided), to change in the block;
        written when the block ends, unless it raised."""
        with self.changing(pid):
            meta = self.meta(pid)
            yield meta
            meta["updated"] = _now()
            self._put_json(f"{self._project(pid)}/meta.json", meta)

    # -- model ---------------------------------------------------------------------------------

    def model(self, pid: str) -> dict[str, Any]:
        return self.model_and_version(pid)[0]

    def model_and_version(self, pid: str) -> tuple[dict[str, Any], str]:
        """The model and the version it is, of the same bytes: what a window goes on from. Never
        put together a model and a version read at two moments."""
        data = self.model_bytes(pid)
        raw = yamlio.load_stored(data)
        upgraded = upgrade_model_data(raw)[0] if isinstance(raw, dict) else {}
        return upgraded, version_of(data)

    def model_bytes(self, pid: str) -> bytes:
        return self._need(f"{self._project(pid)}/model.yaml")

    def save_model(
        self,
        pid: str,
        model: dict[str, Any],
        *,
        reason: str | None = None,
        version: str | None = None,
    ) -> str:
        """Saves the model and returns the version it is now. With a ``reason`` (an import, a
        drawing applied, a restore) the previous version is always kept; plain edits keep one at
        most every 10 minutes.

        ``version``: the one ``model`` was made from. When another is stored by now, nothing is
        saved (``Stale``), but for a model that is already the one stored (a save sent twice)."""
        normalized, _ = upgrade_model_data(model)
        with self._changing_meta(pid) as meta:
            old, stored = self.model_and_version(pid)
            if old != normalized:
                changes = _changes(old, normalized)
                if version is not None and version != stored:
                    raise Stale("project", stored, meta.get("model_saved"), changes)
                if reason or self._snapshot_age(pid) > SNAPSHOT_INTERVAL_S:
                    self.snapshot(pid, reason or "edits")
                self.audit(pid, reason or "edit", changes, merge=reason is None)
                meta["model_saved"] = {"at": _now(), "by": ACTOR.get()}
            return self._write_model(pid, normalized)

    def _write_model(self, pid: str, model: dict[str, Any]) -> str:
        data = yamlio.dump(model).encode("utf-8")
        self._put(f"projects/{pid}/model.yaml", data)
        return version_of(data)

    # -- rule set ----------------------------------------------------------------------------------

    def ruleset(self, pid: str, preset: str) -> tuple[RuleSet, bool]:
        """The project's own rule set for the preset ``preset`` (the preset confirmed for this
        project, or a rule set edited from it) if it has one, else the packaged preset; and
        whether it is the project's."""
        raw = self._get(f"{self._project(pid)}/ruleset.yaml")
        if raw is not None:
            own = RuleSet.model_validate(yamlio.load(raw))
            if own.id == preset or (own.based_on or "").split("@")[0] == preset:
                return own, True
        return load_ruleset(preset), False

    def save_ruleset(self, pid: str, rules: RuleSet | None) -> None:
        """Keeps ``rules`` as the project's copy; None goes back to the packaged preset."""
        key = f"{self._project(pid)}/ruleset.yaml"
        with self.changing(pid):
            if rules is None:
                self._delete(key)
                return
            text = yamlio.dump(rules.model_dump(mode="json"))
            self._put(key, text.encode("utf-8"))

    # -- history and audit -----------------------------------------------------------------------

    def snapshot(self, pid: str, reason: str) -> str:
        prefix = f"{self._project(pid)}/history"
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S-%f")[:19]
        slug = re.sub(r"[^a-z0-9]+", "-", reason.lower()).strip("-")[:40] or "snapshot"
        hid = f"{stamp}-{slug}"
        self._put(f"{prefix}/{hid}.yaml", self.model_bytes(pid))
        drawings = self.meta(pid)["drawings"]
        if drawings:
            applied = {d["id"]: {k: d[k] for k in _APPLIED if k in d} for d in drawings}
            then = {"evidence": self.evidence(pid), "applied": applied}
            self._put_json(f"{prefix}/{hid}.json", then)
        for old in self._snapshots(prefix)[:-MAX_SNAPSHOTS]:
            self._delete(f"{prefix}/{old.name}")
            self._delete(f"{prefix}/{old.name.removesuffix('.yaml')}.json")
        return hid

    def restore_version(
        self, pid: str, hid: str, *, reason: str, version: str | None = None
    ) -> dict[str, Any]:
        """Goes back to a kept version of the model (the one now is kept first), and to what was
        recorded of the drawings with it: the places of its entries, and which levels each
        drawing was applied to, with which reading. Without that, the check before issue would
        take a level for up to date by an application that was undone. The drawings themselves,
        their readings and the edits on them stay as they are. ``version``: as ``save_model``."""
        with self.changing(pid):
            model = self.history_model(pid, hid)
            then = self._json(f"{self._project(pid)}/history/{hid}.json", None)
            self.save_model(pid, model, reason=reason, version=version)
            if then is not None:  # none with versions kept before this was
                with self._changing_meta(pid) as meta:
                    for entry in meta["drawings"]:
                        was = then["applied"].get(entry["id"], {})  # uploaded since: not then
                        for key in _APPLIED:
                            entry.pop(key, None)
                        entry.update(was)
                self.save_evidence(pid, then["evidence"])
        return model

    def history(self, pid: str) -> list[dict[str, Any]]:
        out = []
        for info in reversed(self._snapshots(f"{self._project(pid)}/history")):
            hid = info.name.removesuffix(".yaml")
            stamp, _, reason = hid.partition("-")
            reason = reason.split("-", 1)[1] if "-" in reason else reason
            when = datetime.strptime(stamp, "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
            out.append(
                {
                    "id": hid,
                    "time": when.isoformat(),
                    "reason": reason.replace("-", " "),
                    "bytes": info.size,
                }
            )
        return out

    def history_model(self, pid: str, hid: str) -> dict[str, Any]:
        prefix = self._project(pid)
        raw = self._get(f"{prefix}/history/{hid}.yaml") if _HISTORY_RE.fullmatch(hid) else None
        if raw is None:
            raise NotFound(f"version {hid}")
        loaded = yamlio.load(raw, stored=True)
        if not isinstance(loaded, dict):
            return {}
        upgraded, _ = upgrade_model_data(loaded)
        return upgraded

    def _snapshots(self, prefix: str) -> list[ObjectInfo]:
        return [info for info in self._files(prefix) if info.name.endswith(".yaml")]

    def _snapshot_age(self, pid: str) -> float:
        snapshots = self._snapshots(f"{self._project(pid)}/history")
        if not snapshots:
            return float("inf")
        return datetime.now().timestamp() - snapshots[-1].modified

    def audit(
        self, pid: str, action: str, detail: list[str] | str | None = None, *, merge=False
    ) -> None:
        """Adds a line to the project's audit log, which only grows. A ``merge`` line (an
        autosave) is shown folded into the entry before it when they match (``_log``)."""
        key = f"{self._project(pid)}/audit.jsonl"
        details = [detail] if isinstance(detail, str) else list(detail or [])
        entry = _entry(action, details)
        if merge:
            entry["merge"] = True
        self._append_line(key, entry)

    def audit_log(self, pid: str, limit: int = 300) -> list[dict[str, Any]]:
        return _log(self._get(f"{self._project(pid)}/audit.jsonl"), limit)

    # -- evidence and review ---------------------------------------------------------------------

    def evidence(self, pid: str) -> dict[str, Any]:
        return self._json(f"{self._project(pid)}/evidence.json", {})

    def places(self, pid: str) -> dict[str, Any]:
        """The evidence, without that of entries read from a drawing deleted since, which nothing
        can show."""
        deleted = self.deleted_drawings(pid)
        return {
            entity: at
            for entity, at in self.evidence(pid).items()
            if isinstance(at, dict) and at.get("drawing") not in deleted
        }

    def save_evidence(self, pid: str, evidence: dict[str, Any]) -> None:
        self._put_json(f"{self._project(pid)}/evidence.json", evidence)

    def review(self, pid: str) -> dict[str, Any]:
        return self._json(f"{self._project(pid)}/review.json", {"verified": {}})

    def save_review(self, pid: str, review: dict[str, Any]) -> None:
        self._put_json(f"{self._project(pid)}/review.json", review)

    # -- AI --------------------------------------------------------------------------------------

    def ai_consent(self, pid: str) -> dict[str, Any] | None:
        """Who allowed AI for this project, and when; None: nobody (or they withdrew it)."""
        return self.meta(pid).get("ai")

    def set_ai_consent(self, pid: str, allowed: bool) -> None:
        with self._changing_meta(pid) as meta:
            meta.pop("ai", None)
            if allowed:
                meta["ai"] = {"at": _now(), "by": ACTOR.get()}
        self.audit(pid, "AI allowed for this project" if allowed else "AI no longer allowed")

    def client_data(self, pid: str) -> dict[str, Any] | None:
        """Who marked the project as holding a client's real data, and when; None: not marked
        (its AI requests are then never refused for being on a free-tier key)."""
        return self.meta(pid).get("client_data")

    def set_client_data(self, pid: str, holds: bool) -> None:
        with self._changing_meta(pid) as meta:
            meta.pop("client_data", None)
            if holds:
                meta["client_data"] = {"at": _now(), "by": ACTOR.get()}
        self.audit(
            pid,
            "Project marked as holding client data"
            if holds
            else "Project no longer marked as holding client data",
        )

    def ai_answer(self, pid: str, key: str) -> dict[str, Any] | None:
        return self._json(f"{self._project(pid)}/ai/answers/{key}.json", None)

    def save_ai_answer(self, pid: str, key: str, record: dict[str, Any]) -> None:
        self._put_json(f"{self._project(pid)}/ai/answers/{key}.json", record)

    def ai_run(self, pid: str, purpose: str = "prepare") -> dict[str, Any] | None:
        """The latest run of this purpose (preparing the project, or checking it), if any."""
        prefix = f"{self._project(pid)}/ai/{_RUN_FOLDERS[purpose]}"
        runs = sorted(info.name for info in self._files(prefix))
        return self._json(f"{prefix}/{runs[-1]}", None) if runs else None

    def save_ai_run(self, pid: str, run: dict[str, Any]) -> None:
        folder = _RUN_FOLDERS[run.get("purpose", "prepare")]
        self._put_json(f"{self._project(pid)}/ai/{folder}/{run['id']}.json", run)

    def ai_decisions(self, pid: str) -> dict[str, Any]:
        """Proposal key -> what a person decided about it."""
        return self._json(f"{self._project(pid)}/ai/decisions.json", {})

    def add_ai_decisions(self, pid: str, decisions: dict[str, dict[str, Any]]) -> None:
        with self.changing(pid):
            kept = self.ai_decisions(pid)
            for key, decision in decisions.items():
                kept[key] = {**decision, "at": _now(), "by": ACTOR.get()}
            self._put_json(f"{self._project(pid)}/ai/decisions.json", kept)

    def log_ai_request(self, pid: str, entry: dict[str, Any]) -> None:
        key = f"{self._project(pid)}/ai/log/{entry['at'][:10]}.json"
        with self.changing(pid):
            self._put_json(key, [*self._json(key, []), entry])

    def ai_requests(self, pid: str, now: datetime) -> list[dict[str, Any]]:
        """The requests sent in the 24 hours before ``now``, failed ones included."""
        now = now.astimezone(UTC)
        since = now - timedelta(days=1)
        logs = [
            self._json(f"{self._project(pid)}/ai/log/{day.date().isoformat()}.json", [])
            for day in (since, now)
        ]
        return [e for log in logs for e in log if datetime.fromisoformat(e["at"]) > since]

    # -- the copilot's conversations -------------------------------------------------------------

    def copilot_conversations(self, pid: str, limit: int = 30) -> list[dict[str, Any]]:
        """The latest conversations first, each in brief (id, title, who started it, when, and
        how many questions it holds)."""
        prefix = f"{self._project(pid)}/ai/copilot"
        names = sorted((info.name for info in self._files(prefix)), reverse=True)[:limit]
        out = []
        for name in names:
            found = self._json(f"{prefix}/{name}", None)
            if not isinstance(found, dict):
                continue
            turns = found.get("turns") or []
            out.append(
                {
                    "id": found.get("id"),
                    "title": found.get("title"),
                    "started": found.get("started"),
                    "by": found.get("by"),
                    "questions": len(turns),
                    "last": (turns[-1].get("at") if turns else found.get("started")),
                }
            )
        return out

    def copilot_conversation(self, pid: str, cid: str) -> dict[str, Any] | None:
        if not _CONVERSATION.fullmatch(cid):
            return None
        return self._json(f"{self._project(pid)}/ai/copilot/{cid}.json", None)

    def save_copilot_conversation(self, pid: str, conversation: dict[str, Any]) -> None:
        cid = str(conversation.get("id"))
        if not _CONVERSATION.fullmatch(cid):
            raise ValueError(f"not a conversation id: {cid!r}")
        self._put_json(f"{self._project(pid)}/ai/copilot/{cid}.json", conversation)

    # -- consultant memory (``app/memory.py``) -----------------------------------------------------

    def consultants(self) -> list[dict[str, Any]]:
        """Every consultant's memory, by name."""
        found = []
        for info in self._files("memory"):
            mid = info.name.removesuffix(".json")
            record = self.consultant(mid) if info.name.endswith(".json") else None
            if record is not None and record.get("id") == mid:
                found.append(record)
        return sorted(found, key=lambda c: (str(c.get("name", "")).lower(), c["id"]))

    def consultant(self, mid: str) -> dict[str, Any] | None:
        if not isinstance(mid, str) or not memory_model.ID.fullmatch(mid):
            return None
        found = self._json(f"memory/{mid}.json", None)
        return found if isinstance(found, dict) else None

    def save_consultant(self, record: dict[str, Any]) -> None:
        mid = str(record.get("id"))
        if not memory_model.ID.fullmatch(mid):
            raise ValueError(f"not a consultant id: {mid!r}")
        self._put_json(f"memory/{mid}.json", record)

    def delete_consultant(self, mid: str) -> None:
        if self.consultant(mid) is None:
            raise NotFound(f"consultant {mid}")
        self._delete(f"memory/{mid}.json")

    def memory_decisions(self, pid: str) -> dict[str, Any]:
        """Recall key -> what a person decided about it (``accepted`` or ``rejected``)."""
        return self._json(f"{self._project(pid)}/memory/decisions.json", {})

    def add_memory_decisions(self, pid: str, decisions: dict[str, dict[str, Any]]) -> None:
        with self.changing(pid):
            kept = self.memory_decisions(pid)
            for key, decision in decisions.items():
                kept[key] = {**decision, "at": _now(), "by": ACTOR.get()}
            self._put_json(f"{self._project(pid)}/memory/decisions.json", kept)

    def set_consultant(self, pid: str, mid: str | None) -> None:
        """The consultant whose memory proposes to this project (None: none)."""
        with self._changing_meta(pid) as meta:
            meta.pop("consultant", None)
            if mid is not None:
                meta["consultant"] = {"id": mid, "at": _now(), "by": ACTOR.get()}

    # -- the check before issue ------------------------------------------------------------------

    def check_seen(self, pid: str) -> dict[str, Any]:
        """Finding key -> who set it aside, when, and why (a finding with another key, the same
        thing changed since, is not set aside)."""
        return self._json(f"{self._project(pid)}/check/seen.json", {})

    def set_check_seen(self, pid: str, records: dict[str, dict[str, Any] | None]) -> None:
        """Sets findings aside (a record) or brings them back (None)."""
        with self.changing(pid):
            kept = self.check_seen(pid)
            for key, record in records.items():
                if record is None:
                    kept.pop(key, None)
                else:
                    kept[key] = {**record, "at": _now(), "by": ACTOR.get()}
            self._put_json(f"{self._project(pid)}/check/seen.json", kept)

    # -- drawings ------------------------------------------------------------------------------

    def add_drawing(
        self,
        pid: str,
        filename: str,
        data: bytes,
        *,
        source: bytes | None = None,
        shares: str | None = None,
        **fields: Any,
    ) -> str:
        """Stores a drawing. ``source`` keeps the original DXF beside the generated PDF;
        ``shares`` names an earlier drawing whose PDF this one uses (another page of it)."""
        did = f"d{secrets.token_hex(4)}"
        folder = f"{self._project(pid)}/drawings"
        if shares is None:
            self._put(f"{folder}/{did}.pdf", data)
            if source is not None:
                self._put(f"{folder}/{did}.dxf", source)
        entry = {"id": did, "filename": Path(filename).name or "drawing.pdf", "uploaded": _now()}
        if shares is not None:
            entry["file"] = shares
        entry.update(fields)
        with self._changing_meta(pid) as meta:
            if shares is not None:
                # As it is now: since it was read, it may have been deleted or given its own file.
                owner = next((d for d in meta["drawings"] if d["id"] == shares), None)
                if owner is None:
                    raise NotFound(f"drawing {shares}")
                entry["file"] = owner.get("file", shares)
            meta["drawings"].append(entry)
        return did

    def drawing_entry(self, pid: str, did: str) -> dict[str, Any]:
        for entry in self.meta(pid)["drawings"]:
            if entry["id"] == did:
                return entry
        raise NotFound(f"drawing {did}")

    def update_drawing(self, pid: str, did: str, **fields: Any) -> dict[str, Any]:
        with self._changing_meta(pid) as meta:
            entry = next((d for d in meta["drawings"] if d["id"] == did), None)
            if entry is None:
                raise NotFound(f"drawing {did}")
            entry.update(fields)
        return entry

    def deleted_drawings(self, pid: str) -> dict[str, dict[str, str]]:
        """Drawings a person deleted: id -> ``title`` (file and page) and ``at`` (the date). The
        places of the entries read from them still name them by id."""
        return self.meta(pid).get("drawings_deleted") or {}

    def delete_drawing(self, pid: str, did: str, *, title: str | None = None) -> None:
        """``title``: what it is called from now on, where entries of the model were read from it
        (a drawing a person deletes; none for an upload that could not be read)."""
        with self._changing_meta(pid) as meta:
            entry = next((d for d in meta["drawings"] if d["id"] == did), None)
            if entry is None:
                raise NotFound(f"drawing {did}")
            meta["drawings"] = [d for d in meta["drawings"] if d["id"] != did]
            if title is not None:
                gone = {"title": title, "at": datetime.now().date().isoformat()}
                meta.setdefault("drawings_deleted", {})[did] = gone
            folder = f"{self._project(pid)}/drawings"
            for suffix in (".json", ".png"):
                self._delete(f"{folder}/{did}{suffix}")
            # The file goes when no other page uses it; a page that used it takes it over.
            if "file" not in entry and not self._hand_over(folder, did, meta):
                for suffix in (".pdf", ".dxf"):
                    self._delete(f"{folder}/{did}{suffix}")
            revisions = self._revision_prefix(pid, did)
            self._objects(revisions + "/").delete_prefix(revisions)

    def _hand_over(self, folder: str, did: str, meta: dict[str, Any]) -> bool:
        """Gives drawing ``did``'s own file to the first other page that uses it; False when no
        page does."""
        users = [d for d in meta["drawings"] if d.get("file") == did]
        if not users:
            return False
        heir = users[0]
        for suffix in (".pdf", ".dxf"):
            if self._exists(f"{folder}/{did}{suffix}"):
                self._move(f"{folder}/{did}{suffix}", f"{folder}/{heir['id']}{suffix}")
        del heir["file"]
        for other in users[1:]:
            other["file"] = heir["id"]
        return True

    def _revision_prefix(self, pid: str, did: str) -> str:
        if not _DRAWING_RE.fullmatch(did):
            raise NotFound(f"drawing {did}")
        return f"{self._project(pid)}/drawings/revisions/{did}"

    def revise_drawing(
        self,
        pid: str,
        did: str,
        filename: str,
        data: bytes,
        *,
        source: bytes | None = None,
        extraction: DrawingExtraction,
        updates: dict[str, Any],
        note: str | None = None,
    ) -> dict[str, Any]:
        """Replaces an existing drawing with a new revision while archiving its superseded file
        and extraction under ``drawings/revisions/<did>/``. Settings, edits and level assignment
        stay on the entry; another drawing sharing the old file keeps its copy untouched."""
        if not _DRAWING_RE.fullmatch(did):
            raise NotFound(f"drawing {did}")
        with self._changing_meta(pid) as meta:
            entry = next((d for d in meta["drawings"] if d["id"] == did), None)
            if entry is None:
                raise NotFound(f"drawing {did}")
            folder = f"{self._project(pid)}/drawings"
            rev_num = max(1, int(entry.get("revision", 1)))
            rev_dir = self._revision_prefix(pid, did)
            while self._exists(f"{rev_dir}/r{rev_num}.pdf"):
                rev_num += 1

            old_pdf = self._get(self._drawing_key(pid, did, ".pdf"))
            if old_pdf is not None:
                self._put(f"{rev_dir}/r{rev_num}.pdf", old_pdf)
            old_dxf = self._get(self._drawing_key(pid, did, ".dxf"))
            if old_dxf is not None:
                self._put(f"{rev_dir}/r{rev_num}.dxf", old_dxf)
            old_sha256: str | None = None
            raw_json = self._get(self._drawing_key(pid, did, ".json"))
            if raw_json is not None:
                self._put(f"{rev_dir}/r{rev_num}.json", raw_json)
                try:
                    old_sha256 = json.loads(raw_json).get("sha256")
                except ValueError:
                    old_sha256 = None

            # Siblings sharing this drawing's old file keep the old PDF/DXF.
            if "file" not in entry:
                self._hand_over(folder, did, meta)
            else:
                del entry["file"]

            self._put(f"{folder}/{did}.pdf", data)
            if source is not None:
                self._put(f"{folder}/{did}.dxf", source)
            else:
                self._delete(f"{folder}/{did}.dxf")
            self._delete(f"{folder}/{did}.png")
            self._put(f"{folder}/{did}.json", extraction.model_dump_json(indent=1).encode("utf-8"))

            archived: dict[str, Any] = {
                "revision": rev_num,
                "filename": entry["filename"],
                "uploaded": entry["uploaded"],
                "archived_at": _now(),
                "page": entry.get("page", 0),
                "title": entry.get("title"),
                "suggested_level": entry.get("suggested_level"),
                "spaces": entry.get("spaces"),
                "walls": entry.get("walls"),
                "tags": entry.get("tags"),
                "issues": entry.get("issues"),
            }
            if old_sha256:
                archived["sha256"] = old_sha256
            if entry.get("format"):
                archived["format"] = entry["format"]
            if entry.get("rev_note"):
                archived["note"] = entry["rev_note"]

            for stale in ("format", "dxf", "known_ratio", "converter", "image_format"):
                entry.pop(stale, None)
            entry["filename"] = Path(filename).name or "drawing.pdf"
            entry["uploaded"] = _now()
            entry["revision"] = rev_num + 1
            if note:
                entry["rev_note"] = note
            else:
                entry.pop("rev_note", None)
            entry.setdefault("revisions", []).append(archived)
            entry.update(updates)
        return entry

    def revision_bytes(self, pid: str, did: str, rev: int, suffix: str = ".pdf") -> bytes:
        """An archived revision's file (``.pdf``, ``.dxf``) or reading (``.json``)."""
        if rev < 1 or suffix not in (".pdf", ".dxf", ".json"):
            raise NotFound(f"revision {rev} of drawing {did}")
        self.drawing_entry(pid, did)
        data = self._get(f"{self._revision_prefix(pid, did)}/r{rev}{suffix}")
        if data is None:
            raise NotFound(f"revision {rev} of drawing {did}")
        return data

    def revision_extraction(self, pid: str, did: str, rev: int) -> DrawingExtraction:
        return DrawingExtraction.model_validate_json(self.revision_bytes(pid, did, rev, ".json"))

    def _drawing_key(self, pid: str, did: str, suffix: str) -> str:
        entry = self.drawing_entry(pid, did)
        owner = entry.get("file", did) if suffix in (".pdf", ".dxf") else did
        return f"{self._project(pid)}/drawings/{owner}{suffix}"

    def drawing_bytes(self, pid: str, did: str, suffix: str = ".pdf") -> bytes:
        """The drawing's PDF (or its DXF, ``suffix=".dxf"``): a page's shared file is its
        owner's."""
        return self._need(self._drawing_key(pid, did, suffix), f"file of drawing {did}")

    @contextmanager
    def drawing_file(self, pid: str, did: str) -> Iterator[Path]:
        """The drawing's PDF as a file on this computer, for the ``with`` block only: the data
        folder's own file locally, a temporary copy from any other store."""
        key = self._drawing_key(pid, did, ".pdf")
        objects = self._objects(key)
        if not objects.exists(key):
            raise NotFound(f"file of drawing {did}")
        with objects.local_file(key) as path:
            yield path

    def render(self, pid: str, did: str) -> bytes | None:
        """The rendered page kept from an earlier request, if any."""
        return self._get(self._drawing_key(pid, did, ".png"))

    def save_render(self, pid: str, did: str, png: bytes) -> None:
        self._put(self._drawing_key(pid, did, ".png"), png)

    def drop_render(self, pid: str, did: str) -> None:
        self._delete(self._drawing_key(pid, did, ".png"))

    def save_extraction(self, pid: str, did: str, extraction: DrawingExtraction) -> None:
        key = self._drawing_key(pid, did, ".json")
        self._put(key, extraction.model_dump_json(indent=1).encode("utf-8"))

    def extraction(self, pid: str, did: str) -> DrawingExtraction:
        raw = self._get(self._drawing_key(pid, did, ".json"))
        if raw is None:
            raise NotFound(f"drawing {did} has not been read")
        return DrawingExtraction.model_validate_json(raw)

    def save_export(self, pid: str, filename: str, data: bytes) -> None:
        """Keeps a generated workbook or marked-up PDF (the latest of each name)."""
        self._put(f"{self._project(pid)}/exports/{_export_name(filename)}", data)

    # -- estimates -----------------------------------------------------------------------------

    def list_estimates(self) -> list[dict[str, Any]]:
        return _metas(self.docs, "estimates")

    def create_estimate(self, estimate: Estimate) -> dict[str, Any]:
        name = estimate.info.name_of_work.strip()
        if not name:
            raise ValueError("the name of work is required")
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "estimate"
        eid = f"{slug}-{secrets.token_hex(3)}"
        now = _now()
        meta = {"id": eid, "name": name, "created": now, "updated": now, "blocks": 0}
        if not self.docs.create(f"estimates/{eid}/meta.json", _json_bytes(meta)):
            raise RuntimeError(f"estimate id {eid} is taken")  # pragma: no cover
        self._write_estimate(eid, estimate)
        return self.estimate_meta(eid)

    def estimate_meta(self, eid: str) -> dict[str, Any]:
        return json.loads(self._need(f"{self._estimate(eid)}/meta.json"))

    def estimate_bytes(self, eid: str) -> bytes:
        return self._need(f"{self._estimate(eid)}/estimate.yaml")

    def estimate(self, eid: str) -> Estimate:
        """The stored estimate, validated again (the file may have been edited by hand:
        ``yaml.YAMLError`` or ``pydantic.ValidationError`` then)."""
        raw = yamlio.load(self.estimate_bytes(eid), stored=True)
        if not isinstance(raw, dict):
            raise ValueError(f"estimate {eid}: expected a YAML mapping")
        upgraded, _ = upgrade_estimate_data(raw)
        return Estimate.model_validate(upgraded)

    def save_estimate(self, eid: str, estimate: Estimate) -> None:
        with self.changing_estimate(eid):
            self._write_estimate(eid, estimate)

    def _write_estimate(self, eid: str, estimate: Estimate) -> None:
        data = estimate.model_dump(mode="json", exclude_none=True)
        text = yamlio.dump(data)
        prefix = f"estimates/{eid}"
        self._put(f"{prefix}/estimate.yaml", text.encode("utf-8"))
        meta = json.loads(self._need(f"{prefix}/meta.json"))
        now = _now()
        meta.update(name=estimate.info.name_of_work, blocks=len(estimate.blocks), updated=now)
        meta["saved"] = {"at": now, "by": ACTOR.get()}
        self._put_json(f"{prefix}/meta.json", meta)

    def estimate_audit(self, eid: str, action: str, detail: list[str] | str | None = None) -> None:
        details = [detail] if isinstance(detail, str) else list(detail or [])
        self._append_line(f"{self._estimate(eid)}/audit.jsonl", _entry(action, details))

    def estimate_audit_log(self, eid: str, limit: int = 300) -> list[dict[str, Any]]:
        return _log(self._get(f"{self._estimate(eid)}/audit.jsonl"), limit)

    def save_estimate_export(self, eid: str, filename: str, data: bytes) -> None:
        """Keeps a generated workbook of the estimate (the latest of each name)."""
        self._put(f"{self._estimate(eid)}/exports/{_export_name(filename)}", data)

    # -- baselines: frozen takeoffs of a project or an estimate, written once ----------------

    def _baselines(self, owner: str, oid: str) -> str:
        folder = self._project(oid) if owner == "project" else self._estimate(oid)
        return f"{folder}/baselines"

    def save_baseline(self, owner: str, oid: str, baseline: Baseline) -> dict[str, Any]:
        """Stores a new baseline under a new id; an existing one is never written over."""
        prefix = self._baselines(owner, oid)
        slug = re.sub(r"[^a-z0-9]+", "-", baseline.label.lower()).strip("-")[:40] or "baseline"
        stem = f"{baseline.created_at:%Y%m%dT%H%M%S}-{slug}"
        data = baseline.model_dump_json(indent=1).encode("utf-8")
        for n in range(1, 1000):
            bid = stem if n == 1 else f"{stem}-{n}"
            key = f"{prefix}/{bid}.json"
            if self._objects(key).create(key, data):
                return _baseline_entry(bid, baseline)
        raise RuntimeError("no free baseline id")  # pragma: no cover

    def list_baselines(self, owner: str, oid: str) -> list[dict[str, Any]]:
        """Newest first; a file that no longer reads as a baseline is listed as broken."""
        out = []
        for info in reversed(self._files(self._baselines(owner, oid))):
            bid = info.name.removesuffix(".json")
            if not info.name.endswith(".json") or not _BASELINE_RE.fullmatch(bid):
                continue
            try:
                out.append(_baseline_entry(bid, self.baseline(owner, oid, bid)))
            except ValueError as exc:
                out.append({"id": bid, "broken": str(exc)})
        return out

    def baseline(self, owner: str, oid: str, bid: str) -> Baseline:
        prefix = self._baselines(owner, oid)
        raw = self._get(f"{prefix}/{bid}.json") if _BASELINE_RE.fullmatch(bid) else None
        if raw is None:
            raise NotFound(f"baseline {bid}")
        try:
            return Baseline.model_validate_json(raw)
        except ValidationError as exc:
            raise ValueError(
                f"baseline {bid} is not readable: {exc.error_count()} problem(s)"
            ) from exc

    # -- stored schema checks and upgrades (M10g) ----------------------------------------------

    def check_schemas(self) -> list[dict[str, Any]]:
        """Reports stored schema versions for every project model and estimate in the store."""
        rows: list[dict[str, Any]] = []
        for meta in self.list_projects():
            pid = meta["id"]
            raw = yamlio.load(self.model_bytes(pid), stored=True)
            if not isinstance(raw, dict):
                rows.append(
                    {
                        "kind": "project",
                        "id": pid,
                        "name": meta.get("name", pid),
                        "version": None,
                        "target": CURRENT_MODEL_SCHEMA,
                        "status": "error",
                        "notes": ["expected a YAML mapping at top level"],
                    }
                )
                continue
            try:
                from buildmetric.model.migrations import SUPPORTED_MODEL_SCHEMAS

                ver = check_schema_version(
                    raw,
                    kind="building model",
                    current=CURRENT_MODEL_SCHEMA,
                    supported=SUPPORTED_MODEL_SCHEMAS,
                )
                _, notes = upgrade_model_data(raw)
                rows.append(
                    {
                        "kind": "project",
                        "id": pid,
                        "name": meta.get("name", pid),
                        "version": ver,
                        "target": CURRENT_MODEL_SCHEMA,
                        "status": "needs_upgrade" if notes else "ok",
                        "notes": notes,
                    }
                )
            except ValueError as exc:
                rows.append(
                    {
                        "kind": "project",
                        "id": pid,
                        "name": meta.get("name", pid),
                        "version": str(raw.get("schema_version")),
                        "target": CURRENT_MODEL_SCHEMA,
                        "status": "error",
                        "notes": [str(exc)],
                    }
                )
        for meta in self.list_estimates():
            eid = meta["id"]
            raw = yamlio.load(self.estimate_bytes(eid), stored=True)
            if not isinstance(raw, dict):
                rows.append(
                    {
                        "kind": "estimate",
                        "id": eid,
                        "name": meta.get("name", eid),
                        "version": None,
                        "target": CURRENT_ESTIMATE_SCHEMA,
                        "status": "error",
                        "notes": ["expected a YAML mapping at top level"],
                    }
                )
                continue
            try:
                from buildmetric.model.migrations import SUPPORTED_ESTIMATE_SCHEMAS

                ver = check_schema_version(
                    raw,
                    kind="estimate",
                    current=CURRENT_ESTIMATE_SCHEMA,
                    supported=SUPPORTED_ESTIMATE_SCHEMAS,
                )
                upgraded, notes = upgrade_estimate_data(raw)
                Estimate.model_validate(upgraded)
                rows.append(
                    {
                        "kind": "estimate",
                        "id": eid,
                        "name": meta.get("name", eid),
                        "version": ver,
                        "target": CURRENT_ESTIMATE_SCHEMA,
                        "status": "needs_upgrade" if notes else "ok",
                        "notes": notes,
                    }
                )
            except ValueError as exc:
                rows.append(
                    {
                        "kind": "estimate",
                        "id": eid,
                        "name": meta.get("name", eid),
                        "version": str(raw.get("schema_version")),
                        "target": CURRENT_ESTIMATE_SCHEMA,
                        "status": "error",
                        "notes": [str(exc)],
                    }
                )
        return rows

    def upgrade_schemas(self, *, dry_run: bool = False) -> list[dict[str, Any]]:
        """Checks every project and estimate first; if valid and outdated, snapshots each
        project (via ``save_model``) and writes the upgraded YAML cleanly."""
        report = self.check_schemas()
        errors = [
            f"{r['kind']} {r['id']}: {'; '.join(r['notes'])}"
            for r in report
            if r["status"] == "error"
        ]
        if errors:
            raise ValueError("; ".join(errors))
        if dry_run:
            return report
        out: list[dict[str, Any]] = []
        for row in report:
            item = dict(row)
            if row["status"] == "needs_upgrade":
                if row["kind"] == "project":
                    pid = row["id"]
                    with self._changing_meta(pid):
                        raw = yamlio.load(self.model_bytes(pid), stored=True)
                        upgraded, notes = upgrade_model_data(raw)
                        self.snapshot(pid, f"schema upgrade to {CURRENT_MODEL_SCHEMA}")
                        self.audit(pid, "schema upgrade", notes)
                        self._write_model(pid, upgraded)
                    item["status"] = "upgraded"
                    item["notes"] = notes
                else:
                    eid = row["id"]
                    raw = yamlio.load(self.estimate_bytes(eid), stored=True)
                    upgraded, notes = upgrade_estimate_data(raw)
                    est = Estimate.model_validate(upgraded)
                    self._write_estimate(eid, est)
                    self.estimate_audit(eid, "schema upgrade", notes)
                    item["status"] = "upgraded"
                    item["notes"] = notes
            out.append(item)
        return out

    # -- helpers -------------------------------------------------------------------------------

    def _project(self, pid: str) -> str:
        """The key prefix of an existing project."""
        if not _ID_RE.fullmatch(pid) or not self.docs.exists(f"projects/{pid}/meta.json"):
            raise NotFound(f"project {pid}")
        return f"projects/{pid}"

    def _estimate(self, eid: str) -> str:
        """The key prefix of an existing estimate."""
        if not _ID_RE.fullmatch(eid) or not self.docs.exists(f"estimates/{eid}/meta.json"):
            raise NotFound(f"estimate {eid}")
        return f"estimates/{eid}"

    def _objects(self, key: str) -> ObjectStore:
        return self.blobs if _BLOB_KEY.match(key) else self.docs

    def _get(self, key: str) -> bytes | None:
        return self._objects(key).get(key)

    def _need(self, key: str, what: str | None = None) -> bytes:
        data = self._get(key)
        if data is None:
            raise NotFound(what or key)
        return data

    def _exists(self, key: str) -> bool:
        return self._objects(key).exists(key)

    def _put(self, key: str, data: bytes) -> None:
        self._objects(key).put(key, data)

    def _delete(self, key: str) -> None:
        self._objects(key).delete(key)

    def _move(self, src: str, dst: str) -> None:
        objects = self._objects(src)
        if objects is not self._objects(dst):  # pragma: no cover
            raise ValueError(f"{src} and {dst} are kept in different stores")
        objects.move(src, dst)

    def _files(self, prefix: str) -> list[ObjectInfo]:
        return self._objects(prefix + "/").files(prefix)

    def _json(self, key: str, default: Any) -> Any:
        raw = self._get(key)
        return default if raw is None else json.loads(raw)

    def _put_json(self, key: str, data: Any) -> None:
        self._put(key, _json_bytes(data))

    def _append_line(self, key: str, entry: dict[str, Any]) -> None:
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        self._objects(key).append(key, line.encode("utf-8"))


def _metas(docs: ObjectStore, top: str) -> list[dict[str, Any]]:
    """The meta.json of every folder under ``top`` that has one, newest first."""
    metas = []
    for name in docs.folders(top):
        raw = docs.get(f"{top}/{name}/meta.json")
        if raw is not None:
            metas.append(json.loads(raw))
    return sorted(metas, key=lambda m: m["updated"], reverse=True)


def _export_name(filename: str) -> str:
    if not _EXPORT_RE.fullmatch(filename):
        raise ValueError(f"not a valid export name: {filename!r}")
    return filename


def _log(raw: bytes | None, limit: int) -> list[dict[str, Any]]:
    """The last ``limit`` entries of an audit log, newest first. A line written with ``merge``
    is folded into the entry before it when it is the same action by the same person within
    ``AUDIT_MERGE_S`` of that entry's (latest) time: its details join that entry's (each once,
    the last 30) and its time becomes the entry's. Logs written before M10d were folded when
    written (the last line was rewritten); they have no ``merge`` line and read as they did."""
    if raw is None:
        return []
    folded: list[dict[str, Any]] = []
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        last = folded[-1] if folded else None
        if (
            entry.pop("merge", False)
            and last is not None
            and last["action"] == entry["action"]
            and last.get("by") == entry.get("by")
            and _seconds_between(last["time"], entry["time"]) <= AUDIT_MERGE_S
        ):
            last["detail"] = list(dict.fromkeys(last["detail"] + entry["detail"]))[-30:]
            last["time"] = entry["time"]
            continue
        folded.append(entry)
    return list(reversed(folded[-limit:]))


def _baseline_entry(bid: str, baseline: Baseline) -> dict[str, Any]:
    return {
        "id": bid,
        "label": baseline.label,
        "note": baseline.note,
        "created_at": baseline.created_at.isoformat(),
        "created_by": baseline.created_by,
        "kind": baseline.kind,
        "engine_version": baseline.engine_version,
        "rulesets": baseline.rulesets,
        "blocks": baseline.blocks,
        "items": len(baseline.items),
        "lines": len(baseline.lines),
        "verified": sum(line.status == Status.VERIFIED for line in baseline.lines),
    }


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _entry(action: str, details: list[str]) -> dict[str, Any]:
    """An audit line, with who did it when someone is signed in (``ACTOR``)."""
    entry: dict[str, Any] = {"time": _now(), "action": action, "detail": details}
    by = ACTOR.get()
    if by is not None:
        entry["by"] = by
    return entry


def _seconds_between(a: str, b: str) -> float:
    return abs((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds())


def _json_bytes(data: Any) -> bytes:
    return json.dumps(data, indent=1, ensure_ascii=False).encode("utf-8")


def _changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Short description of what changed between two models (for the audit log)."""
    out = []
    for key in sorted(set(old) | set(new)):
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        if isinstance(a, list) and isinstance(b, list) and all(isinstance(e, dict) for e in a + b):
            ident = "tag" if key == "opening_types" else ("code" if key == "boq_items" else "id")

            def _label(e: dict[str, Any], field: str = ident) -> str:
                val = e.get(field)
                return "(blank)" if val is None or val == "" else str(val)

            before = {_label(e): e for e in a}
            after = {_label(e): e for e in b}
            added = [k for k in after if k not in before]
            removed = [k for k in before if k not in after]
            edited = [k for k in after if k in before and after[k] != before[k]]
            for verb, ids in (("added", added), ("removed", removed), ("changed", edited)):
                if ids:
                    shown = ", ".join(ids[:5]) + (
                        f" and {len(ids) - 5} more" if len(ids) > 5 else ""
                    )
                    out.append(f"{key}: {verb} {shown}")
        else:
            out.append(f"{key} changed")
    return out
