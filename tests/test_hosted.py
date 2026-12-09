"""The hosted stores (M10d): their configuration (always tested), and what PostgreSQL itself
enforces, with two roles and with one (on the hosted test stack, ``tests/hosted_env.py``)."""

from __future__ import annotations

import ssl
import subprocess
import sys

import pytest

from buildmetric.app import hosted
from buildmetric.app.hosted import (
    TRIGGERS,
    HostedConfig,
    HostedConfigError,
    connection_params,
    describe_url,
    store_mode,
)

URL = "postgresql://bm_app:s3cr%40t@db.example.com:6543/bm?sslmode=require"
ENV = {
    "BUILDMETRIC_DATABASE_URL": URL,
    "BUILDMETRIC_S3_ENDPOINT": "https://account.r2.example.com",
    "BUILDMETRIC_S3_BUCKET": "bm-files",
    "BUILDMETRIC_S3_ACCESS_KEY_ID": "key-id",
    "BUILDMETRIC_S3_SECRET_ACCESS_KEY": "very-secret-key",
}


# -- configuration: no database needed ------------------------------------------------------------


def test_the_store_is_chosen_only_as_told():
    assert store_mode(None, {}) == "local"
    assert store_mode(None, {"BUILDMETRIC_STORE": "hosted"}) == "hosted"
    assert store_mode("local", {"BUILDMETRIC_STORE": "hosted"}) == "local"
    # A DATABASE_URL meant for something else never switches BuildMetric over.
    assert store_mode(None, {"DATABASE_URL": "postgresql://x@y/z"}) == "local"
    with pytest.raises(HostedConfigError, match="'local' or 'hosted'"):
        store_mode("cloud", {})


def test_the_hosted_settings_name_what_is_missing_and_never_show_a_secret():
    with pytest.raises(HostedConfigError) as missing:
        HostedConfig.from_env({"BUILDMETRIC_DATABASE_URL": URL})
    assert "BUILDMETRIC_S3_BUCKET" in str(missing.value)
    assert "BUILDMETRIC_DATABASE_URL" not in str(missing.value)
    config = HostedConfig.from_env(ENV)
    assert (config.schema, config.s3_region, config.s3_prefix) == ("buildmetric", "auto", "")
    shown = config.describe() + repr(config)
    assert "s3cr" not in shown and "very-secret-key" not in shown
    assert "bm_app@db.example.com:6543/bm" in config.describe()
    assert describe_url(URL) == "bm_app@db.example.com:6543/bm"
    for name, value, problem in (
        ("BUILDMETRIC_DATABASE_SCHEMA", "Bad-Name", "not a schema name"),
        ("BUILDMETRIC_S3_PREFIX", "../x", "not a valid object key"),
        ("BUILDMETRIC_S3_ENDPOINT", "http://files.example.com", "must be https"),
        ("BUILDMETRIC_S3_ENDPOINT", "files.example.com", "not an http"),
    ):
        with pytest.raises(ValueError, match=problem):
            HostedConfig.from_env({**ENV, name: value})
    # Plain http only for a server on this computer (the test stack).
    assert HostedConfig.from_env({**ENV, "BUILDMETRIC_S3_ENDPOINT": "http://127.0.0.1:58333"})


def test_database_urls_always_check_the_certificate_unless_tls_is_turned_off():
    params = connection_params(URL)
    assert (params["user"], params["password"], params["host"], params["port"]) == (
        "bm_app",
        "s3cr@t",
        "db.example.com",
        6543,
    )
    assert params["database"] == "bm" and params["application_name"] == "buildmetric"
    # require, verify-ca, verify-full, or none given: TLS, certificate and name checked.
    for mode in ("require", "verify-ca", "verify-full", None):
        url = URL.split("?")[0] + (f"?sslmode={mode}" if mode else "")
        context = connection_params(url)["ssl_context"]
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    # Turned off only when written; never "prefer" (pg8000's own default would fall back).
    assert connection_params(URL.replace("require", "disable"))["ssl_context"] is False
    for mode in ("prefer", "allow", "nonsense"):
        with pytest.raises(HostedConfigError, match="sslmode"):
            connection_params(URL.replace("require", mode))
    # A managed database's own string (channel binding) is taken; an unknown parameter is not.
    assert connection_params(URL + "&channel_binding=require")
    with pytest.raises(HostedConfigError, match="options"):
        connection_params(URL + "&options=-c%20search_path%3Dx")
    with pytest.raises(HostedConfigError, match="channel_binding=require needs TLS"):
        connection_params(URL.replace("require", "disable") + "&channel_binding=require")
    for bad in ("mysql://u@h/d", "postgresql://h/d", "postgresql://u@h:port/d"):
        with pytest.raises(HostedConfigError):
            connection_params(bad)


