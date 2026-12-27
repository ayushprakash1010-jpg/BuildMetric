"""The buildmetric command."""

import json

import pytest

from buildmetric.cli import EXIT_INPUT_ERROR, EXIT_OK, EXIT_STRICT, main
from tests.drawing_builder import build_plan
from tests.helpers import SAMPLE


def test_takeoff_writes_the_workbook_and_json(tmp_path, capsys):
    xlsx, js = tmp_path / "out" / "sample.xlsx", tmp_path / "out" / "sample.json"
    assert main(["takeoff", str(SAMPLE), "-o", str(xlsx), "--json", str(js)]) == EXIT_OK
    assert xlsx.stat().st_size > 0
    data = json.loads(js.read_text(encoding="utf-8"))
    assert {r["item"]["code"]: r["total"] for r in data["items"]}["5"] == "185.976"
    out = capsys.readouterr().out
    assert "TAG_NOT_IN_SCHEDULE" in out
    assert "FINISH_LEFT_OUT" in out  # the WC has no wall paint; the other rooms of GF have
    assert "1 error(s), 2 warning(s), 0 info" in out


def test_strict_mode_fails_when_information_is_missing(tmp_path):
    args = ["takeoff", str(SAMPLE), "-o", str(tmp_path / "s.xlsx"), "--strict"]
    assert main(args) == EXIT_STRICT


def test_check_prints_totals(capsys):
    assert main(["check", str(SAMPLE)]) == EXIT_OK
    assert "185.976" in capsys.readouterr().out


def test_invalid_model_is_an_input_error(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    text = SAMPLE.read_text(encoding="utf-8").replace("plaster_height_mm", "plaster_hieght_mm", 1)
    bad.write_text(text, encoding="utf-8")
    assert main(["check", str(bad)]) == EXIT_INPUT_ERROR
    assert "plaster_hieght_mm" in capsys.readouterr().err


def test_missing_file_is_an_input_error(tmp_path, capsys):
    assert main(["check", str(tmp_path / "missing.yaml")]) == EXIT_INPUT_ERROR
    assert "file not found" in capsys.readouterr().err


def test_unknown_rule_set_is_an_input_error(capsys):
    assert main(["check", str(SAMPLE), "--rules", "no_such_preset"]) == EXIT_INPUT_ERROR
    assert "india_pwd_default" in capsys.readouterr().err


def test_rules_lists_the_presets(capsys):
    assert main(["rules"]) == EXIT_OK
    assert capsys.readouterr().out.split() == ["india_pwd_default"]


def test_extract_prints_findings_and_writes_a_draft(tmp_path, capsys):
    pdf = build_plan(tmp_path / "plan.pdf")
    draft, js = tmp_path / "draft.yaml", tmp_path / "plan.json"
    args = ["extract", str(pdf), "--draft", str(draft), "--json", str(js), "--level", "FF"]
    assert main(args) == EXIT_OK
    out = capsys.readouterr().out
    assert "W1    window     1500 x 1200  sill 900" in out
    assert "Tag G5 is used 2 time(s) on the plan but is not in the schedule." in out
    assert "FF-ROOM-3900x3100" in draft.read_text(encoding="utf-8")
    assert json.loads(js.read_text(encoding="utf-8"))["scale"]["stated"] == ["1:100"]


def test_extract_with_a_scale_given(tmp_path, capsys):
    pdf = build_plan(tmp_path / "plan.pdf")
    js = tmp_path / "plan.json"
    assert main(["extract", str(pdf), "--scale", "1:100", "--json", str(js)]) == EXIT_OK
    scale = json.loads(js.read_text(encoding="utf-8"))["scale"]
    assert (scale["ratio"], scale["source"]) == (100.0, "manual")
    assert scale["note"] == "1:100 set by hand (--scale 1:100)."
    assert main(["extract", str(pdf), "--scale", "one to fifty"]) == EXIT_INPUT_ERROR
    assert "is not a scale" in capsys.readouterr().err


def test_extract_of_a_missing_page_is_an_input_error(tmp_path, capsys):
    pdf = build_plan(tmp_path / "plan.pdf")
    assert main(["extract", str(pdf), "--page", "4"]) == EXIT_INPUT_ERROR
    assert "page 4 does not exist" in capsys.readouterr().err


@pytest.mark.parametrize("source", ["levels: &a [*a]", "levels: [1", "info: {date: 2026-13-45}"])
def test_a_file_that_is_no_yaml_is_an_error_not_a_traceback(source, tmp_path, capsys):
    path = tmp_path / "model.yaml"
    path.write_text(source, encoding="utf-8")
    for command in (["check"], ["takeoff", "-o", str(tmp_path / "out.xlsx")]):
        assert main([command[0], str(path), *command[1:]]) == 1
        assert capsys.readouterr().err.startswith("error: ")
