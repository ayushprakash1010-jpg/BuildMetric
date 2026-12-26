"""DXF input: the synthetic floor plan as a DXF reads the same as the PDF version."""

import math
import random
from collections import Counter

import ezdxf
import pymupdf
import pytest

from buildmetric.drawing import extract_drawing
from buildmetric.drawing.dxf import DxfError, convert_dxf
from tests.drawing_builder import build_floor_dxf, build_floor_plan


@pytest.fixture(scope="module")
def converted(tmp_path_factory):
    folder = tmp_path_factory.mktemp("dxf")
    pdf, info = convert_dxf(build_floor_dxf(folder / "floor.dxf").read_bytes())
    (folder / "floor.pdf").write_bytes(pdf)
    return folder / "floor.pdf", info


def test_conversion_info(converted):
    _, info = converted
    assert info.exact
    assert info.units == "mm"
    assert info.ratio == 100.0  # fits on A0 at 1:100
    assert info.layers == [
        "A-DIMS",
        "A-DOOR",
        "A-DOOR-TAGS",
        "A-GRID",
        "A-TEXT",
        "A-WALL",
        "A-WINDOW",
    ]
    assert info.skipped == {}
    assert info.notes == []


def test_reads_like_the_pdf(converted, tmp_path):
    path, info = converted
    ex = extract_drawing(path, known_ratio=info.ratio)
    ref = extract_drawing(build_floor_plan(tmp_path / "floor.pdf"))
    assert ex.scale.note == "1:100 from the drawing units (exact)."
    assert ex.title_block.drawing_no == "SYN/A/201"
    assert [(r.tag, r.width_mm, r.height_mm, r.sill_mm) for r in ex.schedule_rows] == [
        (r.tag, r.width_mm, r.height_mm, r.sill_mm) for r in ref.schedule_rows
    ]
    # Door tags are block attributes, window tags centred TEXT; both are counted.
    assert ex.tag_counts() == {"D1": 3, "D2": 3, "D3": 1, "V1": 1, "W1": 5, "W2": 1}
    # Room labels are two-line MTEXT.
    assert sorted((r.name, r.length_mm, r.breadth_mm) for r in ex.rooms) == sorted(
        (r.name, r.length_mm, r.breadth_mm) for r in ref.rooms
    )

    def shapes(e):
        g = e.geometry
        names = {s.id: s.name for s in g.spaces}
        return (
            sorted((w.description, w.length_mm, w.thickness_mm) for w in g.walls),
            sorted((s.name, s.area_m2) for s in g.spaces),
            Counter(
                (o.tag, o.width_mm, tuple(sorted(names[i] for i in o.spaces))) for o in g.openings
            ),
        )

    assert shapes(ex) == shapes(ref)


def test_units_not_stated(tmp_path):
    pdf, info = convert_dxf(build_floor_dxf(tmp_path / "f.dxf", units=0).read_bytes())
    assert not info.exact
    assert "does not state its units" in info.notes[0]
    (tmp_path / "f.pdf").write_bytes(pdf)
    ex = extract_drawing(tmp_path / "f.pdf")  # no known ratio: calibrated from dimensions
    assert ex.scale.ratio == 100.0
    assert len(ex.geometry.spaces) == 7


def test_hidden_layers_and_strays_are_left_out(tmp_path):
    path = build_floor_dxf(tmp_path / "f.dxf")
    doc = ezdxf.readfile(path)
    doc.layers.add("A-FURN").freeze()
    msp = doc.modelspace()
    msp.add_line((1000, -1000), (2000, -1000), dxfattribs={"layer": "A-FURN"})
    msp.add_line((9e7, 9e7), (9e7 + 10, 9e7), dxfattribs={"layer": "A-WALL"})  # stray, far away
    doc.saveas(path)
    _, info = convert_dxf(path.read_bytes())
    assert info.hidden_layers == ["A-FURN"]
    assert "A-FURN" not in info.layers
    assert info.ratio == 100.0  # the stray line did not shrink the drawing
    assert "1 item(s) far outside the drawing were left out." in info.notes


def test_not_a_dxf():
    with pytest.raises(DxfError):
        convert_dxf(b"%PDF-1.7 this is not a dxf")


def test_prime_in_dxf_text_stays_a_tag_mark(tmp_path):
    from buildmetric.drawing.pdf import read_page

    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (6000, 0), (6000, 4000), (0, 4000)], close=True)
    msp.add_text("W2" + chr(0x2032), height=150).set_placement((1000, 1000))
    path = tmp_path / "prime.dxf"
    doc.saveas(path)
    pdf, _ = convert_dxf(path.read_bytes())
    (tmp_path / "prime.pdf").write_bytes(pdf)
    texts = [s.text for s in read_page(tmp_path / "prime.pdf").spans]
    assert "W2'" in texts  # not "W2?"


