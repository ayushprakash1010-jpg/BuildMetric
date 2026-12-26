"""The project store over object stores (M10c): the data folder's layout kept as it was, the
same layout in any other store, drawings and workbooks kept apart from the records, and a data
folder written before read as it always was."""

import io
import json
import random
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.app import store as store_module
from buildmetric.app.objects import LocalObjects, MemoryObjects, keys_under
from buildmetric.app.store import _BLOB_KEY, NotFound, Store
from tests.test_changes import BEFORE

#: What one walk through the app (below) leaves in the data folder, ids replaced.
LAYOUT = {
    "estimates/<eid>/audit.jsonl",
    "estimates/<eid>/baselines/<bid>.json",
    "estimates/<eid>/estimate.yaml",
    "estimates/<eid>/exports/Synthetic-campus-estimate.xlsx",
    "estimates/<eid>/meta.json",
    "memory/<mid>.json",
    "projects/<pid>/audit.jsonl",
    "projects/<pid>/baselines/<bid>.json",
    "projects/<pid>/drawings/<did>.json",
    "projects/<pid>/drawings/<did>.pdf",
    "projects/<pid>/drawings/<did>.png",
    "projects/<pid>/drawings/revisions/<did>/r1.json",
    "projects/<pid>/drawings/revisions/<did>/r1.pdf",
    "projects/<pid>/evidence.json",
    "projects/<pid>/exports/Synthetic-layout-markup.pdf",
    "projects/<pid>/exports/Synthetic-layout-measurement.xlsx",
    "projects/<pid>/history/<hid>.json",
    "projects/<pid>/history/<hid>.yaml",
    "projects/<pid>/memory/decisions.json",
    "projects/<pid>/meta.json",
    "projects/<pid>/model.yaml",
    "projects/<pid>/review.json",
    "projects/<pid>/ruleset.yaml",
}


def _walk(client: TestClient, tmp_path: Path) -> dict[str, str]:
    """Every kind of thing the app stores, once: a project with a drawing read, rendered and
    revised, a model saved, lines verified, evidence, a confirmed rule set, a baseline, a
    workbook and a marked-up drawing; a consultant's memory and a decision on it; an estimate
    with a baseline and a workbook."""
    from tests.drawing_builder import build_floor_plan

    pid = client.post("/api/projects", json={"name": "Synthetic layout"}).json()["id"]
    plan = build_floor_plan(tmp_path / "plan.pdf").read_bytes()
    added = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("plan.pdf", io.BytesIO(plan), "application/pdf")},
        data={"page": "1"},
    )
    assert added.status_code == 201, added.json()
    did = added.json()["entry"]["id"]
    revised = build_floor_plan(tmp_path / "plan_r2.pdf", pages=1).read_bytes()
    up = client.post(
        f"/api/projects/{pid}/drawings/{did}/revision",
        files={"file": ("plan_r2.pdf", io.BytesIO(revised), "application/pdf")},
        data={"note": "R2"},
    )
    assert up.status_code == 200, up.json()
    assert client.get(f"/api/projects/{pid}/drawings/{did}/page.png").status_code == 200

    body = BEFORE.model_dump(mode="json", exclude_none=True)
    assert client.put(f"/api/projects/{pid}/model", json=body).json()["problems"] == []
    result = client.post(f"/api/projects/{pid}/takeoff").json()
    marks = [ln["fingerprint"] for item in result["items"] for ln in item["lines"]]
    assert client.post(f"/api/projects/{pid}/review", json={"fingerprints": marks}).is_success
    store = client.app.state.store
    store.save_evidence(pid, {"R1": {"drawing": did, "page": 0, "boxes": [[50, 50, 200, 150]]}})
    confirm = {"confirmed_by": "A. Engineer", "confirmed_on": "2026-12-09", "checked": True}
    assert client.post(f"/api/projects/{pid}/ruleset/confirm", json=confirm).is_success
    assert client.post(f"/api/projects/{pid}/baselines", json={"label": "Tender"}).is_success
    assert client.get(f"/api/projects/{pid}/export.xlsx").is_success
    assert client.get(f"/api/projects/{pid}/markup.pdf").is_success
    keys = [c["key"] for c in client.get(f"/api/projects/{pid}/memory").json()["candidates"]]
    taught = client.post(
        f"/api/projects/{pid}/memory/remember", json={"keys": keys, "name": "Synthetic firm"}
    )
    assert keys and taught.status_code == 200, taught.json()
    mid = taught.json()["done"]["consultant"]
    store.add_memory_decisions(pid, {"0" * 16: {"decision": "rejected", "text": "synthetic"}})

    estimate = {
        "info": {"name_of_work": "Synthetic campus"},
        "blocks": [{"id": "A", "name": "Block A", "project": pid}],
    }
    made = client.post("/api/estimates", json=estimate)
    assert made.status_code == 201, made.json()
    eid = made.json()["meta"]["id"]
    assert client.post(f"/api/estimates/{eid}/baselines", json={"label": "Tender"}).is_success
    assert client.get(f"/api/estimates/{eid}/export.xlsx").is_success
    return {"pid": pid, "did": did, "eid": eid, "mid": mid}


