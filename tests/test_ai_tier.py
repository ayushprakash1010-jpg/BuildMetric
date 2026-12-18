"""The key's tier as its owner declares it, the client-data gate, and the AI settings on hosted
stores (M16): nothing of a project marked as holding client data is sent on a key not declared
paid, and on hosted stores the settings come from the environment, never from a page that would
lose them. Everything synthetic; the fake model records what would have been sent."""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from buildmetric.ai.client import PACER, REQUESTS_PER_MINUTE, pacer_for
from buildmetric.ai.gateway import CLIENT_DATA_ON_FREE_TIER
from buildmetric.ai.settings import (
    ENV_REQUESTS_PER_MINUTE,
    ENV_TIER,
    PAID_REQUESTS_PER_MINUTE,
    AISettings,
)
from buildmetric.app.api import HOSTED_SETTINGS, create_app
from tests.test_ai_prepare import App
from tests.test_memory import ITEMS, Firm, _boq

KEY = "AQ.synthetic-test-key-0123456789"
BLOCKED = f"{CLIENT_DATA_ON_FREE_TIER}."


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("GEMINI_API_KEY", ENV_TIER, ENV_REQUESTS_PER_MINUTE, "BUILDMETRIC_STORE"):
        monkeypatch.delenv(name, raising=False)


# -- the tier and the pace ------------------------------------------------------------------------


def test_the_free_tier_is_the_default_and_keeps_its_pace():
    settings = AISettings()
    assert settings.effective_tier() == "free" and settings.tier_source() == "default"
    assert settings.pace() == REQUESTS_PER_MINUTE == 8
    # A pace saved for a paid key does not speed up a free one.
    assert AISettings(tier="free", requests_per_minute=120).pace() == 8
    assert settings.model == "gemini-3.5-flash-lite"  # the tier never changes the model
    assert AISettings(tier="paid").model == "gemini-3.5-flash-lite"


def test_a_paid_key_is_paced_as_its_owner_sets():
    assert AISettings(tier="paid").pace() == PAID_REQUESTS_PER_MINUTE == 60
    assert AISettings(tier="paid", requests_per_minute=120).pace() == 120
    shown = AISettings(tier="paid", requests_per_minute=30).public()
    assert (shown["tier"], shown["tier_source"], shown["requests_per_minute"]) == (
        "paid",
        "settings",
        30,
    )
    for bad in ({"tier": "gold"}, {"requests_per_minute": 0}, {"requests_per_minute": 1001}):
        with pytest.raises(ValidationError):
            AISettings(**bad)


def test_the_environment_declares_the_tier_when_nothing_is_saved(monkeypatch):
    monkeypatch.setenv(ENV_TIER, "Paid")
    settings = AISettings()
    assert settings.effective_tier() == "paid" and settings.tier_source() == "environment"
    assert settings.pace() == 60
    monkeypatch.setenv(ENV_REQUESTS_PER_MINUTE, "30")
    assert settings.pace() == 30
    for bad in ("fast", "0", "5000"):  # not understood: the paid default, never a guess
        monkeypatch.setenv(ENV_REQUESTS_PER_MINUTE, bad)
        assert settings.pace() == 60
    assert AISettings(tier="free").effective_tier() == "free"  # saved wins over the environment
    monkeypatch.setenv(ENV_TIER, "premium")  # not "paid": free
    assert AISettings().effective_tier() == "free"


def test_one_pacer_per_pace_in_the_process():
    assert pacer_for(REQUESTS_PER_MINUTE) is PACER
    assert pacer_for(60) is pacer_for(60) and pacer_for(60) is not PACER


