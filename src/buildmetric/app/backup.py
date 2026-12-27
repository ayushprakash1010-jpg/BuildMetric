"""Full-fidelity ZIP backup and verified restore across local and hosted stores (M10g).

Backups bundle stored objects (records from PostgreSQL or ``data/``, drawings and workbooks
from S3/R2 or ``data/``) together with a SHA-256 ``manifest.json``. Sign-in sessions
(``auth/sessions/``) and local-only ``settings.json`` (API keys) are never backed up.

Inspecting or restoring a backup verifies every member path (blocking zip-slip / unsafe keys)
and every object's size and SHA-256 before writing anything to the target store, refuses newer
stored ``schema_version``s before writing, preserves append-only/create-only object rules, and
verifies every restored byte back from the target store (including PostgreSQL ``digest()``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from buildmetric import yamlio
from buildmetric.app import transfer
from buildmetric.app.objects import APPEND_ONLY, ObjectStore, check_key
from buildmetric.model.migrations import (
    CURRENT_ESTIMATE_SCHEMA,
    CURRENT_MODEL_SCHEMA,
    SchemaVersionError,
    check_schema_version,
    upgrade_estimate_data,
    upgrade_model_data,
)

BACKUP_FORMAT = "buildmetric-backup-v1"
_OBJECT_PREFIX = "objects/"
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


class BackupError(RuntimeError):
    """Raised when a backup cannot be created, inspected, or safely restored."""


@dataclass
class BackupReport:
    archive: Path
    objects: int
    total_bytes: int
    projects: int
    estimates: int
    users: int
    drawings: int
    partial: bool
    archive_sha256: str
    skipped: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class RestoreReport:
    restored: int
    already: int
    manifest: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    schema_notes: list[str] = field(default_factory=list)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _selected_plan(
    docs: ObjectStore,
    blobs: ObjectStore,
    folder: Path | None,
    *,
    project_ids: list[str] | None,
    estimate_ids: list[str] | None,
) -> tuple[transfer.Plan, bool, list[str], list[str]]:
    base_plan = transfer.plan(docs, blobs, folder)
    if not project_ids and not estimate_ids:
        projects = sorted(
            {item.key.split("/")[1] for item in base_plan.items if item.key.startswith("projects/")}
        )
        estimates = sorted(
            {
                item.key.split("/")[1]
                for item in base_plan.items
                if item.key.startswith("estimates/")
            }
        )
        return base_plan, False, projects, estimates

    wanted_projects: set[str] = set(project_ids or [])
    wanted_estimates: set[str] = set(estimate_ids or [])
    for pid in sorted(wanted_projects):
        if not docs.exists(f"projects/{pid}/meta.json"):
            raise BackupError(f"project {pid!r} not found in store")
    for eid in sorted(wanted_estimates):
        raw = docs.get(f"estimates/{eid}/estimate.yaml")
        if raw is None or not docs.exists(f"estimates/{eid}/meta.json"):
            raise BackupError(f"estimate {eid!r} not found in store")
        data = yamlio.load(raw, stored=True)
        if isinstance(data, dict):
            for block in data.get("blocks") or []:
                if isinstance(block, dict):
                    b_pid = block.get("project")
                    if isinstance(b_pid, str) and docs.exists(f"projects/{b_pid}/meta.json"):
                        wanted_projects.add(b_pid)

    prefixes = tuple(
        [f"projects/{pid}/" for pid in sorted(wanted_projects)]
        + [f"estimates/{eid}/" for eid in sorted(wanted_estimates)]
    )
    items = [item for item in base_plan.items if item.key.startswith(prefixes)]
    skipped = [
        *base_plan.skipped,
        ("auth/", "not included in a selective --project / --estimate backup"),
        ("memory/", "consultants' memory: not included in a selective backup"),
    ]
    return (
        transfer.Plan(items, skipped),
        True,
        sorted(wanted_projects),
        sorted(wanted_estimates),
    )


def create_backup(
    docs: ObjectStore,
    blobs: ObjectStore,
    archive: Path,
    *,
    folder: Path | None = None,
    source: str = "store",
    project_ids: list[str] | None = None,
    estimate_ids: list[str] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> BackupReport:
    """Packages stored objects into ``archive`` with SHA-256 verification and atomic write."""
    archive = Path(archive)
    the_plan, partial, projects, estimates = _selected_plan(
        docs, blobs, folder, project_ids=project_ids, estimate_ids=estimate_ids
    )

    manifest_objects: list[dict[str, Any]] = []
    archive.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=archive.parent, prefix=f".{archive.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    total = len(the_plan.items)
    try:
        os.close(fd)
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for n, item in enumerate(the_plan.items, 1):
                key = check_key(item.key)
                if key.startswith(transfer.SESSIONS):  # pragma: no cover
                    continue
                data = transfer._read(key, docs, blobs)
                _, which = transfer._target(key, docs, blobs)
                digest = _sha256(data)
                zf.writestr(f"{_OBJECT_PREFIX}{key}", data)
                manifest_objects.append(
                    {"key": key, "store": which, "size": len(data), "sha256": digest}
                )
                if progress:
                    progress(n, total)
            manifest = {
                "format": BACKUP_FORMAT,
                "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
                "source": source,
                "partial": partial,
                "projects": projects,
                "estimates": estimates,
                "not_copied": [{"path": p, "why": why} for p, why in the_plan.skipped],
                "objects": manifest_objects,
            }
            zf.writestr(
                "manifest.json",
                (json.dumps(manifest, indent=1, ensure_ascii=False) + "\n").encode("utf-8"),
            )
        inspect_backup(tmp_path)
        os.replace(tmp_path, archive)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    users = sum(1 for o in manifest_objects if o["key"].startswith("auth/users/"))
    drawings = sum(
        1
        for o in manifest_objects
        if "/drawings/" in o["key"]
        and "/revisions/" not in o["key"]
        and o["key"].endswith((".pdf", ".dxf", ".dwg"))
    )
    return BackupReport(
        archive=archive,
        objects=len(manifest_objects),
        total_bytes=sum(o["size"] for o in manifest_objects),
        projects=len(projects),
        estimates=len(estimates),
        users=users,
        drawings=drawings,
        partial=partial,
        archive_sha256=_file_sha256(archive),
        skipped=list(the_plan.skipped),
    )


def _validate_zip_member(name: str) -> str | None:
    """Validates a raw zip entry name; returns the object key or None for ``manifest.json``."""
    if "\\" in name or name.startswith("/") or ".." in name.split("/"):
        raise BackupError(f"unsafe backup member path: {name!r}")
    if name == "manifest.json":
        return None
    if not name.startswith(_OBJECT_PREFIX):
        raise BackupError(f"unexpected file in backup archive: {name!r}")
    key = name.removeprefix(_OBJECT_PREFIX)
    try:
        checked = check_key(key)
    except ValueError as exc:
        raise BackupError(f"invalid stored key in backup archive: {name!r}") from exc
    if checked != key or checked.startswith(transfer.SESSIONS):
        raise BackupError(f"disallowed key in backup archive: {name!r}")
    return checked


def inspect_backup(archive: Path) -> dict[str, Any]:
    """Verifies a backup zip's structure, paths, and per-object sizes and SHA-256 digests."""
    archive = Path(archive)
    if not archive.is_file():
        raise BackupError(f"backup file not found: {archive}")
    try:
        with zipfile.ZipFile(archive, "r") as zf:
            names = zf.namelist()
            if len(set(names)) != len(names):
                raise BackupError("duplicate member paths in backup archive")
            present_keys: dict[str, zipfile.ZipInfo] = {}
            has_manifest = False
            for info in zf.infolist():
                if info.is_dir():
                    raise BackupError(
                        f"unexpected directory entry in backup archive: {info.filename!r}"
                    )
                key = _validate_zip_member(info.filename)
                if key is None:
                    has_manifest = True
                else:
                    present_keys[key] = info
            if not has_manifest:
                raise BackupError("backup archive is missing manifest.json")
            try:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise BackupError(f"backup manifest.json is unreadable: {exc}") from exc
            if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT:
                fmt = manifest.get("format") if isinstance(manifest, dict) else None
                raise BackupError(f"unsupported backup format {fmt!r}; expected {BACKUP_FORMAT!r}")
            objects = manifest.get("objects")
            if not isinstance(objects, list):
                raise BackupError("backup manifest is missing an objects list")
            manifest_keys: set[str] = set()
            for entry in objects:
                if not isinstance(entry, dict):
                    raise BackupError("invalid manifest object entry")
                key = entry.get("key")
                size = entry.get("size")
                sha = entry.get("sha256")
                if (
                    not isinstance(key, str)
                    or not isinstance(size, int)
                    or isinstance(size, bool)
                    or size < 0
                    or not isinstance(sha, str)
                    or not _SHA256_RE.fullmatch(sha)
                ):
                    raise BackupError(f"malformed manifest entry for {key!r}")
                try:
                    check_key(key)
                except ValueError as exc:
                    raise BackupError(f"unsafe key in backup manifest: {key!r}") from exc
                if key in manifest_keys:
                    raise BackupError(f"duplicate key in backup manifest: {key!r}")
                manifest_keys.add(key)
                info = present_keys.get(key)
                if info is None:
                    raise BackupError(f"backup archive is missing object {key!r}")
                if info.file_size != size:
                    raise BackupError(
                        f"backup entry size mismatch for {key}: header says {info.file_size}, "
                        f"manifest says {size}"
                    )
                data = zf.read(info)
                if len(data) != size or _sha256(data) != sha:
                    raise BackupError(f"checksum mismatch in backup archive for {key}")
            extra = sorted(set(present_keys) - manifest_keys)
            if extra:
                raise BackupError(f"unlisted object(s) in backup archive: {extra[0]}")
            return manifest
    except zipfile.BadZipFile as exc:
        raise BackupError(f"not a valid zip backup archive: {exc}") from exc


