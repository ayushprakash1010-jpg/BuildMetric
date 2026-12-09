"""Reproducible M4 cross-building validation runner against benchmarks/public/.

Reads benchmarks/public_manifest.yaml, verifies SHA-256 checksums, drives each drawing through
the local FastAPI app (upload -> read/calibrate/crop -> render PNG -> apply -> complete minimal
valid ProjectModel -> takeoff -> export .xlsx -> markup.pdf), checks openpyxl formula cells +
cached values, and exits non-zero if any baseline assertion or export check fails.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import tempfile
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

import openpyxl
import pymupdf
import yaml
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.drawing.patterns import kind_for_tag

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "benchmarks" / "public_manifest.yaml"
PUBLIC_DIR = ROOT / "benchmarks" / "public"
EXPECTED_SHEETS = ("Summary", "Measurement", "Abstract", "Schedules", "Review", "Trace")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fetch_missing(plans: list[dict[str, Any]]) -> None:
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    for entry in plans:
        target = PUBLIC_DIR / entry["filename"]
        if target.is_file() and _sha256(target) == entry["sha256"]:
            continue
        url = entry["source_url"]
        req = urllib.request.Request(url, headers={"User-Agent": "BuildMetric-M4-Validator"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
        target.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        if digest != entry["sha256"]:
            raise RuntimeError(
                f"{entry['filename']}: SHA-256 mismatch after download "
                f"(got {digest}, expected {entry['sha256']})"
            )


def _complete_minimal_model(model: dict[str, Any], extraction: dict[str, Any]) -> dict[str, Any]:
    """Fill required human inputs on a drafted model without inventing drawing measurements."""
    for lv in model.get("levels", []):
        lv.setdefault("plaster_height_mm", 3000)
        if lv.get("plaster_height_mm") is None:
            lv["plaster_height_mm"] = 3000
        if lv.get("brick_height_mm") is None:
            lv["brick_height_mm"] = 3000
        if lv.get("external_height_mm") is None:
            lv["external_height_mm"] = 3000

    for i, room in enumerate(model.get("rooms", []), start=1):
        if not room.get("name"):
            room["name"] = f"Space {i}"
        finishes = dict(room.get("finishes") or {})
        finishes.setdefault("flooring", "standard")
        finishes.setdefault("wall_plaster", "standard")
        finishes.setdefault("ceiling_plaster", "standard")
        room["finishes"] = finishes

    for wall in model.get("walls", []):
        if wall.get("height_mm") is None:
            wall["height_mm"] = 3000
        wall["material"] = "brick"

    geom_openings = {op["id"]: op for op in (extraction.get("geometry") or {}).get("openings", [])}
    known_types = {t["tag"]: t for t in model.get("opening_types", [])}
    auto_seq = 1
    for opening in model.get("openings", []):
        tag = opening.get("type")
        if not tag:
            tag = f"D_AUTO_{auto_seq}"
            auto_seq += 1
            opening["type"] = tag
        if tag not in known_types:
            kind = kind_for_tag(tag)
            kind_str = kind.value if kind is not None else "door"
            width_mm = 1000
            for gop in geom_openings.values():
                if gop.get("tag") == tag and gop.get("width_mm"):
                    width_mm = int(gop["width_mm"])
                    break
            ot = {
                "tag": tag,
                "kind": kind_str,
                "width_mm": width_mm,
                "height_mm": 1200 if kind_str == "window" else 2100,
                "sill_mm": 900 if kind_str == "window" else 0,
            }
            model.setdefault("opening_types", []).append(ot)
            known_types[tag] = ot

    for face in model.get("external_faces", []):
        if face.get("height_mm") is None:
            face["height_mm"] = 3000
        if not face.get("finish"):
            face["finish"] = "external"

    boq: list[dict[str, Any]] = []
    if model.get("rooms"):
        boq.extend(
            [
                {
                    "code": "BM-1",
                    "description": "Flooring",
                    "unit": "Sqm",
                    "calculator": "flooring",
                    "finish": "standard",
                },
                {
                    "code": "BM-2",
                    "description": "Internal wall plaster",
                    "unit": "Sqm",
                    "calculator": "wall_plaster",
                    "finish": "standard",
                },
                {
                    "code": "BM-3",
                    "description": "Ceiling plaster",
                    "unit": "Sqm",
                    "calculator": "ceiling_plaster",
                    "finish": "standard",
                },
            ]
        )
    thick_walls = [w["thickness_mm"] for w in model.get("walls", []) if w["thickness_mm"] > 150]
    thin_walls = [w["thickness_mm"] for w in model.get("walls", []) if w["thickness_mm"] <= 150]
    if thick_walls:
        boq.append(
            {
                "code": "BM-4",
                "description": "Brickwork in superstructure (thick walls)",
                "unit": "Cum",
                "calculator": "brickwork",
                "material": "brick",
                "thickness_mm": sorted(set(thick_walls)),
            }
        )
    if thin_walls:
        boq.append(
            {
                "code": "BM-5",
                "description": "Half-brick masonry (partition walls)",
                "unit": "Sqm",
                "calculator": "brickwork",
                "material": "brick",
                "thickness_mm": sorted(set(thin_walls)),
            }
        )
    if model.get("opening_types") and model.get("openings"):
        kinds = sorted({t["kind"] for t in model["opening_types"]})
        boq.append(
            {
                "code": "BM-6",
                "description": "Door/window shutter area",
                "unit": "Sqm",
                "calculator": "openings",
                "kinds": kinds,
            }
        )
    if model.get("external_faces"):
        boq.append(
            {
                "code": "BM-7",
                "description": "External wall plaster",
                "unit": "Sqm",
                "calculator": "external_plaster",
                "finish": "external",
            }
        )
    model["boq_items"] = boq
    return model


def _check_workbook(xlsx_bytes: bytes) -> dict[str, int]:
    wb_f = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    wb_v = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    if tuple(wb_f.sheetnames) != EXPECTED_SHEETS:
        raise AssertionError(f"Expected sheets {EXPECTED_SHEETS}, got {tuple(wb_f.sheetnames)}")

    formulas = 0
    for sname in wb_f.sheetnames:
        ws_f = wb_f[sname]
        ws_v = wb_v[sname]
        for row_idx in range(1, ws_f.max_row + 1):
            for col_idx in range(1, ws_f.max_column + 1):
                fval = ws_f.cell(row=row_idx, column=col_idx).value
                if isinstance(fval, str) and fval.startswith("="):
                    formulas += 1
                    cval = ws_v.cell(row=row_idx, column=col_idx).value
                    if cval is None or (isinstance(cval, str) and cval.startswith("#")):
                        raise AssertionError(
                            f"Formula {fval} at {sname}!R{row_idx}C{col_idx} "
                            f"has invalid cache {cval!r}"
                        )
    if formulas == 0:
        raise AssertionError("Expected Excel formulas in exported workbook, found 0")
    return {"sheets": len(wb_f.sheetnames), "formulas_cached_ok": formulas}


def _complete_structural(model: dict[str, Any], ex: dict[str, Any]) -> dict[str, Any]:
    """Fill what a person enters on a structural draft: depths, the PCC bed, storey heights.
    Unmarked outlines get types named after the size the drawing measured (nothing invented)."""
    structure = ex["structure"]
    for lv in model.get("levels", []):
        lv["storey_height_mm"] = lv.get("storey_height_mm") or 3000
    footing_sizes = {f"F-{f['length_mm']}x{f['breadth_mm']}": f for f in structure["footings"]}
    column_sizes = {
        f"C-{c['diameter_mm']}dia" if c["diameter_mm"] else f"C-{c['width_mm']}x{c['depth_mm']}": c
        for c in structure["columns"]
    }
    for f in model.get("footings", []):
        f["excavation_depth_mm"] = f.get("excavation_depth_mm") or 1500
        if f.get("type") is None:
            key = f["id"].split("-", 1)[1]
            shape = footing_sizes[key]
            tag = key.replace("-", "")
            if tag not in {t["tag"] for t in model["footing_types"]}:
                model["footing_types"].append(
                    {"tag": tag, "length_mm": shape["length_mm"], "breadth_mm": shape["breadth_mm"]}
                )
            f["type"] = tag
    for t in model.get("footing_types", []):
        t["depth_mm"] = t.get("depth_mm") or 450
        t.setdefault("pcc_thickness_mm", 100)
        t.setdefault("pcc_projection_mm", 75)
    for c in model.get("columns", []):
        if c.get("type") is None:
            key = c["id"].split("-", 1)[1].replace("x", "x", 1)
            shape = column_sizes[key]
            tag = key.replace("-", "")
            if tag not in {t["tag"] for t in model["column_types"]}:
                entry = {"tag": tag}
                if shape["diameter_mm"]:
                    entry["diameter_mm"] = shape["diameter_mm"]
                else:
                    entry |= {"width_mm": shape["width_mm"], "depth_mm": shape["depth_mm"]}
                model["column_types"].append(entry)
            c["type"] = tag
    for b in model.get("frame_beams", []):
        b["width_mm"] = b.get("width_mm") or 230
        b["depth_mm"] = b.get("depth_mm") or 450
        if b.get("slab_thickness_mm") is None and not b.get("on_ground"):
            b["slab_thickness_mm"] = 125
    for s in model.get("slabs", []):
        s["thickness_mm"] = s.get("thickness_mm") or 125
    items = []
    for item_code_idx, item_dict in enumerate(
        [
            {
                "code": "S1",
                "description": "Excavation",
                "unit": "Cum",
                "calculator": "excavation",
            },
            {
                "code": "S2",
                "description": "PCC bed",
                "unit": "Cum",
                "calculator": "footing_pcc",
            },
            {
                "code": "S3",
                "description": "RCC footings",
                "unit": "Cum",
                "calculator": "footing_concrete",
            },
            {
                "code": "S4",
                "description": "Formwork footings",
                "unit": "Sqm",
                "calculator": "footing_formwork",
            },
        ]
    ):
        _ = item_code_idx
        if model.get("footings"):
            items.append(item_dict)
    if model.get("columns"):
        items += [
            {
                "code": "S5",
                "description": "RCC columns",
                "unit": "Cum",
                "calculator": "column_concrete",
            },
            {
                "code": "S6",
                "description": "Formwork columns",
                "unit": "Sqm",
                "calculator": "column_formwork",
            },
        ]
    if model.get("frame_beams"):
        items += [
            {
                "code": "S7",
                "description": "RCC beams",
                "unit": "Cum",
                "calculator": "beam_concrete",
            },
            {
                "code": "S8",
                "description": "Formwork beams",
                "unit": "Sqm",
                "calculator": "beam_formwork",
            },
        ]
    if model.get("slabs"):
        items += [
            {
                "code": "S9",
                "description": "RCC slabs",
                "unit": "Cum",
                "calculator": "slab_concrete",
            },
            {
                "code": "S10",
                "description": "Formwork slabs",
                "unit": "Sqm",
                "calculator": "slab_formwork",
            },
        ]
    model["boq_items"] = items
    return model


def _assert_structure(pid: str, want: dict[str, Any], ex: dict[str, Any]) -> None:
    st = ex["structure"]
    if st is None:
        raise AssertionError(f"{pid}: no structure read")
    footings, columns = st["footings"], st["columns"]
    beams, slabs = st.get("beams", []), st.get("slabs", [])
    if len(footings) != want["footings"]:
        raise AssertionError(f"{pid}: footings={len(footings)} != {want['footings']}")
    if len(columns) != want["columns"]:
        raise AssertionError(f"{pid}: columns={len(columns)} != {want['columns']}")
    if "beams" in want and len(beams) != want["beams"]:
        raise AssertionError(f"{pid}: beams={len(beams)} != {want['beams']}")
    if "slabs" in want and len(slabs) != want["slabs"]:
        raise AssertionError(f"{pid}: slabs={len(slabs)} != {want['slabs']}")
    if "beam_lengths" in want:
        got_lengths = sorted({b["length_mm"] for b in beams})
        if got_lengths != sorted(want["beam_lengths"]):
            raise AssertionError(f"{pid}: beam_lengths={got_lengths} != {want['beam_lengths']}")
    for key, found in (("footing_size", footings), ("column_size", columns), ("slab_size", slabs)):
        if key in want:
            sizes = Counter(
                (e["diameter_mm"],)
                if e.get("diameter_mm")
                else tuple(
                    sorted(
                        (
                            e.get("length_mm") or e.get("width_mm"),
                            e.get("breadth_mm") or e.get("depth_mm"),
                        )
                    )
                )
                for e in found
            )
            common = list(sizes.most_common(1)[0][0])
            expected = want[key] if isinstance(want[key], list) else [want[key]]
            if common != sorted(expected):
                raise AssertionError(f"{pid}: {key}={common} != {expected}")


def _assert_baseline(plan: dict[str, Any], ex: dict[str, Any]) -> None:
    base = plan["baseline"]
    pid = plan["id"]
    if ex["unlayered"] is not base["unlayered"]:
        raise AssertionError(f"{pid}: unlayered={ex['unlayered']} != {base['unlayered']}")
    if "min_layers" in base and len(ex["layers"]) < base["min_layers"]:
        raise AssertionError(f"{pid}: layers={len(ex['layers'])} < {base['min_layers']}")
    if "min_stroke_text" in base and len(ex["stroke_text"]) < base["min_stroke_text"]:
        raise AssertionError(
            f"{pid}: stroke_text={len(ex['stroke_text'])} < {base['min_stroke_text']}"
        )
    sc = ex["scale"]
    if sc["source"] != base["scale_source"]:
        raise AssertionError(f"{pid}: scale source={sc['source']} != {base['scale_source']}")
    if abs(sc["ratio"] - base["expected_scale_ratio"]) > base["scale_tol"]:
        raise AssertionError(
            f"{pid}: scale ratio={sc['ratio']} "
            f"expected {base['expected_scale_ratio']}±{base['scale_tol']}"
        )
    if "structural" in base:
        _assert_structure(pid, base["structural"], ex)
    geom = ex["geometry"] or {}
    walls = len(geom.get("walls", []))
    spaces = len(geom.get("spaces", []))
    openings = len(geom.get("openings", []))
    if walls < base.get("min_walls", 0):
        raise AssertionError(f"{pid}: walls={walls} < {base['min_walls']}")
    if spaces < base.get("min_spaces", 0):
        raise AssertionError(f"{pid}: spaces={spaces} < {base['min_spaces']}")
    if openings < base.get("min_openings", 0):
        raise AssertionError(f"{pid}: openings={openings} < {base['min_openings']}")
    if len(ex["rooms"]) < base.get("min_rooms", 0):
        raise AssertionError(f"{pid}: rooms={len(ex['rooms'])} < {base['min_rooms']}")
    if len(ex["tags"]) < base.get("min_tags", 0):
        raise AssertionError(f"{pid}: tags={len(ex['tags'])} < {base['min_tags']}")
    sub = base.get("expect_issue_substring")
    if sub and not any(sub in issue for issue in ex["issues"]):
        raise AssertionError(
            f"{pid}: expected issue containing {sub!r} not found in {ex['issues']}"
        )


def validate_one(plan: dict[str, Any]) -> dict[str, Any]:
    path = PUBLIC_DIR / plan["filename"]
    if not path.is_file():
        raise FileNotFoundError(
            f"Missing public sample {path}. Run with --fetch to download manifest files."
        )
    digest = _sha256(path)
    if digest != plan["sha256"]:
        raise AssertionError(
            f"{plan['filename']}: SHA-256 mismatch (got {digest}, expected {plan['sha256']})"
        )

    with tempfile.TemporaryDirectory() as tmp:
        # As a browser on this computer: the app answers only this computer's names (M10e).
        client = TestClient(
            create_app(tmp), base_url="http://localhost", client=("127.0.0.1", 50000)
        )
        proj = client.post("/api/projects", json={"name": f"M4-{plan['id']}"})
        proj.raise_for_status()
        pid = proj.json()["id"]

        up = client.post(
            f"/api/projects/{pid}/drawings",
            files={"file": (plan["filename"], path.read_bytes(), "application/octet-stream")},
        )
        up.raise_for_status()
        did = up.json()["entry"]["id"]

        rp = plan["read_params"]
        read_body: dict[str, Any] = {}
        if rp.get("page", 1) != 1:
            read_body["page"] = rp["page"]
        if rp.get("region") is not None:
            read_body["region"] = rp["region"]
        if rp.get("scale", {}).get("source", "auto") != "auto":
            read_body["scale"] = rp["scale"]
        structural = rp.get("kind") == "structural"
        if structural:
            read_body["kind"] = "structural"
        if read_body:
            rd = client.post(f"/api/projects/{pid}/drawings/{did}/read", json=read_body)
            rd.raise_for_status()
            ex = rd.json()["extraction"]
        else:
            gd = client.get(f"/api/projects/{pid}/drawings/{did}")
            gd.raise_for_status()
            ex = gd.json()["extraction"]

        _assert_baseline(plan, ex)

        png_res = client.get(f"/api/projects/{pid}/drawings/{did}/page.png")
        png_res.raise_for_status()
        if not png_res.content.startswith(b"\x89PNG"):
            raise AssertionError(f"{plan['id']}: invalid PNG response from /page.png")

        ap = client.post(
            f"/api/projects/{pid}/drawings/{did}/apply",
            json={"level": rp.get("apply_level", "GF"), "replace": False},
        )
        ap.raise_for_status()
        if structural:
            model = _complete_structural(ap.json()["model"], ex)
        else:
            model = _complete_minimal_model(ap.json()["model"], ex)
        save_res = client.put(
            f"/api/projects/{pid}/model", json=model, params={"reason": "M4 check"}
        )
        save_res.raise_for_status()
        if save_res.json()["problems"]:
            raise AssertionError(
                f"{plan['id']}: validation problems: {save_res.json()['problems']}"
            )

        tk_res = client.post(f"/api/projects/{pid}/takeoff")
        tk_res.raise_for_status()
        tk = tk_res.json()

        xlsx_res = client.get(f"/api/projects/{pid}/export.xlsx")
        xlsx_res.raise_for_status()
        wb_info = _check_workbook(xlsx_res.content)

        mk_res = client.get(f"/api/projects/{pid}/markup.pdf")
        mk_res.raise_for_status()
        mk_doc = pymupdf.open(stream=mk_res.content, filetype="pdf")
        if len(mk_doc) < 1:
            raise AssertionError(f"{plan['id']}: empty markup.pdf")

        geom = ex["geometry"] or {}
        return {
            "id": plan["id"],
            "filename": plan["filename"],
            "format": plan["format"],
            "sha256_ok": True,
            "layers": len(ex["layers"]),
            "unlayered": ex["unlayered"],
            "text_spans": ex["text_spans"],
            "stroke_text": len(ex["stroke_text"]),
            "scale_ratio": round(ex["scale"]["ratio"], 2),
            "scale_source": ex["scale"]["source"],
            "rooms_named": len(ex["rooms"]),
            "tags": len(ex["tags"]),
            "spaces": len(geom.get("spaces", [])),
            "walls": len(geom.get("walls", [])),
            "openings": len(geom.get("openings", [])),
            "external_loops": len(geom.get("external", [])),
            "footings": len((ex.get("structure") or {}).get("footings", [])),
            "columns": len((ex.get("structure") or {}).get("columns", [])),
            "beams": len((ex.get("structure") or {}).get("beams", [])),
            "slabs": len((ex.get("structure") or {}).get("slabs", [])),
            "takeoff_items": len(tk["items"]),
            "takeoff_lines": sum(len(item["lines"]) for item in tk["items"]),
            "xlsx_formulas": wb_info["formulas_cached_ok"],
            "png_bytes": len(png_res.content),
            "markup_bytes": len(mk_res.content),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate BuildMetric across M4 public CAD/PDF suite."
    )
    parser.add_argument(
        "--fetch", action="store_true", help="Download missing files into benchmarks/public/"
    )
    parser.add_argument("--json", action="store_true", help="Print JSON summary after running.")
    args = parser.parse_args(argv)

    manifest = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))
    plans = manifest["plans"]
    if args.fetch:
        _fetch_missing(plans)

    results = [validate_one(plan) for plan in plans]
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            if r["footings"] or r["columns"] or r["beams"] or r["slabs"]:
                geom_summary = (
                    f"footings={r['footings']} columns={r['columns']} "
                    f"beams={r['beams']} slabs={r['slabs']}"
                )
            else:
                geom_summary = f"spaces={r['spaces']} walls={r['walls']} openings={r['openings']}"
            print(
                f"PASS {r['id']}: layers={r['layers']} unlayered={r['unlayered']} "
                f"scale=1:{r['scale_ratio']}({r['scale_source']}) {geom_summary} "
                f"takeoff_lines={r['takeoff_lines']} xlsx_formulas={r['xlsx_formulas']}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
