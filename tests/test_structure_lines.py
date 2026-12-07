"""M5a-1: line forms, derived lines, groups, the levels selector and rounding at the item total.

Synthetic values only; every expected quantity is worked out by hand in the comment beside it.
"""

import hashlib
import json
import math
import re
from decimal import Decimal as D

import openpyxl
import pytest
from pydantic import ValidationError

from buildmetric.app.review import fingerprint
from buildmetric.excel import write_workbook
from buildmetric.model.enums import LineForm, Severity, Status
from buildmetric.units import frustum_dims, line_quantity, round_half_up
from tests.helpers import item, item_result, level, make_model, rules, takeoff, wall

C_DESC, C_NOS, C_L, C_B, C_H, C_QTY, C_REF = 3, 4, 5, 6, 7, 8, 10


def x(description, nos, level="GF", **kw):
    """An item extra line."""
    return {"description": description, "nos": nos, "level": level, **kw}


# ------------------------------------------------------------------------------------------
# Line forms, in units.line_quantity


@pytest.mark.parametrize(
    ("form", "nos", "dims", "expected"),
    [
        # 8 columns 300 x 450, 3.150 high: 8 x 2(0.300 + 0.450) x 3.150 = 8 x 1.5 x 3.15 = 37.800
        ("perimeter", 8, ("0.3", "0.45", "3.15"), "37.800"),
        # beam 4.200 long, soffit 0.230, sides 0.300: 4.2 x (0.23 + 2 x 0.3) = 4.2 x 0.83 = 3.486
        ("u_section", 1, ("4.2", "0.23", "0.3"), "3.486"),
        # ground beam 5.150 long, 0.450 deep, two sides: 2 x 5.15 x 0.45 = 4.635
        ("two_sides", 1, ("5.15", None, "0.45"), "4.635"),
        # 4 round columns 0.450 dia, 3.000 high:
        # 4 x pi x 0.2025 / 4 x 3 = 0.6075 pi = 1.90852 -> 1.909
        ("circle_area", 4, ("0.45", None, "3"), "1.909"),
        # their formwork: 4 x pi x 0.45 x 3 = 5.4 pi = 16.96460 -> 16.965
        ("circumference", 4, ("0.45", None, "3"), "16.965"),
    ],
)
def test_each_line_form(form, nos, dims, expected):
    values = [None if v is None else D(v) for v in dims]
    assert line_quantity(D(nos), values, 3, form) == D(expected)


def test_frustum_from_its_ends_and_height():
    # Bottom 1.500 x 1.800 (A1 = 2.70), top 0.500 x 0.600 (A2 = 0.30), 0.250 high, 4 Nos:
    # sqrt(A1 x A2) = sqrt(0.81) = 0.9;
    # 4 x (2.7 + 0.3 + 0.9) x 0.25 / 3 = 4 x 3.9 x 0.25 / 3 = 1.300
    assert line_quantity(D(4), [], 3, "frustum", (D("2.7"), D("0.3"), D("0.25"))) == D("1.300")
    # Its L, B and H as the sheet writes them: A1 + A2 = 3.0, sqrt = 0.9, h / 3 = 0.08333...
    length, breadth, height = frustum_dims(D("2.7"), D("0.3"), D("0.25"))
    assert (length, breadth) == (D("3.0"), D("0.9"))
    assert height == D("0.25") / 3


def test_frustum_divides_by_three_last_so_a_tie_rounds_up():
    # 2 x (1.0 x 1.0 + 0.25 x 0.25 + sqrt(1.0 x 0.0625)) x 0.100 / 3
    #   = 2 x (1 + 0.0625 + 0.25) x 0.1 / 3 = 0.2625 / 3 = 0.0875 exactly -> 0.088
    assert line_quantity(D(2), [], 3, "frustum", (D(1), D("0.0625"), D("0.1"))) == D("0.088")
    # Taking h / 3 = 0.0333... first would leave 0.087499... and round down to 0.087.
    assert round_half_up(D(2) * D("1.3125") * (D("0.1") / 3), 3) == D("0.087")