def test_small_coordinate_dxf_keeps_text_legible(tmp_path):
    from buildmetric.drawing.pdf import read_page

    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 0  # unitless, small numbers (e.g. inches drafted without units)
    msp = doc.modelspace()
    msp.add_lwpolyline(
        [(0, 0), (400, 0), (400, 300), (0, 300)], close=True, dxfattribs={"layer": "A-WALL"}
    )
    msp.add_text("STUDY", height=5.0, dxfattribs={"layer": "A-TEXT"}).set_placement((150, 150))
    path = tmp_path / "small.dxf"
    doc.saveas(path)
    pdf, info = convert_dxf(path.read_bytes())
    assert info.skipped == {}
    assert info.ratio <= 10.0  # stepped down from 1:100 so text is >= 1.5 pt and not dropped
    (tmp_path / "small.pdf").write_bytes(pdf)
    texts = [s.text for s in read_page(tmp_path / "small.pdf").spans]
    assert "STUDY" in texts


def test_dxf_decodes_control_codes_and_unicode(tmp_path):
    from buildmetric.drawing.dxf import _unicode_font
    from buildmetric.drawing.pdf import read_page

    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (6000, 0), (6000, 4000), (0, 4000)], close=True)
    msp.add_text("%%uGREAT ROOM", height=150).set_placement((1000, 1500))
    msp.add_text("45%%d", height=150).set_placement((1000, 2000))
    msp.add_text(r"29.58 m\U+00B2", height=150).set_placement((1000, 2500))
    if _unicode_font() is not None:
        msp.add_text("GİRİŞ", height=150).set_placement((1000, 3000))
        msp.add_text("PHÒNG NGỦ", height=150).set_placement((1000, 3500))
    path = tmp_path / "codes.dxf"
    doc.saveas(path)
    pdf, _ = convert_dxf(path.read_bytes())
    (tmp_path / "codes.pdf").write_bytes(pdf)
    texts = [s.text.replace("\u00a0", " ") for s in read_page(tmp_path / "codes.pdf").spans]
    assert "GREAT ROOM" in texts
    assert "45°" in texts
    assert "29.58 m²" in texts
    if _unicode_font() is not None:
        assert "GİRİŞ" in texts
        assert "PHÒNG NGỦ" in texts


# -- M14: unbound external references and paper-space title blocks ----------------------------


def _with_xrefs(path, names, *, nested=False):
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    for name in names:
        doc.add_xref_def(f"{name.lower()}.dxf", name)
        if nested:  # an xref inserted inside an ordinary block
            holder = doc.blocks.new(f"HOLD-{name}")
            holder.add_blockref(name, (0, 0))
            msp.add_blockref(f"HOLD-{name}", (0, 0))
        else:
            msp.add_blockref(name, (0, 0), dxfattribs={"layer": "A-WALL"})
    doc.saveas(path)
    return path


def test_unbound_xrefs_are_named_not_dropped(tmp_path):
    path = _with_xrefs(build_floor_dxf(tmp_path / "f.dxf"), ["BASE", "GRID-XR"])
    pdf, info = convert_dxf(path.read_bytes())
    assert info.xrefs == ["BASE", "GRID-XR"]
    note = next(n for n in info.notes if "external reference" in n)
    assert note.startswith(
        "2 external references not bound: bind them in CAD and export again (BASE, GRID-XR)."
    )
    # The rest of the drawing converts as before: the same layers, nothing else skipped.
    assert info.layers == [
        "A-DIMS",
        "A-DOOR",
        "A-DOOR-TAGS",
        "A-GRID",
        "A-TEXT",
        "A-WALL",
        "A-WINDOW",
    ]
    assert info.skipped == {}
    assert pdf.startswith(b"%PDF")


def test_an_xref_inside_a_block_is_found(tmp_path):
    path = _with_xrefs(build_floor_dxf(tmp_path / "f.dxf"), ["BASE"], nested=True)
    _, info = convert_dxf(path.read_bytes())
    assert info.xrefs == ["BASE"]
    assert any(n.startswith("1 external reference not bound: bind them") for n in info.notes)


def test_a_dxf_of_xrefs_only_says_so(tmp_path):
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    doc.add_xref_def("plan.dxf", "PLAN")
    doc.modelspace().add_blockref("PLAN", (0, 0))
    doc.saveas(tmp_path / "x.dxf")
    with pytest.raises(DxfError, match="1 external reference not bound: bind them in CAD"):
        convert_dxf((tmp_path / "x.dxf").read_bytes())


def test_a_drawing_without_xrefs_or_layouts_has_no_note(converted):
    _, info = converted
    assert info.xrefs == []
    assert info.title_block is None and info.title_layout is None