def _check_archive_schemas(zf: zipfile.ZipFile, manifest: dict[str, Any]) -> list[str]:
    """Pre-checks model.yaml and estimate.yaml versions inside the zip before restoring anything."""
    notes: list[str] = []
    for entry in manifest["objects"]:
        key = entry["key"]
        is_model = (
            key.startswith("projects/") and key.endswith("/model.yaml") and key.count("/") == 2
        )
        is_est = (
            key.startswith("estimates/") and key.endswith("/estimate.yaml") and key.count("/") == 2
        )
        if not (is_model or is_est):
            continue
        raw_bytes = zf.read(f"{_OBJECT_PREFIX}{key}")
        try:
            parsed = yamlio.load(raw_bytes, stored=True)
        except yaml.YAMLError as exc:
            raise BackupError(f"{key} in backup is not valid YAML: {exc}") from exc
        if not isinstance(parsed, dict):
            raise BackupError(f"{key} in backup must be a YAML mapping")
        try:
            if is_model:
                ver = check_schema_version(
                    parsed,
                    kind=key,
                    current=CURRENT_MODEL_SCHEMA,
                    supported=frozenset({"0.0", CURRENT_MODEL_SCHEMA}),
                )
                _, item_notes = upgrade_model_data(parsed)
            else:
                ver = check_schema_version(
                    parsed,
                    kind=key,
                    current=CURRENT_ESTIMATE_SCHEMA,
                    supported=frozenset({"0.0", CURRENT_ESTIMATE_SCHEMA}),
                )
                _, item_notes = upgrade_estimate_data(parsed)
        except SchemaVersionError as exc:
            raise BackupError(str(exc)) from exc
        if item_notes:
            notes.append(f"{key} (schema {ver}): {'; '.join(item_notes)}")
    return notes


