"""App changes for hosted/container deployment (M10f-1): initial-owner bootstrap, demo banner,
health/readiness routes, JSON request logs, pre-parse upload cap, security headers, PORT fallback,
and suffix host matching. Synthetic data only."""

from __future__ import annotations

import asyncio
import json
import os

import pytest
from fastapi.testclient import TestClient

from buildmetric import cli
from buildmetric.app import auth, create_app
from buildmetric.app.hosted import (
    Bucket,
    HostedConfig,
    PostgresObjects,
    S3Objects,
    is_pooled_database_url,
)
from buildmetric.app.store import Store
from tests.drawing_builder import build_floor_plan

PASSWORD = "a long synthetic bootstrap password"


@pytest.fixture
def clean_env(monkeypatch):
    """Clears BUILDMETRIC_* (except BUILDMETRIC_TEST_*) and PORT for deterministic CLI tests."""
    for name in list(os.environ):
        if name.startswith("BUILDMETRIC_") and not name.startswith("BUILDMETRIC_TEST_"):
            monkeypatch.delenv(name)
    monkeypatch.delenv("PORT", raising=False)

    def use(values: dict[str, str]) -> None:
        for name, value in values.items():
            monkeypatch.setenv(name, value)

    return use


# -- bootstrap owner ---------------------------------------------------------------------------


def test_bootstrap_owner_from_password_and_file_is_idempotent(tmp_path, clean_env):
    data = tmp_path / "data"
    accounts = auth.Accounts(Store(data).docs)
    clean_env(
        {
            "BUILDMETRIC_BOOTSTRAP_OWNER": "Olive",
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD": PASSWORD,
        }
    )
    assert auth.bootstrap_owner_from_env(accounts) == "olive"
    owner = accounts.user("olive")
    assert owner is not None and owner["role"] == "owner" and owner["active"]
    assert owner["created_by"] == "(bootstrap)"
    assert accounts.check_password("olive", PASSWORD) is not None

    # Restart with the env var still set: never overwrites the existing owner.
    clean_env(
        {
            "BUILDMETRIC_BOOTSTRAP_OWNER": "olive",
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD": "completely different password",
        }
    )
    assert auth.bootstrap_owner_from_env(accounts) is None
    assert accounts.check_password("olive", PASSWORD) is not None

    # Another active owner already exists on restart: clean no-op, adds nobody new.
    clean_env(
        {
            "BUILDMETRIC_BOOTSTRAP_OWNER": "second.owner",
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD": PASSWORD,
        }
    )
    assert auth.bootstrap_owner_from_env(accounts) is None
    assert accounts.user("second.owner") is None

    # Password file preserves internal spaces and strips only trailing CR/LF.
    data2 = tmp_path / "data2"
    accounts2 = auth.Accounts(Store(data2).docs)
    pw_file = tmp_path / "secret.txt"
    pw_file.write_bytes(b"  synthetic passphrase with spaces \r\n")
    os.environ.pop("BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD", None)
    clean_env(
        {
            "BUILDMETRIC_BOOTSTRAP_OWNER": "admin1",
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD_FILE": str(pw_file),
        }
    )
    assert auth.bootstrap_owner_from_env(accounts2) == "admin1"
    assert accounts2.check_password("admin1", "  synthetic passphrase with spaces ") is not None
    log = (data / "auth" / "audit.jsonl").read_text(encoding="utf-8")
    assert PASSWORD not in log and '"by": "(bootstrap)"' in log


