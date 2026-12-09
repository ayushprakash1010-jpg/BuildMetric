"""Copying the project store (M10d): a data folder to other stores and back, byte for byte."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from buildmetric.app import create_app, transfer
from buildmetric.app.auth import Accounts
from buildmetric.app.objects import LocalObjects, MemoryObjects
from buildmetric.app.store import Store
from tests.test_store import _walk

#: What a copy leaves behind, by design.
NOT_COPIED = {"settings.json", "notes.txt"}


def _data_folder(tmp_path: Path) -> Path:
    """A synthetic data folder with everything the app stores (``test_store._walk``), accounts,
    a session, an old audit log with Windows line ends, and things that are not stored objects."""
    data = tmp_path / "data"
    client = TestClient(create_app(data, store=Store(data)))
    _walk(client, tmp_path)
    accounts = Accounts(LocalObjects(data))
    accounts.add_user(
        "olive", name="Olive", role="owner", password="synthetic password 1", by="test"
    )
    accounts.grant("projects", "some-project", "olive", by="test")
    accounts.start_session("olive")
    old = data / "projects" / "old-hall-a1b2c3"
    old.mkdir(parents=True)
    (old / "meta.json").write_text('{"id": "old-hall-a1b2c3"}', encoding="utf-8")
    (old / "audit.jsonl").write_bytes(b'{"action": "created"}\r\n{"action": "edit"}\r\n')
    (old / ".model.yaml.tmp123").write_bytes(b"a write in progress")
    (data / "settings.json").write_text('{"gemini_api_key": "synthetic"}', encoding="utf-8")
    (data / "notes.txt").write_text("a person's own file", encoding="utf-8")
    return data


def _files(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


def _round_trip(tmp_path: Path, target: tuple) -> None:
    """Data folder -> ``target`` (docs, blobs) -> a new data folder: the same bytes, but for
    what is never copied."""
    data = _data_folder(tmp_path)
    source = LocalObjects(data)
    plan = transfer.plan(source, source, data)
    skipped = dict(plan.skipped)
    assert skipped["settings.json"] == "the AI settings and key stay on this computer"
    assert skipped["notes.txt"] == "not part of the project store"
    assert "not a stored object" in skipped["projects/old-hall-a1b2c3/.model.yaml.tmp123"]
    [session] = [k for k in skipped if k.startswith("auth/sessions/")]
    assert "signs in again" in skipped[session]

    report = transfer.copy(plan, (source, source), target)
    assert (report.copied, report.already) == (len(plan.items), 0)
    assert transfer.verify(report.manifest, target) == []

    back = tmp_path / "back"
    folder = LocalObjects(back)
    again = transfer.plan(*target)
    assert [i.key for i in again.items] == [i.key for i in plan.items]
    returned = transfer.copy(again, target, (folder, folder))
    assert transfer.verify(returned.manifest, (folder, folder)) == []

    before = {
        k: v
        for k, v in _files(data).items()
        if k not in NOT_COPIED and k not in skipped and not k.startswith("auth/sessions/")
    }
    after = _files(back)
    assert sorted(after) == sorted(before)
    assert after == before  # every byte, the Windows line ends of the old log included
    assert after["projects/old-hall-a1b2c3/audit.jsonl"].count(b"\r\n") == 2
    assert any(k.endswith(".pdf") for k in after) and "auth/users/olive.json" in after


def test_a_data_folder_goes_to_other_stores_and_back_byte_for_byte(tmp_path):
    _round_trip(tmp_path, (MemoryObjects(), MemoryObjects()))


def test_a_data_folder_goes_to_postgres_and_s3_and_back_byte_for_byte(tmp_path, hosted_stack):
    _round_trip(tmp_path, (hosted_stack.postgres(), hosted_stack.s3()))


def test_a_copy_goes_only_into_an_empty_store_or_resumes_an_unchanged_one(tmp_path):
    data = _data_folder(tmp_path)
    source = LocalObjects(data)
    plan = transfer.plan(source, source, data)
    docs, blobs = MemoryObjects(), MemoryObjects()
    half = transfer.Plan(plan.items[: len(plan.items) // 2])
    transfer.copy(half, (source, source), (docs, blobs))
    with pytest.raises(transfer.TransferError, match="already holds"):
        transfer.copy(plan, (source, source), (docs, blobs))
    report = transfer.copy(plan, (source, source), (docs, blobs), resume=True)
    assert (report.already, report.copied) == (len(half.items), len(plan.items) - len(half.items))
    assert transfer.verify(report.manifest, (docs, blobs)) == []
    # An object changed in the target since: never written over, the copy stops.
    key = next(i.key for i in plan.items if i.key.endswith("/model.yaml"))
    docs.put(key, b"changed by hand")
    with pytest.raises(transfer.TransferError, match="differs from the source"):
        transfer.copy(plan, (source, source), (docs, blobs), resume=True)


def test_verify_finds_a_changed_byte_a_missing_object_and_an_extra_one(tmp_path):
    data = _data_folder(tmp_path)
    source = LocalObjects(data)
    plan = transfer.plan(source, source, data)
    docs, blobs = MemoryObjects(), MemoryObjects()
    report = transfer.copy(plan, (source, source), (docs, blobs))
    model = next(i.key for i in plan.items if i.key.endswith("/model.yaml"))
    drawing = next(i.key for i in plan.items if i.key.endswith(".png"))
    docs.put(model, docs.get(model)[:-1] + b"#")
    blobs.delete(drawing)
    docs.put("projects/stray/meta.json", b"{}")
    problems = transfer.verify(report.manifest, (docs, blobs))
    size = len(source.get(model))
    assert sorted(problems) == sorted(
        [
            f"{drawing}: missing from the target's files store",
            f"{model}: the copy's bytes differ ({size} of {size})",  # same size, one byte changed
            "projects/stray/meta.json: in the target but not copied from the source",
        ]
    )


def test_the_database_checks_the_copy_with_its_own_sha256(tmp_path, hosted_stack):
    docs = hosted_stack.postgres()
    docs.append("projects/p1/audit.jsonl", b"one\n")
    docs.append("projects/p1/audit.jsonl", b"two\n")
    docs.put("projects/p1/model.yaml", b"levels: []\n")
    # sha256 of b"one\ntwo\n" and of b"levels: []\n", computed by PostgreSQL.
    assert docs.digest("projects/p1/audit.jsonl") == (8, hashlib.sha256(b"one\ntwo\n").hexdigest())
    assert docs.digest("projects/p1/model.yaml") == (
        11,
        hashlib.sha256(b"levels: []\n").hexdigest(),
    )
    assert docs.digest("projects/p1/none.yaml") is None
