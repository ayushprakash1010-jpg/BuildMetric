"""Sign-in, sessions and roles (M10e): passwords, sessions, the guard in front of the app, what
each role may do, what a user who is not an owner may see, who did what, and the commands that
make accounts. Synthetic data; the scrypt setting is the cheap one of ``conftest.py`` but one
test, which hashes with the setting the app uses."""

from __future__ import annotations

import base64
import hashlib
import inspect
import io
import json
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import openpyxl
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from buildmetric import cli
from buildmetric.app import auth, create_app
from buildmetric.app.store import Store
from tests.test_estimate import BLOCK_A, BLOCK_B
from tests.test_simultaneous import meanwhile

PASSWORD = "a long synthetic password"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


def _add(app, login, role, password=PASSWORD):
    return app.state.accounts.add_user(
        login, name=f"{login.title()} Test", role=role, password=password, by="test"
    )


def _sign_in(client, login, password=PASSWORD):
    return client.post("/api/auth/login", json={"login": login, "password": password})


def _signed_in(app, login, password=PASSWORD, **kw) -> TestClient:
    client = TestClient(app, **kw)
    response = _sign_in(client, login, password)
    assert response.status_code == 200, response.text
    return client


def _token(client) -> str:
    return client.cookies[auth.COOKIE]


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path / "data", auth=True)


@pytest.fixture
def team(app):
    """An owner, an estimator and a reviewer, each signed in."""
    for login, role in (("olive", "owner"), ("esha", "estimator"), ("ravi", "reviewer")):
        _add(app, login, role)
    return {login: _signed_in(app, login) for login in ("olive", "esha", "ravi")}


def _project(client, name="Synthetic block", model=None) -> str:
    response = client.post("/api/projects", json={"name": name})
    assert response.status_code == 201, response.text
    pid = response.json()["id"]
    if model is None:
        model = client.get(f"/api/projects/{pid}").json()["model"]
        model.update(
            levels=[{"id": "GF", "name": "Ground"}],
            boq_items=[
                {
                    "code": "1",
                    "description": "Synthetic item",
                    "unit": "Nos",
                    "calculator": "manual",
                    "extra_lines": [{"description": "x", "nos": 2, "level": "GF"}],
                }
            ],
        )
    else:
        model = model.model_dump(mode="json", exclude_none=True)
    saved = client.put(f"/api/projects/{pid}/model", json=model)
    assert saved.status_code == 200 and saved.json()["problems"] == []
    return pid


def _estimate(client, *blocks, name="Synthetic campus"):
    body = {
        "info": {"name_of_work": name},
        "blocks": [{"id": b, "name": f"Block {b}", "project": pid} for b, pid in blocks],
    }
    return client.post("/api/estimates", json=body)


def _grant(owner, login, projects=(), estimates=()):
    body = {"projects": list(projects), "estimates": list(estimates)}
    response = owner.put(f"/api/users/{login}/access", json=body)
    assert response.status_code == 200, response.text
    return response.json()


# -- passwords ---------------------------------------------------------------------------------


def test_password_hash_matches_the_scrypt_test_vector():
    # RFC 7914, section 12: P="password", S="NaCl", N=1024, r=8, p=16; the first 32 bytes of
    # its 64-byte key (PBKDF2's first block is the same for any length).
    vector = "fdbabe1c9d3472007856e7190d01e9fe7c6ad7cbc8237830e77376634b373162"
    stored = {
        "scheme": "scrypt",
        "n": 1024,
        "r": 8,
        "p": 16,
        "salt": base64.b64encode(b"NaCl").decode(),
        "hash": base64.b64encode(bytes.fromhex(vector)).decode(),
    }
    assert auth.password_matches("password", stored)
    assert not auth.password_matches("Password", stored)
    assert not auth.password_matches("password", {**stored, "scheme": "md5"})
    assert not auth.password_matches("password", {"scheme": "scrypt"})


def test_each_hash_has_its_own_salt_and_its_setting():
    one, two = auth.hash_password(PASSWORD), auth.hash_password(PASSWORD)
    assert one["salt"] != two["salt"] and one["hash"] != two["hash"]
    assert auth.password_matches(PASSWORD, one) and auth.password_matches(PASSWORD, two)
    assert (one["n"], one["r"], one["p"]) == (auth.SCRYPT.n, auth.SCRYPT.r, auth.SCRYPT.p)


def test_the_app_hashes_with_the_recommended_setting():
    """OWASP: N=2^15, r=8, p=3 (32 MiB) is as strong as its N=2^17, p=1 minimum."""
    assert auth.Scrypt(n=2**15, r=8, p=3) == auth.RECOMMENDED
    assert "SCRYPT = RECOMMENDED" in inspect.getsource(auth)
    stored = auth.hash_password(PASSWORD, auth.RECOMMENDED)
    assert (stored["n"], stored["r"], stored["p"]) == (32768, 8, 3)
    assert auth.password_matches(PASSWORD, stored)


def test_password_rules_are_length_only():
    assert auth.password_problem("esha", "short") == "a password needs at least 10 characters"
    assert auth.password_problem("esha", "x" * 257) == "a password has at most 256 characters"
    assert auth.password_problem("esha.kumar", "Esha.Kumar") == "a password must not be the login"
    assert auth.password_problem("esha", "plain words only here") is None


def test_an_unknown_login_takes_as_long_as_a_known_one(app, monkeypatch):
    _add(app, "olive", "owner")
    calls = []
    real = auth.password_matches
    monkeypatch.setattr(auth, "password_matches", lambda p, s: calls.append(s) or real(p, s))
    accounts = app.state.accounts
    assert accounts.check_password("nobody", PASSWORD) is None
    assert accounts.check_password("olive", "wrong password here") is None
    assert accounts.check_password("olive", PASSWORD)["login"] == "olive"
    assert len(calls) == 3  # a hash is checked every time, the stand-in for "nobody"


def test_a_password_is_hashed_again_with_a_new_setting(app, monkeypatch):
    _add(app, "olive", "owner")
    monkeypatch.setattr(auth, "SCRYPT", auth.Scrypt(n=2**5, r=8, p=1))
    assert app.state.accounts.sign_in("olive", PASSWORD) is not None
    assert app.state.accounts.user("olive")["password"]["n"] == 32
    assert app.state.accounts.sign_in("olive", PASSWORD) is not None


# -- sessions ----------------------------------------------------------------------------------


def test_sign_in_sets_a_session_cookie(app):
    _add(app, "olive", "owner")
    client = TestClient(app)
    response = _sign_in(client, "Olive")  # a login is not case-sensitive
    assert response.json() == {
        "auth": "required",
        "user": {"login": "olive", "name": "Olive Test", "role": "owner"},
        "can": auth.can("owner"),
    }
    cookie = response.headers["set-cookie"]
    for part in ("bm_session=", "HttpOnly", "Max-Age=604800", "Path=/", "SameSite=lax"):
        assert part in cookie, part
    assert "Secure" not in cookie  # plain http, as on this computer
    assert client.get("/api/auth/session").json()["user"]["login"] == "olive"
    secure = TestClient(app, base_url="https://testserver")
    assert "Secure" in _sign_in(secure, "olive").headers["set-cookie"]


def test_the_store_keeps_only_a_hash_of_the_token(app):
    _add(app, "olive", "owner")
    client = _signed_in(app, "olive")
    token = _token(client)
    docs = app.state.store.docs
    names = [info.name for info in docs.files("auth/sessions")]
    assert names == [f"{hashlib.sha256(token.encode()).hexdigest()}.json"]
    for folder in ("auth/sessions", "auth/users"):
        for info in docs.files(folder):
            assert token not in docs.get(f"{folder}/{info.name}").decode()
    assert token not in (docs.get("auth/audit.jsonl") or b"").decode()