def test_bootstrap_owner_refuses_conflicts_and_bad_settings(
    tmp_path, clean_env, capsys, monkeypatch
):
    import uvicorn

    started = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: started.append((app, kw)))
    data = tmp_path / "data"
    accounts = auth.Accounts(Store(data).docs)
    accounts.add_user("esha", name="Esha", role="estimator", password=PASSWORD, by="test")

    # Existing non-owner refuses to start (never promoted).
    clean_env(
        {
            "BUILDMETRIC_BOOTSTRAP_OWNER": "esha",
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD": PASSWORD,
        }
    )
    code = cli.main(["serve", "--auth", "--no-browser", "--data", str(data)])
    assert code == cli.EXIT_INPUT_ERROR
    err = capsys.readouterr().err
    assert "already exists as active estimator" in err and PASSWORD not in err and not started

    # Disabled owner refuses to start too.
    accounts.add_user("old_owner", name="Old", role="owner", password=PASSWORD, by="test")
    accounts.add_user("temp_owner", name="Temp", role="owner", password=PASSWORD, by="test")
    accounts.update_user("old_owner", by="test", active=False)
    clean_env(
        {
            "BUILDMETRIC_BOOTSTRAP_OWNER": "old_owner",
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD": PASSWORD,
        }
    )
    with pytest.raises(auth.AuthError, match="disabled owner"):
        auth.bootstrap_owner_from_env(accounts)

    # Both password and file fails cleanly; missing password on empty store fails cleanly.
    data2 = tmp_path / "data2"
    clean_env(
        {
            "BUILDMETRIC_BOOTSTRAP_OWNER": "olive",
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD": PASSWORD,
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD_FILE": str(tmp_path / "missing"),
        }
    )
    code = cli.main(["serve", "--auth", "--no-browser", "--data", str(data2)])
    assert code == cli.EXIT_INPUT_ERROR and "not both" in capsys.readouterr().err

    os.environ.pop("BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD", None)
    clean_env({"BUILDMETRIC_BOOTSTRAP_OWNER": "olive"})
    os.environ.pop("BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD_FILE", None)
    code = cli.main(["serve", "--auth", "--no-browser", "--data", str(data2)])
    assert code == cli.EXIT_INPUT_ERROR
    assert "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD" in capsys.readouterr().err

    # A password still holding the published example's placeholder is refused (audit
    # 2026-12-10: deploy/demo/.env.example is public, so that would be a known owner password),
    # from the variable or from a file, without echoing it; nobody is created.
    for placeholder in ("REPLACE_WITH_LONG_PASSPHRASE", "my REPLACE_ME passphrase"):
        clean_env(
            {
                "BUILDMETRIC_BOOTSTRAP_OWNER": "olive",
                "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD": placeholder,
            }
        )
        code = cli.main(["serve", "--auth", "--no-browser", "--data", str(data2)])
        err = capsys.readouterr().err
        assert code == cli.EXIT_INPUT_ERROR and "placeholder" in err and placeholder not in err
    os.environ.pop("BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD", None)
    pw_file = tmp_path / "placeholder.txt"
    pw_file.write_text("REPLACE_WITH_LONG_PASSPHRASE\n", encoding="utf-8")
    clean_env(
        {
            "BUILDMETRIC_BOOTSTRAP_OWNER": "olive",
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD_FILE": str(pw_file),
        }
    )
    with pytest.raises(auth.AuthError, match="placeholder"):
        auth.bootstrap_owner_from_env(auth.Accounts(Store(data2).docs))
    os.environ.pop("BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD_FILE", None)
    assert auth.Accounts(Store(data2).docs).user("olive") is None and not started

    # Valid bootstrap succeeds through `serve --auth` without printing the secret.
    clean_env(
        {
            "BUILDMETRIC_BOOTSTRAP_OWNER": "olive",
            "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD": PASSWORD,
            "PORT": "9123",
            "BUILDMETRIC_MAX_UPLOAD_MB": "90",
            "BUILDMETRIC_AI": "off",
            "BUILDMETRIC_DEMO_BANNER": "Demo only — synthetic drawings",
        }
    )
    code = cli.main(["serve", "--auth", "--no-browser", "--data", str(data2)])
    io_out = capsys.readouterr()
    assert code == cli.EXIT_OK
    assert PASSWORD not in io_out.out and PASSWORD not in io_out.err
    assert "Initial owner olive created (bootstrap)" in io_out.out
    app, opts = started[-1]
    assert opts["port"] == 9123
    assert app.state.max_upload_mb == 90
    assert app.state.ai_enabled is False
    assert app.state.demo_banner == "Demo only — synthetic drawings"


# -- health, readiness, headers and request log ------------------------------------------------


