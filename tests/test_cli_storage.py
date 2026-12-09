"""``buildmetric storage`` and ``--store hosted`` (M10d): the stores set up and checked, and a data
folder copied to them and back through the command line, byte for byte."""

from __future__ import annotations

import json
import os

import pytest

from buildmetric.app import transfer
from buildmetric.app.hosted import open_store
from buildmetric.app.objects import LocalObjects
from buildmetric.cli import main
from tests.test_transfer import NOT_COPIED, _data_folder, _files


@pytest.fixture
def environ(monkeypatch):
    """No BUILDMETRIC_* setting from the shell (but the test stack's); returns a setter."""
    for name in list(os.environ):
        if name.startswith("BUILDMETRIC_") and not name.startswith("BUILDMETRIC_TEST_"):
            monkeypatch.delenv(name)

    def use(values: dict[str, str]) -> None:
        for name, value in values.items():
            monkeypatch.setenv(name, value)

    return use


def test_the_hosted_stores_need_their_settings(environ, capsys, tmp_path):
    assert main(["storage", "check"]) == 1
    err = capsys.readouterr().err
    for name in (
        "BUILDMETRIC_DATABASE_URL",
        "BUILDMETRIC_S3_ENDPOINT",
        "BUILDMETRIC_S3_BUCKET",
        "BUILDMETRIC_S3_ACCESS_KEY_ID",
        "BUILDMETRIC_S3_SECRET_ACCESS_KEY",
    ):
        assert name in err
    assert main(["storage", "init"]) == 1
    assert "BUILDMETRIC_DATABASE_ADMIN_URL" in capsys.readouterr().err
    # Never started, and never on the data folder instead.
    data = str(tmp_path / "data")
    assert main(["serve", "--store", "hosted", "--no-browser", "--data", data]) == 1
    assert "the hosted stores need BUILDMETRIC_DATABASE_URL" in capsys.readouterr().err
    assert main(["user", "list", "--store", "hosted", "--data", data]) == 1
    assert "the hosted stores need" in capsys.readouterr().err
    environ({"BUILDMETRIC_STORE": "cloud"})
    assert main(["user", "list", "--data", data]) == 1
    assert "BUILDMETRIC_STORE is 'local' or 'hosted'" in capsys.readouterr().err
    assert not (tmp_path / "data").exists()
    # A database URL that would send the password unencrypted to another computer.
    environ(
        {
            "BUILDMETRIC_STORE": "hosted",
            "BUILDMETRIC_DATABASE_URL": "postgresql://app:pw@db.example.com/bm?sslmode=prefer",
            "BUILDMETRIC_S3_ENDPOINT": "https://s3.example.com",
            "BUILDMETRIC_S3_BUCKET": "b",
            "BUILDMETRIC_S3_ACCESS_KEY_ID": "k",
            "BUILDMETRIC_S3_SECRET_ACCESS_KEY": "synthetic-secret",
        }
    )
    assert main(["user", "list", "--data", data]) == 1
    err = capsys.readouterr().err
    assert "sslmode=prefer could fall back" in err and ":pw@" not in err


def test_storage_init_and_check_with_two_roles(environ, capsys, hosted_stack):
    env = hosted_stack.env(init=False)
    environ(env)
    schema, app = env["BUILDMETRIC_DATABASE_SCHEMA"], hosted_stack.app_role
    # The app signs in as another role than the owner: it must be named, to get its grants.
    assert main(["storage", "init"]) == 1
    assert f"give --app-role {app}" in capsys.readouterr().err
    assert main(["storage", "check"]) == 1
    assert f"schema {schema} is not in" in capsys.readouterr().err
    assert main(["storage", "init", "--app-role", app]) == 0
    out = capsys.readouterr().out
    assert f"schema {schema} created (version 1; owned by buildmetric_owner, the app" in out
    assert main(["storage", "init", "--app-role", app]) == 0
    assert f"schema {schema} up to date" in capsys.readouterr().out
    assert main(["storage", "check"]) == 0
    out = capsys.readouterr().out
    assert f"the tables are owned by buildmetric_owner, the app signs in as {app}" in out
    assert "its triggers are there and enabled" in out
    assert "the app's role may only read and add audit lines" in out
    assert "written, read back, conditional writes kept" in out
    assert "refuses to give an object to a request that is not signed" in out
    assert "synthetic" not in out  # no password, no key
    # The probe object is gone.
    listed = hosted_stack.bucket.client.list_objects_v2(
        Bucket=hosted_stack.bucket.name, Prefix=env["BUILDMETRIC_S3_PREFIX"] + "/"
    )
    assert listed["KeyCount"] == 0

    # Someone with the owner's password weakens the rules: check says so; init puts them back.
    owner = hosted_stack.owner
    owner.run(f'ALTER TABLE "{schema}".bm_lines DISABLE TRIGGER bm_lines_only_grow')
    owner.run(f'GRANT UPDATE ON "{schema}".bm_lines TO "{app}"')
    assert main(["storage", "check"]) == 1
    err = capsys.readouterr().err
    assert "trigger bm_lines_only_grow is disabled" in err
    assert f"the app's role {app} may update audit lines" in err
    assert main(["storage", "init", "--app-role", app]) == 0
    capsys.readouterr()
    assert main(["storage", "check"]) == 0