def test_paper_space_text_fills_the_title_block_and_its_lines_are_not_drawn(tmp_path):
    path = build_floor_dxf(tmp_path / "f.dxf", title_in_paper=True)
    pdf, info = convert_dxf(path.read_bytes())
    # TEXT ("REV: R2"), MTEXT (the title) and a block attribute (the drawing number).
    assert info.title_layout == "Layout1"
    assert info.title_block.model_dump() == {
        "drawing_no": "SYN/A/301",
        "title": "FIRST FLOOR PLAN",
        "revision": "R2",
        "level": "FF",
    }
    assert any(
        n.startswith("Model space was drawn and read. Of the paper space layouts only their text")
        for n in info.notes
    )
    (tmp_path / "f.pdf").write_bytes(pdf)
    # The model space alone has no title block now.
    bare = extract_drawing(tmp_path / "f.pdf", known_ratio=info.ratio)
    assert bare.title_block.drawing_no is None
    ex = extract_drawing(tmp_path / "f.pdf", known_ratio=info.ratio, paper_title=info.title_block)
    assert (ex.title_block.drawing_no, ex.title_block.revision) == ("SYN/A/301", "R2")
    assert ex.title_block.level == "FF"
    # The paper frame is on A-WALL but never drawn: the walls and spaces are the model's alone.
    ref = extract_drawing(build_floor_plan(tmp_path / "ref.pdf"))
    assert sorted((w.length_mm, w.thickness_mm) for w in ex.geometry.walls) == sorted(
        (w.length_mm, w.thickness_mm) for w in ref.geometry.walls
    )
    assert sorted(s.area_m2 for s in ex.geometry.spaces) == sorted(
        s.area_m2 for s in ref.geometry.spaces
    )


def test_the_model_space_title_block_wins_over_the_paper_space(converted, tmp_path):
    from buildmetric.drawing.titleblock import TitleBlock

    path, info = converted
    paper = TitleBlock(drawing_no="P-9", title="SITE PLAN", revision="R7", level=None)
    ex = extract_drawing(path, known_ratio=info.ratio, paper_title=paper)
    # The model space gives all three fields; the paper space fills none of them.
    assert ex.title_block.drawing_no == "SYN/A/201"
    assert ex.title_block.revision == "R1"
    assert ex.title_block.level == "GF"


@pytest.mark.parametrize("rotation", [30, 90])
def test_rotated_dxf_text_turns_counter_clockwise_as_in_cad(tmp_path, rotation):
    """A DXF angle turns counter-clockwise (y up): on the page (y down) the text runs up and to
    the right. It was drawn turned the other way, so a centred label landed off its anchor."""
    import pymupdf

    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_line((0, 0), (10000, 0))
    msp.add_line((0, 0), (0, 10000))
    msp.add_text("ABCDEFGH", height=300, rotation=rotation).set_placement((5000, 5000))
    doc.saveas(tmp_path / "t.dxf")
    pdf, _ = convert_dxf((tmp_path / "t.dxf").read_bytes())
    (trace,) = pymupdf.open(stream=pdf)[0].get_texttrace()
    first, last = trace["chars"][0][2], trace["chars"][-1][2]
    # The glyph origins run at the text's angle: dy / dx = -tan(rotation) on the page.
    angle = math.degrees(math.atan2(-(last[1] - first[1]), last[0] - first[0]))
    assert angle == pytest.approx(rotation, abs=0.5)


def test_a_dxf_of_many_lines_is_drawn_in_time_and_exactly_as_line_by_line(tmp_path, monkeypatch):
    """Every line was added to one text growing with the drawing: the time went up with the
    square of the lines (40 000 lines took 19 s, 100 000 over 2 minutes)."""
    from buildmetric.drawing import dxf

    rng = random.Random(7)
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for i in range(3000):
        x, y, a = rng.uniform(0, 9000), rng.uniform(0, 9000), {"layer": f"L{i % 3}"}
        if i % 3:
            msp.add_line((x, y), (x + 200, y + rng.uniform(-90, 90)), dxfattribs=a)
        else:  # its four lines go on from one another, over any place the buffer is cut
            msp.add_lwpolyline([(x, y), (x + 90, y), (x + 90, y + 60)], close=True, dxfattribs=a)
    for i in range(1200):
        msp.add_text(f"T{i}", height=60, dxfattribs={"layer": "NAMES", "rotation": i % 2 * 30})
    path = tmp_path / "many.dxf"
    doc.saveas(path)

    def content():
        pdf, _ = convert_dxf(path.read_bytes())
        return pymupdf.open(stream=pdf)[0].read_contents()

    kept, commits = [], []

    def commit(self, *args, real=pymupdf.Shape.commit):
        commits.append(1)
        return real(self, *args)

    def draw_line(self, a, b, real=pymupdf.Shape.draw_line):
        kept.append(len(self.draw_cont))
        return real(self, a, b)

    monkeypatch.setattr(pymupdf.Shape, "draw_line", draw_line)
    monkeypatch.setattr(pymupdf.Shape, "commit", commit)
    in_parts = content()
    assert len(commits) == 2  # the page is read through at each: once for lines, once for texts
    # The text a line is added to stays short, whatever the number of lines.
    assert len(kept) == 2000 + 3 * 1000 and max(kept) < 100 * dxf._AT_ONCE
    monkeypatch.setattr(dxf, "_AT_ONCE", 10**9)
    assert content() == in_parts
