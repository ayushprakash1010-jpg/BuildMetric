"""File-based project store.

    <data>/projects/<project id>/
        meta.json              name, timestamps, drawings
        model.yaml             the building model (may be an incomplete draft)
        drawings/<id>.pdf      uploaded drawing (pages of one PDF share the first page's file)
        drawings/<id>.dxf      uploaded DXF (the .pdf is generated from it)
        drawings/<id>.json     what the drawing reader found
        drawings/<id>.png      rendered page (cache)
        history/*.yaml         earlier versions of model.yaml
        audit.jsonl            what was done, when (no drawing content)
        evidence.json          model entity id -> where on which drawing it was read
        review.json            measurement lines a human has verified
        baselines/<id>.json    frozen takeoffs (written once, never changed)
        exports/               generated workbooks

    <data>/estimates/<estimate id>/
        meta.json              name, timestamps, number of blocks
        estimate.yaml          the estimate: its information and its blocks (app projects)
        audit.jsonl            what was done, when
        baselines/<id>.json    frozen takeoffs of all its blocks (written once)
        exports/               generated workbooks

Drafts are stored as plain data so an incomplete model can be saved and finished later; the
takeoff validates strictly. An estimate is small and is stored only when it is valid
(``Estimate``): its blocks name projects, whose models may still be drafts.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from buildmetric.drawing.models import DrawingExtraction
from buildmetric.model.changes import Baseline
from buildmetric.model.enums import Status
from buildmetric.model.estimate import Estimate
from buildmetric.rules import RuleSet, load_ruleset

_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,80}")
_DRAWING_RE = re.compile(r"[A-Za-z0-9_-]{1,60}")
_HISTORY_RE = re.compile(r"\d{8}T\d{6}-\d{3}-[a-z0-9-]{1,40}")
_BASELINE_RE = re.compile(r"\d{8}T\d{6}-[a-z0-9-]{1,48}")
#: Snapshots kept per project; the oldest are removed beyond this.
MAX_SNAPSHOTS = 200
#: Autosaves within this many seconds of the last snapshot do not take a new one.
SNAPSHOT_INTERVAL_S = 600
#: Audit entries for edits within this many seconds of each other are merged.
AUDIT_MERGE_S = 120


class NotFound(LookupError):
    pass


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
    def __init__(self, root: str | Path) -> None:
        self.projects = Path(root) / "projects"
        self.projects.mkdir(parents=True, exist_ok=True)
        self.estimates = Path(root) / "estimates"
        self.estimates.mkdir(parents=True, exist_ok=True)

    # -- projects ------------------------------------------------------------------------------

    def list_projects(self) -> list[dict[str, Any]]:
        metas = []
        for folder in self.projects.iterdir():
            meta_path = folder / "meta.json"
            if folder.is_dir() and meta_path.is_file():
                metas.append(json.loads(meta_path.read_text(encoding="utf-8")))
        return sorted(metas, key=lambda m: m["updated"], reverse=True)

    def create_project(self, name: str, building: str | None = None) -> dict[str, Any]:
        name = name.strip()
        if not name:
            raise ValueError("project name is required")
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "project"
        pid = f"{slug}-{secrets.token_hex(3)}"
        folder = self.projects / pid
        (folder / "drawings").mkdir(parents=True)
        now = _now()
        meta = {"id": pid, "name": name, "created": now, "updated": now, "drawings": []}
        _write_json(folder / "meta.json", meta)
        self._write_model(pid, starter_model(name, building))
        return meta

    def meta(self, pid: str) -> dict[str, Any]:
        return json.loads((self._folder(pid) / "meta.json").read_text(encoding="utf-8"))

    def _save_meta(self, pid: str, meta: dict[str, Any]) -> None:
        meta["updated"] = _now()
        _write_json(self._folder(pid) / "meta.json", meta)

    # -- model ---------------------------------------------------------------------------------

    def model(self, pid: str) -> dict[str, Any]:
        raw = yaml.safe_load(self.model_bytes(pid))
        return raw if isinstance(raw, dict) else {}

    def model_bytes(self, pid: str) -> bytes:
        return (self._folder(pid) / "model.yaml").read_bytes()

    def save_model(self, pid: str, model: dict[str, Any], *, reason: str | None = None) -> None:
        """Saves the model. With a ``reason`` (an import, a drawing applied, a restore) the
        previous version is always kept; plain edits keep one at most every 10 minutes."""
        old = self.model(pid)
        if old != model:
            if reason or self._snapshot_age(pid) > SNAPSHOT_INTERVAL_S:
                self.snapshot(pid, reason or "edits")
            self.audit(pid, reason or "edit", _changes(old, model), merge=reason is None)
        self._write_model(pid, model)
        self._save_meta(pid, self.meta(pid))

    def _write_model(self, pid: str, model: dict[str, Any]) -> None:
        text = yaml.safe_dump(model, sort_keys=False, allow_unicode=True, width=100)
        _write_bytes(self._folder(pid) / "model.yaml", text.encode("utf-8"))

    # -- rule set ----------------------------------------------------------------------------------

    def ruleset(self, pid: str, preset: str) -> tuple[RuleSet, bool]:
        """The project's own rule set for the preset ``preset`` (the preset confirmed for this
        project, or a rule set edited from it) if it has one, else the packaged preset; and
        whether it is the project's."""
        path = self._folder(pid) / "ruleset.yaml"
        if path.is_file():
            own = RuleSet.model_validate(yaml.safe_load(path.read_bytes()))
            if own.id == preset or (own.based_on or "").split("@")[0] == preset:
                return own, True
        return load_ruleset(preset), False

    def save_ruleset(self, pid: str, rules: RuleSet | None) -> None:
        """Keeps ``rules`` as the project's copy; None goes back to the packaged preset."""
        path = self._folder(pid) / "ruleset.yaml"
        if rules is None:
            path.unlink(missing_ok=True)
            return
        text = yaml.safe_dump(rules.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
        _write_bytes(path, text.encode("utf-8"))

    # -- history and audit -----------------------------------------------------------------------

    def snapshot(self, pid: str, reason: str) -> str:
        folder = self._folder(pid) / "history"
        folder.mkdir(exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S-%f")[:19]
        slug = re.sub(r"[^a-z0-9]+", "-", reason.lower()).strip("-")[:40] or "snapshot"
        hid = f"{stamp}-{slug}"
        _write_bytes(folder / f"{hid}.yaml", self.model_bytes(pid))
        for old in sorted(folder.glob("*.yaml"))[:-MAX_SNAPSHOTS]:
            old.unlink(missing_ok=True)
        return hid

    def history(self, pid: str) -> list[dict[str, Any]]:
        folder = self._folder(pid) / "history"
        out = []
        for path in sorted(folder.glob("*.yaml"), reverse=True) if folder.is_dir() else []:
            stamp, _, reason = path.stem.partition("-")
            reason = reason.split("-", 1)[1] if "-" in reason else reason
            when = datetime.strptime(stamp, "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
            out.append(
                {
                    "id": path.stem,
                    "time": when.isoformat(),
                    "reason": reason.replace("-", " "),
                    "bytes": path.stat().st_size,
                }
            )
        return out

    def history_model(self, pid: str, hid: str) -> dict[str, Any]:
        path = self._folder(pid) / "history" / f"{hid}.yaml"
        if not _HISTORY_RE.fullmatch(hid) or not path.is_file():
            raise NotFound(f"version {hid}")
        raw = yaml.safe_load(path.read_bytes())
        return raw if isinstance(raw, dict) else {}

    def _snapshot_age(self, pid: str) -> float:
        folder = self._folder(pid) / "history"
        newest = max(folder.glob("*.yaml"), default=None) if folder.is_dir() else None
        if newest is None:
            return float("inf")
        return datetime.now().timestamp() - newest.stat().st_mtime

    def audit(
        self, pid: str, action: str, detail: list[str] | str | None = None, *, merge=False
    ) -> None:
        path = self._folder(pid) / "audit.jsonl"
        details = [detail] if isinstance(detail, str) else list(detail or [])
        entry = {"time": _now(), "action": action, "detail": details}
        if merge and path.is_file():
            lines = path.read_text(encoding="utf-8").splitlines()
            last = json.loads(lines[-1]) if lines else None
            if (
                last
                and last["action"] == action
                and _seconds_between(last["time"], entry["time"]) <= AUDIT_MERGE_S
            ):
                last["detail"] = list(dict.fromkeys(last["detail"] + details))[-30:]
                last["time"] = entry["time"]
                lines[-1] = json.dumps(last, ensure_ascii=False)
                _write_bytes(path, ("\n".join(lines) + "\n").encode("utf-8"))
                return
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def audit_log(self, pid: str, limit: int = 300) -> list[dict[str, Any]]:
        path = self._folder(pid) / "audit.jsonl"
        if not path.is_file():
            return []
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
        return [json.loads(line) for line in reversed(lines) if line.strip()]

    # -- evidence and review ---------------------------------------------------------------------

    def evidence(self, pid: str) -> dict[str, Any]:
        return _read_json(self._folder(pid) / "evidence.json", {})

    def save_evidence(self, pid: str, evidence: dict[str, Any]) -> None:
        _write_json(self._folder(pid) / "evidence.json", evidence)

    def review(self, pid: str) -> dict[str, Any]:
        return _read_json(self._folder(pid) / "review.json", {"verified": {}})

    def save_review(self, pid: str, review: dict[str, Any]) -> None:
        _write_json(self._folder(pid) / "review.json", review)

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
        meta = self.meta(pid)
        did = f"d{secrets.token_hex(4)}"
        folder = self._folder(pid) / "drawings"
        if shares is None:
            _write_bytes(folder / f"{did}.pdf", data)
            if source is not None:
                _write_bytes(folder / f"{did}.dxf", source)
        entry = {"id": did, "filename": Path(filename).name or "drawing.pdf", "uploaded": _now()}
        if shares is not None:
            entry["file"] = shares
        entry.update(fields)
        meta["drawings"].append(entry)
        self._save_meta(pid, meta)
        return did

    def drawing_entry(self, pid: str, did: str) -> dict[str, Any]:
        for entry in self.meta(pid)["drawings"]:
            if entry["id"] == did:
                return entry
        raise NotFound(f"drawing {did}")

    def update_drawing(self, pid: str, did: str, **fields: Any) -> dict[str, Any]:
        meta = self.meta(pid)
        for entry in meta["drawings"]:
            if entry["id"] == did:
                entry.update(fields)
                self._save_meta(pid, meta)
                return entry
        raise NotFound(f"drawing {did}")

    def delete_drawing(self, pid: str, did: str) -> None:
        meta = self.meta(pid)
        entry = next((d for d in meta["drawings"] if d["id"] == did), None)
        if entry is None:
            raise NotFound(f"drawing {did}")
        meta["drawings"] = [d for d in meta["drawings"] if d["id"] != did]
        folder = self._folder(pid) / "drawings"
        for suffix in (".json", ".png"):
            (folder / f"{did}{suffix}").unlink(missing_ok=True)
        # The file goes when no other page uses it; a page that used it takes it over.
        if "file" not in entry:
            users = [d for d in meta["drawings"] if d.get("file") == did]
            if users:
                heir = users[0]
                for suffix in (".pdf", ".dxf"):
                    if (folder / f"{did}{suffix}").is_file():
                        os.replace(folder / f"{did}{suffix}", folder / f"{heir['id']}{suffix}")
                del heir["file"]
                for other in users[1:]:
                    other["file"] = heir["id"]
            else:
                for suffix in (".pdf", ".dxf"):
                    (folder / f"{did}{suffix}").unlink(missing_ok=True)
        shutil.rmtree(self._revision_folder(pid, did), ignore_errors=True)
        self._save_meta(pid, meta)

    def _revision_folder(self, pid: str, did: str) -> Path:
        if not _DRAWING_RE.fullmatch(did):
            raise NotFound(f"drawing {did}")
        return self._folder(pid) / "drawings" / "revisions" / did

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
        meta = self.meta(pid)
        entry = next((d for d in meta["drawings"] if d["id"] == did), None)
        if entry is None:
            raise NotFound(f"drawing {did}")
        folder = self._folder(pid) / "drawings"
        rev_num = max(1, int(entry.get("revision", 1)))
        rev_dir = self._revision_folder(pid, did)
        rev_dir.mkdir(parents=True, exist_ok=True)
        while (rev_dir / f"r{rev_num}.pdf").exists():
            rev_num += 1

        old_pdf = self.drawing_path(pid, did, ".pdf")
        if old_pdf.is_file():
            _write_bytes(rev_dir / f"r{rev_num}.pdf", old_pdf.read_bytes())
        old_dxf = self.drawing_path(pid, did, ".dxf")
        if old_dxf.is_file():
            _write_bytes(rev_dir / f"r{rev_num}.dxf", old_dxf.read_bytes())
        old_sha256: str | None = None
        old_json = self.drawing_path(pid, did, ".json")
        if old_json.is_file():
            raw_json = old_json.read_bytes()
            _write_bytes(rev_dir / f"r{rev_num}.json", raw_json)
            try:
                old_sha256 = json.loads(raw_json).get("sha256")
            except ValueError:
                old_sha256 = None

        # Siblings sharing this drawing's old file keep the old PDF/DXF.
        if "file" not in entry:
            users = [d for d in meta["drawings"] if d.get("file") == did]
            if users:
                heir = users[0]
                for suffix in (".pdf", ".dxf"):
                    if (folder / f"{did}{suffix}").is_file():
                        os.replace(folder / f"{did}{suffix}", folder / f"{heir['id']}{suffix}")
                del heir["file"]
                for other in users[1:]:
                    other["file"] = heir["id"]
        else:
            del entry["file"]

        _write_bytes(folder / f"{did}.pdf", data)
        if source is not None:
            _write_bytes(folder / f"{did}.dxf", source)
        else:
            (folder / f"{did}.dxf").unlink(missing_ok=True)
        (folder / f"{did}.png").unlink(missing_ok=True)
        _write_bytes(folder / f"{did}.json", extraction.model_dump_json(indent=1).encode("utf-8"))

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

        for stale in ("format", "dxf", "known_ratio"):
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
        self._save_meta(pid, meta)
        return entry

    def revision_path(self, pid: str, did: str, rev: int, suffix: str = ".pdf") -> Path:
        if rev < 1 or suffix not in (".pdf", ".dxf", ".json"):
            raise NotFound(f"revision {rev} of drawing {did}")
        self.drawing_entry(pid, did)
        path = self._revision_folder(pid, did) / f"r{rev}{suffix}"
        if not path.is_file():
            raise NotFound(f"revision {rev} of drawing {did}")
        return path

    def revision_extraction(self, pid: str, did: str, rev: int) -> DrawingExtraction:
        return DrawingExtraction.model_validate_json(
            self.revision_path(pid, did, rev, ".json").read_bytes()
        )

    def drawing_path(self, pid: str, did: str, suffix: str = ".pdf") -> Path:
        entry = self.drawing_entry(pid, did)
        owner = entry.get("file", did) if suffix in (".pdf", ".dxf") else did
        return self._folder(pid) / "drawings" / f"{owner}{suffix}"

    def save_extraction(self, pid: str, did: str, extraction: DrawingExtraction) -> None:
        path = self.drawing_path(pid, did, ".json")
        _write_bytes(path, extraction.model_dump_json(indent=1).encode("utf-8"))

    def extraction(self, pid: str, did: str) -> DrawingExtraction:
        path = self.drawing_path(pid, did, ".json")
        if not path.is_file():
            raise NotFound(f"drawing {did} has not been read")
        return DrawingExtraction.model_validate_json(path.read_bytes())

    def export_dir(self, pid: str) -> Path:
        folder = self._folder(pid) / "exports"
        folder.mkdir(exist_ok=True)
        return folder

    # -- estimates -----------------------------------------------------------------------------

    def list_estimates(self) -> list[dict[str, Any]]:
        metas = []
        for folder in self.estimates.iterdir():
            meta_path = folder / "meta.json"
            if folder.is_dir() and meta_path.is_file():
                metas.append(json.loads(meta_path.read_text(encoding="utf-8")))
        return sorted(metas, key=lambda m: m["updated"], reverse=True)

    def create_estimate(self, estimate: Estimate) -> dict[str, Any]:
        name = estimate.info.name_of_work.strip()
        if not name:
            raise ValueError("the name of work is required")
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "estimate"
        eid = f"{slug}-{secrets.token_hex(3)}"
        folder = self.estimates / eid
        folder.mkdir(parents=True)
        now = _now()
        meta = {"id": eid, "name": name, "created": now, "updated": now, "blocks": 0}
        _write_json(folder / "meta.json", meta)
        self._write_estimate(eid, estimate)
        return self.estimate_meta(eid)

    def estimate_meta(self, eid: str) -> dict[str, Any]:
        return json.loads((self._estimate_folder(eid) / "meta.json").read_text(encoding="utf-8"))

    def estimate_bytes(self, eid: str) -> bytes:
        return (self._estimate_folder(eid) / "estimate.yaml").read_bytes()

    def estimate(self, eid: str) -> Estimate:
        """The stored estimate, validated again (the file may have been edited by hand:
        ``yaml.YAMLError`` or ``pydantic.ValidationError`` then)."""
        return Estimate.model_validate(yaml.safe_load(self.estimate_bytes(eid)))

    def save_estimate(self, eid: str, estimate: Estimate) -> None:
        self._estimate_folder(eid)
        self._write_estimate(eid, estimate)

    def _write_estimate(self, eid: str, estimate: Estimate) -> None:
        data = estimate.model_dump(mode="json", exclude_none=True)
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
        folder = self.estimates / eid
        _write_bytes(folder / "estimate.yaml", text.encode("utf-8"))
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        meta.update(name=estimate.info.name_of_work, blocks=len(estimate.blocks), updated=_now())
        _write_json(folder / "meta.json", meta)

    def estimate_audit(self, eid: str, action: str, detail: list[str] | str | None = None) -> None:
        path = self._estimate_folder(eid) / "audit.jsonl"
        details = [detail] if isinstance(detail, str) else list(detail or [])
        entry = {"time": _now(), "action": action, "detail": details}
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def estimate_audit_log(self, eid: str, limit: int = 300) -> list[dict[str, Any]]:
        path = self._estimate_folder(eid) / "audit.jsonl"
        if not path.is_file():
            return []
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
        return [json.loads(line) for line in reversed(lines) if line.strip()]

    def estimate_export_dir(self, eid: str) -> Path:
        folder = self._estimate_folder(eid) / "exports"
        folder.mkdir(exist_ok=True)
        return folder

    # -- baselines: frozen takeoffs of a project or an estimate, written once ----------------

    def _baseline_folder(self, owner: str, oid: str) -> Path:
        folder = self._folder(oid) if owner == "project" else self._estimate_folder(oid)
        return folder / "baselines"

    def save_baseline(self, owner: str, oid: str, baseline: Baseline) -> dict[str, Any]:
        """Stores a new baseline under a new id; an existing file is never written over."""
        folder = self._baseline_folder(owner, oid)
        folder.mkdir(exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", baseline.label.lower()).strip("-")[:40] or "baseline"
        stem = f"{baseline.created_at:%Y%m%dT%H%M%S}-{slug}"
        data = baseline.model_dump_json(indent=1).encode("utf-8")
        for n in range(1, 1000):
            bid = stem if n == 1 else f"{stem}-{n}"
            try:
                with (folder / f"{bid}.json").open("xb") as handle:
                    handle.write(data)
            except FileExistsError:
                continue
            return _baseline_entry(bid, baseline)
        raise RuntimeError("no free baseline id")  # pragma: no cover

    def list_baselines(self, owner: str, oid: str) -> list[dict[str, Any]]:
        """Newest first; a file that no longer reads as a baseline is listed as broken."""
        folder = self._baseline_folder(owner, oid)
        out = []
        for path in sorted(folder.glob("*.json"), reverse=True) if folder.is_dir() else []:
            if not _BASELINE_RE.fullmatch(path.stem):
                continue
            try:
                out.append(_baseline_entry(path.stem, self.baseline(owner, oid, path.stem)))
            except ValueError as exc:
                out.append({"id": path.stem, "broken": str(exc)})
        return out

    def baseline(self, owner: str, oid: str, bid: str) -> Baseline:
        path = self._baseline_folder(owner, oid) / f"{bid}.json"
        if not _BASELINE_RE.fullmatch(bid) or not path.is_file():
            raise NotFound(f"baseline {bid}")
        try:
            return Baseline.model_validate_json(path.read_bytes())
        except ValidationError as exc:
            raise ValueError(
                f"baseline {bid} is not readable: {exc.error_count()} problem(s)"
            ) from exc

    # -- helpers -------------------------------------------------------------------------------

    def _folder(self, pid: str) -> Path:
        if not _ID_RE.fullmatch(pid):
            raise NotFound(f"project {pid}")
        folder = self.projects / pid
        if not (folder / "meta.json").is_file():
            raise NotFound(f"project {pid}")
        return folder

    def _estimate_folder(self, eid: str) -> Path:
        if not _ID_RE.fullmatch(eid):
            raise NotFound(f"estimate {eid}")
        folder = self.estimates / eid
        if not (folder / "meta.json").is_file():
            raise NotFound(f"estimate {eid}")
        return folder


def _baseline_entry(bid: str, baseline: Baseline) -> dict[str, Any]:
    return {
        "id": bid,
        "label": baseline.label,
        "note": baseline.note,
        "created_at": baseline.created_at.isoformat(),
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


def _seconds_between(a: str, b: str) -> float:
    return abs((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds())


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Short description of what changed between two models (for the audit log)."""
    out = []
    for key in sorted(set(old) | set(new)):
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        if isinstance(a, list) and isinstance(b, list) and all(isinstance(e, dict) for e in a + b):
            ident = "tag" if key == "opening_types" else ("code" if key == "boq_items" else "id")
            before = {str(e.get(ident)): e for e in a}
            after = {str(e.get(ident)): e for e in b}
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


def _write_json(path: Path, data: Any) -> None:
    _write_bytes(path, json.dumps(data, indent=1, ensure_ascii=False).encode("utf-8"))


def _write_bytes(path: Path, data: bytes) -> None:
    """Writes atomically, so a crash never leaves a half-written model."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