def _pattern(keys: list[str], ids: dict[str, str]) -> set[str]:
    out = set()
    for key in keys:
        for name, value in ids.items():
            key = key.replace(value, f"<{name}>")
        key = re.sub(r"history/\d{8}T\d{6}-\d{3}-[a-z0-9-]+\.(?=\w+$)", "history/<hid>.", key)
        key = re.sub(r"baselines/\d{8}T\d{6}-[a-z0-9-]+\.json$", "baselines/<bid>.json", key)
        out.add(key)
    return out


def test_the_data_folder_keeps_its_layout(tmp_path):
    data = tmp_path / "data"
    client = TestClient(create_app(data, store=Store(data)))
    ids = _walk(client, tmp_path)
    files = [p.relative_to(data).as_posix() for p in data.rglob("*") if p.is_file()]
    assert _pattern(files, ids) == LAYOUT


def _all_keys(objects) -> list[str]:
    return [
        k for top in ("auth", "estimates", "memory", "projects") for k in keys_under(objects, top)
    ]


@pytest.mark.parametrize("kind", ["memory", "hosted"])
def test_other_stores_keep_the_same_layout_with_files_apart_from_records(tmp_path, request, kind):
    if kind == "memory":
        docs, blobs = MemoryObjects(), MemoryObjects()
    else:  # PostgreSQL and S3 (M10d), on the hosted test stack
        stack = request.getfixturevalue("hosted_stack")
        docs, blobs = stack.postgres(), stack.s3()
    client = TestClient(create_app(tmp_path / "data", store=Store(docs=docs, blobs=blobs)))
    ids = _walk(client, tmp_path)
    doc_keys, blob_keys = _all_keys(docs), _all_keys(blobs)
    if kind == "memory":
        assert sorted(doc_keys + blob_keys) == sorted(docs.all_keys() + blobs.all_keys())
    assert _pattern(doc_keys + blob_keys, ids) == LAYOUT
    # Drawings, what is made from them and workbooks are files; the rest are records.
    assert blob_keys and all(_BLOB_KEY.match(k) for k in blob_keys)
    assert doc_keys and not any(_BLOB_KEY.match(k) for k in doc_keys)
    # Nothing was written to the data folder: it holds no projects at all.
    assert not (tmp_path / "data" / "projects").exists()


