"""M6c-1: bar groups drafted from the reinforcement of structural schedules (``draft_bars.py``).

Synthetic drawings only (``tests/drawing_builder.py``). What a schedule gives is drafted; what it
does not give stays None, so those bars are MISSING_INFO; every drafted group has a review note,
so its bars are NEEDS_REVIEW until a person clears it. Applied again, the schedule's values come
from it again and what a person entered is kept. Lengths are worked out by hand beside each
assertion (india_pwd_default: cover footing 50, column 40; laps 50d; tie hooks 10d, min 75 mm).
"""

import io
from decimal import Decimal as D

import pytest
import yaml
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.cli import main
from buildmetric.drawing.draft import DraftConflict
from buildmetric.drawing.draft_structure import apply_structure
from buildmetric.drawing.extract import extract_drawing
from buildmetric.drawing.models import BarCallout
from buildmetric.model.building import ProjectModel
from buildmetric.model.enums import Status
from tests.drawing_builder import build_foundation_plan, build_framing_plan, reinforcement_pdf
from tests.helpers import item, takeoff

SCHEDULE = "SCHEDULE_TABLE"


def hand_model():
    """Members entered by hand: the schedules-only DXF gives their types and bars."""
    return {
        "project": {"name_of_work": "Synthetic frame", "building": "Block R"},
        "levels": [{"id": "FDN", "name": "Foundation"}, {"id": "GF", "name": "Ground Floor"}],
        "boq_items": [
            item("M", "manual", "Cum", extra_lines=[{"description": "x", "nos": 1, "level": "FDN"}])
        ],
        "footings": [
            {"id": "FDN-F3", "level": "FDN", "type": "F3", "count": 2},
            {"id": "FDN-F4", "level": "FDN", "type": "F4", "count": 1},
        ],
        "columns": [
            *(
                {"id": f"FDN-{t}", "level": "FDN", "type": t, "count": 1, "height_mm": 3000}
                for t in ("C3", "C4", "C5", "C6")
            ),
            *(
                {"id": f"GF-{t}", "level": "GF", "type": t, "count": 1, "height_mm": 3000}
                for t in ("C5", "C6")
            ),
        ],
        "frame_beams": [
            {
                "id": "GF-B1",
                "level": "GF",
                "description": "Beam B1",
                "mark": "FB3",
                "length_mm": 4000,
                "width_mm": 230,
                "depth_mm": 450,
                "count": 2,
            },
            {
                "id": "GF-B2",
                "level": "GF",
                "description": "Beam B2",
                "mark": "FB4",
                "length_mm": 5000,
                "width_mm": 230,
                "depth_mm": 600,
            },
        ],
        "slabs": [
            {
                "id": "GF-S2",
                "level": "GF",
                "description": "Slab S2",
                "mark": "S2",
                "length_mm": 4000,
                "breadth_mm": 3000,
                "thickness_mm": 150,
            },
            {
                "id": "GF-S3",
                "level": "GF",
                "description": "Slab S3",
                "mark": "S3",
                "length_mm": 3000,
                "breadth_mm": 3000,
                "thickness_mm": 125,
            },
        ],
    }


@pytest.fixture
def sheet(tmp_path):
    return extract_drawing(reinforcement_pdf(tmp_path), kind="structural")


def groups(model):
    return {g["id"]: g for g in model["bar_groups"]}


def note_of(group):
    return group["review_note"]


# ------------------------------------------------------------------------------------------
# Drafting


