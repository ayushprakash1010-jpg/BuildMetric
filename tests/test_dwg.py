"""Optional external DWG converters and CLI/API/licences integration (M10h)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from buildmetric import licences
from buildmetric.app import create_app
from buildmetric.cli import main
from buildmetric.drawing import dwg
from tests.drawing_builder import build_floor_dxf


def _fake_dxf_bytes(tmp_path: Path) -> bytes:
    dxf_path = build_floor_dxf(tmp_path / "synthetic_source.dxf")
    return dxf_path.read_bytes()


def test_dwg_magic_header_validation_blocks_before_subprocess(monkeypatch):
    called = False

    def fail_run(*args, **kwargs):  # pragma: no cover - must never run on bad bytes
        nonlocal called
        called = True
        raise AssertionError("subprocess.run called before AC10 header validation")

    monkeypatch.setattr(subprocess, "run", fail_run)
    conv = dwg.LibreDwgConverter("dwg2dxf")

    assert dwg.is_dwg("plan.dwg", b"AC1032payload")
    assert dwg.is_dwg("plan.bin", b"AC1024binary")
    assert not dwg.is_dwg("plan.pdf", b"%PDF-1.7")

    with pytest.raises(dwg.DwgError, match=r"AC10xx"):
        conv.convert(b"not a dwg at all", "bad.dwg")
    assert not called


def test_oda_and_libredwg_subprocess_contracts(monkeypatch, tmp_path):
    dxf_bytes = _fake_dxf_bytes(tmp_path)
    seen_commands: list[list[str]] = []

    def fake_oda(cmd, **kwargs):
        seen_commands.append(cmd)
        assert cmd[0] == "/opt/ODAFileConverter"
        assert cmd[3:7] == ["ACAD2018", "DXF", "0", "1"]
        assert cmd[7] == "drawing.dwg"  # untrusted upload filename never hits argv or disk
        assert kwargs["env"]["QT_QPA_PLATFORM"] == "offscreen"
        assert Path(cmd[1], "drawing.dwg").read_bytes().startswith(b"AC1032")
        Path(cmd[2], "drawing.dxf").write_bytes(dxf_bytes)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_oda)
    oda = dwg.OdaConverter("/opt/ODAFileConverter")
    pdf, out_dxf, info, conv_name = dwg.dwg_to_pdf(
        b"AC1032\x00\x00synthetic", "../../evil --name.dwg", converter=oda
    )
    assert pdf.startswith(b"%PDF")
    assert out_dxf == dxf_bytes
    assert info.units == "mm" and info.exact
    assert "ODA File Converter" in conv_name

    def fake_libredwg(cmd, **kwargs):
        seen_commands.append(cmd)
        assert cmd[:3] == ["dwg2dxf", "-y", "-o"]
        Path(cmd[3]).write_bytes(dxf_bytes)
        assert Path(cmd[4]).name == "drawing.dwg"
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_libredwg)
    ldwg = dwg.LibreDwgConverter("dwg2dxf")
    pdf2, _dxf2, _info2, conv2 = dwg.dwg_to_pdf(b"AC1027\x00data", "plan.dwg", converter=ldwg)
    assert pdf2.startswith(b"%PDF")
    assert "GNU LibreDWG" in conv2
    assert len(seen_commands) == 2


def test_find_converter_discovery_and_missing_error(tmp_path):
    assert dwg.find_converter(env={dwg.ENV: "off"}) is None

    fake_oda = tmp_path / "ODAFileConverter.exe"
    fake_oda.write_text("stub", encoding="utf-8")
    conv = dwg.find_converter(env={dwg.ENV: str(fake_oda)})
    assert isinstance(conv, dwg.OdaConverter)

    fake_ldwg = tmp_path / "dwg2dxf"
    fake_ldwg.write_text("stub", encoding="utf-8")
    conv2 = dwg.find_converter(env={dwg.ENV: str(fake_ldwg)})
    assert isinstance(conv2, dwg.LibreDwgConverter)

    with pytest.raises(dwg.DwgError, match="ODA File Converter"):
        dwg.dwg_to_pdf(b"AC1032data", "plan.dwg", env={})

    with pytest.raises(dwg.DwgError, match="disabled"):
        dwg.dwg_to_pdf(b"AC1032data", "plan.dwg", env={dwg.ENV: "off"})


def test_api_upload_revision_and_copy_with_dwg(monkeypatch, tmp_path):
    dxf_bytes = _fake_dxf_bytes(tmp_path)

    class _FakeConv:
        name = "Fake DWG Converter 1.0 (local)"

        def convert(self, data: bytes, filename: str = "drawing.dwg") -> bytes:
            dwg.validate_dwg_bytes(data)
            return dxf_bytes

    client = TestClient(create_app(tmp_path / "data"))
    pid = client.post("/api/projects", json={"name": "DWG Project"}).json()["id"]

    # Without an external converter installed, .dwg returns 400 with actionable guidance.
    monkeypatch.setattr(dwg, "find_converter", lambda **kw: None)
    r_missing = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("plan.dwg", b"AC1032dummy", "application/acad")},
    )
    assert r_missing.status_code == 400
    assert "ODA File Converter" in r_missing.json()["detail"]

    # With a local converter available, upload reads rooms, walls, schedule and records DWG fields.
    monkeypatch.setattr(dwg, "find_converter", lambda **kw: _FakeConv())
    up = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("plan.dwg", b"AC1032v1", "application/acad")},
    )
    assert up.status_code == 201, up.json()
    body = up.json()
    did = body["entry"]["id"]
    assert body["entry"]["format"] == "dwg"
    assert body["entry"]["converter"] == _FakeConv.name
    assert len(body["extraction"]["geometry"]["spaces"]) > 0
    assert len(body["extraction"]["geometry"]["walls"]) > 0

    # Copy preserves DWG format metadata; revision replaces cleanly with another DWG or PDF.
    cp = client.post(f"/api/projects/{pid}/drawings/{did}/copy", json={})
    assert cp.status_code == 200
    assert cp.json()["entry"]["format"] == "dwg"
    assert cp.json()["entry"]["converter"] == _FakeConv.name

    rev = client.post(
        f"/api/projects/{pid}/drawings/{did}/revision",
        files={"file": ("plan_r2.dwg", b"AC1032v2", "application/acad")},
        data={"note": "Rev 2"},
    )
    assert rev.status_code == 200, rev.json()
    assert rev.json()["entry"]["revision"] == 2
    assert rev.json()["entry"]["format"] == "dwg"


def test_cli_extract_and_doctor_with_dwg(monkeypatch, capsys, tmp_path):
    dxf_bytes = _fake_dxf_bytes(tmp_path)

    class _FakeConv:
        name = "Fake LibreDWG (local)"

        def convert(self, data: bytes, filename: str = "drawing.dwg") -> bytes:
            dwg.validate_dwg_bytes(data)
            return dxf_bytes

    monkeypatch.setattr(dwg, "find_converter", lambda **kw: _FakeConv())
    dwg_path = tmp_path / "floor.dwg"
    dwg_path.write_bytes(b"AC1024dummy")

    assert main(["extract", str(dwg_path), "--json", str(tmp_path / "ex.json")]) == 0
    out = capsys.readouterr().out
    assert "converted via Fake LibreDWG (local)" in out
    assert (tmp_path / "floor.dwg.pdf").is_file()

    assert main(["doctor", "--data", str(tmp_path / "data"), "--json"]) == 0
    doc_payload = json.loads(capsys.readouterr().out)
    assert doc_payload["optional_tools"]["dwg_converter"] == "Fake LibreDWG (local)"


def test_licences_external_lists_dwg_converters():
    programs = [p[0] for p in licences.EXTERNAL]
    assert programs[0] == "Tesseract OCR"
    assert "ODA File Converter" in programs
    assert "GNU LibreDWG (dwg2dxf)" in programs