def test_a_data_folder_written_before_reads_as_it_did(tmp_path):
    """Files laid out by hand as the store always wrote them, with Windows line ends in the
    audit log (it was appended in text mode), read the same through the object store."""
    folder = tmp_path / "data" / "projects" / "old-hall-a1b2c3"
    (folder / "drawings").mkdir(parents=True)
    (folder / "history").mkdir()
    meta = {
        "id": "old-hall-a1b2c3",
        "name": "Old hall",
        "created": "2026-01-02T03:04:05+00:00",
        "updated": "2026-01-02T03:04:05+00:00",
        "drawings": [{"id": "d0a1b2c3", "filename": "plan.pdf", "uploaded": "2026-01-02"}],
    }
    (folder / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    (folder / "model.yaml").write_text("schema_version: '0.1'\nlevels: []\n", encoding="utf-8")
    (folder / "history" / "20260102T030405-123-import.yaml").write_bytes(b"levels: []\n")
    (folder / "audit.jsonl").write_bytes(
        b'{"time": "2026-01-02T03:04:05+00:00", "action": "created", "detail": []}\r\n'
        b'{"time": "2026-01-02T03:05:05+00:00", "action": "edit", "detail": ["levels"]}\r\n'
    )
    (folder / "evidence.json").write_text('{"R1": {"drawing": "d0a1b2c3"}}', encoding="utf-8")
    (folder / "review.json").write_text('{"verified": {"abc": {"by": "A"}}}', encoding="utf-8")
    (folder / "drawings" / "d0a1b2c3.pdf").write_bytes(b"%PDF-1.7 synthetic")

    store = Store(tmp_path / "data")
    assert [m["id"] for m in store.list_projects()] == ["old-hall-a1b2c3"]
    assert store.meta("old-hall-a1b2c3") == meta
    assert store.model("old-hall-a1b2c3") == {"schema_version": "0.1", "levels": []}
    [version] = store.history("old-hall-a1b2c3")
    assert (version["id"], version["reason"], version["bytes"]) == (
        "20260102T030405-123-import",
        "import",
        len(b"levels: []\n"),
    )
    assert [e["action"] for e in store.audit_log("old-hall-a1b2c3")] == ["edit", "created"]
    assert store.evidence("old-hall-a1b2c3") == {"R1": {"drawing": "d0a1b2c3"}}
    assert store.review("old-hall-a1b2c3") == {"verified": {"abc": {"by": "A"}}}
    assert store.drawing_bytes("old-hall-a1b2c3", "d0a1b2c3") == b"%PDF-1.7 synthetic"
    with store.drawing_file("old-hall-a1b2c3", "d0a1b2c3") as path:
        assert path == folder / "drawings" / "d0a1b2c3.pdf"
    # A new audit line goes after the old ones, which still read.
    store.audit("old-hall-a1b2c3", "renamed")
    assert [e["action"] for e in store.audit_log("old-hall-a1b2c3")][:2] == ["renamed", "edit"]


def test_unsafe_or_unknown_ids_are_not_found(tmp_path):
    store = Store(tmp_path / "data")
    pid = store.create_project("Synthetic")["id"]
    for bad in ("../x", "..", "a/b", "A", "x" * 90, ""):
        with pytest.raises(NotFound):
            store.meta(bad)
    with pytest.raises(NotFound):
        store.history_model(pid, "../../meta")
    with pytest.raises(NotFound):
        store.baseline("project", pid, "../meta")
    with pytest.raises(NotFound):
        store.drawing_bytes(pid, "../d1")
    with pytest.raises(ValueError):
        store.save_export(pid, "../model.yaml", b"x")


def test_a_store_needs_somewhere_to_keep_things(tmp_path):
    with pytest.raises(ValueError):
        Store()
    with pytest.raises(ValueError):
        Store(docs=MemoryObjects())
    # A data folder with only one of the two given keeps the other there.
    assert isinstance(Store(tmp_path / "data", docs=MemoryObjects()).blobs, LocalObjects)


# -- the audit log only grows (M10d): autosaves are folded when read, as they were when written ---


def _old_audit(lines: list[str], entry: dict, merge: bool) -> None:
    """``Store.audit`` before M10d, on the log's lines: a merge rewrote the last line."""
    if merge and lines:
        last = json.loads(lines[-1])
        if (
            last["action"] == entry["action"]
            and last.get("by") == entry.get("by")
            and store_module._seconds_between(last["time"], entry["time"])
            <= store_module.AUDIT_MERGE_S
        ):
            last["detail"] = list(dict.fromkeys(last["detail"] + entry["detail"]))[-30:]
            last["time"] = entry["time"]
            lines[-1] = json.dumps(last, ensure_ascii=False)
            return
    lines.append(json.dumps(entry, ensure_ascii=False))


def _old_log(lines: list[str], limit: int) -> list[dict]:
    """``_log`` before M10d."""
    return [json.loads(line) for line in reversed(lines[-limit:]) if line.strip()]


def _events(seed: int, count: int) -> list[tuple[int, str, list[str], bool, str | None]]:
    """Synthetic audit calls: (seconds after the last, action, details, merge, by). The gaps
    straddle the 120 s merge window; long detail lists reach the 30-detail cap."""
    rng = random.Random(seed)
    names = [f"rooms: changed R{n}" for n in range(45)]
    out = []
    for _ in range(count):
        action = rng.choice(["edit", "edit", "edit", "import", "drawing uploaded"])
        out.append(
            (
                rng.choice([0, 1, 30, 119, 120, 121, 600]),
                action,
                rng.sample(names, rng.randint(0, 9)),
                rng.random() < 0.7,
                rng.choice([None, None, "olive", "esha"]),
            )
        )
    return out


@pytest.mark.parametrize("kind", ["local", "memory"])
@pytest.mark.parametrize("seed", range(12))
def test_audit_log_reads_as_the_old_merge_wrote_it(tmp_path, monkeypatch, kind, seed):
    """New lines folded on reading give ``audit_log(limit)`` exactly as merging on writing did,
    for any limit: on a new log, on an old one (lines merged when written), and on an old one
    continued now (the first new lines fold into the last old entry as the old merge did)."""
    store = (
        Store(tmp_path / "data")
        if kind == "local"
        else Store(docs=MemoryObjects(), blobs=MemoryObjects())
    )
    clock = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)
    monkeypatch.setattr(store_module, "_now", lambda: clock.isoformat())
    events = _events(seed, 90)
    old_lines: list[str] = []
    new_pid = store.create_project("New log")["id"]
    mixed_pid = store.create_project("Old log continued")["id"]
    old_pid = store.create_project("Old log")["id"]
    for n, (gap, action, details, merge, by) in enumerate(events):
        clock += timedelta(seconds=gap)
        token = store_module.ACTOR.set(by)
        try:
            store.audit(new_pid, action, details, merge=merge)
            if n >= 45:
                store.audit(mixed_pid, action, details, merge=merge)
            entry = store_module._entry(action, list(details))
            _old_audit(old_lines, entry, merge)
        finally:
            store_module.ACTOR.reset(token)
        if n == 44:  # the log as the old code had written it after 45 calls
            store.docs.append(f"projects/{mixed_pid}/audit.jsonl", _text(old_lines))
    store.docs.append(f"projects/{old_pid}/audit.jsonl", _text(old_lines, "\r\n"))

    assert len(old_lines) < len(events), "the events must exercise the merge"
    for limit in (1, 2, 5, 17, 44, 300, 1000):
        expected = _old_log(old_lines, limit)
        assert store.audit_log(new_pid, limit) == expected, (seed, limit)
        assert store.audit_log(mixed_pid, limit) == expected, (seed, limit)
        assert store.audit_log(old_pid, limit) == expected, (seed, limit)
    # The log itself only grew: one line per call, the autosaves marked.
    raw = store.docs.get(f"projects/{new_pid}/audit.jsonl").decode().splitlines()
    assert len(raw) == len(events)
    assert [json.loads(line).get("merge", False) for line in raw] == [e[3] for e in events]


def _text(lines: list[str], end: str = "\n") -> bytes:
    return "".join(line + end for line in lines).encode("utf-8")


def test_audit_changes_labels_blank_ident_without_none():
    diff = store_module._changes(
        {"opening_types": [{"tag": None, "kind": "door"}], "boq_items": []},
        {"opening_types": [], "boq_items": [{"code": None, "unit": "Sqm"}]},
    )
    assert diff == ["boq_items: added (blank)", "opening_types: removed (blank)"]
