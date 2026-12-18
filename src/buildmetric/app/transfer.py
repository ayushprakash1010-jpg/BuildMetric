"""Copying the project store from one place to another, every byte checked (M10d):
``buildmetric storage migrate`` (a data folder to the hosted stores) and ``storage export`` (the
hosted stores to a new data folder, the way back).

A copy goes only into an empty store (or, with ``resume``, one holding an earlier copy's objects
unchanged), keeps each store's rules (audit logs are appended, every other object created, never
written over) and puts each object in the store ``Store`` would (``_BLOB_KEY``). Never copied: the
sign-in sessions (everyone signs in again), and in a data folder anything that is not a stored
object, such as ``settings.json`` (the AI settings and key stay on this computer); each is listed.

After copying, every object is read back from the target and its size and SHA-256 compared with
the source's (and the database's own SHA-256 where the target is PostgreSQL), and the target must
hold exactly the objects copied.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from buildmetric.app.objects import (
    APPEND_ONLY,
    ObjectStore,
    check_key,
)
from buildmetric.app.store import _BLOB_KEY

#: The top folders of a store: accounts, estimates, consultants' memory, projects.
ROOTS = ("auth", "estimates", "memory", "projects")
#: Never copied: sign-in sessions (only their hashes are stored, and a copy signs nobody in).
SESSIONS = "auth/sessions/"
_NOT_STORED = {
    "settings.json": "the AI settings and key stay on this computer",
}


class TransferError(RuntimeError):
    """The copy cannot start, or stopped: nothing after the reported object was written."""


@dataclass(frozen=True)
class Item:
    key: str
    size: int


@dataclass
class Plan:
    """What a copy would copy, and what it leaves, and why."""

    items: list[Item]
    skipped: list[tuple[str, str]] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(item.size for item in self.items)

    def summary(self) -> list[str]:
        keys = [item.key for item in self.items]
        projects = {k.split("/")[1] for k in keys if k.startswith("projects/")}
        estimates = {k.split("/")[1] for k in keys if k.startswith("estimates/")}
        users = [k for k in keys if k.startswith("auth/users/")]
        drawings = [
            k
            for k in keys
            if "/drawings/" in k and "/revisions/" not in k and k.endswith((".pdf", ".dxf"))
        ]
        files = [item for item in self.items if _BLOB_KEY.match(item.key)]
        lines = [
            f"{len(projects)} project(s), {len(estimates)} estimate(s), {len(users)} user(s), "
            f"{len(drawings)} drawing file(s)",
            f"{len(self.items)} object(s), {_mb(self.size)}: "
            f"{len(files)} file(s) ({_mb(sum(i.size for i in files))}) to the files store, "
            f"{len(self.items) - len(files)} record(s) to the records store",
        ]
        lines += [f"not copied: {path}: {why}" for path, why in self.skipped]
        return lines


@dataclass
class Report:
    copied: int = 0
    already: int = 0
    manifest: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _mb(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB" if size >= 100_000 else f"{size:,} bytes"


def _walk(objects: ObjectStore, prefix: str) -> list[Item]:
    out = [Item(f"{prefix}/{info.name}", info.size) for info in objects.files(prefix)]
    for name in objects.folders(prefix):
        out += _walk(objects, f"{prefix}/{name}")
    return out


def _stores(docs: ObjectStore, blobs: ObjectStore) -> list[ObjectStore]:
    return [docs] if docs is blobs else [docs, blobs]


def stored_keys(docs: ObjectStore, blobs: ObjectStore) -> list[Item]:
    """Every object of a project store (both of its stores), by key."""
    found: dict[str, Item] = {}
    for objects in _stores(docs, blobs):
        for root in ROOTS:
            for item in _walk(objects, root):
                found[item.key] = item
    return [found[k] for k in sorted(found)]


def plan(docs: ObjectStore, blobs: ObjectStore, folder: Path | None = None) -> Plan:
    """What to copy from a project store; with its data ``folder``, what in it is not copied."""
    items, skipped = [], []
    for item in stored_keys(docs, blobs):
        if item.key.startswith(SESSIONS):
            skipped.append((item.key, "a sign-in session: everyone signs in again"))
        else:
            items.append(item)
    if folder is not None:
        skipped += _not_stored(folder)
    return Plan(items, sorted(skipped))


def _not_stored(folder: Path) -> list[tuple[str, str]]:
    """What a data folder holds that is not a stored object."""
    out = []
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        if path.name in ROOTS and path.is_dir():
            for inner in sorted(path.rglob("*")):
                if not inner.is_file():
                    continue
                rel = inner.relative_to(folder).as_posix()
                try:
                    check_key(rel)
                except ValueError:
                    out.append((rel, "not a stored object (a temporary or hand-made file)"))
            continue
        why = _NOT_STORED.get(path.name, "not part of the project store")
        out.append((path.name + ("/" if path.is_dir() else ""), why))
    return out


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _target(key: str, docs: ObjectStore, blobs: ObjectStore) -> tuple[ObjectStore, str]:
    return (blobs, "files") if _BLOB_KEY.match(key) else (docs, "records")


def copy(
    the_plan: Plan,
    source: tuple[ObjectStore, ObjectStore],
    target: tuple[ObjectStore, ObjectStore],
    *,
    resume: bool = False,
    progress: Callable[[int, int], None] | None = None,
) -> Report:
    """Copies the plan's objects from ``source`` (docs, blobs) to ``target`` (docs, blobs). The
    target must hold nothing (or, with ``resume``, only objects equal to the source's). Stops at
    the first object that differs (TransferError)."""
    src_docs, src_blobs = source
    dst_docs, dst_blobs = target
    held = stored_keys(dst_docs, dst_blobs)
    if held and not resume:
        raise TransferError(
            f"the target already holds {len(held)} object(s) (first: {held[0].key}): copy only "
            "into an empty store, or continue an earlier copy with --resume"
        )
    report = Report()
    total = len(the_plan.items)
    for n, item in enumerate(the_plan.items, 1):
        data = _read(item.key, src_docs, src_blobs)
        objects, which = _target(item.key, dst_docs, dst_blobs)
        if APPEND_ONLY.fullmatch(item.key):
            written = not objects.exists(item.key)
            if written:
                objects.append(item.key, data)
        else:
            written = objects.create(item.key, data)
        if not written:
            there = objects.get(item.key)
            if there is None or _sha(there) != _sha(data):
                raise TransferError(
                    f"{item.key} is already in the target and differs from the source: "
                    "nothing was written over; stopped"
                )
            report.already += 1
        else:
            report.copied += 1
        report.manifest.append(
            {"key": item.key, "store": which, "size": len(data), "sha256": _sha(data)}
        )
        if progress:
            progress(n, total)
    return report


def _read(key: str, docs: ObjectStore, blobs: ObjectStore) -> bytes:
    """The source's bytes, from the store it is in (where ``Store`` puts it, else the other)."""
    first, other = (blobs, docs) if _BLOB_KEY.match(key) else (docs, blobs)
    data = first.get(key)
    if data is None and other is not first:
        data = other.get(key)
    if data is None:
        raise TransferError(f"{key} disappeared from the source while copying; stopped")
    return data


def verify(manifest: list[dict[str, Any]], target: tuple[ObjectStore, ObjectStore]) -> list[str]:
    """Every object of the manifest read back from the target, its size and SHA-256 compared
    (and the database's own, where it computes one); and nothing else in the target."""
    dst_docs, dst_blobs = target
    problems = []
    for entry in manifest:
        key = entry["key"]
        objects, which = _target(key, dst_docs, dst_blobs)
        data = objects.get(key)
        if data is None:
            problems.append(f"{key}: missing from the target's {which} store")
            continue
        if len(data) != entry["size"] or _sha(data) != entry["sha256"]:
            problems.append(f"{key}: the copy's bytes differ ({len(data)} of {entry['size']})")
            continue
        digest = getattr(objects, "digest", None)
        if digest is not None and digest(key) != (entry["size"], entry["sha256"]):
            problems.append(f"{key}: the database's own SHA-256 differs from the source's")
    expected = {entry["key"] for entry in manifest}
    for item in stored_keys(dst_docs, dst_blobs):
        if item.key not in expected:
            problems.append(f"{item.key}: in the target but not copied from the source")
    return problems


def write_manifest(
    path: Path, *, source: str, target: str, the_plan: Plan, report: Report, problems: list[str]
) -> None:
    """The copy's record, on this computer only: every object's key, size and SHA-256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "written": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "source": source,
        "target": target,
        "copied": report.copied,
        "already_there": report.already,
        "objects": report.manifest,
        "not_copied": [{"path": p, "why": why} for p, why in the_plan.skipped],
        "problems": problems,
    }
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