def test_a_session_ends_after_12_hours_idle(app):
    clock = Clock()
    app.state.accounts.clock = clock
    _add(app, "olive", "owner")
    client = _signed_in(app, "olive")
    clock.advance(hours=11)
    assert client.get("/api/projects").status_code == 200  # seen again at 11 h
    clock.advance(hours=11)
    assert client.get("/api/projects").status_code == 200  # 11 h after it was last seen
    clock.advance(hours=12, minutes=1)
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects").json() == {"detail": "Sign in first."}


def test_a_session_ends_after_7_days_however_busy(app):
    clock = Clock()
    app.state.accounts.clock = clock
    _add(app, "olive", "owner")
    client = _signed_in(app, "olive")
    for _ in range(15):  # 15 x 11 h = 165 h < 168 h
        clock.advance(hours=11)
        assert client.get("/api/projects").status_code == 200
    clock.advance(hours=3)  # 168 h
    assert client.get("/api/projects").status_code == 401


def test_signing_out_ends_the_session(app):
    _add(app, "olive", "owner")
    client = _signed_in(app, "olive")
    token = _token(client)
    assert client.post("/api/auth/logout").json() == {"auth": "required", "user": None}
    again = TestClient(app, cookies={auth.COOKIE: token})
    assert again.get("/api/projects").status_code == 401


def test_signing_in_again_never_keeps_the_old_session(app):
    _add(app, "olive", "owner")
    client = _signed_in(app, "olive")
    first = _token(client)
    assert _sign_in(client, "olive").status_code == 200
    assert _token(client) != first
    assert TestClient(app, cookies={auth.COOKIE: first}).get("/api/projects").status_code == 401


def test_a_new_password_signs_out_the_other_sessions(app):
    _add(app, "esha", "estimator")
    here, there = _signed_in(app, "esha"), _signed_in(app, "esha")
    wrong = here.post("/api/auth/password", json={"current": "not it at all", "new": "x" * 12})
    assert (wrong.status_code, wrong.json()["detail"]) == (400, "The current password is wrong.")
    short = here.post("/api/auth/password", json={"current": PASSWORD, "new": "short"})
    assert short.status_code == 400
    done = here.post("/api/auth/password", json={"current": PASSWORD, "new": "another long one"})
    assert done.json() == {"changed": True}
    assert here.get("/api/projects").status_code == 200
    assert there.get("/api/projects").status_code == 401
    assert _sign_in(TestClient(app), "esha").status_code == 401
    assert _sign_in(TestClient(app), "esha", "another long one").status_code == 200


def test_a_disabled_user_is_signed_out_and_cannot_sign_in(team):
    olive, esha = team["olive"], team["esha"]
    assert olive.patch("/api/users/esha", json={"active": False}).json()["active"] is False
    assert esha.get("/api/projects").status_code == 401
    assert _sign_in(TestClient(esha.app), "esha").status_code == 401


# -- failed sign-ins ---------------------------------------------------------------------------


def test_five_failed_sign_ins_lock_the_login_for_15_minutes(app):
    clock = Clock()
    app.state.throttle.clock = clock
    _add(app, "olive", "owner")
    client = TestClient(app)
    wrong = [_sign_in(client, "olive", "not the password") for _ in range(5)]
    assert [r.status_code for r in wrong] == [401] * 5
    locked = _sign_in(client, "olive")  # even the right password
    assert locked.status_code == 429
    assert locked.json()["detail"] == "Too many failed sign-ins: try again in 15 minute(s)."
    clock.advance(minutes=14)
    assert _sign_in(client, "olive").status_code == 429
    clock.advance(minutes=1)
    assert _sign_in(client, "olive").status_code == 200


def test_twenty_failed_sign_ins_from_one_address_refuse_it(app):
    app.state.throttle.clock = Clock()
    _add(app, "olive", "owner")
    client = TestClient(app)
    for n in range(20):
        assert _sign_in(client, f"user{n}", "not the password").status_code == 401
    assert _sign_in(client, "olive").status_code == 429
    elsewhere = TestClient(app, client=("127.0.0.2", 50000))
    assert _sign_in(elsewhere, "olive").status_code == 200


def test_a_failed_sign_in_says_nothing_of_which_part_was_wrong(app):
    _add(app, "olive", "owner")
    _add(app, "esha", "estimator")
    app.state.accounts.update_user("esha", by="test", active=False)
    client = TestClient(app)
    answers = {
        _sign_in(client, login, password).text
        for login, password in (
            ("nobody", PASSWORD),
            ("olive", "not the password"),
            ("esha", PASSWORD),
            ("NOT A LOGIN!", PASSWORD),
        )
    }
    assert answers == {'{"detail":"The login or the password is wrong."}'}
    log = app.state.store.docs.get("auth/audit.jsonl").decode()
    assert PASSWORD not in log and "not the password" not in log
    failed = [json.loads(x) for x in log.splitlines() if '"sign-in failed"' in x]
    assert [f.get("login") for f in failed] == ["nobody", "olive", "esha", None]


# -- the guard in front of the app -------------------------------------------------------------


def test_the_app_answers_only_the_host_names_it_was_started_for(tmp_path):
    app = create_app(tmp_path / "data", hosts=["localhost", "bm.example.org:443"])
    assert TestClient(app, base_url="http://localhost:8765").get("/api/info").status_code == 200
    assert TestClient(app, base_url="https://bm.example.org").get("/").status_code == 200
    for base in ("http://testserver", "http://attacker.example", "http://127.0.0.1.example"):
        refused = TestClient(app, base_url=base).get("/api/info")
        assert refused.status_code == 400, base
        assert "not started for this address" in refused.json()["detail"]


def test_this_computer_is_named_by_loopback_names_only():
    # The tests add Starlette's "testserver" and "testclient" (conftest.py); the app's own:
    source = inspect.getsource(auth)
    assert 'LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})' in source
    assert "LOCAL_CLIENTS: frozenset[str] = frozenset()" in source
    assert auth.host_name("[::1]:8765") == "::1"
    assert auth.host_name("LocalHost.:8765") == "localhost"
    assert auth.is_local_client("127.0.0.1") and auth.is_local_client("127.8.9.1")
    assert auth.is_local_client("::1") and auth.is_local_client("::ffff:127.0.0.1")
    assert not auth.is_local_client("10.0.0.5") and not auth.is_local_client("testclient")


def test_with_sign_in_off_only_this_computer_is_answered(tmp_path):
    app = create_app(tmp_path / "data")
    for address in ("127.0.0.1", "::1"):
        assert TestClient(app, client=(address, 1)).get("/api/projects").status_code == 200
    remote = TestClient(app, client=("192.168.1.20", 1))
    for path in ("/api/projects", "/", "/app.js", "/js/router.js", "/api/about"):
        response = remote.get(path)
        assert response.status_code == 403, path
        assert "only this computer" in response.json()["detail"]
    signed = create_app(tmp_path / "data2", auth=True)
    assert TestClient(signed, client=("192.168.1.20", 1)).get("/api/projects").status_code == 401