def test_footing_and_column_bars_from_a_schedule_only_sheet(sheet):
    draft = apply_structure(hand_model(), sheet, "FDN")
    assert "schedules only" in draft.notes[0]
    by_id = groups(draft.model)
    assert sorted(by_id) == [
        "FDN-C3-R1",
        "FDN-C3-R2",
        "FDN-C4-R1",
        "FDN-C4-R2",
        "FDN-C5-R1",
        "FDN-C5-R2",
        "FDN-C6-R1",
        "FDN-C6-R2",
        "FDN-F3-R1",
        "FDN-F3-R2",
        "FDN-F4-R1",
        "FDN-F4-R2",
    ]
    # Footing bars end in the footing: laps and bearing 0; the direction from the header.
    f3 = by_id["FDN-F3-R1"]
    assert {k: v for k, v in f3.items() if k not in ("review_note", "as_read")} == {
        "level": "FDN",
        "member": "FDN-F3",
        "mark": "F3 bottom along L 12Ø",
        "dia_mm": 12,
        "shape": "straight",
        "from_member": {"along": "length", "bearing_mm": 0},
        "spacing_mm": 150,
        "laps": 0,
        "layer": "bottom",
        "provenance": SCHEDULE,
        "id": "FDN-F3-R1",
    }
    assert f3["as_read"] == {
        "dia_mm": 12,
        "per_member": None,
        "spacing_mm": 150,
        "layer": "bottom",
        "along": "length",
    }
    assert note_of(f3) == (
        'From the footing schedule, F3 "Ø12 @ 150 C/C": straight bars (the notation gives no '
        "shape; hooks and bends are on the sections). Check against the drawings, then clear "
        "this note."
    )
    assert by_id["FDN-F3-R2"]["from_member"]["along"] == "breadth"
    # Column main bars run on into the members above and below: laps and bearing not known.
    c3 = by_id["FDN-C3-R1"]
    assert (c3["mark"], c3["per_member"], c3["from_member"], c3["laps"]) == (
        "C3 main 16Ø",
        8,
        {"along": "height", "bearing_mm": None},
        None,
    )
    assert "laps and bearing into other members are not given" in note_of(c3)
    # Ties are closed stirrups; on the circular column C4 they are rings.
    ties = by_id["FDN-C3-R2"]
    assert (ties["shape"], ties["spacing_mm"], ties["laps"], ties["from_member"]) == (
        "stirrup",
        150,
        0,
        {"bearing_mm": 0},
    )
    assert (by_id["FDN-C4-R2"]["shape"], by_id["FDN-C4-R2"]["mark"]) == ("ring", "C4 ties 8Ø")
    # The floor range FDN TO GF of the schedule with the marks across.
    assert by_id["FDN-C5-R1"]["per_member"] == 6 and by_id["FDN-C6-R1"]["per_member"] == 4
    # Each group's evidence is its cell; the members entered by hand are untouched.
    assert all(draft.evidence[gid] for gid in by_id)
    assert draft.model["footings"] == hand_model()["footings"]
    assert any(n.startswith("Drafted 12 bar group(s)") for n in draft.notes)


def test_beam_slab_and_upper_column_bars(sheet):
    model = apply_structure(hand_model(), sheet, "FDN").model
    draft = apply_structure(model, sheet, "GF")
    by_id = groups(draft.model)
    gf = sorted(gid for gid in by_id if gid.startswith("GF-"))
    assert gf == [
        "GF-B1-R1",
        "GF-B1-R2",
        "GF-B1-R3",
        "GF-B2-R1",
        "GF-B2-R2",
        "GF-B2-R3",
        "GF-B2-R4",
        "GF-C5-R1",
        "GF-C5-R2",
        "GF-C6-R1",
        "GF-C6-R2",
        "GF-S2-R1",
        "GF-S2-R2",
        "GF-S3-R1",
        "GF-S3-R2",
    ]
    assert len(by_id) == 12 + 15  # FDN's groups are kept
    # The GF TO FF range: C6 has 4 bars of 12 and ties at 200.
    assert (by_id["GF-C6-R1"]["dia_mm"], by_id["GF-C6-R2"]["spacing_mm"]) == (12, 200)
    # Beam bars run along the beam; top and bottom are in the mark.
    assert [(by_id[g]["mark"], by_id[g].get("per_member")) for g in gf[:3]] == [
        ("FB3 top 12Ø", 2),
        ("FB3 bottom 16Ø", 3),
        ("FB3 stirrups 8Ø", None),
    ]
    assert by_id["GF-B1-R1"]["from_member"] == {"along": "length", "bearing_mm": None}
    assert by_id["GF-B1-R3"]["spacing_mm"] == 150
    # '#12': 12 mm with the doubt in the note.
    assert "Indian use of '#'" in note_of(by_id["GF-B2-R1"])
    # An extra bar: its length is not in the schedule (no segments, no from_member).
    extra = by_id["GF-B2-R2"]
    assert (extra["mark"], "from_member" in extra, extra["per_member"]) == (
        "FB4 top extra 16Ø",
        False,
        1,
    )
    # Zoned stirrups: no spacing drafted.
    zoned = by_id["GF-B2-R4"]
    assert "spacing_mm" not in zoned and "per_member" not in zoned
    assert "changes along the member (zones)" in note_of(zoned)
    # Slab MAIN and DIST: the short span of S2 (4000 x 3000) is its breadth.
    s2 = by_id["GF-S2-R1"]
    assert (s2["mark"], s2["from_member"], s2["laps"], s2["spacing_mm"]) == (
        "S2 main along B 10Ø",
        {"along": "breadth", "bearing_mm": None},
        None,
        150,
    )
    assert "MAIN read as bars along the short span." in note_of(s2)
    assert by_id["GF-S2-R2"]["from_member"]["along"] == "length"
    # BOTH WAYS: one group each way.
    assert [by_id[g]["from_member"]["along"] for g in ("GF-S3-R1", "GF-S3-R2")] == [
        "length",
        "breadth",
    ]


