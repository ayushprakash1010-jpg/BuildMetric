"""Backups, verified restores, stored schema migrations, and CLI doctor (M10g)."""

from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from buildmetric.app import backup, create_app, transfer
from buildmetric.app.objects import LocalObjects, MemoryObjects
from buildmetric.app.store import Store
from buildmetric.cli import main
from buildmetric.inputs import load_estimate, load_model, validate_model_data
from buildmetric.model.estimate import Estimate
from buildmetric.model.migrations import (
    CURRENT_ESTIMATE_SCHEMA,
    CURRENT_MODEL_SCHEMA,
    SchemaVersionError,
    upgrade_estimate_data,
    upgrade_model_data,
)
from tests.helpers import item, make_model, wall
from tests.test_transfer import NOT_COPIED, _data_folder, _files


@pytest.fixture
def clean_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("BUILDMETRIC_") and not name.startswith("BUILDMETRIC_TEST_"):
            monkeypatch.delenv(name)

    def use(values: dict[str, str]) -> None:
        for k, v in values.items():
            monkeypatch.setenv(k, v)

    return use


# --------------------------------------------------------------------------------------
# Stored schema versions and migrations


def test_schema_upgrade_from_legacy_and_refusal_of_future_versions(tmp_path):
    legacy = make_model(
        walls=[wall("W1", 3000, 115)],
        items=[item("24", "brickwork", "Sqm")],
    ).model_dump(mode="json")
    legacy.pop("schema_version", None)
    legacy["beams"] = None
    snapshot_input = dict(legacy)
    upgraded, notes = upgrade_model_data(legacy)
    assert legacy == snapshot_input  # pure: never mutates caller dict
    assert upgraded["schema_version"] == CURRENT_MODEL_SCHEMA
    assert upgraded["beams"] == []
    assert any("schema_version" in n for n in notes)

    explicit_old = {**legacy, "schema_version": "0.0"}
    upgraded2, notes2 = upgrade_model_data(explicit_old)
    assert upgraded2["schema_version"] == CURRENT_MODEL_SCHEMA
    assert any("0.0 -> 0.1" in n for n in notes2)

    future = {**legacy, "schema_version": "0.2"}
    with pytest.raises(SchemaVersionError, match=r"0\.2"):
        upgrade_model_data(future)
    model_ok, problems = validate_model_data(future)
    assert model_ok is None
    assert problems and "0.2" in problems[0]

    future_yaml = tmp_path / "future.yaml"
    future_yaml.write_text(yaml.safe_dump(future, sort_keys=False), encoding="utf-8")
    with pytest.raises(SchemaVersionError, match=r"0\.2"):
        load_model(future_yaml)

    est_legacy = {
        "schema_version": "0.0",
        "info": {"name_of_work": "Legacy Block"},
        "blocks": [{"id": "B1", "name": "Block 1", "model": "future.yaml"}],
        "agreement": None,
        "charges": None,
    }
    est_up, est_notes = upgrade_estimate_data(est_legacy)
    assert est_up["schema_version"] == CURRENT_ESTIMATE_SCHEMA
    assert est_up["agreement"] == []
    assert est_up["charges"] == {}
    assert any("0.0 -> 0.1" in n for n in est_notes)
    est_obj = Estimate.model_validate(est_up)
    assert est_obj.schema_version == CURRENT_ESTIMATE_SCHEMA

    est_future_yaml = tmp_path / "future_est.yaml"
    est_future_yaml.write_text(
        yaml.safe_dump({**est_legacy, "schema_version": "9.0"}, sort_keys=False),
        encoding="utf-8",
    )
    with pytest.raises(SchemaVersionError, match=r"9\.0"):
        load_estimate(est_future_yaml)