def test_a_page_of_another_site_cannot_change_anything(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))

    def create(**headers):
        return client.post("/api/projects", json={"name": "Synthetic"}, headers=headers)

    assert create().status_code == 201  # not a browser: no Origin
    assert create(origin="http://testserver").status_code == 201
    assert create(**{"sec-fetch-site": "same-origin"}).status_code == 201
    assert create(referer="http://testserver/#/").status_code == 201
    for headers in (
        {"origin": "http://attacker.example"},
        {"origin": "null"},
        {"origin": "http://testserver:9999"},
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},
        {"referer": "http://attacker.example/page"},
    ):
        refused = create(**headers)
        assert refused.status_code == 403, headers
        assert refused.json() == {"detail": "A request from another site was refused."}
    pid = create().json()["id"]
    # A form posted from another site (a file upload needs no preflight): refused too.
    upload = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("plan.pdf", b"%PDF-1.4", "application/pdf")},
        headers={"origin": "http://attacker.example"},
    )
    assert upload.status_code == 403
    # Reading is not refused: a page of another site cannot read the answer (no CORS).
    assert client.get("/api/projects", headers={"origin": "http://x.example"}).status_code == 200


def test_signing_in_from_another_site_is_refused(app):
    _add(app, "olive", "owner")
    client = TestClient(app)
    body = {"login": "olive", "password": PASSWORD}
    response = client.post("/api/auth/login", json=body, headers={"origin": "http://x.example"})
    assert response.status_code == 403 and auth.COOKIE not in client.cookies


def test_the_login_screen_and_notices_open_before_signing_in(app):
    _add(app, "olive", "owner")
    client = TestClient(app)
    for path in ("/", "/index.html", "/app.js", "/js/account.js", "/app.css", "/api/about"):
        assert client.get(path).status_code == 200, path
    assert "AGPL" in client.get("/api/about/licences/pymupdf").text
    assert client.get("/api/auth/session").json() == {"auth": "required", "user": None}
    assert client.post("/api/auth/logout").status_code == 200
    for path in (
        "/api/info",
        "/api/profiles",
        "/api/projects",
        "/api/estimates",
        "/api/settings",
        "/api/users",
        "/api/docs",
        "/api/openapi.json",
        "/api/no-such-route",
    ):
        response = client.get(path)
        assert (response.status_code, response.json()) == (401, {"detail": "Sign in first."}), path
    assert client.put("/api/settings", json={"model": "x"}).status_code == 401


def test_settings_are_for_owners_only(team):
    assert team["olive"].get("/api/settings").status_code == 200
    for login in ("esha", "ravi"):
        response = team[login].get("/api/settings")
        assert response.status_code == 403
        assert "cannot change the settings" in response.json()["detail"]
        assert team[login].put("/api/settings", json={"model": "x"}).status_code == 403
        assert team[login].post("/api/settings/test").status_code == 403