def test_a_mesh_with_no_direction_is_left_for_a_person(tmp_path):
    ex = extract_drawing(build_foundation_plan(tmp_path / "fdn.pdf"), kind="structural")
    draft = apply_structure({"levels": [{"id": "FDN", "name": "Foundation"}]}, ex, "FDN")
    f1 = groups(draft.model)["FDN-F1-R1"]
    # "12 @ 150 C/C": no direction written: along None (MISSING_INFO) and a note.
    assert f1["from_member"] == {"along": None, "bearing_mm": 0}
    assert "The schedule gives no direction for these bars" in note_of(f1)
    # The evidence of a group is the cell its bars were read from.
    (f1_row,) = [r for s in ex.structural_schedules for r in s.footings if r.tag == "F1"]
    assert draft.evidence["FDN-F1-R1"] == [f1_row.reinforcement[0].bbox]


def test_bars_by_floor_range(tmp_path, sheet):
    # Plan schedule with the marks across: FDN TO GF gives no bars, GF TO FF does.
    ex = extract_drawing(
        build_foundation_plan(tmp_path / "fdn.pdf", column_schedule="across"), kind="structural"
    )
    at_fdn = apply_structure({"levels": [{"id": "FDN", "name": "Foundation"}]}, ex, "FDN")
    assert not any(g["member"].startswith("FDN-C") for g in at_fdn.model["bar_groups"])
    assert (
        "Column C1: the schedule gives no bars for FDN TO GF, the floor range of level FDN: "
        "enter its bar groups." in at_fdn.notes
    )
    # A level no range starts at: nothing is guessed.
    model = hand_model()
    model["levels"].append({"id": "FF", "name": "First Floor"})
    model["columns"].append({"id": "FF-C5", "level": "FF", "type": "C5", "height_mm": 3000})
    at_ff = apply_structure(model, sheet, "FF")
    assert "FF-C5" not in {g["member"] for g in at_ff.model.get("bar_groups", [])}
    assert (
        "Column C5's reinforcement changes by floor (FDN TO GF: 6-Ø16 + Ø8 @ 150 C/C; "
        "GF TO FF: 4-Ø16 + Ø8 @ 150 C/C); none is marked for level FF: enter its bar groups."
        in at_ff.notes
    )


def test_a_mark_in_two_schedules_with_other_bars(sheet):
    ex = sheet.model_copy(deep=True)
    footings = next(s for s in ex.structural_schedules if s.kind == "footing")
    second = footings.footings[0].model_copy(deep=True)
    second.reinforcement = [
        BarCallout(text="16 @ 100", spec="16 @ 100", spacing_mm=100, dia_mm=16, bbox=second.bbox)
    ]
    footings.footings.append(second)
    draft = apply_structure(hand_model(), ex, "FDN")
    f3 = groups(draft.model)["FDN-F3-R1"]
    assert f3["dia_mm"] == 12  # the first is used, with the doubt in its note
    assert "F3 is in the schedules more than once with other bars ('16 @ 100')" in note_of(f3)