def test_storage_init_and_check_with_one_role(environ, capsys, hosted_stack):
    """A managed database with a single account (M10f): the same schema and triggers."""
    env = hosted_stack.env(one_role=True, init=False)
    environ(env)
    schema = env["BUILDMETRIC_DATABASE_SCHEMA"]
    assert main(["storage", "init", "--app-role", "buildmetric_single"]) == 1
    assert "with one role, leave the app role out" in capsys.readouterr().err
    assert main(["storage", "init"]) == 0
    out = capsys.readouterr().out
    assert f"schema {schema} created (version 1; one role, buildmetric_single)" in out
    assert main(["storage", "check"]) == 0
    out = capsys.readouterr().out
    assert "its triggers are there and enabled" in out
    assert "note: one role owns the tables and runs the app" in out
    # The triggers refuse the one role too.
    store, _ = open_store(None, "hosted")
    store.docs.append("projects/p1/audit.jsonl", b"one\n")
    with pytest.raises(Exception, match="an audit log only grows"):
        hosted_stack.single.run(f'DELETE FROM "{schema}".bm_lines')


def test_migrate_then_export_gives_back_the_same_bytes(environ, capsys, hosted_stack, tmp_path):
    environ(hosted_stack.env())
    data = _data_folder(tmp_path)
    # Without --yes: what it would copy, and nothing copied.
    assert main(["storage", "migrate", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert "Nothing copied" in out and "--yes" in out
    assert "not copied: settings.json: the AI settings and key stay on this computer" in out
    assert "a sign-in session: everyone signs in again" in out
    hosted, where = open_store(None, "hosted")
    assert transfer.stored_keys(hosted.docs, hosted.blobs) == []
    assert "records in PostgreSQL buildmetric_app@" in where

    assert main(["storage", "migrate", "--data", str(data), "--yes"]) == 0
    out = capsys.readouterr().out
    plan = transfer.plan(LocalObjects(data), LocalObjects(data), data)
    assert f"Copied {len(plan.items)} object(s); every object read back and checked" in out
    [record] = (data / "migrations").iterdir()
    manifest = json.loads(record.read_text(encoding="utf-8"))
    assert manifest["copied"] == len(manifest["objects"]) == len(plan.items)
    assert manifest["problems"] == []
    # Copied once only: again, it stops; resumed, everything is there already.
    assert main(["storage", "migrate", "--data", str(data), "--yes"]) == 1
    assert "already holds" in capsys.readouterr().err
    assert main(["storage", "migrate", "--data", str(data), "--yes", "--resume"]) == 0
    assert f"Copied 0 object(s), {len(plan.items)} already there" in capsys.readouterr().out

    # The app's accounts came along: the command line sees them on the hosted stores.
    assert main(["user", "list", "--store", "hosted"]) == 0
    assert "olive" in capsys.readouterr().out

    back = tmp_path / "back"
    assert main(["storage", "export", "--to", str(back)]) == 0
    assert f"Copied {len(plan.items)} object(s)" in capsys.readouterr().out
    assert main(["storage", "export", "--to", str(back)]) == 1
    assert "is not empty" in capsys.readouterr().err
    skipped = dict(plan.skipped)
    before = {
        k: v
        for k, v in _files(data).items()
        if k not in NOT_COPIED
        and k not in skipped
        and not k.startswith(("auth/sessions/", "migrations/"))
    }
    after = {k: v for k, v in _files(back).items() if not k.startswith("migrations/")}
    assert sorted(after) == sorted(before)
    assert after == before  # every byte