def test_with_sign_in_off_the_accounts_routes_are_not_there(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    assert client.get("/api/auth/session").json() == {"auth": "off"}
    assert client.post("/api/auth/login", json={"login": "x", "password": "y"}).status_code == 404
    assert client.get("/api/users").status_code == 404
    assert client.post("/api/auth/password", json={"current": "a", "new": "b"}).status_code == 404


# -- every route says what it does -------------------------------------------------------------


def _actions(app) -> dict[tuple[str, str], str]:
    found = {}
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        declared = [
            d.dependency.action for d in route.dependencies if hasattr(d.dependency, "action")
        ]
        assert len(declared) == 1, (route.path, declared)
        for method in route.methods:
            found[(method, route.path)] = declared[0]
    return found


def test_every_route_declares_what_it_does(tmp_path):
    """A route added without ``need(...)`` fails here, so none is left open by mistake."""
    actions = _actions(create_app(tmp_path / "data", auth=True))
    assert len(actions) > 70
    for (method, path), action in actions.items():
        assert path.startswith("/api/") or path in auth.HEALTH_PATHS, path
        assert action == auth.PUBLIC or action in auth.PERMISSIONS, (path, action)
        if action.startswith("project.") and action != "project.create":
            assert path.startswith("/api/projects/{pid}"), (method, path)
        if action.startswith("estimate.") and action != "estimate.create":
            assert path.startswith("/api/estimates/{eid}"), (method, path)
        # The guard lets through exactly the routes that say they are public.
        assert auth.is_public(path) == (action == auth.PUBLIC), (method, path)
    assert {p for (_, p), a in actions.items() if a == auth.PUBLIC} == {
        "/healthz",
        "/readyz",
        "/api/auth/session",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/about",
        "/api/about/licences/{name}",
    }


# -- what each role may do ---------------------------------------------------------------------

OWN, EST, REV = "olive", "esha", "ravi"
#: Written out by hand (not taken from auth.PERMISSIONS): one route of every kind, and the roles
#: that may call it. The others get 403.
MATRIX = [
    ("GET", "/api/info", None, {OWN, EST, REV}),
    ("GET", "/api/profiles", None, {OWN, EST, REV}),
    ("GET", "/api/projects", None, {OWN, EST, REV}),
    ("GET", "/api/estimates", None, {OWN, EST, REV}),
    ("POST", "/api/samples/project", None, {OWN, EST}),
    ("POST", "/api/samples/estimate", None, {OWN, EST}),
    ("POST", "/api/projects", {"name": "Another"}, {OWN, EST}),
    ("GET", "/api/projects/{pid}", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/model.yaml", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/ruleset", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/history", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/audit", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/evidence", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/preflight", None, {OWN, EST, REV}),
    ("POST", "/api/projects/{pid}/takeoff", None, {OWN, EST, REV}),
    ("POST", "/api/projects/{pid}/bbs", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/export.xlsx", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/baselines", None, {OWN, EST, REV}),
    ("PUT", "/api/projects/{pid}/model", "MODEL", {OWN, EST}),
    ("DELETE", "/api/projects/{pid}/ruleset", None, {OWN, EST}),
    ("POST", "/api/projects/{pid}/history/20260101T000000-000-x/restore", None, {OWN, EST}),
    ("POST", "/api/projects/{pid}/boq/import", None, {OWN, EST}),
    ("GET", "/api/projects/{pid}/ai", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/ai/plan", None, {OWN, EST, REV}),
    ("PUT", "/api/projects/{pid}/ai/consent", {"allowed": True}, {OWN}),
    ("PUT", "/api/projects/{pid}/ai/client-data", {"client_data": False}, {OWN}),
    ("POST", "/api/projects/{pid}/ai/finishes", None, {OWN, EST}),
    ("POST", "/api/projects/{pid}/ai/prepare", None, {OWN, EST}),
    ("POST", "/api/projects/{pid}/ai/stop", None, {OWN, EST}),
    ("POST", "/api/projects/{pid}/ai/decide", {"keys": ["x"], "accept": True}, {OWN, EST}),
    ("PUT", "/api/projects/{pid}/ai/scans/D1", {"looked": False}, {OWN, EST}),
    ("GET", "/api/projects/{pid}/check", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/check/plan", None, {OWN, EST, REV}),
    ("POST", "/api/projects/{pid}/check/ai", None, {OWN, EST}),
    ("POST", "/api/projects/{pid}/check/ai/resume", None, {OWN, EST}),
    ("PUT", "/api/projects/{pid}/check/seen", {"keys": ["x"], "seen": True}, {OWN, REV}),
    ("POST", "/api/projects/{pid}/check/fix", {"key": "x", "action": "open_ruleset"}, {OWN, EST}),
    ("GET", "/api/projects/{pid}/copilot", None, {OWN, EST, REV}),
    ("GET", "/api/projects/{pid}/copilot/20260101T000000000000-abcdef", None, {OWN, EST, REV}),
    ("POST", "/api/projects/{pid}/copilot", {"question": "Which rooms?"}, {OWN, EST}),
    (
        "POST",
        "/api/projects/{pid}/copilot/20260101T000000000000-abcdef/decide",
        {"keys": ["x"], "apply": True},
        {OWN, EST},
    ),
    ("GET", "/api/memory", None, {OWN, EST, REV}),
    ("GET", "/api/memory/c-0000000000", None, {OWN, EST, REV}),
    ("PATCH", "/api/memory/c-0000000000", {"name": "Renamed"}, {OWN}),
    ("DELETE", "/api/memory/c-0000000000", None, {OWN}),
    ("POST", "/api/memory/c-0000000000/forget", {"keys": ["x"]}, {OWN}),
    ("GET", "/api/projects/{pid}/memory", None, {OWN, EST, REV}),
    ("PUT", "/api/projects/{pid}/memory/consultant", {"consultant": None}, {OWN, EST}),
    (
        "POST",
        "/api/projects/{pid}/memory/remember",
        {"keys": ["x"], "name": "Synthetic Architects"},
        {OWN, EST},
    ),
    ("POST", "/api/projects/{pid}/memory/decide", {"keys": ["x"], "accept": True}, {OWN, EST}),
    ("POST", "/api/projects/{pid}/review", {"fingerprints": []}, {OWN, REV}),
    ("POST", "/api/projects/{pid}/ruleset/withdraw", None, {OWN, REV}),
    (
        "POST",
        "/api/projects/{pid}/ruleset/confirm",
        {"confirmed_by": "A. Engineer", "confirmed_on": "2026-12-09", "checked": False},
        {OWN, REV},
    ),
    ("POST", "/api/projects/{pid}/baselines", {"label": "Tender"}, {OWN, EST}),
    ("POST", "/api/estimates", "ESTIMATE", {OWN, EST}),
    ("GET", "/api/estimates/{eid}", None, {OWN, EST, REV}),
    ("POST", "/api/estimates/{eid}/takeoff", None, {OWN, EST, REV}),
    ("GET", "/api/estimates/{eid}/export.xlsx", None, {OWN, EST, REV}),
    ("GET", "/api/estimates/{eid}/audit", None, {OWN, EST, REV}),
    ("GET", "/api/estimates/{eid}/baselines", None, {OWN, EST, REV}),
    ("PUT", "/api/estimates/{eid}", "ESTIMATE", {OWN, EST}),
    ("POST", "/api/estimates/{eid}/agreement/seed", None, {OWN, EST}),
    ("POST", "/api/estimates/{eid}/baselines", {"label": "Tender"}, {OWN, EST}),
    ("GET", "/api/estimates/{eid}/ai", None, {OWN, EST, REV}),
    ("GET", "/api/estimates/{eid}/ai/plan", None, {OWN, EST, REV}),
    ("POST", "/api/estimates/{eid}/ai/prepare", None, {OWN, EST}),
    ("POST", "/api/estimates/{eid}/ai/check", None, {OWN, EST}),
    ("POST", "/api/estimates/{eid}/ai/stop", None, {OWN, EST}),
    ("PUT", "/api/estimates/{eid}/consultant", {"consultant": None}, {OWN, EST}),
    ("GET", "/api/settings", None, {OWN}),
    ("GET", "/api/users", None, {OWN}),
    ("GET", "/api/users/activity", None, {OWN}),
    (
        "POST",
        "/api/users",
        {"login": "x1", "name": "X", "role": "reviewer", "password": "y"},
        {OWN},
    ),
]


def test_what_each_role_may_do(team):
    olive = team["olive"]
    pid = _project(olive)
    eid = _estimate(olive, ("A", pid)).json()["meta"]["id"]
    for login in (EST, REV):
        _grant(olive, login, projects=[pid], estimates=[eid])
    model = olive.get(f"/api/projects/{pid}").json()["model"]
    estimate = olive.get(f"/api/estimates/{eid}").json()["estimate"]
    bodies = {"MODEL": model, "ESTIMATE": estimate}
    checked = set()
    for method, path, body, allowed in MATRIX:
        url = path.format(pid=pid, eid=eid)
        body = bodies.get(body, body) if isinstance(body, str) else body
        for login in (OWN, EST, REV):
            response = team[login].request(method, url, json=body)
            if login in allowed:
                assert response.status_code not in (401, 403), (login, method, path, response.text)
            else:
                assert response.status_code == 403, (login, method, path, response.text)
                role = {OWN: "owner", EST: "estimator", REV: "reviewer"}[login]
                assert response.json()["detail"].startswith(f"Your role ({role}) cannot")
        checked.add(
            _actions(olive.app).get((method, path.replace("20260101T000000-000-x", "{hid}")))
        )
    # Every action of the table is tried at least once.
    assert set(auth.PERMISSIONS) - {"signed_in"} <= checked | {"signed_in"}


def test_a_sample_is_given_to_the_person_who_made_it(team):
    """The samples are made as any project or estimate: given to the one who made them, and to
    nobody else."""
    esha, ravi = team["esha"], team["ravi"]
    pid = esha.post("/api/samples/project").json()["id"]
    assert esha.post(f"/api/projects/{pid}/takeoff").status_code == 200
    sample = esha.post("/api/samples/estimate").json()
    eid = sample["meta"]["id"]
    assert esha.post(f"/api/estimates/{eid}/takeoff").status_code == 200
    assert {p["id"] for p in esha.get("/api/projects").json()} == {pid, *sample["projects"]}
    # The reviewer may not make one, and sees none of these.
    assert ravi.post("/api/samples/project").status_code == 403
    assert ravi.get(f"/api/projects/{pid}").status_code == 404
    assert ravi.get(f"/api/estimates/{eid}").status_code == 404
    audit = esha.get(f"/api/projects/{pid}/audit").json()
    assert {line["by"] for line in audit} == {"esha"}


def test_the_permission_table_is_the_plan(team):
    """The roles of the plan signed off for M10e, written out again."""
    expected = {
        "owner": {
            "signed_in", "project.create", "project.read", "project.edit", "project.ai",
            "project.ai_consent", "project.verify", "project.confirm", "project.baseline",
            "estimate.create", "estimate.read", "estimate.edit", "estimate.baseline", "users",
            "settings",
        },
        "estimator": {
            "signed_in", "project.create", "project.read", "project.edit", "project.ai",
            "project.baseline", "estimate.create", "estimate.read", "estimate.edit",
            "estimate.baseline",
        },
        "reviewer": {
            "signed_in", "project.read", "project.verify", "project.confirm", "estimate.read",
        },
    }  # fmt: skip
    assert {role: set(auth.can(role)) for role in auth.ROLES} == expected
    assert team["ravi"].get("/api/auth/session").json()["can"] == sorted(expected["reviewer"])


# -- what a user who is not an owner may see ---------------------------------------------------


def test_a_user_sees_only_the_projects_given(team):
    olive, esha = team["olive"], team["esha"]
    one, two = _project(olive, "Synthetic one"), _project(olive, "Synthetic two")
    _grant(olive, "esha", projects=[one])
    assert [p["id"] for p in esha.get("/api/projects").json()] == [one]
    assert {p["id"] for p in olive.get("/api/projects").json()} == {one, two}
    assert team["ravi"].get("/api/projects").json() == []
    # A project not given answers exactly as one that does not exist.
    for path in ("", "/model.yaml", "/audit", "/export.xlsx", "/drawings/d1/page.png"):
        hidden = esha.get(f"/api/projects/{two}{path}")
        missing = esha.get(f"/api/projects/no-such-project{path}")
        assert hidden.status_code == missing.status_code == 404, path
        assert hidden.json() == {"detail": f"not found: project {two}"}
        assert missing.json() == {"detail": "not found: project no-such-project"}
    assert esha.put(f"/api/projects/{two}/model", json={}).status_code == 404


def test_the_creator_of_a_project_may_open_it(team):
    esha, ravi = team["esha"], team["ravi"]
    pid = _project(esha, "Synthetic made by an estimator")
    assert [p["id"] for p in esha.get("/api/projects").json()] == [pid]
    assert ravi.get(f"/api/projects/{pid}").status_code == 404
    _grant(team["olive"], "ravi", projects=[pid])
    assert ravi.get(f"/api/projects/{pid}").status_code == 200


def test_an_estimate_opens_only_with_every_block(team):
    olive, esha = team["olive"], team["esha"]
    one = _project(olive, "Synthetic visible block", BLOCK_A)
    two = _project(olive, "Synthetic hidden block", BLOCK_B)
    eid = _estimate(olive, ("A", one), ("B", two)).json()["meta"]["id"]
    _grant(olive, "esha", projects=[one], estimates=[eid])
    # Listed (it was given), but not opened: one of its blocks is not.
    assert [e["id"] for e in esha.get("/api/estimates").json()] == [eid]
    for method, path in (
        ("GET", ""),
        ("POST", "/takeoff"),
        ("GET", "/export.xlsx"),
        ("GET", "/audit"),
        ("GET", "/baselines"),
        ("PUT", ""),
    ):
        refused = esha.request(method, f"/api/estimates/{eid}{path}", json={})
        assert refused.status_code == 403, path
        assert refused.json() == {"detail": auth.BLOCKS_REFUSED}
        for secret in (two, one, "Synthetic hidden block", "Synthetic visible block", "B"):
            assert secret not in refused.text, (path, secret)
    _grant(olive, "esha", projects=[one, two], estimates=[eid])
    assert esha.get(f"/api/estimates/{eid}").status_code == 200
    assert esha.post(f"/api/estimates/{eid}/takeoff").status_code == 200


def test_an_estimate_not_given_answers_as_one_that_does_not_exist(team):
    olive, esha = team["olive"], team["esha"]
    pid = _project(olive)
    eid = _estimate(olive, ("A", pid)).json()["meta"]["id"]
    _grant(olive, "esha", projects=[pid])
    assert esha.get("/api/estimates").json() == []
    hidden, missing = esha.get(f"/api/estimates/{eid}"), esha.get("/api/estimates/no-such-one")
    assert (hidden.status_code, hidden.json()) == (404, {"detail": f"not found: estimate {eid}"})
    assert missing.json() == {"detail": "not found: estimate no-such-one"}


def test_an_estimate_names_only_projects_its_maker_may_open(team):
    olive, esha = team["olive"], team["esha"]
    mine, hidden = _project(esha, "Synthetic mine"), _project(olive, "Synthetic hidden")
    refused = _estimate(esha, ("A", mine), ("B", hidden))
    missing = _estimate(esha, ("A", mine), ("B", "no-such-project"))
    assert refused.status_code == missing.status_code == 422
    assert refused.json()["detail"]["problems"] == [f"block B: project {hidden} not found"]
    assert missing.json()["detail"]["problems"] == ["block B: project no-such-project not found"]
    assert "Synthetic hidden" not in refused.text
    made = _estimate(esha, ("A", mine))
    assert made.status_code == 201
    eid = made.json()["meta"]["id"]
    assert [e["id"] for e in esha.get("/api/estimates").json()] == [eid]
    body = made.json()["estimate"]
    body["blocks"].append({"id": "B", "name": "Block B", "project": hidden})
    assert esha.put(f"/api/estimates/{eid}", json=body).status_code == 422


def test_a_consultants_history_names_only_projects_the_person_may_open(team):
    """The conventions said "another project"; the history below them gave its name to everybody
    signed in (finding 19 of the December 2026 audit)."""
    olive, esha = team["olive"], team["esha"]
    secret = _project(olive, name="Confidential tower")
    shared = _project(esha, name="Shared block")
    keys = [c["key"] for c in olive.get(f"/api/projects/{secret}/memory").json()["candidates"]]
    body = {"keys": keys, "name": "Synthetic Architects"}
    mid = olive.post(f"/api/projects/{secret}/memory/remember", json=body).json()["done"][
        "consultant"
    ]
    body = {"keys": keys, "consultant": mid}
    done = esha.post(f"/api/projects/{shared}/memory/remember", json=body)
    assert done.status_code == 200, done.text

    def history(client):
        shown = client.get(f"/api/memory/{mid}")
        return shown.text, [(x["what"].split(" from ")[1], x["by"]) for x in shown.json()["log"]]

    text, lines = history(esha)
    assert "Confidential" not in text and secret not in text
    assert lines == [("project Shared block", "esha"), ("another project", None)]
    assert history(olive)[1] == [
        ("project Shared block", "esha"),
        ("project Confidential tower", "olive"),
    ]
    text, lines = history(team["ravi"])  # opens neither
    assert "Confidential" not in text and "Shared block" not in text
    assert lines == [("another project", None)] * 2


def test_a_history_written_before_it_named_its_projects_apart_is_read_as_carefully(app, team):
    """A line of an older BuildMetric has the project's name in its text and nothing else."""
    olive, esha = team["olive"], team["esha"]
    secret = _project(olive, name="Confidential tower")
    keys = [c["key"] for c in olive.get(f"/api/projects/{secret}/memory").json()["candidates"]]
    body = {"keys": keys, "name": "Synthetic Architects"}
    done = olive.post(f"/api/projects/{secret}/memory/remember", json=body).json()["done"]
    store = app.state.store
    record = store.consultant(done["consultant"])
    record["log"] = [
        {"at": "2026-12-18T09:00:00+00:00", "by": "olive", "what": f"Remembered 3 from project {n}"}
        for n in ("Confidential tower", "A project from which nothing is remembered any more")
    ] + [{"at": "2026-12-18T09:00:00+00:00", "by": "olive", "what": "Renamed from Synthetic"}]
    store.save_consultant(record)

    def history(client):
        shown = client.get(f"/api/memory/{done['consultant']}").json()["log"]
        return [(line["what"], line["by"]) for line in reversed(shown)]

    unknown = ("Remembered 3 from another project", None)
    assert history(esha) == [unknown, unknown, ("Renamed from Synthetic", "olive")]
    # Which project the second was cannot be told: owners, who open every project, see it.
    assert [what for what, _ in history(olive)] == [line["what"] for line in record["log"]]


# -- who did what ------------------------------------------------------------------------------


def test_a_consultants_memory_names_only_projects_the_person_may_open(team):
    """Everyone signed in sees a consultant's conventions (the firm's); the projects they came
    from are named only to those who may open them."""
    olive, esha = team["olive"], team["esha"]
    mine, other = _project(olive, "Given"), _project(olive, "Not given")
    _grant(olive, EST, projects=[mine])
    model = olive.get(f"/api/projects/{mine}").json()["model"]
    model["boq_items"] = [
        {"code": "1", "description": "Tile flooring", "unit": "Sqm", "calculator": "flooring",
         "finish": "tile"}
    ]  # fmt: skip
    mid = None
    for pid in (mine, other):
        assert olive.put(f"/api/projects/{pid}/model", json=model).status_code == 200
        keys = [c["key"] for c in olive.get(f"/api/projects/{pid}/memory").json()["candidates"]]
        body = {"keys": keys, "consultant": mid, "name": None if mid else "Synthetic Firm"}
        mid = olive.post(f"/api/projects/{pid}/memory/remember", json=body).json()["done"][
            "consultant"
        ]
    shown = esha.get(f"/api/memory/{mid}").json()
    (item,) = next(k for k in shown["kinds"] if k["kind"] == "boq_item")["conventions"]
    (variant,) = item["variants"]
    assert sorted((s["name"], s["project"], s["by"]) for s in variant["sources"]) == [
        ("Given", mine, "olive"),
        ("another project", None, None),
    ]
    assert shown["projects"] == [{"id": mine, "name": "Given"}]
    assert esha.delete(f"/api/memory/{mid}").status_code == 403  # owners only
    assert olive.get(f"/api/memory/{mid}").json()["projects"] == [
        {"id": mine, "name": "Given"},
        {"id": other, "name": "Not given"},
    ]
    assert team["ravi"].get(f"/api/projects/{other}/memory").status_code == 404


def test_who_verified_a_line_is_recorded(team):
    olive, ravi = team["olive"], team["ravi"]
    pid = _project(olive)
    _grant(olive, "ravi", projects=[pid])
    line = olive.post(f"/api/projects/{pid}/takeoff").json()["items"][0]["lines"][0]
    assert "verified_by" not in line
    done = ravi.post(f"/api/projects/{pid}/review", json={"fingerprints": [line["fingerprint"]]})
    assert done.json() == {"changed": 1, "verified": 1}
    shown = olive.post(f"/api/projects/{pid}/takeoff").json()["items"][0]["lines"][0]
    assert (shown["status"], shown["verified_by"], shown["fingerprint"]) == (
        "VERIFIED",
        "ravi",
        line["fingerprint"],  # who verified it is not part of the line
    )
    audit = olive.get(f"/api/projects/{pid}/audit").json()
    assert [(a["action"], a["by"]) for a in audit[:1]] == [("lines verified", "ravi")]


def test_every_audit_line_says_who_when_signed_in(team):
    olive, esha = team["olive"], team["esha"]
    pid = _project(esha)
    _grant(olive, "esha", projects=[pid])
    model = esha.get(f"/api/projects/{pid}").json()["model"]
    model["project"]["name_of_work"] = "Synthetic, renamed"
    olive.put(f"/api/projects/{pid}/model", json=model)
    olive.post(
        f"/api/projects/{pid}/ruleset/confirm",
        json={"confirmed_by": "A. Engineer, EE", "confirmed_on": "2026-12-09", "checked": True},
    )
    audit = olive.get(f"/api/projects/{pid}/audit").json()
    assert all("by" in a for a in audit)
    # Edits are merged into one line only when the same person made them.
    assert [(a["action"], a["by"]) for a in audit] == [
        ("rule set confirmed", "olive"),
        ("edit", "olive"),
        ("edit", "esha"),
        ("project created", "esha"),
    ]
    # The rule set says who vouches for it; the audit line, who recorded it.
    assert audit[0]["detail"] == ["india_pwd_default@0.10.0 by A. Engineer, EE on 2026-12-09"]


def test_audit_lines_are_as_before_with_sign_in_off(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    pid = _project(client)
    audit = client.get(f"/api/projects/{pid}/audit").json()
    assert audit and all(set(a) == {"time", "action", "detail"} for a in audit)
    review = client.post(f"/api/projects/{pid}/takeoff").json()["items"][0]["lines"][0]
    client.post(f"/api/projects/{pid}/review", json={"fingerprints": [review["fingerprint"]]})
    stored = client.app.state.store.review(pid)["verified"]
    kept = {"time", "line", "quantity", "note", "status", "notes"}  # and no "by"
    assert [set(v) for v in stored.values()] == [kept]


def test_who_froze_a_baseline_is_kept_with_it(team):
    olive, esha = team["olive"], team["esha"]
    pid = _project(esha)
    made = esha.post(f"/api/projects/{pid}/baselines", json={"label": "Tender"})
    assert made.status_code == 201 and made.json()["created_by"] == "esha"
    bid = made.json()["id"]
    changes = olive.get(f"/api/projects/{pid}/baselines/{bid}/changes").json()
    assert changes["baseline_created_by"] == "esha"
    workbook = olive.get(f"/api/projects/{pid}/export.xlsx", params={"baseline": bid})
    assert workbook.status_code == 200, workbook.text
    sheet = openpyxl.load_workbook(io.BytesIO(workbook.content))["Changes"]
    texts = [c.value for row in sheet.iter_rows() for c in row if isinstance(c.value, str)]
    assert any("Baseline 'Tender' of " in x and "(frozen by esha)," in x for x in texts)
    eid = _estimate(olive, ("A", pid)).json()["meta"]["id"]
    frozen = olive.post(f"/api/estimates/{eid}/baselines", json={"label": "Tender"}).json()
    assert frozen["created_by"] == "olive"
    audit = olive.get(f"/api/estimates/{eid}/audit").json()
    assert [(a["action"], a["by"]) for a in audit] == [
        ("baseline frozen", "olive"),
        ("estimate created", "olive"),
    ]


# -- users and access (owners) -----------------------------------------------------------------


def test_owners_manage_users(team):
    olive = team["olive"]
    body = {"login": "Kiran", "name": "Kiran  Synthetic", "role": "reviewer", "password": PASSWORD}
    added = olive.post("/api/users", json=body)
    assert added.status_code == 201
    assert added.json() == {
        "login": "kiran",
        "name": "Kiran Synthetic",
        "role": "reviewer",
        "active": True,
        "created": added.json()["created"],
        "created_by": "olive",
        "last_sign_in": None,
    }
    assert olive.post("/api/users", json=body).json()["detail"] == "the login kiran is taken"
    bad = olive.post("/api/users", json={**body, "login": "a b"})
    assert bad.status_code == 400 and "a login is" in bad.json()["detail"]
    weak = olive.post("/api/users", json={**body, "login": "kiran2", "password": "short"})
    assert weak.json()["detail"] == "a password needs at least 10 characters"
    assert olive.post("/api/users", json={**body, "role": "admin"}).status_code == 422
    changed = olive.patch("/api/users/kiran", json={"role": "estimator", "name": "K. Synthetic"})
    assert (changed.json()["role"], changed.json()["name"]) == ("estimator", "K. Synthetic")
    assert olive.patch("/api/users/nobody", json={"active": False}).status_code == 404
    assert olive.patch("/api/users/kiran", json={"admin": True}).status_code == 422
    kiran = _signed_in(olive.app, "kiran")
    assert olive.patch("/api/users/kiran", json={"password": "a reset password"}).status_code == 200
    assert kiran.get("/api/projects").status_code == 401
    logins = [u["login"] for u in olive.get("/api/users").json()["users"]]
    assert sorted(logins) == ["esha", "kiran", "olive", "ravi"]
    users = olive.get("/api/users").json()["users"]
    assert all("password" not in u for u in users)


def test_the_last_owner_stays_an_owner(team):
    olive = team["olive"]
    for change in ({"role": "estimator"}, {"active": False}):
        refused = olive.patch("/api/users/olive", json=change)
        assert refused.status_code == 400
        assert "last active owner" in refused.json()["detail"]
    olive.patch("/api/users/esha", json={"role": "owner"})
    assert olive.patch("/api/users/olive", json={"role": "reviewer"}).status_code == 200
    assert team["olive"].get("/api/users").status_code == 403


def test_owners_give_access(team):
    olive = team["olive"]
    one, two = _project(olive, "Synthetic one", BLOCK_A), _project(olive, "Synthetic two", BLOCK_B)
    eid = _estimate(olive, ("A", one), ("B", two)).json()["meta"]["id"]
    shown = _grant(olive, "esha", projects=[one], estimates=[eid])
    esha = next(u for u in shown["users"] if u["login"] == "esha")
    assert (esha["projects"], esha["estimates"], esha["incomplete"]) == ([one], [eid], [eid])
    shown = _grant(olive, "esha", projects=[one, two], estimates=[eid])
    esha = next(u for u in shown["users"] if u["login"] == "esha")
    assert (sorted(esha["projects"]), esha["incomplete"]) == (sorted([one, two]), [])
    _grant(olive, "esha", projects=[two])  # exactly these: the rest taken away
    assert [p["id"] for p in team["esha"].get("/api/projects").json()] == [two]
    unknown = olive.put(
        "/api/users/esha/access", json={"projects": ["no-such-project"], "estimates": []}
    )
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["problems"] == ["project no-such-project not found"]
    assert (
        olive.put("/api/users/nobody/access", json={"projects": [], "estimates": []}).status_code
        == 404
    )
    events = [a["event"] for a in olive.get("/api/users/activity").json()]
    assert "access given" in events and "access taken away" in events and "signed in" in events


# -- the commands ------------------------------------------------------------------------------


def _user_cmd(monkeypatch, capsys, data: Path, *args: str, stdin: str = "") -> tuple[int, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = cli.main(["user", *args, "--data", str(data)])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_the_user_commands(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    code, text = _user_cmd(monkeypatch, capsys, data, "list")
    assert (code, "No users" in text) == (cli.EXIT_OK, True)
    code, text = _user_cmd(
        monkeypatch, capsys, data, "add", "Olive", "--role", "owner", "--password-stdin",
        stdin=PASSWORD + "\n",
    )  # fmt: skip
    assert (code, text) == (cli.EXIT_OK, "Added olive (owner).\n")
    code, text = _user_cmd(
        monkeypatch, capsys, data, "add", "esha", "--role", "estimator", "--name", "Esha S.",
        "--password-stdin", stdin="short\n",
    )  # fmt: skip
    assert (code, text) == (
        cli.EXIT_INPUT_ERROR,
        "error: a password needs at least 10 characters\n",
    )
    code, text = _user_cmd(
        monkeypatch, capsys, data, "add", "esha", "--role", "estimator", "--name", "Esha S.",
        "--password-stdin", stdin=PASSWORD + "\r\n",
    )  # fmt: skip
    assert code == cli.EXIT_OK and "LICENSING.md" in text
    accounts = auth.Accounts(Store(data).docs)
    assert accounts.check_password("esha", PASSWORD)["name"] == "Esha S."
    code, text = _user_cmd(monkeypatch, capsys, data, "disable", "olive")
    assert code == cli.EXIT_INPUT_ERROR and "last active owner" in text
    assert _user_cmd(monkeypatch, capsys, data, "role", "esha", "reviewer")[0] == cli.EXIT_OK
    code, text = _user_cmd(monkeypatch, capsys, data, "grant", "esha", "--project", "nope-1")
    assert (code, text) == (cli.EXIT_INPUT_ERROR, "error: not found: project nope-1\n")
    pid = Store(data).create_project("Synthetic")["id"]
    assert _user_cmd(monkeypatch, capsys, data, "grant", "ESHA", "--project", pid)[0] == 0
    assert accounts.members("projects", pid) == ["esha"]
    assert _user_cmd(monkeypatch, capsys, data, "revoke", "esha", "--project", pid)[0] == 0
    assert accounts.members("projects", pid) == []
    code, _ = _user_cmd(monkeypatch, capsys, data, "passwd", "esha", "--password-stdin",
                        stdin="another long password\n")  # fmt: skip
    assert code == cli.EXIT_OK
    assert accounts.check_password("esha", "another long password") is not None
    assert _user_cmd(monkeypatch, capsys, data, "disable", "nobody")[1] == (
        "error: not found: user nobody\n"
    )
    code, text = _user_cmd(monkeypatch, capsys, data, "list")
    assert "olive" in text and "esha" in text and "reviewer" in text and "owner" in text
    log = (data / "auth" / "audit.jsonl").read_text(encoding="utf-8")
    assert PASSWORD not in log and '"by": "(command line)"' in log


def test_serve_refuses_what_is_not_safe(tmp_path, monkeypatch, capsys):
    import uvicorn

    started = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: started.append((app, kw)))
    monkeypatch.delenv("BUILDMETRIC_AUTH", raising=False)
    monkeypatch.delenv("BUILDMETRIC_ALLOWED_HOSTS", raising=False)
    data = tmp_path / "data"

    def serve(*args):
        code = cli.main(["serve", "--data", str(data), "--no-browser", *args])
        return code, capsys.readouterr().err

    code, err = serve("--host", "0.0.0.0")
    assert code == cli.EXIT_INPUT_ERROR and not started
    assert "start with --auth" in err and "--allowed-host" in err
    code, err = serve("--auth")
    assert code == cli.EXIT_INPUT_ERROR and "no active owner" in err and not started
    auth.Accounts(Store(data).docs).add_user(
        "olive", name="Olive", role="owner", password=PASSWORD, by="test"
    )
    code, err = serve("--host", "0.0.0.0", "--auth")
    assert code == cli.EXIT_INPUT_ERROR and "--allowed-host" in err and not started
    monkeypatch.setenv("BUILDMETRIC_AUTH", "yes")
    assert serve()[0] == cli.EXIT_INPUT_ERROR
    monkeypatch.setenv("BUILDMETRIC_AUTH", "required")
    monkeypatch.setenv("BUILDMETRIC_ALLOWED_HOSTS", "bm.example.org, ")
    code, err = serve("--host", "0.0.0.0")
    assert code == cli.EXIT_OK and "AGPL" in err and "HTTPS" in err
    app, options = started[-1]
    assert app.state.gate.required is True
    assert options["host"] == "0.0.0.0" and options["proxy_headers"] is True
    assert options["forwarded_allow_ips"] == "127.0.0.1"
    remote = TestClient(app, base_url="https://bm.example.org", client=("203.0.113.9", 1))
    assert remote.get("/api/auth/session").json() == {"auth": "required", "user": None}
    assert TestClient(app, base_url="http://attacker.example").get("/").status_code == 400
    monkeypatch.delenv("BUILDMETRIC_AUTH")
    monkeypatch.delenv("BUILDMETRIC_ALLOWED_HOSTS")
    code, _ = serve()  # this computer, sign-in off, as always
    assert code == cli.EXIT_OK and started[-1][0].state.gate.required is False


def test_serve_problems_and_served_hosts():
    class NoUsers:
        def active_owners(self):
            return []

    none = frozenset()
    assert (
        auth.serve_problems("127.0.0.1", required=False, accounts=NoUsers(), allowed_hosts=none)
        == []
    )
    assert (
        auth.serve_problems("localhost", required=False, accounts=NoUsers(), allowed_hosts=none)
        == []
    )
    lan = auth.serve_problems("192.168.1.5", required=False, accounts=NoUsers(), allowed_hosts=none)
    assert len(lan) == 1 and "--auth" in lan[0]
    assert auth.served_hosts("127.0.0.1", none) == auth.LOCAL_HOSTS
    assert auth.served_hosts("192.168.1.5", none) == auth.LOCAL_HOSTS | {"192.168.1.5"}
    assert auth.served_hosts("0.0.0.0", frozenset({"BM.example.org:443"})) == (
        auth.LOCAL_HOSTS | {"bm.example.org"}
    )
    assert auth.served_hosts("[fe80::1]", none) == auth.LOCAL_HOSTS | {"fe80::1"}


# -- two changes of one account at the same moment (finding 10 of the December 2026 audit) --------


@pytest.fixture
def when_checked(monkeypatch):
    """Runs something exactly when the next password was checked, which takes most of a second: what
    an owner changes meanwhile used to be written over by the account as it was read before it."""
    real = auth.password_matches

    def after(change):
        waiting = [change]

        def matches(password, stored):
            found = real(password, stored)
            if waiting:
                waiting.pop()()
            return found

        monkeypatch.setattr(auth, "password_matches", matches)

    return after


def _sessions(app, login) -> int:
    docs = app.state.accounts.docs
    found = [json.loads(docs.get(f"auth/sessions/{i.name}")) for i in docs.files("auth/sessions")]
    return sum(s["login"] == login for s in found)


def test_an_account_disabled_while_it_signs_in_stays_disabled(app, team, when_checked):
    accounts = app.state.accounts
    when_checked(lambda: accounts.update_user("esha", by="olive", active=False))
    refused = _sign_in(TestClient(app), "esha")
    assert refused.status_code == 401
    assert accounts.user("esha")["active"] is False
    assert _sessions(app, "esha") == 0
    assert team["esha"].get("/api/projects").status_code == 401  # signed in before: out as well
    last = accounts.audit_log(1)[0]
    assert (last["event"], last["login"]) == ("sign-in failed", "esha")


def test_a_password_reset_while_the_old_one_signs_in_stands(app, team, when_checked):
    accounts, new = app.state.accounts, "another synthetic password"
    when_checked(lambda: accounts.update_user("esha", by="olive", password=new))
    assert _sign_in(TestClient(app), "esha").status_code == 401
    assert _sessions(app, "esha") == 0
    assert _sign_in(TestClient(app), "esha").status_code == 401
    assert _sign_in(TestClient(app), "esha", new).status_code == 200


def test_a_new_role_given_while_a_person_signs_in_is_kept(app, team, when_checked):
    accounts = app.state.accounts
    when_checked(lambda: accounts.update_user("esha", by="olive", role="reviewer", name="Esha R"))
    signed_in = _sign_in(TestClient(app), "esha")
    assert signed_in.status_code == 200
    assert (signed_in.json()["user"]["role"], signed_in.json()["user"]["name"]) == (
        "reviewer",
        "Esha R",
    )
    record = accounts.user("esha")
    assert (record["role"], record["name"]) == ("reviewer", "Esha R")
    assert record["last_sign_in"] is not None


def test_an_owners_reset_is_not_undone_by_the_users_own_change(app, team, when_checked):
    accounts, reset = app.state.accounts, "the password an owner set"
    when_checked(lambda: accounts.update_user("esha", by="olive", password=reset))
    mine = {"current": PASSWORD, "new": "the password the user wanted"}
    assert team["esha"].post("/api/auth/password", json=mine).status_code == 400
    assert _sessions(app, "esha") == 0
    assert _sign_in(TestClient(app), "esha", mine["new"]).status_code == 401
    assert _sign_in(TestClient(app), "esha", reset).status_code == 200


SESSION = r"auth/sessions/[0-9a-f]+\.json"


def test_a_session_begun_while_the_account_is_disabled_is_ended(app):
    """Disabled between the password's check and the session: nobody is left signed in."""
    _add(app, "olive", "owner")
    _add(app, "esha", "estimator")
    accounts = app.state.accounts
    with meanwhile(
        accounts.docs, SESSION, lambda: accounts.update_user("esha", by="olive", active=False)
    ):
        _sign_in(TestClient(app), "esha")
    assert accounts.user("esha")["active"] is False
    assert _sessions(app, "esha") == 0


def test_a_session_ended_while_it_is_used_stays_ended(app):
    """A request notes when the session was last used, every ten minutes. Signed out meanwhile (or
    by a password reset), that brought the session back."""
    accounts, clock = app.state.accounts, Clock()
    accounts.clock = clock
    _add(app, "olive", "owner")
    for ends in (accounts.end_session, lambda _: accounts.end_sessions("olive")):
        token = _token(_signed_in(app, "olive"))
        clock.advance(minutes=11)
        with meanwhile(accounts.docs, SESSION, partial(ends, token)):
            assert accounts.session_user(token)["login"] == "olive"
        assert accounts.session_user(token) is None


def test_access_set_twice_at_once_is_one_of_the_two(app, team):
    accounts = app.state.accounts
    a, b, c = (_project(team["olive"], name) for name in ("A", "B", "C"))
    accounts.set_access("ravi", "projects", [a], by="olive")
    with meanwhile(
        accounts.docs,
        r"auth/access/projects/.*",
        lambda: accounts.set_access("ravi", "projects", [c], by="olive"),
    ):
        accounts.set_access("ravi", "projects", [b], by="olive")
    assert accounts.granted("projects", "ravi") == {c}  # the one that came last, whole


def test_two_sign_ins_at_once_that_hash_the_password_again_both_go_in(
    app, when_checked, monkeypatch
):
    """The first sign-in after the setting was raised writes the password's new hash: another one of
    the same person, checked against the old hash meanwhile, is checked again, not turned away."""
    _add(app, "olive", "owner")
    monkeypatch.setattr(auth, "SCRYPT", auth.Scrypt(n=2**5, r=8, p=1))
    accounts = app.state.accounts
    when_checked(lambda: accounts.sign_in("olive", PASSWORD))
    assert accounts.sign_in("olive", PASSWORD) is not None
    assert _sessions(app, "olive") == 2


@pytest.mark.parametrize(
    ("said", "action"),
    [
        ("BOQ imported: 3 item(s)", "edit: BOQ imported: 3 item(s)"),
        ("rule set confirmed", "edit: rule set confirmed"),
        ("undo: back to version 2026", "edit: undo: back to version 2026"),
        ("  lines\tverified\n", "edit: lines verified"),
        ("\u202erule set\u2028confirmed\u200b", "edit: rule set confirmed"),
        ("edit", "edit: edit"),
    ],
)
def test_what_a_save_says_of_itself_is_no_action_of_the_server(team, said, action):
    """``?reason=`` was the audit log's action as it came: an estimator could write the line of an
    owner's confirmation, or of a check that never was (finding 20 of the December 2026 audit)."""
    olive, esha = team["olive"], team["esha"]
    pid = _project(esha)
    model = olive.get(f"/api/projects/{pid}").json()["model"]
    model["rooms"] = [{"id": "R1", "level": "GF", "name": "Hall"}]
    path = f"/api/projects/{pid}/model"
    assert esha.put(path, json=model, params={"reason": said}).status_code == 200
    line = olive.get(f"/api/projects/{pid}/audit").json()[0]
    assert (line["action"], line["by"]) == (action, "esha")
    kept = olive.get(f"/api/projects/{pid}/history").json()[0]
    assert kept["reason"].startswith("edit ")


def test_a_save_that_says_nothing_of_itself_is_an_edit(team):
    esha = team["esha"]
    pid = _project(esha)
    path = f"/api/projects/{pid}/model"
    model = esha.get(f"/api/projects/{pid}").json()["model"]
    for n, said in enumerate(("", " ", "\n\u200b")):
        model["rooms"] = [{"id": f"R{n}", "level": "GF", "name": "Hall"}]
        assert esha.put(path, json=model, params={"reason": said}).status_code == 200
        assert esha.get(f"/api/projects/{pid}/audit").json()[0]["action"] == "edit"
    assert esha.put(path, json=model, params={"reason": "x" * 81}).status_code == 422