def test_unrounded_quantity_when_places_is_none():
    # 3 x 0.333 x 0.335 = 0.334665, kept whole
    assert line_quantity(D(3), [D("0.333"), D("0.335")], None) == D("0.334665")


def test_a_form_without_its_dimensions_is_an_error():
    with pytest.raises(ValueError, match="perimeter line needs B"):
        line_quantity(D(1), [D(1), None, D(1)], 3, "perimeter")


# ------------------------------------------------------------------------------------------
# A small synthetic frame: excavation, PCC, concrete in groups, and filling derived from them


def frame_model(**overrides):
    excavation = item(
        "E1",
        "manual",
        "Cum",
        extra_lines=[
            # 4 x 2.100 x 2.400 x 1.500 = 30.240
            x("Footing (FA)", 4, length_mm=2100, breadth_mm=2400, height_mm=1500, group="Footings")
        ],
    )
    pcc = item(
        "P1",
        "manual",
        "Cum",
        # 4 x 1.800 x 2.100 x 0.100 = 1.512
        extra_lines=[x("Footing (FA)", 4, length_mm=1800, breadth_mm=2100, height_mm=100)],
    )
    concrete = item(
        "R1",
        "manual",
        "Cum",
        extra_lines=[
            # 4 x 1.500 x 1.800 x 0.300 = 3.240
            x(
                "Footing (FA) block",
                4,
                length_mm=1500,
                breadth_mm=1800,
                height_mm=300,
                group="Footings",
            ),
            # 4 x (2.7 + 0.3 + 0.9) x 0.250 / 3 = 1.300 (see test_frustum_from_its_ends...)
            x(
                "Footing (FA) slope",
                4,
                length_mm=1500,
                breadth_mm=1800,
                height_mm=250,
                form="frustum",
                top_length_mm=500,
                top_breadth_mm=600,
                group="Footings",
            ),
            # 8 x 0.300 x 0.450 x 1.200 = 1.296
            x(
                "Column (CA) 300 X 450",
                8,
                length_mm=300,
                breadth_mm=450,
                height_mm=1200,
                group="Columns",
            ),
            # 4 x pi x 0.450^2 / 4 x 1.200 = 0.243 pi = 0.76341 -> 0.763
            x(
                "Column (CR) 450 dia",
                4,
                length_mm=450,
                height_mm=1200,
                form="circle_area",
                group="Columns",
            ),
        ],
    )
    formwork = item(
        "S1",
        "manual",
        "Sqm",
        extra_lines=[
            # 8 x 2(0.300 + 0.450) x 1.200 = 8 x 1.5 x 1.2 = 14.400
            x(
                "Column (CA) 300 X 450",
                8,
                length_mm=300,
                breadth_mm=450,
                height_mm=1200,
                form="perimeter",
            ),
            # 4 x 2(1.500 + 1.800) x 0.300 = 4 x 6.6 x 0.3 = 7.920
            x("Footing (FA)", 4, length_mm=1500, breadth_mm=1800, height_mm=300, form="perimeter"),
            # 4 x pi x 0.450 x 1.200 = 2.16 pi = 6.78584 -> 6.786
            x("Column (CR) 450 dia", 4, length_mm=450, height_mm=1200, form="circumference"),
            # 4.200 x (0.230 + 2 x 0.300) = 4.2 x 0.83 = 3.486
            x("Beam (BA)", 1, length_mm=4200, breadth_mm=230, height_mm=300, form="u_section"),
            # 2 x 5.150 x 0.450 = 4.635
            x("Tie beam (TA)", 1, length_mm=5150, height_mm=450, form="two_sides"),
        ],
    )
    # Listed first: measured after the items it is derived from, reported in this order.
    filling = item(
        "F1",
        "derived",
        "Cum",
        derived=[
            {"description": "Excavation", "level": "GF", "from_item": "E1"},
            {"description": "Less PCC", "level": "GF", "from_item": "P1", "factor": -1},
            {
                "description": "Less RCC footings",
                "level": "GF",
                "from_item": "R1",
                "from_group": "Footings",
                "factor": -1,
            },
        ],
    )
    items = {"F1": filling, "E1": excavation, "P1": pcc, "R1": concrete, "S1": formwork}
    items.update(overrides)
    return make_model(items=[v for v in items.values() if v is not None])


