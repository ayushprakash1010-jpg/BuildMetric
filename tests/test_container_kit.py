"""Deployment kit checks (M10f-2): allow-list .dockerignore, hardened Dockerfile and Compose,
placeholder-only .env.example, and an opt-in Docker build + live smoke test on the hosted test
stack (`BUILDMETRIC_TEST_CONTAINER=1`)."""

from __future__ import annotations

import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from tests import hosted_env
from tests.drawing_builder import build_floor_plan

ROOT = Path(__file__).resolve().parents[1]
KIT_DIR = ROOT / "deploy" / "demo"


def _run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=check)


# -- always-on structural checks ---------------------------------------------------------------


def test_dockerignore_is_an_allow_list_excluding_private_and_local_files():
    raw = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    lines = [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines[0] == "*", ".dockerignore must start with `*` (allow-list only)"
    for required in ("!src", "!src/**", "!pyproject.toml", "!uv.lock", "!LICENSE", "!LICENSING.md"):
        assert required in lines, required
    for sensitive in ("!data", "!benchmarks", "!.env", "!tests", "!out"):
        assert all(not line.startswith(sensitive) for line in lines), sensitive


def test_dockerfile_and_compose_hardening_and_env_example():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim-bookworm AS builder" in dockerfile
    assert "ghcr.io/astral-sh/uv:0.11.16" in dockerfile
    assert "uv sync --frozen --no-dev --extra hosted" in dockerfile
    assert "buildmetric.licences --write" in dockerfile
    assert "ARG INSTALL_OCR=0" in dockerfile
    assert "USER 10001:10001" in dockerfile
    assert "/healthz" in dockerfile
    assert "/readyz" not in dockerfile  # /readyz would keep Neon compute awake every 30 s
    assert "--store" in dockerfile and "hosted" in dockerfile and "--auth" in dockerfile

    compose = yaml.safe_load((KIT_DIR / "compose.yaml").read_text(encoding="utf-8"))
    app = compose["services"]["app"]
    assert "ports" not in app, "app port must stay internal behind cloudflared"
    assert app["read_only"] is True
    assert any(t.startswith("/tmp:") and "noexec" in t for t in app["tmpfs"])
    assert app["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in app["security_opt"]
    assert app.get("mem_limit")

    for svc_name in ("tunnel-quick", "tunnel-named"):
        svc = compose["services"][svc_name]
        assert re.fullmatch(r"cloudflare/cloudflared:\d+\.\d+\.\d+", svc["image"]), svc["image"]
        assert svc["read_only"] is True and svc["cap_drop"] == ["ALL"]

    env_example = (KIT_DIR / ".env.example").read_text(encoding="utf-8")
    assert "REPLACE_" in env_example
    # The bootstrap password is blank (audit 2026-12-10): a placeholder copied unchanged would be
    # a known owner password; the app refuses a blank one and any containing "REPLACE".
    settings = dict(
        line.split("=", 1)
        for line in env_example.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )
    assert settings["BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD"] == ""
    assert "BUILDMETRIC_DATABASE_URL=" in env_example
    assert "BUILDMETRIC_ALLOWED_HOSTS=.trycloudflare.com" in env_example
    assert "AIza" not in env_example
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "!.env.example" in gitignore


# -- opt-in live Docker build + smoke test -----------------------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _http(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, data
    finally:
        conn.close()


def _multipart(
    field_name: str, filename: str, content: bytes, content_type: str
) -> tuple[str, bytes]:
    boundary = f"----bm-{secrets.token_hex(8)}"
    disp = f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
    body = b"".join(
        [
            f"--{boundary}\r\n".encode("ascii"),
            disp.encode(),
            f"Content-Type: {content_type}\r\n\r\n".encode("ascii"),
            content,
            f"\r\n--{boundary}--\r\n".encode("ascii"),
        ]
    )
    return f"multipart/form-data; boundary={boundary}", body


@pytest.mark.skipif(
    os.environ.get("BUILDMETRIC_TEST_CONTAINER") != "1",
    reason="opt-in container build & smoke test: set BUILDMETRIC_TEST_CONTAINER=1",
)
def test_container_build_and_hardened_smoke_run(tmp_path):
    values = hosted_env.settings(read_file=True)
    if values is None or not hosted_env.extra_installed():
        pytest.skip("hosted test stack required (deploy/hosted-test/compose.yaml)")
    stack = hosted_env.HostedStack(values)
    store = stack.store()
    # Extract the isolated schema / prefix allocated for this test store.
    schema = store.docs.schema
    prefix = store.blobs.prefix.rstrip("/")

    image = f"buildmetric-smoke:{secrets.token_hex(4)}"
    proxy_name = f"bm-smoke-proxy-{secrets.token_hex(3)}"
    app_name = f"bm-smoke-app-{secrets.token_hex(3)}"
    host_port = _free_port()
    password = "a long synthetic container smoke password"
    banner = "Smoke container banner — synthetic drawings only"

    try:
        _run("docker", "build", "-t", image, ".")

        # Image contents: non-root, no private/dev files, no pytest/ruff, Linux licence file built.
        inspect = _run(
            "docker",
            "run",
            "--rm",
            "--entrypoint",
            "sh",
            image,
            "-c",
            'id -u; ls -la /app; python -c "import importlib.util; '
            "print('pytest:', importlib.util.find_spec('pytest')); "
            "print('ruff:', importlib.util.find_spec('ruff')); "
            "from buildmetric import licences; print('problems:', licences.problems())\" || true; "
            "grep -m1 '^Licence texts copied' /app/THIRD_PARTY_LICENSES.md",
        )
        assert inspect.stdout.splitlines()[0].strip() == "10001"
        assert "benchmarks" not in inspect.stdout and "data" not in inspect.stdout
        assert "pytest: None" in inspect.stdout and "ruff: None" in inspect.stdout
        assert "linux" in inspect.stdout.lower()

        # Sidecar on buildmetric-hosted-test_default forwarding loopback ports into the app netns so
        # the container uses the real HTTPS-required check unchanged while reaching postgres + s3.
        fwd_script = (
            "import socket, threading\n"
            "def bridge(src_port, dst_host, dst_port):\n"
            "  srv = socket.socket()\n"
            "  srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
            "  srv.bind(('127.0.0.1', src_port))\n"
            "  srv.listen(32)\n"
            "  def pipe(a, b):\n"
            "    try:\n"
            "      while d := a.recv(65536): b.sendall(d)\n"
            "    except OSError: pass\n"
            "    finally:\n"
            "      for s in (a, b):\n"
            "        try: s.close()\n"
            "        except OSError: pass\n"
            "  while True:\n"
            "    cli, _ = srv.accept()\n"
            "    rem = socket.create_connection((dst_host, dst_port))\n"
            "    threading.Thread(target=pipe, args=(cli, rem), daemon=True).start()\n"
            "    threading.Thread(target=pipe, args=(rem, cli), daemon=True).start()\n"
            "threading.Thread(target=bridge, args=(5432, 'postgres', 5432), daemon=True).start()\n"
            "bridge(8333, 's3', 8333)\n"
        )
        _run(
            "docker",
            "run",
            "-d",
            "--name",
            proxy_name,
            "--network",
            "buildmetric-hosted-test_default",
            "-p",
            f"127.0.0.1:{host_port}:8765",
            "python:3.12-slim-bookworm",
            "python",
            "-c",
            fwd_script,
        )

        subnet = _run(
            "docker",
            "network",
            "inspect",
            "buildmetric-hosted-test_default",
            "--format",
            "{{(index .IPAM.Config 0).Subnet}}",
        ).stdout.strip()
        trusted_proxies = f"127.0.0.1,{subnet}" if subnet else "127.0.0.1"

        # Replace 127.0.0.1:<testport> with the sidecar loopback ports inside shared netns.
        db_url = values[hosted_env.APP].replace("127.0.0.1:55432", "127.0.0.1:5432")
        s3_ep = "http://127.0.0.1:8333"
        _run(
            "docker",
            "run",
            "-d",
            "--name",
            app_name,
            f"--network=container:{proxy_name}",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=256m",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--memory",
            "1024m",
            "-e",
            "BUILDMETRIC_STORE=hosted",
            "-e",
            "BUILDMETRIC_AUTH=required",
            "-e",
            f"BUILDMETRIC_DATABASE_URL={db_url}",
            "-e",
            f"BUILDMETRIC_DATABASE_SCHEMA={schema}",
            "-e",
            f"BUILDMETRIC_S3_ENDPOINT={s3_ep}",
            "-e",
            f"BUILDMETRIC_S3_BUCKET={values['BUILDMETRIC_TEST_S3_BUCKET']}",
            "-e",
            f"BUILDMETRIC_S3_ACCESS_KEY_ID={values['BUILDMETRIC_TEST_S3_ACCESS_KEY_ID']}",
            "-e",
            f"BUILDMETRIC_S3_SECRET_ACCESS_KEY={values['BUILDMETRIC_TEST_S3_SECRET_ACCESS_KEY']}",
            "-e",
            "BUILDMETRIC_S3_REGION=us-east-1",
            "-e",
            f"BUILDMETRIC_S3_PREFIX={prefix}",
            "-e",
            "BUILDMETRIC_ALLOWED_HOSTS=.trycloudflare.com",
            "-e",
            f"BUILDMETRIC_TRUSTED_PROXIES={trusted_proxies}",
            "-e",
            "BUILDMETRIC_BOOTSTRAP_OWNER=olive",
            "-e",
            f"BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD={password}",
            "-e",
            "BUILDMETRIC_MAX_UPLOAD_MB=1",
            "-e",
            f"BUILDMETRIC_DEMO_BANNER={banner}",
            "-e",
            "BUILDMETRIC_AI=off",
            image,
        )

        # Wait until /readyz answers 200.
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                st, _, _ = _http(host_port, "GET", "/readyz")
                if st == 200:
                    break
            except OSError:
                pass
            time.sleep(0.3)
        else:
            logs = _run("docker", "logs", app_name, check=False)
            pytest.fail(f"container did not become ready:\n{logs.stdout}\n{logs.stderr}")

        # Health routes bypass Host header; regular routes enforce suffix allow-list.
        assert _http(host_port, "GET", "/healthz", headers={"Host": "10.0.0.5"})[0] == 200
        assert (
            _http(host_port, "GET", "/api/about", headers={"Host": "badtrycloudflare.com"})[0]
            == 400
        )

        host_hdr = "demo-smoke.trycloudflare.com"
        common = {"Host": host_hdr, "X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.7"}
        st, hdrs, session_raw = _http(host_port, "GET", "/api/auth/session", headers=common)
        assert st == 200 and json.loads(session_raw)["demo_banner"] == banner
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["x-frame-options"] == "DENY"
        assert hdrs["strict-transport-security"] == "max-age=31536000; includeSubDomains"
        assert "style-src-attr 'unsafe-inline'" in hdrs["content-security-policy"]

        # Sign in as bootstrapped owner; check Secure cookie & AI off.
        st, hdrs, _ = _http(
            host_port,
            "POST",
            "/api/auth/login",
            headers={**common, "Origin": f"https://{host_hdr}", "Content-Type": "application/json"},
            body=json.dumps({"login": "olive", "password": password}).encode("utf-8"),
        )
        assert st == 200
        assert "Secure" in hdrs["set-cookie"] and "HttpOnly" in hdrs["set-cookie"]
        cookie = hdrs["set-cookie"].split(";", 1)[0]
        auth_hdrs = {**common, "Origin": f"https://{host_hdr}", "Cookie": cookie}

        st, _, proj_raw = _http(
            host_port,
            "POST",
            "/api/projects",
            headers={**auth_hdrs, "Content-Type": "application/json"},
            body=json.dumps({"name": "Smoke Block"}).encode("utf-8"),
        )
        assert st == 201
        pid = json.loads(proj_raw)["id"]

        # Pre-parse 413 on upload > 1 MB, and 201 on synthetic PDF under 1 MB (PyMuPDF + /tmp).
        ctype, too_big = _multipart(
            "file", "big.pdf", b"%PDF" + b"0" * (2 * 1024 * 1024), "application/pdf"
        )
        st, _, big_raw = _http(
            host_port,
            "POST",
            f"/api/projects/{pid}/drawings?token=secret-qs",
            headers={**auth_hdrs, "Content-Type": ctype},
            body=too_big,
        )
        assert st == 413 and b"1 MB" in big_raw

        pdf = build_floor_plan(tmp_path / "floor.pdf")
        ctype, ok_body = _multipart("file", "floor.pdf", pdf.read_bytes(), "application/pdf")
        st, _, _ = _http(
            host_port,
            "POST",
            f"/api/projects/{pid}/drawings",
            headers={**auth_hdrs, "Content-Type": ctype},
            body=ok_body,
        )
        assert st == 201
        assert (
            _http(host_port, "POST", f"/api/projects/{pid}/ai/finishes", headers=auth_hdrs)[0]
            == 403
        )

        logs = _run("docker", "logs", app_name)
        assert password not in logs.stdout and password not in logs.stderr
        assert "secret-qs" not in logs.stdout and cookie not in logs.stdout
        json_lines = [json.loads(line) for line in logs.stdout.splitlines() if line.startswith("{")]
        assert any(
            row["method"] == "POST"
            and row["path"] == f"/api/projects/{pid}/drawings"
            and row["status"] == 413
            and row["user"] == "olive"
            and row["client"] == "203.0.113.7"
            for row in json_lines
        )
    finally:
        for name in (app_name, proxy_name):
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        subprocess.run(["docker", "rmi", "-f", image], capture_output=True)
        stack.cleanup()
