"""The buildmetric command."""

import json

from buildmetric.cli import EXIT_INPUT_ERROR, EXIT_OK, EXIT_STRICT, main
from tests.helpers import SAMPLE


def test_takeoff_writes_the_workbook_and_json(tmp_path, capsys):
    xlsx, js = tmp_path / "out" / "sample.xlsx", tmp_path / "out" / "sample.json"
    assert main(["takeoff", str(SAMPLE), "-o", str(xlsx), "--json", str(js)]) == EXIT_OK
    assert xlsx.stat().st_size > 0
    data = json.loads(js.read_text(encoding="utf-8"))
    assert {r["item"]["code"]: r["total"] for r in data["items"]}["5"] == "185.976"
    out = capsys.readouterr().out
    assert "TAG_NOT_IN_SCHEDULE" in out
    assert "1 error(s), 1 warning(s), 0 info" in out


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