def test_groups_and_derived_lines_in_the_engine():
    result = takeoff(frame_model())
    concrete = item_result(result, "R1")
    # Footings 3.240 + 1.300 = 4.540; Columns 1.296 + 0.763 = 2.059; total 6.599
    assert concrete.group_totals == {"Footings": D("4.540"), "Columns": D("2.059")}
    assert concrete.total == D("6.599")
    assert [ln.group for ln in concrete.lines] == ["Footings", "Footings", "Columns", "Columns"]

    filling = item_result(result, "F1")
    assert [r.item.code for r in result.items] == ["F1", "E1", "P1", "R1", "S1"]
    assert [(ln.nos, ln.length_m, ln.quantity) for ln in filling.lines] == [
        (D(1), D("30.240"), D("30.240")),
        (D(-1), D("1.512"), D("-1.512")),
        (D(-1), D("4.540"), D("-4.540")),
    ]
    # 30.240 - 1.512 - 4.540 = 24.188
    assert filling.total == D("24.188")
    assert all(ln.status == Status.CALCULATED for ln in filling.lines)
    assert filling.lines[2].derived_from.model_dump() == {"item": "R1", "group": "Footings"}

    formwork = item_result(result, "S1")
    assert [ln.form.value for ln in formwork.lines] == [
        "perimeter",
        "perimeter",
        "circumference",
        "u_section",
        "two_sides",
    ]
    # 14.400 + 7.920 + 6.786 + 3.486 + 4.635 = 37.227
    assert [ln.quantity for ln in formwork.lines] == [
        D("14.400"),
        D("7.920"),
        D("6.786"),
        D("3.486"),
        D("4.635"),
    ]
    assert formwork.total == D("37.227")


def test_derived_from_a_group_that_does_not_exist_is_missing_info():
    model = frame_model(
        F1=item(
            "F1",
            "derived",
            "Cum",
            derived=[
                {
                    "description": "Less RCC",
                    "level": "GF",
                    "from_item": "R1",
                    "from_group": "Raft",
                    "factor": -1,
                }
            ],
        )
    )
    (line,) = item_result(takeoff(model), "F1").lines
    assert line.status == Status.MISSING_INFO and line.quantity is None
    assert "no group 'Raft'" in line.notes[0] and "'Footings', 'Columns'" in line.notes[0]


def test_a_doubtful_source_makes_the_derived_line_need_review():
    # A brickwork wall with no height is MISSING_INFO, so the total it gives is incomplete.
    model = make_model(
        levels=[level(brick_height_mm=None)],
        walls=[wall("W1", 5000, 230)],
        items=[
            item("B1", "brickwork", "Cum"),
            item(
                "B2",
                "derived",
                "Cum",
                derived=[{"description": "Same quantity", "level": "GF", "from_item": "B1"}],
            ),
        ],
    )
    (line,) = item_result(takeoff(model), "B2").lines
    assert line.status == Status.NEEDS_REVIEW
    assert "Item B1 has lines MISSING_INFO" in line.notes[0]


@pytest.mark.parametrize(
    ("derived", "message"),
    [
        ({"from_item": "X9"}, "unknown item 'X9'"),
        ({"from_item": "F1"}, "from the item itself"),
        ({"from_item": "S1"}, "from item S1 in Sqm, not Cum"),
        ({"from_item": "E1", "factor": 0}, "factor 0 measures nothing"),
    ],
)
def test_derived_lines_are_checked(derived, message):
    bad = item("F1", "derived", "Cum", derived=[{"description": "Line", "level": "GF", **derived}])
    with pytest.raises(ValidationError, match=message):
        frame_model(F1=bad)


