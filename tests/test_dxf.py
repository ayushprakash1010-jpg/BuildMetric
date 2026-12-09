"""DXF input: the synthetic floor plan as a DXF reads the same as the PDF version."""

from collections import Counter

import ezdxf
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
