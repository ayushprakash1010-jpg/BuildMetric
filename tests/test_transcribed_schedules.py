"""Structural schedule rows transcribed by AI (as printed) and member marks read by AI, once a
person accepted them: parsed by the reader's own code, drafted with their review notes, and their
lines NEEDS_REVIEW (quantities unchanged) until a person clears the note. No AI is used here."""

from decimal import Decimal as D

from buildmetric.drawing.draft_structure import apply_structure
from buildmetric.drawing.extract import extract_drawing
from buildmetric.drawing.models import TranscribedRow
from buildmetric.drawing.structural_schedule import (
    TRANSCRIBED_BARS_NOTE,
    row_from_cells,
    with_transcribed,
)
from buildmetric.geometry.models import TagStructure
from buildmetric.model.building import ProjectModel
from buildmetric.model.enums import Provenance, Status
from buildmetric.model.notes import FROM_DRAWING
from tests.drawing_builder import MM_PER_PT, build_foundation_plan
from tests.helpers import item_result, takeoff
from tests.test_structure_reading import complete, starter

NOTE = f"{FROM_DRAWING}: check the footing schedule row"


def row(schedule="footing", tag="F1", cells=None, bars=(), **kw):
    return TranscribedRow(
        schedule=schedule,
        tag=tag,
        cells=cells or {},
        bars=[{"heading": h, "text": t} for h, t in bars],
        box=(700, 90, 1000, 180),
        review_note=kw.pop("review_note", f"{NOTE} {tag}"),
        **kw,
    )


def test_a_transcribed_row_is_parsed_like_a_row_found_on_the_page():
    footing = row_from_cells(
        row(
            cells={"size": "1500 X 1500", "edge": "300", "total": "550"},
            bars=[("REINFORCEMENT", "12Ø @ 150 C/C")],
        )
    )
    assert (footing.length_mm, footing.breadth_mm) == (1500, 1500)
    assert (footing.depth_mm, footing.total_depth_mm) == (300, 550)
    (bars,) = footing.reinforcement
    assert (bars.dia_mm, bars.spacing_mm) == (12, 150)
    assert TRANSCRIBED_BARS_NOTE in bars.notes
    assert footing.review_note == f"{NOTE} F1"
    # Feet and inches as printed: 12" x 18" = 304.8 x 457.2 mm -> 305 x 457.
    column = row_from_cells(row("column", "C-1", {"size": '12" X 18"'}, imperial=True))
    assert (column.tag, column.width_mm, column.depth_mm) == ("C1", 305, 457)
    beam = row_from_cells(
        row("beam", "FB1", {"size": "230 X 450"}, [("MAIN", "3-16Ø"), ("STIRRUPS", "2L-8Ø @ 150")])
    )
    assert (beam.width_mm, beam.depth_mm) == (230, 450)
    assert [(c.count, c.dia_mm, c.legs, c.spacing_mm) for c in beam.reinforcement] == [
        (3, 16, None, None),
        (None, 8, 2, 150),
    ]
    assert row_from_cells(row("slab", "S1", {"thickness": "125 THK"})).thickness_mm == 125
    # What does not parse is noted, never guessed: 15 mm is no IS 1786 size.
    odd = row_from_cells(row(cells={"size": "1500"}, bars=[("", "4-15Ø")]))
    assert odd.length_mm is None and any("size not read" in n for n in odd.notes)
    assert any("IS 1786" in n for n in odd.reinforcement[0].notes)


def test_a_transcribed_mark_replaces_the_row_read_for_it(tmp_path):
    ex = extract_drawing(build_foundation_plan(tmp_path / "fdn.pdf"), kind="structural")
    merged = with_transcribed(
        ex.structural_schedules, [row(cells={"size": "1600 X 1600", "depth": "350"})]
    )
    footings = [r for s in merged for r in s.footings]
    # F2 as read; F1 only as transcribed (it was accepted in place of the reading).
    assert [(r.tag, r.length_mm, r.review_note is not None) for r in footings] == [
        ("F2", 2000, False),
        ("F1", 1600, True),
    ]
    assert with_transcribed(ex.structural_schedules, []) is ex.structural_schedules


def _transcribed():
    return [
        row(
            cells={"size": "1500 X 1500", "edge": "300", "total": "550"},
            bars=[("REINFORCEMENT", "12 @ 150 C/C")],
        ),
        row(tag="F2", cells={"size": "2000 X 1800", "depth": "450"}),
    ]