def test_items_deriving_in_a_circle_are_rejected():
    a = item(
        "A1", "derived", "Cum", derived=[{"description": "a", "level": "GF", "from_item": "B1"}]
    )
    b = item(
        "B1", "derived", "Cum", derived=[{"description": "b", "level": "GF", "from_item": "A1"}]
    )
    with pytest.raises(ValidationError, match=r"in a circle: A1 -> B1 -> A1"):
        make_model(items=[a, b])


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ({"form": "perimeter", "length_mm": 300, "height_mm": 3000}, "needs breadth_mm"),
        (
            {"form": "two_sides", "length_mm": 300, "breadth_mm": 230, "height_mm": 450},
            "has no breadth_mm",
        ),
        (
            {"form": "frustum", "length_mm": 1500, "breadth_mm": 1800, "height_mm": 250},
            "needs top_length_mm, top_breadth_mm",
        ),
        ({"length_mm": 300, "top_length_mm": 200}, "has no top_length_mm"),
    ],
)
def test_extra_lines_give_what_their_form_needs(line, message):
    with pytest.raises(ValidationError, match=message):
        make_model(items=[item("M1", "manual", "Cum", extra_lines=[x("Line", 1, **line)])])


# ------------------------------------------------------------------------------------------
# The levels selector


def two_level_walls(items):
    return make_model(
        levels=[level("FDN", "Foundation to plinth", brick_height_mm=900), level("GF")],
        walls=[wall("W1", 5000, 230, level="FDN"), wall("W2", 4000, 230, level="GF")],
        items=items,
    )


def test_items_split_by_level_measure_their_own_levels_only():
    result = takeoff(
        two_level_walls(
            [
                item("B1", "brickwork", "Cum", levels=["FDN"]),
                item("B2", "brickwork", "Cum", levels=["GF"]),
            ]
        )
    )
    # FDN: 5.000 x 0.230 x 0.900 = 1.035; GF: 4.000 x 0.230 x 2.800 = 2.576
    assert [(ln.level, ln.quantity) for ln in item_result(result, "B1").lines] == [
        ("FDN", D("1.035"))
    ]
    assert [(ln.level, ln.quantity) for ln in item_result(result, "B2").lines] == [
        ("GF", D("2.576"))
    ]
    codes = {i.code for i in result.issues}
    assert "WALL_MEASURED_TWICE" not in codes and "WALL_NOT_MEASURED" not in codes


def test_a_level_no_item_covers_is_reported():
    result = takeoff(two_level_walls([item("B1", "brickwork", "Cum", levels=["FDN"])]))
    (issue,) = [i for i in result.issues if i.code == "WALL_NOT_MEASURED"]
    assert issue.entities == ["W2"] and issue.severity == Severity.WARNING


def test_levels_must_exist():
    with pytest.raises(ValidationError, match="'levels' names unknown level 'PL'"):
        two_level_walls([item("B1", "brickwork", "Cum", levels=["PL"])])


# ------------------------------------------------------------------------------------------
# Rounding at the item total


def rounding_model():
    return make_model(
        items=[
            item(
                "M1",
                "manual",
                "Cum",
                extra_lines=[
                    x("Part one", 3, length_mm=333, breadth_mm=335),  # 3 x 0.333 x 0.335 = 0.334665
                    x("Part two", 1, length_mm=111, breadth_mm=5),  # 0.111 x 0.005 = 0.000555
                ],
            )
        ]
    )


def test_round_at_line_and_at_item_total():
    by_line = item_result(takeoff(rounding_model()), "M1")
    # 0.335 + 0.001 = 0.336
    assert [ln.quantity for ln in by_line.lines] == [D("0.335"), D("0.001")]
    assert by_line.total == D("0.336")

    by_total = item_result(
        takeoff(rounding_model(), rules({"rounding.round_at": "item_total"})), "M1"
    )
    # 0.334665 + 0.000555 = 0.335220 -> 0.335
    assert [ln.quantity for ln in by_total.lines] == [D("0.334665"), D("0.000555")]
    assert by_total.level_totals == {"GF": D("0.335220")}
    assert by_total.total == D("0.335")