def test_the_app_never_loads_the_hosted_libraries_unless_asked():
    """The default install has no pg8000 or boto3; the app and the command line run without
    them, importing them only when a hosted store is opened."""
    code = (
        "import sys, buildmetric.cli, buildmetric.app.api, buildmetric.app.hosted;"
        "print(sorted(m for m in ('pg8000', 'boto3', 'botocore') if m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


# -- PostgreSQL itself refuses: with two roles and with one ---------------------------------------


def _error(db, sql: str, **params) -> str:
    from pg8000.native import DatabaseError

    with pytest.raises(DatabaseError) as raised:
        db.run(sql, **params)
    return str(raised.value)


@pytest.fixture(params=["two roles", "one role"])
def schema(request, hosted_stack):
    """(the app's database, the owner's, the schema) with an audit log and a baseline in it."""
    one = request.param == "one role"
    db, name = hosted_stack.schema(one_role=one)
    owner = hosted_stack.single if one else hosted_stack.owner
    objects = hosted.PostgresObjects(db, name)
    objects.append("projects/p1/audit.jsonl", b"one\n")
    assert objects.create("projects/p1/baselines/b1.json", b"frozen")
    objects.put("projects/p1/model.yaml", b"m")
    return db, owner, name


def test_the_database_refuses_to_change_an_audit_line_or_a_baseline(schema):
    db, owner, s = schema
    # Even the role that owns the tables: the triggers refuse (the one guard with one role).
    for who in (owner, db):
        for sql in (
            f'UPDATE "{s}".bm_lines SET data = :d',
            f'DELETE FROM "{s}".bm_lines',
            f'TRUNCATE "{s}".bm_lines',
            f"UPDATE \"{s}\".bm_objects SET data = :d WHERE key LIKE '%baselines%'",
            f"DELETE FROM \"{s}\".bm_objects WHERE key LIKE '%baselines%'",
            f'TRUNCATE "{s}".bm_objects',
        ):
            params = {"d": b"x"} if ":d" in sql else {}
            message = _error(who, sql, **params)
            if who is owner:  # the owner has every privilege: the trigger refused
                assert "BuildMetric" in message, (sql, message)
            else:
                assert "BuildMetric" in message or "permission denied" in message, (sql, message)
    # Renaming a record into a baseline, or an audit log into a record, is refused too.
    for sql in (
        f"UPDATE \"{s}\".bm_objects SET key = 'projects/p1/baselines/b2.json' "
        "WHERE key = 'projects/p1/model.yaml'",
        f"INSERT INTO \"{s}\".bm_objects (key, data) VALUES ('auth/audit.jsonl', :d)",
        f"INSERT INTO \"{s}\".bm_lines (key, data) VALUES ('projects/p1/model.yaml', :d)",
        f"INSERT INTO \"{s}\".bm_objects (key, data) VALUES ('../outside', :d)",
    ):
        params = {"d": b"x"} if ":d" in sql else {}
        _error(owner, sql, **params)
    objects = hosted.PostgresObjects(db, s)
    assert objects.get("projects/p1/audit.jsonl") == b"one\n"
    assert objects.get("projects/p1/baselines/b1.json") == b"frozen"
    assert objects.get("projects/p1/model.yaml") == b"m"


def test_with_two_roles_the_app_cannot_change_a_line_or_drop_a_trigger(hosted_stack):
    db, s = hosted_stack.schema()
    for sql in (
        f'UPDATE "{s}".bm_lines SET data = data',
        f'DELETE FROM "{s}".bm_lines',
        f'TRUNCATE "{s}".bm_lines',
        f'TRUNCATE "{s}".bm_objects',
        f'DROP TRIGGER bm_lines_only_grow ON "{s}".bm_lines',
        f'ALTER TABLE "{s}".bm_lines DISABLE TRIGGER ALL',
        f'CREATE TABLE "{s}".other (n int)',
    ):
        message = _error(db, sql)
        assert "permission denied" in message or "must be owner" in message, (sql, message)
    status = hosted.schema_status(db, s)
    assert status["version"] == hosted.SCHEMA_VERSION
    assert (status["one_role"], status["app_may_change_lines"]) == (False, [])
    assert status["triggers"] == dict.fromkeys(TRIGGERS, True)


def test_with_one_role_the_schema_works_and_says_so(hosted_stack):
    db, s = hosted_stack.schema(one_role=True)
    status = hosted.schema_status(db, s)
    assert status["one_role"] is True
    assert set(status["app_may_change_lines"]) == {"UPDATE", "DELETE", "TRUNCATE"}
    assert status["triggers"] == dict.fromkeys(TRIGGERS, True)


def test_init_again_changes_nothing_and_refuses_what_it_cannot_do(hosted_stack):
    owner, single = hosted_stack.owner, hosted_stack.single
    db, s = hosted_stack.schema()
    objects = hosted.PostgresObjects(db, s)
    objects.append("auth/audit.jsonl", b"kept\n")
    assert hosted.init_schema(owner, s, app_role=hosted_stack.app_role).startswith(
        f"schema {s} up to date"
    )
    assert objects.get("auth/audit.jsonl") == b"kept\n"
    with pytest.raises(HostedConfigError, match="leave the app role out"):
        hosted.init_schema(owner, s, app_role="buildmetric_owner")
    with pytest.raises(HostedConfigError, match="no role"):
        hosted.init_schema(owner, s, app_role="nobody_here")
    # A later BuildMetric's schema is never touched, nor used.
    owner.run(f'UPDATE "{s}".bm_schema SET version = 2')
    with pytest.raises(HostedConfigError, match="later BuildMetric"):
        hosted.init_schema(owner, s)
    with pytest.raises(HostedConfigError, match="version 2"):
        hosted.check_schema(db, s)
    with pytest.raises(HostedConfigError, match="storage init"):
        hosted.check_schema(single, "bm_never_made")


def test_a_connection_lost_while_idle_is_replaced(hosted_stack):
    from pg8000.native import InterfaceError

    from tests.hosted_env import SINGLE, settings

    url = settings(read_file=True)[SINGLE]
    checked = hosted.Database(url, size=1, idle_check_s=0)
    pid = checked.run("SELECT pg_backend_pid()")[0][0]
    hosted_stack.single.run("SELECT pg_terminate_backend(:p)", p=pid)
    # Checked before use (idle longer than idle_check_s): replaced, the statement runs once.
    assert checked.run("SELECT pg_backend_pid()")[0][0] != pid
    # Not checked: the statement fails, never sent again; the next one gets a new connection.
    unchecked = hosted.Database(url, size=1, idle_check_s=3600)
    pid = unchecked.run("SELECT pg_backend_pid()")[0][0]
    hosted_stack.single.run("SELECT pg_terminate_backend(:p)", p=pid)
    with pytest.raises((InterfaceError, OSError)):
        unchecked.run("SELECT 1")
    assert unchecked.run("SELECT 1") == [[1]]
    checked.close()
    unchecked.close()


def test_the_test_bucket_refuses_anonymous_reads(hosted_stack):
    objects = hosted_stack.s3()
    objects.put("projects/p1/drawings/d1.pdf", b"%PDF synthetic")
    key = objects.prefix + "projects/p1/drawings/d1.pdf"
    assert hosted.anonymous_read_refused(hosted_stack.bucket, key)


def test_hosted_store_opens_only_an_initialised_schema(hosted_stack, monkeypatch):
    from tests.hosted_env import APP, settings

    values = settings(read_file=True)
    _, s = hosted_stack.schema()
    env = {
        "BUILDMETRIC_STORE": "hosted",
        "BUILDMETRIC_DATABASE_URL": values[APP],
        "BUILDMETRIC_DATABASE_SCHEMA": s,
        "BUILDMETRIC_S3_ENDPOINT": values["BUILDMETRIC_TEST_S3_ENDPOINT"],
        "BUILDMETRIC_S3_BUCKET": values["BUILDMETRIC_TEST_S3_BUCKET"],
        "BUILDMETRIC_S3_ACCESS_KEY_ID": values["BUILDMETRIC_TEST_S3_ACCESS_KEY_ID"],
        "BUILDMETRIC_S3_SECRET_ACCESS_KEY": values["BUILDMETRIC_TEST_S3_SECRET_ACCESS_KEY"],
        "BUILDMETRIC_S3_PREFIX": hosted_stack.s3().prefix.rstrip("/"),
        "BUILDMETRIC_S3_REGION": "us-east-1",
    }
    store, where = hosted.open_store(None, env=env)
    assert f"schema {s}" in where and "synthetic" not in where
    pid = store.create_project("Synthetic hosted")["id"]
    store.audit(pid, "project created")
    assert [m["id"] for m in store.list_projects()] == [pid]
    with pytest.raises(HostedConfigError, match="storage init"):
        hosted.open_store(None, env={**env, "BUILDMETRIC_DATABASE_SCHEMA": "bm_never_made"})