def test_health_and_readiness_routes(tmp_path):
    store = Store(tmp_path / "data")
    app = create_app(tmp_path / "data", store=store, auth=True, hosts=["bm.example.org"])

    # Probe arrives with pod IP Host header that allowed_hosts does not list.
    probe = TestClient(app, base_url="http://10.0.0.5:8765")
    assert probe.get("/healthz").json() == {"ok": True}
    assert probe.get("/readyz").json() == {"ok": True}
    assert probe.get("/api/about").status_code == 400  # non-health route still requires Host

    # Broken/unready store: /healthz stays 200 (never calls ready), /readyz gives bare 503.
    calls = []

    def boom():
        calls.append("ready")
        raise RuntimeError("secret-db-password@internal-host failed")

    store.ready = boom  # type: ignore[method-assign]
    assert probe.get("/healthz").status_code == 200
    assert calls == []
    bad = probe.get("/readyz")
    assert bad.status_code == 503 and bad.text == ""
    assert "secret-db-password" not in bad.text


def test_readyz_against_hosted_stores(hosted_stack, tmp_path):
    store = hosted_stack.store()
    app = create_app(tmp_path / "data", store=store, auth=True, hosts=["bm.example.org"])
    client = TestClient(app, base_url="http://10.42.0.9:8765")
    assert client.get("/readyz").status_code == 200

    # Missing bucket gives bare 503.
    missing_bucket = Bucket(
        endpoint=hosted_stack.bucket.endpoint,
        name="no-such-buildmetric-bucket-000",
        key_id=hosted_stack.values["BUILDMETRIC_TEST_S3_ACCESS_KEY_ID"],
        secret=hosted_stack.values["BUILDMETRIC_TEST_S3_SECRET_ACCESS_KEY"],
        region="us-east-1",
    )
    bad_store = Store(docs=store.docs, blobs=S3Objects(missing_bucket, "x"))
    bad_app = create_app(tmp_path / "d2", store=bad_store, auth=True)
    assert TestClient(bad_app).get("/readyz").status_code == 503

    # Wrong/uninitialized schema gives bare 503.
    bad_db = PostgresObjects(hosted_stack.owner, "nonexistent_schema_99")
    bad_db_app = create_app(tmp_path / "d3", store=Store(docs=bad_db, blobs=store.blobs), auth=True)
    assert TestClient(bad_db_app).get("/readyz").status_code == 503


def test_security_headers_and_clean_json_request_logs(tmp_path):
    logs: list[dict[str, object]] = []
    app = create_app(tmp_path / "data", auth=True, request_log=logs.append)
    app.state.accounts.add_user("olive", name="Olive", role="owner", password=PASSWORD, by="test")

    plain = TestClient(app, base_url="http://localhost:8765")
    r_home = plain.get("/?token=secret-query-value")
    assert r_home.status_code == 200
    assert r_home.headers["x-content-type-options"] == "nosniff"
    assert r_home.headers["x-frame-options"] == "DENY"
    assert r_home.headers["referrer-policy"] == "no-referrer"
    csp = r_home.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "style-src-attr 'unsafe-inline'" in csp
    assert "img-src 'self' data:" in csp
    assert "frame-ancestors 'none'" in csp
    assert "strict-transport-security" not in r_home.headers

    # Over HTTPS (or behind proxy forwarding HTTPS), HSTS is sent; refused requests are logged too.
    https = TestClient(app, base_url="https://localhost:8765")
    assert https.get("/api/projects").status_code == 401
    ok = https.post("/api/auth/login", json={"login": "olive", "password": PASSWORD})
    assert ok.status_code == 200
    r_projects = https.get("/api/projects?filter=secret-qs")
    assert r_projects.status_code == 200
    assert r_projects.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"

    assert len(logs) == 4
    assert logs[0]["path"] == "/" and logs[0]["user"] == "-" and logs[0]["status"] == 200
    assert logs[1]["path"] == "/api/projects" and logs[1]["status"] == 401
    assert logs[3]["path"] == "/api/projects" and logs[3]["user"] == "olive"
    dumped = json.dumps(logs)
    assert "secret-query-value" not in dumped
    assert "secret-qs" not in dumped
    assert PASSWORD not in dumped


# -- suffix host matching, upload limit, AI off, demo banner and pooler check ------------------