def restore_backup(
    archive: Path,
    docs: ObjectStore,
    blobs: ObjectStore,
    *,
    resume: bool = False,
    verify_schemas: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> RestoreReport:
    """Restores a verified backup zip into ``(docs, blobs)`` and verifies every byte back."""
    manifest = inspect_backup(archive)
    held = transfer.stored_keys(docs, blobs)
    if held and not resume:
        raise BackupError(
            f"the target already holds {len(held)} object(s) (first: {held[0].key}): restore only "
            "into an empty store, or continue an earlier restore with --resume"
        )

    restored = 0
    already = 0
    schema_notes: list[str] = []
    entries = manifest["objects"]
    total = len(entries)

    with zipfile.ZipFile(archive, "r") as zf:
        if verify_schemas:
            schema_notes = _check_archive_schemas(zf, manifest)
        for n, entry in enumerate(entries, 1):
            key = entry["key"]
            data = zf.read(f"{_OBJECT_PREFIX}{key}")
            objects, _ = transfer._target(key, docs, blobs)
            if APPEND_ONLY.fullmatch(key):
                written = not objects.exists(key)
                if written:
                    objects.append(key, data)
            else:
                written = objects.create(key, data)
            if not written:
                existing = objects.get(key)
                if existing is None or _sha256(existing) != entry["sha256"]:
                    raise BackupError(
                        f"{key} is already in the target and differs from the backup: "
                        "nothing was written over; stopped"
                    )
                already += 1
            else:
                restored += 1
            if progress:
                progress(n, total)

    if not manifest.get("partial") and not resume:
        problems = transfer.verify(entries, (docs, blobs))
    else:
        problems = _verify_entries(entries, docs, blobs)
        if not manifest.get("partial"):
            expected = {e["key"] for e in entries}
            for item in transfer.stored_keys(docs, blobs):
                if item.key not in expected:
                    problems.append(f"{item.key}: in the target but not in the backup")

    return RestoreReport(
        restored=restored,
        already=already,
        manifest=entries,
        problems=problems,
        schema_notes=schema_notes,
    )


def _verify_entries(
    entries: list[dict[str, Any]], docs: ObjectStore, blobs: ObjectStore
) -> list[str]:
    problems: list[str] = []
    for entry in entries:
        key = entry["key"]
        objects, which = transfer._target(key, docs, blobs)
        data = objects.get(key)
        if data is None:
            problems.append(f"{key}: missing from the target's {which} store")
            continue
        if len(data) != entry["size"] or _sha256(data) != entry["sha256"]:
            problems.append(f"{key}: restored bytes differ ({len(data)} of {entry['size']})")
            continue
        digest = getattr(objects, "digest", None)
        if digest is not None and digest(key) != (entry["size"], entry["sha256"]):
            problems.append(f"{key}: the database's own SHA-256 differs from the backup's")
    return problems