def test_no_bars_drafted_when_asked(sheet):
    draft = apply_structure(hand_model(), sheet, "FDN", bars=False)
    assert "bar_groups" not in draft.model
    assert not any("-R" in key for key in draft.evidence)


def test_framing_plan_beams_get_their_mark(tmp_path):
    ex = extract_drawing(build_framing_plan(tmp_path / "ff.pdf"), kind="structural")
    draft = apply_structure(
        {"levels": [{"id": "FF", "name": "First Floor"}]}, ex, "FF", columns_level=""
    )
    assert {b["id"]: b["mark"] for b in draft.model["frame_beams"]} == {
        "FF-FB1": "FB1",
        "FF-FB2": "FB2",
    }
    assert {s["mark"] for s in draft.model["slabs"]} == {"S1"}
    marks = sorted(g["mark"] for g in draft.model["bar_groups"])
    assert marks == ["FB1 12Ø", "FB1 16Ø", "FB2 12Ø", "FB2 16Ø", "S1 10Ø", "S1 10Ø"]


# ------------------------------------------------------------------------------------------
# Measuring the drafts


def test_drafted_bars_need_review_and_unknowns_are_missing_info(sheet):
    model = ProjectModel.model_validate(apply_structure(hand_model(), sheet, "FDN").model)
    lines = {ln.group: ln for ln in takeoff(model).bbs.lines}
    # F3 along L: 2500 - 2 x 50 = 2.4 m a bar, measured, but NEEDS_REVIEW until checked.
    f3 = lines["FDN-F3-R1"]
    assert (f3.cutting_m, f3.status) == (D("2.4"), Status.NEEDS_REVIEW)
    assert note_of(groups(model.model_dump(mode="json"))["FDN-F3-R1"]) in f3.notes
    # C3 main bars: bearing and laps not known: MISSING_INFO, nothing measured.
    c3 = lines["FDN-C3-R1"]
    assert (c3.status, c3.cutting_m, c3.total_m) == (Status.MISSING_INFO, None, None)
    assert any("from_member.bearing_mm" in n for n in c3.notes)
    assert any("laps not given" in n for n in c3.notes)


def test_a_completed_draft_measures(sheet):
    data = apply_structure(hand_model(), sheet, "FDN").model
    by_id = groups(data)
    by_id["FDN-C3-R1"]["laps"] = 1
    by_id["FDN-C3-R1"]["from_member"]["bearing_mm"] = 0
    for g in data["bar_groups"]:
        g.pop("review_note")  # checked by a person
    lines = {ln.group: ln for ln in takeoff(ProjectModel.model_validate(data)).bbs.lines}

    def measured(gid):
        ln = lines[gid]
        assert ln.status == Status.CALCULATED
        return (ln.cutting_m, ln.per_member, ln.bars, ln.total_m)

    # F3 2500 x 1900, 2 footings, cover 50. Along L: 2500 - 100 = 2.4 m; across B:
    # round((1900 - 100) / 150 + 1) = 13 a footing, 26 bars; 26 x 2.4 = 62.4 m
    assert measured("FDN-F3-R1") == (D("2.4"), 13, 26, D("62.4"))
    # Along B: 1900 - 100 = 1.8 m; round((2500 - 100) / 200 + 1) = 13, 26 bars; 46.8 m
    assert measured("FDN-F3-R2") == (D("1.8"), 13, 26, D("46.8"))
    # C3 main: 3000 + 2 x 0 = 3.0 m + one lap of 50 x 0.016 = 0.8 m: 3.8 m; 8 bars: 30.4 m
    assert measured("FDN-C3-R1") == (D("3.8"), 8, 8, D("30.4"))
    # C3 ties 300 x 600, cover 40: 220 + 520 + 220 + 520 = 1.48 + two hooks of
    # max(10 x 0.008, 0.075) = 0.16: 1.64 m; round((3000 - 80) / 150 + 1) = round(20.47) = 20
    assert measured("FDN-C3-R2") == (D("1.64"), 20, 20, D("32.8"))
    # C4 rings, 450 dia: round(pi x 370) = 1162 mm = 1.162 + 0.16 = 1.322 m; 20 rings: 26.44 m
    assert measured("FDN-C4-R2") == (D("1.322"), 20, 20, D("26.44"))
    # Still not entered: the main bars of C4 to C6.
    assert lines["FDN-C4-R1"].status == Status.MISSING_INFO