def test_suffix_allowed_hosts_and_validation(tmp_path):
    app = create_app(tmp_path / "data", auth=True, hosts=["*.trycloudflare.com"])
    for good in ("https://blue-lake-42.trycloudflare.com", "https://sub.demo.trycloudflare.com"):
        assert TestClient(app, base_url=good).get("/api/about").status_code == 200, good
    for bad in (
        "https://badtrycloudflare.com",
        "https://trycloudflare.com",
        "https://evil.example.org",
    ):
        assert TestClient(app, base_url=bad).get("/api/about").status_code == 400, bad

    class DummyAccounts:
        def active_owners(self):
            return ["olive"]

    assert (
        auth.serve_problems(
            "0.0.0.0",
            required=True,
            accounts=DummyAccounts(),  # type: ignore[arg-type]
            allowed_hosts=frozenset({".trycloudflare.com"}),
        )
        == []
    )
    for bad_pattern in ("*", "*.", ".com", "foo.*.com"):
        assert auth.serve_problems(
            "0.0.0.0",
            required=True,
            accounts=DummyAccounts(),  # type: ignore[arg-type]
            allowed_hosts=frozenset({bad_pattern}),
        ), bad_pattern


def test_preparse_upload_cap_and_ai_disabled_and_banner(tmp_path):
    app = create_app(
        tmp_path / "data",
        max_upload_mb=1,
        demo_banner="Synthetic demo banner — no real drawings",
        ai_enabled=False,
    )
    client = TestClient(app)
    session = client.get("/api/auth/session").json()
    assert session == {
        "auth": "off",
        "demo_banner": "Synthetic demo banner — no real drawings",
    }
    info = client.get("/api/info").json()
    assert info["max_upload_mb"] == 1 and info["ai_enabled"] is False
    assert client.get("/api/settings").json()["ai"]["enabled"] is False

    pid = client.post("/api/projects", json={"name": "Cap Test"}).json()["id"]
    # AI routes refused cleanly when turned off.
    assert client.put("/api/settings", json={"model": "x"}).status_code == 403
    assert client.post("/api/settings/test").status_code == 403
    assert client.post(f"/api/projects/{pid}/ai/boq", json={}).status_code == 403
    assert client.post(f"/api/projects/{pid}/ai/finishes").status_code == 403
    assert client.put(f"/api/projects/{pid}/ai/consent", json={"allowed": True}).status_code == 403
    assert client.post(f"/api/projects/{pid}/ai/prepare").status_code == 403
    assert client.get(f"/api/projects/{pid}/ai").json()["enabled"] is False

    # Content-Length exceeding cap + headroom gets 413 before multipart parses an invalid body.
    huge_header = client.post(
        f"/api/projects/{pid}/drawings",
        content=b"not-valid-multipart-and-short",
        headers={
            "content-type": "multipart/form-data; boundary=abc",
            "content-length": str(2 * 1024 * 1024),
        },
    )
    assert huge_header.status_code == 413 and "1 MB" in huge_header.json()["detail"]

    # Streamed chunked upload without Content-Length is refused once > 1 MB + headroom arrives.
    from buildmetric.app.api import BodyLimitMiddleware

    async def stream_too_large():
        chunks = iter(
            [
                {"type": "http.request", "body": b"a" * (600 * 1024), "more_body": True},
                {"type": "http.request", "body": b"b" * (600 * 1024), "more_body": False},
            ]
        )
        sent = []

        async def downstream(_scope, receive, _send):
            while True:
                msg = await receive()
                if not msg.get("more_body"):
                    break
            raise AssertionError("multipart parser should not reach end of oversized stream")

        async def receive():
            return next(chunks)

        async def send(msg):
            sent.append(msg)

        mw = BodyLimitMiddleware(downstream, max_upload_mb=1)
        await mw({"type": "http", "method": "POST", "headers": []}, receive, send)
        return sent

    sent = asyncio.run(stream_too_large())
    assert sent[0]["status"] == 413 and b"1 MB" in sent[1]["body"]

    # File just over 1 MB (within headroom) still fails with 413 naming "1 MB", never "200 MB".
    slightly_over = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("big.pdf", b"%PDF" + b"0" * (1024 * 1024), "application/pdf")},
    )
    assert slightly_over.status_code == 413 and "1 MB" in slightly_over.json()["detail"]

    # Small valid PDF succeeds.
    pdf = build_floor_plan(tmp_path / "plan.pdf")
    ok = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("plan.pdf", pdf.read_bytes(), "application/pdf")},
    )
    assert ok.status_code == 201