def test_an_owner_declares_the_tier_in_settings(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    shown = client.get("/api/settings").json()["ai"]
    assert (shown["tier"], shown["requests_per_minute"], shown["saved_here"]) == ("free", 8, True)
    assert shown["hosted_notice"] is None
    r = client.put("/api/settings", json={"tier": "paid", "requests_per_minute": 30})
    assert r.status_code == 200, r.text
    assert (r.json()["ai"]["tier"], r.json()["ai"]["requests_per_minute"]) == ("paid", 30)
    saved = json.loads((tmp_path / "data" / "settings.json").read_text())["ai"]
    assert (saved["tier"], saved["requests_per_minute"]) == ("paid", 30)

    # 0 goes back to the paid default; free again keeps the free pace whatever is saved.
    def pace(body):
        return client.put("/api/settings", json=body).json()["ai"]["requests_per_minute"]

    assert pace({"requests_per_minute": 0}) == 60
    assert pace({"tier": "free"}) == 8
    for bad in ({"tier": "gold"}, {"requests_per_minute": 1001}, {"requests_per_minute": -1}):
        assert client.put("/api/settings", json=bad).status_code == 422


# -- the client-data gate -------------------------------------------------------------------------


def test_nothing_of_a_client_data_project_is_sent_on_a_free_key(tmp_path):
    app = App(tmp_path)  # AI allowed; the fake answers nothing, so any request would fail
    view = app.client.get(app.url("/ai")).json()
    assert (view["client_data"], view["tier"], view["blocked"]) == (None, "free", None)
    r = app.client.put(app.url("/ai/client-data"), json={"client_data": True})
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["client_data"]["at"] and view["blocked"] == CLIENT_DATA_ON_FREE_TIER
    assert view["consent"] is not None  # consent stays as it was; the gate is on top of it
    for method, path, body in [
        ("post", "/ai/prepare", None),
        ("post", "/ai/resume", None),
        ("post", "/check/ai", None),
        ("post", "/check/ai/resume", None),
        ("post", "/ai/boq", {}),
        ("post", "/ai/finishes", None),
        ("post", "/copilot", {"question": "Which rooms have no skirting?"}),
    ]:
        r = getattr(app.client, method)(app.url(path), **({"json": body} if body else {}))
        assert (r.status_code, r.json()["detail"]) == (403, BLOCKED), path
    assert app.fake.questions == []  # nothing was sent, nothing asked
    assert app.client.get(app.url("/ai")).json()["requests_last_day"] == 0
    audit = [e["action"] for e in app.client.get(app.url("/audit")).json()]
    assert "Project marked as holding client data" in audit


def test_a_key_declared_paid_lets_a_client_data_project_through(tmp_path):
    app = App(tmp_path)
    app.client.put(app.url("/ai/client-data"), json={"client_data": True})
    assert app.client.put("/api/settings", json={"tier": "paid"}).status_code == 200
    view = app.client.get(app.url("/ai")).json()
    assert (view["tier"], view["blocked"]) == ("paid", None) and view["client_data"]
    # No room names to ask about: the route passes the gate and sends nothing.
    r = app.client.post(app.url("/ai/finishes"))
    assert r.status_code == 200, r.text
    assert app.fake.questions == []


def test_unmarking_a_project_opens_the_gate_again_and_is_audited(tmp_path):
    app = App(tmp_path)
    app.client.put(app.url("/ai/client-data"), json={"client_data": True})
    view = app.client.put(app.url("/ai/client-data"), json={"client_data": False}).json()
    assert (view["client_data"], view["blocked"]) == (None, None)
    assert app.client.post(app.url("/ai/finishes")).status_code == 200
    audit = [e["action"] for e in app.client.get(app.url("/audit")).json()]
    assert audit.count("Project marked as holding client data") == 1
    assert "Project no longer marked as holding client data" in audit
    # Marking it twice writes nothing the second time; the body is strict.
    app.client.put(app.url("/ai/client-data"), json={"client_data": True})
    app.client.put(app.url("/ai/client-data"), json={"client_data": True})
    audit = [e["action"] for e in app.client.get(app.url("/audit")).json()]
    assert audit.count("Project marked as holding client data") == 2
    assert app.client.put(app.url("/ai/client-data"), json={"holds": True}).status_code == 422


def test_an_estimate_leaves_out_its_client_data_blocks_on_a_free_key(tmp_path):
    firm = Firm(tmp_path, boq_mapping=_boq({"code": "1", "calculator": "flooring", "finish": "t"}))
    a = firm.project("Block A", allow=True)
    b = firm.project("Block B", allow=True)
    for pid in (a, b):
        firm.model(pid, boq_items=ITEMS)
    r = firm.client.put(firm.url(b, "/ai/client-data"), json={"client_data": True})
    assert r.status_code == 200, r.text
    eid = firm.estimate(("A", a), ("B", b))
    blocks = {x["id"]: x for x in firm.client.get(f"/api/estimates/{eid}/ai").json()["blocks"]}
    assert blocks["A"]["client_data"] is None and blocks["B"]["client_data"]["at"]
    r = firm.client.post(f"/api/estimates/{eid}/ai/prepare")
    assert r.status_code == 200, r.text
    assert r.json()["started"] == ["A"]
    assert "holding client data" in r.json()["skipped"]["B"]
    assert firm.runs.wait(a)
    assert firm.fake.asked("boq_mapping") == 1  # block A's question only
    assert firm.client.get(firm.url(b, "/ai")).json()["requests_last_day"] == 0


# -- hosted stores --------------------------------------------------------------------------------


def _saved(tmp_path):
    """A settings.json in the data folder, as a container's own folder might hold one."""
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    body = {"ai": {"model": "gemini-3.5-flash-lite", "api_key": KEY, "tier": "paid"}}
    (data / "settings.json").write_text(json.dumps(body), encoding="utf-8")
    return data


def test_on_hosted_stores_the_settings_come_from_the_environment(tmp_path, monkeypatch):
    data = _saved(tmp_path)
    before = (data / "settings.json").read_bytes()
    client = TestClient(create_app(data, hosted=True))
    shown = client.get("/api/settings").json()["ai"]
    assert (shown["saved_here"], shown["hosted_notice"]) == (False, HOSTED_SETTINGS)
    assert "GEMINI_API_KEY" in shown["hosted_notice"] and ENV_TIER in shown["hosted_notice"]
    # The file is not read: its key and tier would be gone on the next restart anyway.
    assert (shown["has_key"], shown["tier"]) == (False, "free")
    r = client.put("/api/settings", json={"api_key": KEY})
    assert (r.status_code, r.json()["detail"]) == (409, HOSTED_SETTINGS)
    assert (data / "settings.json").read_bytes() == before  # nothing written
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setenv(ENV_TIER, "paid")
    monkeypatch.setenv(ENV_REQUESTS_PER_MINUTE, "30")
    shown = client.get("/api/settings").json()["ai"]
    assert (shown["has_key"], shown["key_source"]) == (True, "environment")
    assert KEY not in str(shown)
    assert (shown["tier"], shown["tier_source"], shown["requests_per_minute"]) == (
        "paid",
        "environment",
        30,
    )


def test_a_missing_key_on_hosted_stores_names_the_environment(tmp_path):
    client = TestClient(create_app(_saved(tmp_path), hosted=True))
    r = client.post("/api/settings/test")
    assert r.status_code == 400 and "GEMINI_API_KEY" in r.json()["detail"]


def test_hosted_mode_is_read_from_the_store_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("BUILDMETRIC_STORE", "hosted")
    client = TestClient(create_app(_saved(tmp_path)))
    assert client.get("/api/settings").json()["ai"]["saved_here"] is False
    monkeypatch.setenv("BUILDMETRIC_STORE", "local")
    local = TestClient(create_app(tmp_path / "data"))
    shown = local.get("/api/settings").json()["ai"]
    # This computer's settings are saved and read as always.
    assert (shown["saved_here"], shown["has_key"], shown["tier"]) == (True, True, "paid")