# ------------------------------------------------------------------------------------------
# Applying again


def test_applying_again_keeps_what_a_person_entered(sheet):
    first = apply_structure(hand_model(), sheet, "FDN")
    model = first.model
    by_id = groups(model)
    by_id["FDN-C3-R1"].update(laps=1, from_member={"along": "height", "bearing_mm": 600})
    by_id["FDN-C3-R1"].pop("review_note")
    by_id["FDN-F3-R1"]["note"] = "Checked against section 2"
    hand = {
        "id": "FDN-C3-extra",
        "level": "FDN",
        "member": "FDN-C3",
        "mark": "C3 main 16Ø",
        "dia_mm": 16,
        "shape": "straight",
        "segments": {"a": 900},
        "per_member": 2,
    }
    model["bar_groups"].append(dict(hand))
    with pytest.raises(DraftConflict, match="12 bar group"):
        apply_structure(model, sheet, "FDN")
    again = apply_structure(model, sheet, "FDN", replace=True, previous_evidence=first.evidence)
    by_id = groups(again.model)
    # The same groups, the same ids; what the person entered is kept, the note stays cleared.
    assert len(by_id) == 13
    c3 = by_id["FDN-C3-R1"]
    assert (c3["laps"], c3["from_member"], "review_note" in c3) == (
        1,
        {"along": "height", "bearing_mm": 600},
        False,
    )
    assert by_id["FDN-F3-R1"]["note"] == "Checked against section 2"
    assert "review_note" in by_id["FDN-F3-R1"]  # not cleared: still there
    # A group a person added is never touched.
    assert by_id["FDN-C3-extra"] == hand
    assert any(n.startswith("Kept what was set by hand on 12 bar group(s)") for n in again.notes)


def test_a_changed_schedule_comes_through(sheet):
    first = apply_structure(hand_model(), sheet, "FDN")
    model = first.model
    c3 = groups(model)["FDN-C3-R1"]
    c3.update(laps=1, from_member={"along": "height", "bearing_mm": 0})
    c3.pop("review_note")
    changed = sheet.model_copy(deep=True)
    row = next(r for s in changed.structural_schedules for r in s.columns if r.tag == "C3")
    row.reinforcement[0] = row.reinforcement[0].model_copy(
        update={"text": "10-Ø20", "spec": "10-Ø20", "count": 10, "dia_mm": 20}
    )
    again = apply_structure(model, changed, "FDN", replace=True, previous_evidence=first.evidence)
    c3 = groups(again.model)["FDN-C3-R1"]
    # The schedule's values replace the old ones; the laps and bearing entered are kept, and
    # the note comes back because the bars changed.
    assert (c3["mark"], c3["dia_mm"], c3["per_member"], c3["laps"]) == ("C3 main 20Ø", 20, 10, 1)
    assert c3["from_member"] == {"along": "height", "bearing_mm": 0}
    assert '"10-Ø20"' in note_of(c3)
    assert (
        "Bar group FDN-C3-R1: dia_mm 16, per_member 8 replaced by the schedule's values."
        in again.notes
    )


def test_bars_a_schedule_no_longer_gives_are_removed(sheet):
    first = apply_structure(hand_model(), sheet, "FDN")
    changed = sheet.model_copy(deep=True)
    row = next(r for s in changed.structural_schedules for r in s.columns if r.tag == "C3")
    row.reinforcement = []
    again = apply_structure(
        first.model, changed, "FDN", replace=True, previous_evidence=first.evidence
    )
    assert not any(g["member"] == "FDN-C3" for g in again.model["bar_groups"])
    assert (
        "Removed bar group(s) drafted earlier that the schedules no longer give: "
        "FDN-C3-R1, FDN-C3-R2." in again.notes
    )
    assert "No reinforcement in the schedules for C3: enter their bar groups by hand." in (
        again.notes
    )