def test_store_upgrade_schemas_snapshots_audits_and_refuses_atomically(tmp_path, capsys):
    data = tmp_path / "data"
    store = Store(data)
    p1 = store.create_project("Legacy Project")["id"]
    # Simulate an older 0.0 file stored prior to 0.1 with null beams list.
    old_model = {
        "schema_version": "0.0",
        "project": {"name_of_work": "Legacy Project", "building": "Block A"},
        "ruleset": "india_pwd_default",
        "levels": [],
        "opening_types": [],
        "rooms": [],
        "openings": [],
        "walls": [],
        "beams": None,
        "boq_items": [],
    }
    store.docs.put(f"projects/{p1}/model.yaml", yaml.safe_dump(old_model).encode("utf-8"))

    # Reading in memory upgrades safely without touching disk.
    loaded = store.model(p1)
    assert loaded["schema_version"] == "0.1"
    assert loaded["beams"] == []
    assert store.history(p1) == []

    # Upgrade on disk via CLI snapshots the prior YAML first and writes an audit line.
    assert main(["storage", "upgrade-schemas", "--data", str(data), "--dry-run"]) == 0
    assert "needs_upgrade" in capsys.readouterr().out
    assert store.history(p1) == []

    assert main(["storage", "upgrade-schemas", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert "upgraded" in out
    assert len(store.history(p1)) == 1
    assert any("schema upgrade" in entry["action"] for entry in store.audit_log(p1))
    disk = yaml.safe_load(store.model_bytes(p1))
    assert disk["schema_version"] == "0.1"
    assert disk["beams"] == []

    # A future schema_version anywhere in the store refuses upgrade-schemas before writes,
    # and the web app returns HTTP 400 rather than crashing with 500.
    p2 = store.create_project("Future Project")["id"]
    future_model = {**old_model, "schema_version": "0.2"}
    store.docs.put(f"projects/{p2}/model.yaml", yaml.safe_dump(future_model).encode("utf-8"))
    assert main(["storage", "upgrade-schemas", "--data", str(data)]) == 1
    assert "0.2" in capsys.readouterr().err

    client = TestClient(create_app(data, store=store))
    resp = client.get(f"/api/projects/{p2}")
    assert resp.status_code == 400
    assert "0.2" in resp.json()["detail"]


# --------------------------------------------------------------------------------------
# Verified backups and restores


def test_local_backup_and_restore_round_trip(tmp_path, capsys):
    src = _data_folder(tmp_path)
    zip_path = tmp_path / "backups" / "full.zip"
    assert main(["storage", "backup", "--data", str(src), "-o", str(zip_path)]) == 0
    out = capsys.readouterr().out
    assert "Wrote full backup" in out
    assert "Archive SHA-256:" in out
    assert zip_path.is_file()

    manifest = backup.inspect_backup(zip_path)
    assert manifest["format"] == backup.BACKUP_FORMAT
    assert manifest["partial"] is False
    keys = {o["key"] for o in manifest["objects"]}
    assert not any(k.startswith("auth/sessions/") for k in keys)
    assert "settings.json" not in keys

    # Restoring into a new empty folder reproduces every stored byte identically.
    dst = tmp_path / "restored"
    assert main(["storage", "restore", str(zip_path), "--data", str(dst)]) == 0
    assert "Restored " in capsys.readouterr().out

    # Restoring again without --resume refuses non-empty target.
    assert main(["storage", "restore", str(zip_path), "--data", str(dst)]) == 1
    assert "already holds" in capsys.readouterr().err
    # With --resume and identical bytes, succeeds cleanly without rewriting.
    assert main(["storage", "restore", str(zip_path), "--data", str(dst), "--resume"]) == 0
    assert "0 object(s)" in capsys.readouterr().out

    plan = transfer.plan(LocalObjects(src), LocalObjects(src), src)
    skipped = dict(plan.skipped)
    before = {
        k: v
        for k, v in _files(src).items()
        if k not in NOT_COPIED and k not in skipped and not k.startswith("auth/sessions/")
    }
    after = _files(dst)
    assert sorted(after) == sorted(before)
    assert after == before


def test_selective_project_backup_excludes_auth_and_tracks_estimate_blocks(tmp_path):
    store = Store(tmp_path / "data")
    p1 = store.create_project("Alpha")["id"]
    p2 = store.create_project("Beta")["id"]
    m1 = make_model(
        walls=[wall("W1", 3000, 115)], items=[item("24", "brickwork", "Sqm")]
    ).model_dump(mode="json")
    store.save_model(p1, m1, reason="seed alpha")
    store.save_model(p2, m1, reason="seed beta")

    est = Estimate.model_validate(
        {
            "info": {"name_of_work": "Campus"},
            "blocks": [{"id": "A", "name": "Block Alpha", "project": p1}],
        }
    )
    eid = store.create_estimate(est)["id"]

    arch = tmp_path / "selective.zip"
    rep = backup.create_backup(store.docs, store.blobs, arch, estimate_ids=[eid])
    assert rep.partial is True
    assert rep.projects == 1
    assert rep.estimates == 1

    fresh_docs, fresh_blobs = MemoryObjects(), MemoryObjects()
    restored = backup.restore_backup(arch, fresh_docs, fresh_blobs)
    assert restored.problems == []
    fresh = Store(docs=fresh_docs, blobs=fresh_blobs)
    assert [p["id"] for p in fresh.list_projects()] == [p1]
    assert [e["id"] for e in fresh.list_estimates()] == [eid]


def test_backup_security_and_integrity_refusals(tmp_path):
    src = _data_folder(tmp_path)
    docs, blobs = LocalObjects(src), LocalObjects(src)
    good = tmp_path / "good.zip"
    backup.create_backup(docs, blobs, good)

    # 1. Tampered payload byte in zip refuses inspect & restore without touching target.
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(good, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
        first_obj_rewritten = False
        for item in zin.infolist():
            data = zin.read(item)
            if not first_obj_rewritten and item.filename.startswith("objects/projects/"):
                data = data + b"!"
                first_obj_rewritten = True
            zout.writestr(item.filename, data)
    with pytest.raises(backup.BackupError, match=r"size mismatch|checksum mismatch"):
        backup.restore_backup(tampered, MemoryObjects(), MemoryObjects())

    # 2. Zip-slip member path refused before writing anything.
    slip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip, "w") as zout:
        zout.writestr("objects/projects/../../evil.txt", b"bad")
        zout.writestr("manifest.json", '{"format":"buildmetric-backup-v1","objects":[]}')
    target = MemoryObjects()
    with pytest.raises(backup.BackupError, match="unsafe backup member path"):
        backup.restore_backup(slip, target, target)
    assert target.all_keys() == []

    # 3. Backup holding a future schema_version refuses restore cleanly.
    future_zip = tmp_path / "future_schema.zip"
    bad_yaml = b'schema_version: "0.2"\nlevels: []\n'
    key = "projects/p-future/model.yaml"
    sha = hashlib.sha256(bad_yaml).hexdigest()
    meta_bytes = (
        b'{"id":"p-future","name":"Future","created":"2026-01-01",'
        b'"updated":"2026-01-01","drawings":[]}'
    )
    meta_key = "projects/p-future/meta.json"
    meta_sha = hashlib.sha256(meta_bytes).hexdigest()
    with zipfile.ZipFile(future_zip, "w") as zout:
        zout.writestr(f"objects/{meta_key}", meta_bytes)
        zout.writestr(f"objects/{key}", bad_yaml)
        zout.writestr(
            "manifest.json",
            json.dumps(
                {
                    "format": backup.BACKUP_FORMAT,
                    "objects": [
                        {
                            "key": meta_key,
                            "store": "records",
                            "size": len(meta_bytes),
                            "sha256": meta_sha,
                        },
                        {"key": key, "store": "records", "size": len(bad_yaml), "sha256": sha},
                    ],
                }
            ),
        )
    target2 = MemoryObjects()
    with pytest.raises(backup.BackupError, match=r"0\.2"):
        backup.restore_backup(future_zip, target2, target2)
    assert target2.all_keys() == []


def test_backup_missing_local_folder_refuses(tmp_path, capsys):
    assert (
        main(
            [
                "storage",
                "backup",
                "--data",
                str(tmp_path / "missing"),
                "-o",
                str(tmp_path / "x.zip"),
            ]
        )
        == 1
    )
    assert "no data folder" in capsys.readouterr().err


def test_hosted_backup_restore_round_trip(clean_env, capsys, hosted_stack, tmp_path):
    clean_env(hosted_stack.env())
    src = _data_folder(tmp_path)
    zip_a = tmp_path / "local_to_hosted.zip"
    assert main(["storage", "backup", "--data", str(src), "-o", str(zip_a)]) == 0
    capsys.readouterr()

    assert main(["storage", "restore", str(zip_a), "--store", "hosted"]) == 0
    assert "Restored " in capsys.readouterr().out

    zip_b = tmp_path / "hosted_to_local.zip"
    assert main(["storage", "backup", "--store", "hosted", "-o", str(zip_b)]) == 0
    assert "Archive SHA-256:" in capsys.readouterr().out

    out_dir = tmp_path / "from_hosted"
    assert main(["storage", "restore", str(zip_b), "--data", str(out_dir)]) == 0
    capsys.readouterr()

    plan = transfer.plan(LocalObjects(src), LocalObjects(src), src)
    skipped = dict(plan.skipped)
    before = {
        k: v
        for k, v in _files(src).items()
        if k not in NOT_COPIED and k not in skipped and not k.startswith("auth/sessions/")
    }
    assert _files(out_dir) == before


# --------------------------------------------------------------------------------------
# Doctor and BuildMetric.bat


def test_doctor_reports_health_and_detects_problems(clean_env, capsys, tmp_path):
    data = tmp_path / "data"
    assert main(["doctor", "--data", str(data), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["store_mode"] == "local"
    assert "pymupdf" in payload["dependencies"]
    assert "india_pwd_default" in payload["presets"]

    # Auth enabled without any owner fails doctor cleanly.
    clean_env({"BUILDMETRIC_AUTH": "required"})
    assert main(["doctor", "--data", str(data)]) == 1
    assert "no active owner" in capsys.readouterr().err

    # Future stored schema fails doctor.
    clean_env({})
    store = Store(data)
    pid = store.create_project("Broken")["id"]
    store.docs.put(
        f"projects/{pid}/model.yaml",
        b'schema_version: "9.9"\nlevels: []\n',
    )
    assert main(["doctor", "--data", str(data)]) == 1
    assert "9.9" in capsys.readouterr().err


def test_windows_batch_launcher_present_and_well_formed():
    bat = Path(__file__).resolve().parents[1] / "BuildMetric.bat"
    text = bat.read_text(encoding="utf-8")
    assert "BUILDMETRIC_DATA" in text
    assert ".venv\\Scripts\\buildmetric.exe" in text
    assert "doctor" in text
