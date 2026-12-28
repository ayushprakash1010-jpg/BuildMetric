"""M16: a change the copilot proposes over a filter ("every ROOM's skirting height 150"). Code runs
the filter, checks each entry it selects as a change of its own, shows them, and applies them in
one person's decision, each changed entry with a review note; or refuses the whole change. With a
fake model: nothing reaches a network."""

import pytest

from buildmetric.ai import copilot as ai
from buildmetric.app.copilot import select
from buildmetric.app.measure import take_off
from tests.test_copilot import Asking, last, said


@pytest.fixture
def make(tmp_path):
    return lambda **answers: Asking(tmp_path, **answers)


def _where(collection, field, value, *, where=None, op="contains", match="ROOM"):
    return {
        "op": "set_where",
        "collection": collection,
        "where": where if where is not None else [{"field": "name", "op": op, "value": match}],
        "field": field,
        "value": value,
        "why": "asked",
    }


def _rooms(app, name):
    return [r for r in app.model()["rooms"] if r.get("name") == name]


def test_a_change_over_a_filter_is_expanded_by_code_and_changes_nothing_until_applied(
    make, tmp_path
):
    app = make(
        copilot=said("Proposed.", changes=[_where("rooms", "skirting_height_mm", "150", op="is")])
    )
    app.good(tmp_path)
    before = app.store.model_bytes(app.pid)
    conversation = app.ask("Set the skirting height of every ROOM to 150")
    assert app.store.model_bytes(app.pid) == before  # asking changed nothing
    (change,) = last(conversation)["changes"]
    rooms = _rooms(app, "ROOM")
    assert len(rooms) == 2  # the synthetic plan has two room entries named ROOM
    ids = [r["id"] for r in rooms]
    assert change["op"] == "set_where" and change["matched"] == ids
    assert [e["target"] for e in change["entries"]] == ids
    assert all(e["before"] is None for e in change["entries"])
    assert change["value"] == 150 and change["skipped"] == []
    assert change["text"] == "2 rooms where name is ROOM: skirting height -> 150 mm"
    assert change["entries"][0]["text"] == f"Room {ids[0]}: skirting height not set -> 150 mm"

    done = app.decide(conversation, [change])
    assert done["done"]["applied"] == [change["key"]] and done["done"]["model_changed"]
    for room in _rooms(app, "ROOM"):
        assert room["skirting_height_mm"] == 150
        assert room["review_note"].startswith(
            "Changed through the copilot, one of 2 rooms where name is ROOM: skirting height "
            '150 mm (was not set), asked "Set the skirting height'
        )
    # Rooms the filter did not select are as they were, with no note.
    others = [r for r in app.model()["rooms"] if r.get("name") != "ROOM"]
    assert others and all("skirting_height_mm" not in r and "review_note" not in r for r in others)
    # Their lines stay NEEDS_REVIEW until a person clears the note (the engine measures them).
    result = take_off(app.store, app.pid).result
    for line in result.all_lines():
        if set(line.sources) & set(ids):
            assert line.status.value == "NEEDS_REVIEW"
    assert any(
        e["action"] == "Copilot changes applied" and e["detail"] == [change["text"]]
        for e in app.audit()
    )
    again = app.decide(conversation, [change])
    assert again["done"]["refused"] == {change["key"]: "it was applied already"}


def test_entries_already_so_are_left_and_said(make, tmp_path):
    app = make(
        copilot=said("Proposed.", changes=[_where("rooms", "skirting_height_mm", "150", op="is")])
    )
    model = app.good(tmp_path)
    first = next(r for r in model["rooms"] if r.get("name") == "ROOM")
    first["skirting_height_mm"] = 150
    app.model(**model)
    (change,) = last(app.ask("Every ROOM's skirting 150"))["changes"]
    assert len(change["matched"]) == 2 and len(change["entries"]) == 1
    (left,) = change["skipped"]
    assert (left["text"], left["why"]) == (f"Room {first['id']}", "it is 150 mm already")
    assert change["text"].startswith("1 room where name is ROOM")


NONE = "none of the 2 rooms where name contains ROOM changes: "
BAD_FILTER = [{"field": "colour", "op": "is", "value": "red"}]


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        # Nothing matches: set aside, nothing to apply
        (
            _where("rooms", "dado_height_mm", "2100", match="BATHROOM-NONE"),
            "no rooms where name contains BATHROOM-NONE: nothing to change",
        ),
        # No filter at all: never "every entry" by default
        (
            _where("rooms", "dado_height_mm", "2100", where=[]),
            "a change of several entries needs a filter saying which ones",
        ),
        # A field outside the allowlist, or of the wrong type
        (_where("rooms", "id", "X"), NONE + "id is not changed through the copilot"),
        (
            _where("rooms", "review_note", "ok"),
            NONE + "review_note is not changed through the copilot",
        ),
        (
            _where("rooms", "dado_height_mm", "2.1 m"),
            NONE + "'2.1 m' is not a value dado_height_mm can take (give sizes in mm)",
        ),
        (_where("rooms", "colour", "red"), NONE + "rooms have no field 'colour'"),
        # A filter on a field the entries do not have
        (_where("rooms", "dado_height_mm", "2100", where=BAD_FILTER), "rooms have no field colour"),
        # A collection the copilot does not change, or none at all
        (
            _where("beams", "depth_mm", "300"),
            "beams are not changed through the copilot: change them on their tab",
        ),
        (_where("", "depth_mm", "300"), "name the collection"),
        # More filters than a list lookup takes
        (
            _where(
                "rooms", "dado_height_mm", "2100", where=[{"field": "name", "op": "present"}] * 4
            ),
            "at most 3 filters",
        ),
    ],
)
def test_a_change_over_a_filter_is_refused_with_zero_writes(make, tmp_path, raw, why):
    app = make(copilot=said("Proposed.", changes=[raw]))
    app.good(tmp_path)
    before = app.store.model_bytes(app.pid)
    turn = last(app.ask("Change them"))
    assert turn["changes"] == []
    assert [s["why"] for s in turn["set_aside"]] == [why]
    assert app.store.model_bytes(app.pid) == before