def test_rows_kept_with_the_drawing_are_drafted_with_their_note(tmp_path):
    # The deterministic reader finds no schedule under "FOOTING DETAILS".
    path = build_foundation_plan(tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS")
    found = extract_drawing(path, kind="structural").structural_schedules
    assert [s.kind for s in found] == ["column"]
    ex = extract_drawing(path, kind="structural", transcribed=_transcribed())
    draft = apply_structure(starter(), ex, "FDN")
    f1 = next(t for t in draft.model["footing_types"] if t["tag"] == "F1")
    assert (f1["length_mm"], f1["depth_mm"], f1["slope_height_mm"]) == (1500, 300, 250)
    assert f1["provenance"] == Provenance.AI_INFERRED.value
    assert f1["review_note"] == f"{NOTE} F1"
    # The bars drafted from the transcribed notation carry its note.
    groups = [g for g in draft.model["bar_groups"] if g["member"] == "FDN-F1"]
    assert groups and all(TRANSCRIBED_BARS_NOTE in g["review_note"] for g in groups)
    result = takeoff(ProjectModel.model_validate(complete(draft.model)))
    concrete = item_result(result, "R")
    # As measured from a schedule read by the reader: F1 pad 4 x 1.5 x 1.5 x 0.3 = 2.700; slope
    # 4 x (2.25 + 0.25 + 0.75) x 0.25 / 3 = 1.083; F2 2 x 2.0 x 1.8 x 0.45 = 3.240.
    assert [ln.quantity for ln in concrete.lines] == [D("2.700"), D("1.083"), D("3.240")]
    assert all(ln.status == Status.NEEDS_REVIEW for ln in concrete.lines)
    assert f"{NOTE} F2" in concrete.lines[2].notes


def test_a_note_cleared_by_a_person_stays_cleared_while_the_row_reads_the_same(tmp_path):
    path = build_foundation_plan(tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS")
    ex = extract_drawing(path, kind="structural", transcribed=_transcribed())
    model = apply_structure(starter(), ex, "FDN").model
    for t in model["footing_types"]:
        t.pop("review_note")  # checked against the schedule
    again = apply_structure(model, ex, "FDN", replace=True).model
    assert all("review_note" not in t for t in again["footing_types"])
    # The schedule now says another depth: the doubt is back.
    changed = [*_transcribed()[:1], row(tag="F2", cells={"size": "2000 X 1800", "depth": "500"})]
    ex = extract_drawing(path, kind="structural", transcribed=changed)
    later = apply_structure(again, ex, "FDN", replace=True).model
    f2 = next(t for t in later["footing_types"] if t["tag"] == "F2")
    assert (f2["depth_mm"], f2["review_note"]) == (500, f"{NOTE} F2")
    # Read by the reader itself (no transcription): the AI's doubt goes.
    plain = extract_drawing(build_foundation_plan(tmp_path / "f.pdf"), kind="structural")
    read = apply_structure(later, plain, "FDN", replace=True).model
    f2 = next(t for t in read["footing_types"] if t["tag"] == "F2")
    assert "review_note" not in f2 and f2["provenance"] == Provenance.SCHEDULE_TABLE.value


def _centre(x_mm, y_mm):
    return (60 + x_mm / MM_PER_PT, 120 + y_mm / MM_PER_PT)


def test_a_mark_read_by_ai_keeps_its_members_lines_in_review_until_cleared(tmp_path):
    path = build_foundation_plan(tmp_path / "fdn.pdf", unmarked=("F2",))
    note = f"{FROM_DRAWING}: check the mark"
    edit = TagStructure(
        id="E1",
        element="footing",
        at=[_centre(13500, 1500), _centre(13500, 7500)],
        tag="F2",
        review_note=note,
    )
    ex = extract_drawing(path, kind="structural", edits=[edit])
    marked = [f for f in ex.structure.footings if f.tag == "F2"]
    assert len(marked) == 2 and all(f.review_note == note for f in marked)
    draft = apply_structure(starter(), ex, "FDN")
    f2 = next(f for f in draft.model["footings"] if f["type"] == "F2")
    assert (f2["count"], f2["review_note"]) == (2, note)
    model = complete(draft.model)
    result = takeoff(ProjectModel.model_validate(model))
    line = next(ln for ln in item_result(result, "R").lines if ln.description == "Footing (F2)")
    # 2 x 2.0 x 1.8 x 0.45 = 3.240, as without the note.
    assert (line.quantity, line.status) == (D("3.240"), Status.NEEDS_REVIEW)
    assert f"{f2['id']}: {note}" in line.notes
    assert any(i.code == "REVIEW_NOTES_OPEN" for i in result.issues)
    # A person checks the mark and clears the note; applying again keeps it cleared.
    next(f for f in model["footings"] if f["type"] == "F2").pop("review_note")
    again = apply_structure(model, ex, "FDN", replace=True).model
    assert "review_note" not in next(f for f in again["footings"] if f["type"] == "F2")