def test_applying_a_plan_again_keeps_a_direction_set_by_hand(tmp_path):
    ex = extract_drawing(build_foundation_plan(tmp_path / "fdn.pdf"), kind="structural")
    first = apply_structure({"levels": [{"id": "FDN", "name": "Foundation"}]}, ex, "FDN")
    model = first.model
    f1 = groups(model)["FDN-F1-R1"]
    f1["from_member"]["along"] = "length"
    f1.pop("review_note")
    # The other direction, added by a person as a copy.
    model["bar_groups"].append(
        {**f1, "id": "FDN-F1-R1-B", "provenance": "USER_INPUT", "from_member": {"along": "breadth"}}
    )
    again = apply_structure(model, ex, "FDN", replace=True, previous_evidence=first.evidence)
    by_id = groups(again.model)
    # The schedule gives no direction: the person's stays, and so does the cleared note.
    assert by_id["FDN-F1-R1"]["from_member"] == {"along": "length", "bearing_mm": 0}
    assert "review_note" not in by_id["FDN-F1-R1"]
    assert by_id["FDN-F1-R1-B"]["from_member"] == {"along": "breadth"}


# ------------------------------------------------------------------------------------------
# The CLI and the app


def test_cli_prints_and_drafts_the_bars(tmp_path, capsys):
    pdf = build_foundation_plan(tmp_path / "fdn.pdf")
    draft = tmp_path / "draft.yaml"
    args = ["extract", str(pdf), "--structural", "--draft", str(draft), "--level", "FDN"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "C1      bars: 4-16 + 2-12" in out
    data = yaml.safe_load(draft.read_text(encoding="utf-8"))
    # F1 and F2 (one mesh each), C1 (4-16 and 2-12) and C2 (6-16)
    assert sorted(g["id"] for g in data["bar_groups"]) == [
        "FDN-C1-R1",
        "FDN-C1-R2",
        "FDN-C2-R1",
        "FDN-F1-R1",
        "FDN-F2-R1",
    ]
    assert main([*args, "--no-bars"]) == 0
    assert "bar_groups" not in yaml.safe_load(draft.read_text(encoding="utf-8"))


def test_the_app_applies_bars_and_keeps_their_evidence(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    pid = client.post("/api/projects", json={"name": "Synthetic frame"}).json()["id"]
    data = build_foundation_plan(tmp_path / "fdn.pdf").read_bytes()
    did = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("fdn.pdf", io.BytesIO(data), "application/pdf")},
        data={"page": "1"},
    ).json()["entry"]["id"]
    client.post(f"/api/projects/{pid}/drawings/{did}/read", json={"kind": "structural"})
    applied = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "FDN"})
    assert applied.status_code == 200
    ids = {g["id"] for g in applied.json()["model"]["bar_groups"]}
    assert "FDN-C1-R1" in ids
    evidence = client.get(f"/api/projects/{pid}/evidence").json()
    assert evidence["FDN-C1-R1"]["drawing"] == did
    # Applying again without replacing: a conflict that names the bar groups too.
    conflict = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "FDN"})
    assert conflict.status_code == 409 and "bar group(s)" in conflict.json()["detail"]
    again = client.post(
        f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "FDN", "replace": True}
    ).json()
    assert {g["id"] for g in again["model"]["bar_groups"]} == ids
    assert client.get(f"/api/projects/{pid}/evidence").json()["FDN-C1-R1"]["drawing"] == did
    # bars: false leaves the bar groups as they are.
    kept = client.post(
        f"/api/projects/{pid}/drawings/{did}/apply",
        json={"level": "FDN", "replace": True, "bars": False},
    ).json()
    assert {g["id"] for g in kept["model"]["bar_groups"]} == ids