def test_a_change_over_a_filter_is_refused_whole_when_one_entry_changed(make, tmp_path):
    app = make(
        copilot=said("Proposed.", changes=[_where("rooms", "skirting_height_mm", "150", op="is")])
    )
    app.good(tmp_path)
    conversation = app.ask("Every ROOM's skirting 150")
    (change,) = last(conversation)["changes"]
    model = app.model()
    second = [r for r in model["rooms"] if r.get("name") == "ROOM"][1]
    second["skirting_height_mm"] = 100
    app.model(**model)
    before = app.store.model_bytes(app.pid)
    done = app.decide(conversation, [change])
    assert done["done"]["refused"] == {
        change["key"]: f"{second['id']} is 100 mm now, not not set: ask again"
    }
    assert done["done"]["applied"] == [] and not done["done"]["model_changed"]
    assert app.store.model_bytes(app.pid) == before  # neither was changed
    assert last(app.conversation(conversation["id"]))["changes"][0]["status"] == "refused"


def test_a_change_over_a_filter_is_refused_when_the_filter_selects_others_now(make, tmp_path):
    app = make(
        copilot=said("Proposed.", changes=[_where("rooms", "skirting_height_mm", "150", op="is")])
    )
    app.good(tmp_path)
    conversation = app.ask("Every ROOM's skirting 150")
    (change,) = last(conversation)["changes"]
    model = app.model()
    office = next(r for r in model["rooms"] if r.get("name") == "OFFICE")
    office["name"] = "ROOM"  # a third room the preview did not show
    app.model(**model)
    before = app.store.model_bytes(app.pid)
    done = app.decide(conversation, [change])
    assert done["done"]["refused"] == {
        change["key"]: "the filter selects 3 rooms now, not the 2 proposed: ask again"
    }
    assert app.store.model_bytes(app.pid) == before


def test_a_single_change_keeps_its_key_and_works_as_before():
    one = ai.Change(
        op="set", collection="rooms", target="R1", field="length_mm", before=1, value=2, text="t"
    )
    # The key of a single change is made of what it always was (bulk fields left out).
    import hashlib
    import json

    content = ["set", "rooms", "R1", "length_mm", 1, 2, None, None]
    raw = json.dumps(content, sort_keys=True, ensure_ascii=False, default=str)
    assert one.keyed().key == hashlib.sha256(raw.encode()).hexdigest()[:16]
    bulk = one.model_copy(update={"op": "set_where", "matched": ["R1"]})
    assert bulk.keyed().key != one.keyed().key


def test_select_filters_as_a_list_lookup_does():
    entries = [
        {"id": "A", "name": "Toilet 1", "dado_height_mm": 1200},
        {"id": "B", "name": "TOILET 2"},
        {"id": "C", "name": "Kitchen"},
        "not an entry",
    ]
    where = [ai.Where(field="name", op="contains", value="toilet")]
    assert [e["id"] for e in select(entries, where)] == ["A", "B"]
    where.append(ai.Where(field="dado_height_mm", op="missing"))
    assert [e["id"] for e in select(entries, where)] == ["B"]


# -- a change asked of a type, and what is not taken ---------------------------------------------


def _type_set(field, value, target="W1"):
    return {
        "op": "set",
        "collection": "opening_types",
        "target": target,
        "field": field,
        "value": value,
        "why": "asked",
    }


def test_a_field_of_the_openings_asked_of_their_type_changes_every_opening_of_it(make, tmp_path):
    app = make(copilot=said("I have proposed it.", changes=[_type_set("sill_finish", "granite")]))
    model = app.good(tmp_path)
    windows = [o["id"] for o in model["openings"] if o["type"] == "W1"]
    assert len(windows) > 1
    turn = last(app.ask("The sill finish of W1 is granite"))
    (change,) = turn["changes"]
    assert (change["op"], change["collection"]) == ("set_where", "openings")
    assert change["where"] == [{"field": "type", "op": "is", "value": "W1"}]
    assert [e["target"] for e in change["entries"]] == windows
    assert turn["set_aside"] == []


def test_a_change_that_is_not_taken_is_marked_as_one(make, tmp_path):
    raw = [_type_set("colour", "red"), {**_type_set("width_mm", "900"), "collection": "openings"}]
    raw[1]["target"] = "GF-O1"
    app = make(copilot=said("I have proposed both.", changes=raw))
    model = app.good(tmp_path)
    raw[1]["target"] = model["openings"][0]["id"]
    turn = last(app.ask("Paint W1 red, and the opening 900 wide"))
    assert turn["changes"] == []
    aside = turn["set_aside"]
    assert [s["change"] for s in aside] == [True, True]  # the page says so beside the answer
    assert aside[0]["why"] == "types have no field 'colour'"
    assert aside[1]["why"].startswith("openings have no field 'width_mm': types")
    assert aside[1]["why"].endswith("have it")