# ------------------------------------------------------------------------------------------
# The workbook: every formula, recalculated, gives the engine's value


def _excel_eval(formula: str, ws, row: int) -> float:
    """Evaluate one of our formulas the way Excel does (doubles), from the cached cells."""

    def value(ref: str) -> float:
        cell = ws[ref].value
        return 0.0 if cell is None else float(cell)

    expr = formula.lstrip("=")
    expr = re.sub(
        r"PRODUCT\(D(\d+):G\1\)",
        lambda m: "*".join(
            str(ws.cell(int(m.group(1)), c).value)
            for c in (C_NOS, C_L, C_B, C_H)
            if ws.cell(int(m.group(1)), c).value is not None
        ),
        expr,
    )
    expr = re.sub(r"\b([D-G])(\d+)\b", lambda m: repr(value(m.group(0))), expr)
    expr = expr.replace("PI()", repr(math.pi)).replace("SQRT", "math.sqrt").replace("^", "**")
    expr = re.sub(r"ROUND\((.*),(\d+)\)$", r"_round(\1,\2)", expr)
    return eval(expr, {"math": math, "_round": _excel_round})  # our own formulas, from our workbook


def _excel_round(value: float, places: int) -> float:
    # Excel rounds the value as it shows it, to 15 significant digits.
    return float(round_half_up(D(f"{value:.15g}"), places))


@pytest.fixture(scope="module")
def frame_book(tmp_path_factory):
    result = takeoff(frame_model())
    path = tmp_path_factory.mktemp("xlsx") / "frame.xlsx"
    write_workbook(result, path)
    return result, openpyxl.load_workbook(path, data_only=True), openpyxl.load_workbook(path)


def _rows_by_ref(ws):
    return {
        ws.cell(r, C_REF).value: r
        for r in range(1, ws.max_row + 1)
        if str(ws.cell(r, C_REF).value or "").startswith("ML-")
    }


def test_every_form_formula_recalculates_to_the_engine_value(frame_book):
    result, cached, formulas = frame_book
    ws, wf = cached["Measurement"], formulas["Measurement"]
    rows = _rows_by_ref(ws)
    seen_forms = set()
    for line in result.all_lines():
        r = rows[line.id]
        formula = wf.cell(r, C_QTY).value
        seen_forms.add(line.form)
        assert D(str(ws.cell(r, C_QTY).value)) == line.quantity, line.id
        if line.derived_from is None:  # derived L cells refer to another cell: checked below
            got = _excel_eval(formula, ws, r)
            assert D(f"{got:.15g}") == line.quantity, (line.id, formula)
    assert seen_forms == set(LineForm)  # every form's formula has been recalculated


def test_frustum_cells_are_formulas_of_its_ends(frame_book):
    result, cached, formulas = frame_book
    ws, wf = cached["Measurement"], formulas["Measurement"]
    (line,) = [ln for ln in result.all_lines() if ln.form == LineForm.FRUSTUM]
    r = _rows_by_ref(ws)[line.id]
    assert [wf.cell(r, c).value for c in (C_L, C_B, C_H, C_QTY)] == [
        "=1.5*1.8+0.5*0.6",
        "=SQRT(1.5*1.8*0.5*0.6)",
        "=0.25/3",
        f"=ROUND(D{r}*(E{r}+F{r})*G{r},3)",
    ]
    # Cached: 3.0, 0.9, 0.0833...; recalculated as Excel would, the same
    assert ws.cell(r, C_L).value == 3.0 and ws.cell(r, C_B).value == 0.9
    assert ws.cell(r, C_H).value == pytest.approx(0.25 / 3, abs=1e-15)