def test_pooled_database_url_detection_and_warning(monkeypatch):
    assert is_pooled_database_url(
        "postgresql://user:pw@ep-calm-pond-1234-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    )
    assert not is_pooled_database_url(
        "postgresql://user:pw@ep-calm-pond-1234.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    )
    from buildmetric.app import hosted

    class DummyDb:
        def __init__(self, *a, **kw):
            pass

        def close(self):
            pass

    class DummyBucket:
        def exists(self):
            return False

    cfg = HostedConfig(
        database_url="postgresql://app:pw@ep-calm-pooler.aws.neon.tech/neondb?sslmode=require",
        s3_endpoint="https://example.r2.cloudflarestorage.com",
        s3_bucket="b",
        s3_key_id="k",
        s3_secret="s",
    )
    cfg.check()
    monkeypatch.setattr(hosted, "Database", DummyDb)
    monkeypatch.setattr(
        hosted,
        "schema_status",
        lambda _db, _s: {"version": None, "owner": None, "role": None, "triggers": {}},
    )
    monkeypatch.setattr(hosted.Bucket, "from_config", staticmethod(lambda _c: DummyBucket()))
    found, _ = hosted.check_stores(cfg)
    assert any("connection pooler (-pooler)" in line for line in found)


def test_optional_source_url_for_agpl_about_page(tmp_path, monkeypatch):
    monkeypatch.delenv("BUILDMETRIC_SOURCE_URL", raising=False)
    plain = TestClient(create_app(tmp_path / "d1"))
    assert "source_url" not in plain.get("/api/about").json()

    monkeypatch.setenv("BUILDMETRIC_SOURCE_URL", "https://example.org/buildmetric-src")
    with_src = TestClient(create_app(tmp_path / "d2"))
    assert with_src.get("/api/about").json()["source_url"] == "https://example.org/buildmetric-src"

    monkeypatch.setenv("BUILDMETRIC_SOURCE_URL", "javascript:alert(1)")
    with pytest.raises(ValueError, match="BUILDMETRIC_SOURCE_URL"):
        create_app(tmp_path / "d3")


def test_serve_refuses_a_bad_source_url_cleanly(tmp_path, clean_env, capsys, monkeypatch):
    """Audit 2026-12-10: create_app raised the ValueError after `serve` had checked its other
    settings, so a bad BUILDMETRIC_SOURCE_URL ended in a traceback. Now a one-line error."""
    import uvicorn

    started = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: started.append(app))
    clean_env({"BUILDMETRIC_SOURCE_URL": "ftp://example.org/src"})
    code = cli.main(["serve", "--no-browser", "--data", str(tmp_path / "data")])
    err = capsys.readouterr().err
    assert code == cli.EXIT_INPUT_ERROR and not started
    assert err.strip() == "error: BUILDMETRIC_SOURCE_URL must be an http:// or https:// URL"
    assert not (tmp_path / "data").exists()  # refused before the store is opened


def test_a_streamed_body_over_the_limit_gets_413_through_the_whole_app(tmp_path):
    """Audit 2026-12-10: a body without Content-Length (chunked) that passed the limit was cut
    off, but FastAPI turned the middleware's error into a 400 "There was an error parsing the
    body". Through the real app (middleware, FastAPI form parsing, route) it is now the 413
    that a Content-Length over the limit gets."""
    client = TestClient(create_app(tmp_path / "data", max_upload_mb=1))
    pid = client.post("/api/projects", json={"name": "Chunked"}).json()["id"]
    boundary = "bmchunkedtest"
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="big.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n%PDF"
    ).encode()

    def body(chunks: int):
        yield head
        for _ in range(chunks):  # 100 KiB each
            yield b"0" * (100 * 1024)
        yield f"\r\n--{boundary}--\r\n".encode()

    headers = {"content-type": f"multipart/form-data; boundary={boundary}"}
    # 1.2 MB > 1 MB + 64 KiB of headroom.
    resp = client.post(f"/api/projects/{pid}/drawings", content=body(12), headers=headers)
    assert "content-length" not in {k.lower() for k in resp.request.headers}
    assert resp.status_code == 413
    assert resp.json() == {"detail": "File larger than 1 MB."}
    assert client.get(f"/api/projects/{pid}").json()["meta"].get("drawings", []) == []

    # Under the limit, the same streamed form reaches the route (which then reads the file:
    # not a real PDF, so a 400 from the reader, not from the body limit).
    resp = client.post(f"/api/projects/{pid}/drawings", content=body(2), headers=headers)
    assert resp.status_code == 400 and "larger than" not in resp.text
