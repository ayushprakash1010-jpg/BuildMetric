"""Asking Gemini within the free tier's limits: pacing, busy answers, the daily limit, and what
is never shown. The service is a fake; no test sends anything."""

import io
import json
import threading
import urllib.error
from datetime import UTC, datetime

import pytest

from buildmetric.ai import client as ai_client
from buildmetric.ai.client import (
    AIBusy,
    AIError,
    AIRefused,
    AIStopped,
    DailyLimit,
    GeminiClient,
    Pacer,
    Picture,
    Question,
)
from buildmetric.ai.gateway import (
    CLIENT_DATA_ON_FREE_TIER,
    ClientDataOnFreeTier,
    Gateway,
    NotAllowed,
    blocked,
    looks_priced,
    without_prices,
)

KEY = "synthetic-key-0123456789"
QUESTION = Question("t", ("What?", Picture(b"png")), {"type": "object"}, system="Be exact.")
NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)


class Clock:
    """Time that passes only when something sleeps."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def _body(answer, **usage):
    return json.dumps(
        {
            "status": "completed",
            "steps": [
                {"type": "thought", "content": [{"type": "text", "text": "hmm"}]},
                {"type": "output", "content": [{"type": "text", "text": json.dumps(answer)}]},
            ],
            "usage": usage or {"total_input_tokens": 90, "total_tokens": 100},
        }
    ).encode()


def _error(code, text="", retry=None):
    headers = {"Retry-After": str(retry)} if retry is not None else {}
    return urllib.error.HTTPError("u", code, "x", headers, io.BytesIO(text.encode()))


class Service:
    """Gives the answers in turn and records when and what it was asked."""

    def __init__(self, clock, *answers):
        self.clock, self.answers, self.requests = clock, list(answers), []

    def __call__(self, request, timeout):
        self.requests.append((self.clock(), request))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)


@pytest.fixture
def ask(monkeypatch):
    clock = Clock()

    def make(*answers):
        service = Service(clock, *answers)
        monkeypatch.setattr(ai_client.urllib.request, "urlopen", service)
        pacer = Pacer(8, clock=clock, sleep=clock.sleep)
        return GeminiClient(KEY, pacer=pacer, now=lambda: NOW), service

    return make


def test_one_question_and_its_answer(ask):
    client, service = ask(_body({"ok": 1}))
    reply = client.ask(QUESTION)
    assert reply.answer == {"ok": 1}  # the thought is left out
    # 100 tokens in all, 90 of them the question: 10 written
    assert (reply.usage.prompt_tokens, reply.usage.output_tokens) == (90, 10)
    request = service.requests[0][1]
    assert request.get_header("X-goog-api-key") == KEY
    assert KEY not in request.full_url
    sent = json.loads(request.data)
    assert sent["model"] == "gemini-3.5-flash-lite"
    assert sent["store"] is False
    assert sent["generation_config"] == {"thinking_level": "medium"}
    assert [part["type"] for part in sent["input"]] == ["text", "image"]


def test_requests_are_spaced_below_ten_a_minute(ask):
    client, service = ask(*[_body({})] * 10)
    for _ in range(10):
        client.ask(QUESTION)
    times = [t for t, _ in service.requests]
    assert times == [7.5 * n for n in range(10)]  # 60 s / 8 = 7.5 s apart
    # whatever minute is looked at, at most 8 requests started in it
    assert max(sum(1 for t in times if s <= t < s + 60) for s in times) == 8


def test_a_busy_service_is_asked_three_times_in_all(ask):
    client, service = ask(*[_error(503)] * 9)
    logged = []
    with pytest.raises(AIBusy, match=r"busy \(asked 3 time"):
        client.ask(QUESTION, log=lambda *entry: logged.append(entry))
    assert len(service.requests) == 3
    assert [entry[0] for entry in logged] == [503, 503, 503]  # each counts in the day's limit


def test_busy_once_then_answered(ask):
    client, service = ask(_error(503), _error(429, "quota per minute", retry=12), _body({"a": 1}))
    assert client.ask(QUESTION).usage.requests == 3
    first, second, third = (t for t, _ in service.requests)
    # 10 s after the first failure; then the 12 s the service asked for
    assert (second - first, third - second) == (10, 12)


def test_the_daily_limit_is_not_asked_again(ask):
    text = "You exceeded your quota: requests per day. Please retry in 13h6m14s."
    client, service = ask(_error(429, text))
    with pytest.raises(DailyLimit) as caught:
        client.ask(QUESTION)
    # 08:00:00 + 13 h 6 min 14 s = 21:06:14
    assert caught.value.until == datetime(2026, 1, 5, 21, 6, 14, tzinfo=UTC)
    assert len(service.requests) == 1


def test_a_long_wait_without_words_is_the_daily_limit_too(ask):
    client, _ = ask(_error(429, "quota", retry=7200))
    with pytest.raises(DailyLimit) as caught:
        client.ask(QUESTION)
    assert caught.value.until == datetime(2026, 1, 5, 10, 0, tzinfo=UTC)  # 7200 s = 2 h


def test_the_daily_limit_without_a_wait_lasts_until_midnight_in_california(ask):
    """The free tier's day is counted in Pacific time: without a wait in the answer, it is asked
    again at the next midnight in America/Los_Angeles, not after a guessed hour."""
    client, service = ask(_error(429, "You exceeded your quota: requests per day."))
    with pytest.raises(DailyLimit) as caught:
        client.ask(QUESTION)
    # NOW is 5 Jan 2026 08:00 UTC = 5 Jan 00:00 PST (UTC-8): the next midnight is 6 Jan
    # 00:00 PST = 6 Jan 08:00 UTC, 24 h on.
    assert caught.value.until == datetime(2026, 1, 6, 8, 0, tzinfo=UTC)
    assert "06 Jan 08:00 UTC" in str(caught.value)
    assert len(service.requests) == 1


# (now, the next Pacific midnight), both in UTC: winter (PST, UTC-8) and summer (PDT, UTC-7),
# and the days the clocks change (2:00 on 8 March and 1 November 2026).
PACIFIC_MIDNIGHTS = [
    (datetime(2026, 1, 5, 7, 59, tzinfo=UTC), datetime(2026, 1, 5, 8, 0, tzinfo=UTC)),
    (datetime(2026, 1, 5, 8, 0, tzinfo=UTC), datetime(2026, 1, 6, 8, 0, tzinfo=UTC)),
    (datetime(2026, 7, 1, 12, 0, tzinfo=UTC), datetime(2026, 7, 2, 7, 0, tzinfo=UTC)),
    (datetime(2026, 7, 1, 6, 30, tzinfo=UTC), datetime(2026, 7, 1, 7, 0, tzinfo=UTC)),
    # 7 Mar 20:00 PST: midnight of 8 Mar is still PST (the clocks go forward at 2:00).
    (datetime(2026, 3, 8, 4, 0, tzinfo=UTC), datetime(2026, 3, 8, 8, 0, tzinfo=UTC)),
    # 8 Mar 12:00 PDT: the next midnight, of 9 Mar, is PDT.
    (datetime(2026, 3, 8, 19, 0, tzinfo=UTC), datetime(2026, 3, 9, 7, 0, tzinfo=UTC)),
    # 31 Oct 20:00 PDT: midnight of 1 Nov is still PDT (the clocks go back at 2:00).
    (datetime(2026, 11, 1, 3, 0, tzinfo=UTC), datetime(2026, 11, 1, 7, 0, tzinfo=UTC)),
    # 1 Nov 12:00 PST: the next midnight, of 2 Nov, is PST.
    (datetime(2026, 11, 1, 20, 0, tzinfo=UTC), datetime(2026, 11, 2, 8, 0, tzinfo=UTC)),
]


@pytest.mark.parametrize(("now", "midnight"), PACIFIC_MIDNIGHTS)
def test_the_next_pacific_midnight_without_the_time_zone_database(monkeypatch, now, midnight):
    # As on Windows without the tzdata package: the US rule, applied by BuildMetric itself.
    monkeypatch.setattr(ai_client, "_pacific", lambda: None)
    assert ai_client.next_pacific_midnight(now) == midnight


@pytest.mark.parametrize(("now", "midnight"), PACIFIC_MIDNIGHTS)
def test_the_next_pacific_midnight_with_the_time_zone_database(now, midnight):
    if ai_client._pacific() is None:
        pytest.skip("no time zone database here (Windows without tzdata)")
    assert ai_client.next_pacific_midnight(now) == midnight


@pytest.mark.parametrize(("code", "kind"), [(403, AIRefused), (404, AIRefused), (400, AIError)])
def test_a_refusal_is_not_repeated_and_never_quotes_the_service(ask, code, kind):
    client, service = ask(_error(code, f"bad key {KEY}"))
    with pytest.raises(kind) as caught:
        client.ask(QUESTION)
    assert KEY not in str(caught.value)
    assert len(service.requests) == 1


@pytest.mark.parametrize("body", [b"<html>", b"[]", b'{"status": "failed", "steps": []}'])
def test_an_answer_that_is_none_is_an_error(ask, body):
    client, _ = ask(body)
    with pytest.raises(AIError):
        client.ask(QUESTION)


def test_waiting_ends_when_a_person_stops_it(ask):
    client, service = ask(_body({}), _body({}))
    client.ask(QUESTION)
    stop = threading.Event()
    stop.set()
    with pytest.raises(AIStopped):
        client.ask(QUESTION, stop=stop)
    assert len(service.requests) == 1


# -- the gateway -----------------------------------------------------------------------------


class Book:
    def __init__(self, allowed=True, client_data=False):
        self.ok, self.answers, self.entries = allowed, {}, []
        self.holds = client_data

    def allowed(self):
        return self.ok

    def client_data(self):
        return self.holds

    def answer(self, key):
        return self.answers.get(key)

    def keep(self, key, record):
        self.answers[key] = record

    def log(self, entry):
        self.entries.append(entry)


def test_nothing_is_sent_without_consent(ask):
    client, service = ask(_body({}))
    book = Book(allowed=False)
    with pytest.raises(NotAllowed):
        Gateway(client, book).ask(QUESTION)
    assert service.requests == [] and book.entries == []


def test_the_same_question_is_sent_once(ask):
    client, service = ask(_body({"a": 1}), _body({"a": 2}))
    book = Book()
    gateway = Gateway(client, book)
    assert gateway.ask(QUESTION).answer == {"a": 1}
    again = gateway.ask(QUESTION)
    assert again.answer == {"a": 1} and again.usage.cached
    assert len(service.requests) == 1
    other = Question("t", ("What?", Picture(b"another")), {"type": "object"}, system="Be exact.")
    assert gateway.ask(other).answer == {"a": 2}  # another picture is another question
    # The log says what it cost, never what was asked or answered.
    assert len(book.entries) == 2
    assert set(book.entries[0]) == {
        "at", "task", "model", "status", "seconds", "prompt_tokens", "output_tokens",
    }  # fmt: skip


def test_consent_withdrawn_stops_kept_answers_too(ask):
    client, _ = ask(_body({"a": 1}))
    book = Book()
    gateway = Gateway(client, book)
    gateway.ask(QUESTION)
    book.ok = False
    with pytest.raises(NotAllowed):
        gateway.ask(QUESTION)


def test_nothing_of_a_client_data_project_is_sent_on_a_free_key(ask):
    client, service = ask(_body({"a": 1}))
    book = Book(client_data=True)
    with pytest.raises(ClientDataOnFreeTier) as raised:
        Gateway(client, book).ask(QUESTION)  # the tier left out is free
    assert str(raised.value) == CLIENT_DATA_ON_FREE_TIER and "nothing was sent" in str(raised.value)
    assert isinstance(raised.value, NotAllowed)  # a run stops on it as on consent withdrawn
    assert service.requests == [] and book.entries == [] and book.answers == {}
    with pytest.raises(ClientDataOnFreeTier):
        Gateway(client, book, tier="free").ask(QUESTION)
    assert service.requests == []


def test_a_kept_answer_is_not_handed_out_once_the_project_is_marked(ask):
    client, service = ask(_body({"a": 1}), _body({"b": 2}))
    book = Book()
    Gateway(client, book).ask(QUESTION)
    assert len(service.requests) == 1
    book.holds = True  # an owner marks the project as holding client data
    with pytest.raises(ClientDataOnFreeTier):
        Gateway(client, book).ask(QUESTION)
    assert len(service.requests) == 1
    # Declared paid, the kept answer is given again and nothing new is sent for it.
    paid = Gateway(client, book, tier="paid")
    assert paid.ask(QUESTION).usage.cached and len(service.requests) == 1
    other = Question("t", ("Another?",), {"type": "object"})
    assert paid.ask(other).answer == {"b": 2} and len(service.requests) == 2


def test_only_client_data_on_a_key_not_declared_paid_is_blocked():
    assert blocked(False, "free") is False
    assert blocked(False, "paid") is False
    assert blocked(True, "free") is True
    assert blocked(True, "paid") is False
    assert blocked(True, "unknown") is True  # anything but paid is taken as free


@pytest.mark.parametrize(
    ("text", "priced"),
    [
        ("S.No Description Qty Rate Amount", True),
        ("ITEM RATE (Rs.) AMT", True),
        ("SEPARATE DRAWING, THE AMOUNT OF COVER", False),  # "rate" inside another word
        ("Application rate 2 kg per sqm", False),
    ],
)
def test_priced_pages_are_known_by_their_columns(text, priced):
    assert looks_priced(text) is priced


def test_sums_of_money_are_blanked_and_sizes_are_not():
    assert without_prices("Tiles 600x600 mm costing Rs. 1,250/- per sqm") == (
        "Tiles 600x600 mm costing (price) per sqm"
    )
    assert without_prices("basic rate ₹ 450.50, 12 mm thick 1:6") == (
        "basic rate (price), 12 mm thick 1:6"
    )