def test_groups_have_totals_and_the_item_total_adds_lines_only(frame_book):
    _, cached, formulas = frame_book
    ws, wf = cached["Measurement"], formulas["Measurement"]
    texts = {ws.cell(r, C_DESC).value: r for r in range(1, ws.max_row + 1)}
    footings = texts["Total Footings"]
    assert ws.cell(footings, C_QTY).value == 4.54  # 3.240 + 1.300
    match = re.fullmatch(r"=ROUND\(SUM\(H(\d+):H(\d+)\),3\)", wf.cell(footings, C_QTY).value)
    first, last = map(int, match.groups())
    assert last - first == 1 and texts["Footings"] == first - 1  # heading, then its two lines

    concrete_total = next(
        r for r in range(footings, ws.max_row + 1) if ws.cell(r, C_DESC).value == "Total Qty."
    )
    formula = wf.cell(concrete_total, C_QTY).value
    cells = re.findall(r"H(\d+)(?::H(\d+))?", formula)
    rows = [r for a, b in cells for r in range(int(a), int(b or a) + 1)]
    assert footings not in rows and texts["Total Columns"] not in rows
    assert sum(D(str(ws.cell(r, C_QTY).value)) for r in rows) == D("6.599")
    assert ws.cell(concrete_total, C_QTY).value == 6.599


def test_derived_lines_refer_to_the_total_cells(frame_book):
    result, cached, formulas = frame_book
    ws, wf = cached["Measurement"], formulas["Measurement"]
    rows = _rows_by_ref(ws)
    filling = item_result(result, "F1")
    targets = [wf.cell(rows[ln.id], C_L).value for ln in filling.lines]
    for target, line in zip(targets, filling.lines, strict=True):
        m = re.fullmatch(r"=Measurement!\$H\$(\d+)", target)
        assert m, target
        # The referenced cell holds the total the line's L was taken from.
        assert D(str(ws.cell(int(m.group(1)), C_QTY).value)) == line.length_m
    assert ws.cell(int(re.search(r"\d+$", targets[2]).group()), C_DESC).value == "Total Footings"


def test_item_total_rounding_in_the_workbook(tmp_path):
    result = takeoff(rounding_model(), rules({"rounding.round_at": "item_total"}))
    path = tmp_path / "rounding.xlsx"
    write_workbook(result, path)
    ws = openpyxl.load_workbook(path, data_only=True)["Measurement"]
    wf = openpyxl.load_workbook(path)["Measurement"]
    rows = _rows_by_ref(ws)
    line = item_result(result, "M1").lines[0]
    r = rows[line.id]
    assert wf.cell(r, C_QTY).value == f"=PRODUCT(D{r}:G{r})"  # not rounded
    assert ws.cell(r, C_QTY).value == 0.334665
    abstract = openpyxl.load_workbook(path, data_only=True)["Abstract"]
    row = next(r for r in range(1, abstract.max_row + 1) if abstract.cell(r, 2).value == "M1")
    # Level GF 0.33522 (unrounded), total 0.335, check ROUND(0.33522, 3) - 0.335 = 0
    assert [abstract.cell(row, c).value for c in (5, 6, 7)] == [0.33522, 0.335, 0]


# ------------------------------------------------------------------------------------------
# Review fingerprints


def test_fingerprints_of_ordinary_lines_are_unchanged():
    line = item_result(takeoff(rounding_model()), "M1").lines[0]
    # The fingerprint as computed before line forms existed:
    old = [
        line.item_code,
        line.level,
        line.location,
        line.description,
        str(line.nos),
        str(line.length_m),
        str(line.breadth_m),
        str(line.height_m),
        str(line.quantity),
        sorted(line.sources),
    ]
    assert fingerprint(line) == hashlib.sha256(json.dumps(old).encode()).hexdigest()[:24]


def test_a_line_form_is_part_of_the_fingerprint():
    result = takeoff(frame_model())
    perimeter = item_result(result, "S1").lines[0]
    as_product = perimeter.model_copy(update={"form": LineForm.PRODUCT})
    assert fingerprint(perimeter) != fingerprint(as_product)
