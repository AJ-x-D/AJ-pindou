from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "pindou-core"))
sys.path.insert(0, str(ROOT / "packages" / "pindou-ai"))

from pindou_core.analyze.report import analyze_project
from pindou_core.candidates.features import attach_feature_map, confirm_features
from pindou_core.candidates.service import register_candidate, select_candidate
from pindou_core.canonical import file_sha256, read_json
from pindou_core.errors import ConstraintError, QualityGateError
from pindou_core.export.render import export_project
from pindou_core.grid.fit import fit_grid, source_grid_payload_sha256
from pindou_core.palette import load_palette, palette_payload_sha256
from pindou_core.project.operations import approve_project, init_project
from pindou_core.project.regions import attach_regions
from pindou_core.quantize.color import ciede2000
from pindou_core.quantize.engine import quantize_project
from pindou_core.style import list_style_packs, load_style_pack


class CoreContractTests(unittest.TestCase):
    def test_ciede2000_sharma_reference_pair(self):
        first = np.array([50.0000, 2.6772, -79.7751])
        second = np.array([50.0000, 0.0000, -82.7485])
        self.assertAlmostEqual(float(ciede2000(first, second)), 2.0425, places=3)

    def test_palette_function_hash_ignores_source_metadata(self):
        palette, digest, _ = load_palette(str(ROOT / "data" / "palettes" / "test-221-1.0.0.json"))
        changed = json.loads(json.dumps(palette))
        changed["source"]["retrieved_at"] = "2099-01-01"
        self.assertEqual(digest, palette_payload_sha256(changed))
        changed["colors"][0]["display_rgb"][0] = 1
        self.assertNotEqual(digest, palette_payload_sha256(changed))

    def test_source_grid_hash_ignores_npz_container(self):
        arrays = {"rgb_u8": np.zeros((2, 2, 3), dtype=np.uint8), "lab_f32": np.zeros((2, 2, 3), dtype=np.float32), "active_mask": np.ones((2, 2), dtype=bool), "coverage_f32": np.ones((2, 2), dtype=np.float32)}
        self.assertEqual(source_grid_payload_sha256(arrays), source_grid_payload_sha256({key: value.copy() for key, value in arrays.items()}))

    def test_dual_host_skill_adapters_point_to_one_canonical_contract(self):
        canonical = (ROOT / "skills" / "make-pindou-pattern" / "SKILL.md").read_text(encoding="utf-8")
        claude = (ROOT / ".claude" / "skills" / "make-pindou-pattern" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("canonical Skill", claude)
        self.assertIn("pindou-core", canonical)
        self.assertTrue((ROOT / "skills" / "make-pindou-pattern" / "agents" / "openai.yaml").exists())

    def test_skill_bundle_contains_the_declared_core_wheel(self):
        skill_root = ROOT / "skills" / "make-pindou-pattern"
        manifest = json.loads((skill_root / "runtime" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], 2)
        wheel = skill_root / "runtime" / manifest["core"]["wheel"]
        self.assertTrue(wheel.is_file())
        self.assertEqual(manifest["core"]["version"], __import__("pindou_core").__version__)
        self.assertEqual(hashlib.sha256(wheel.read_bytes()).hexdigest(), manifest["core"]["sha256"])
        package_root = ROOT / "packages" / "pindou-core" / "pindou_core"
        with zipfile.ZipFile(wheel) as archive:
            names = set(archive.namelist())
            self.assertFalse(any(name.startswith("build/") for name in names), "wheel must not contain setuptools build leftovers")
            for source in package_root.rglob("*"):
                if not source.is_file() or "__pycache__" in source.parts or "build" in source.parts:
                    continue
                relative = source.relative_to(package_root).as_posix()
                self.assertIn(f"pindou_core/{relative}", names, relative)
                bundled = archive.read(f"pindou_core/{relative}")
                checkout = source.read_bytes()
                if source.suffix.lower() in {".py", ".json"}:
                    bundled = bundled.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                    checkout = checkout.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                self.assertEqual(bundled, checkout, relative)

    def test_skill_bundle_contains_the_declared_ai_wheel(self):
        import pindou_ai

        skill_root = ROOT / "skills" / "make-pindou-pattern"
        manifest = json.loads((skill_root / "runtime" / "manifest.json").read_text(encoding="utf-8"))
        wheel = skill_root / "runtime" / manifest["ai"]["wheel"]
        self.assertTrue(wheel.is_file())
        self.assertEqual(manifest["ai"]["distribution"], "pindou-ai")
        self.assertEqual(manifest["ai"]["version"], pindou_ai.__version__)
        self.assertEqual(hashlib.sha256(wheel.read_bytes()).hexdigest(), manifest["ai"]["sha256"])
        package_root = ROOT / "packages" / "pindou-ai" / "pindou_ai"
        with zipfile.ZipFile(wheel) as archive:
            names = set(archive.namelist())
            self.assertFalse(any(name.startswith("build/") for name in names))
            for source in package_root.rglob("*"):
                if not source.is_file() or "__pycache__" in source.parts or "build" in source.parts:
                    continue
                relative = source.relative_to(package_root).as_posix()
                self.assertIn(f"pindou_ai/{relative}", names, relative)
                bundled = archive.read(f"pindou_ai/{relative}")
                checkout = source.read_bytes()
                if source.suffix.lower() in {".py", ".json"}:
                    bundled = bundled.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                    checkout = checkout.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                self.assertEqual(bundled, checkout, relative)

    def test_packaged_resources_match_checkout_resources(self):
        package_root = ROOT / "packages" / "pindou-core" / "pindou_core" / "resources"
        relative_paths = [
            *(Path("schemas") / path.name for path in sorted((ROOT / "schemas").glob("*.json"))),
            *(Path("data") / "board-profiles" / path.name for path in sorted((ROOT / "data" / "board-profiles").glob("*.json"))),
            *(Path("data") / "palettes" / path.name for path in sorted((ROOT / "data" / "palettes").glob("*.json"))),
            *(Path("data") / "style-packs" / path.name for path in sorted((ROOT / "data" / "style-packs").glob("*.json"))),
        ]
        for relative in relative_paths:
            checkout_path = ROOT / relative
            package_path = package_root / relative
            self.assertTrue(package_path.exists(), relative)
            self.assertEqual(json.loads(checkout_path.read_text(encoding="utf-8")), json.loads(package_path.read_text(encoding="utf-8")), relative)

    def test_end_to_end_project_and_exports(self):
        spec = json.loads((ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8"))
        ppm = """P3
4 4
255
255 0 0 255 0 0 0 255 0 0 255 0
255 0 0 255 0 0 0 255 0 0 255 0
0 0 255 0 0 255 255 255 255 255 255 255
0 0 255 0 0 255 255 255 255 255 255 255
"""
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            spec_path = temp_root / "spec.json"
            input_path = temp_root / "source.ppm"
            project_path = temp_root / "project"
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            input_path.write_text(ppm, encoding="ascii")
            init_project(str(spec_path), str(project_path))
            self.assertEqual(read_json(str(project_path / "project.json"))["state"], "spec_locked")
            fit_grid(str(project_path), str(input_path), "known-grid")
            quantize_project(str(project_path))
            report = analyze_project(str(project_path))
            self.assertEqual(report["summary"]["error_count"], 0)
            with self.assertRaises(QualityGateError):
                export_project(str(project_path), formats=["svg"])
            approve_project(str(project_path))
            result = export_project(str(project_path), formats=["svg", "png", "bom"])
            self.assertTrue((project_path / "revisions/rev-0001/grid.json").exists())
            self.assertTrue((project_path / "revisions/rev-0001/quality-report.json").exists())
            self.assertTrue((project_path / "exports/rev-0001/pattern.svg").exists())
            self.assertTrue((project_path / "exports/rev-0001/pattern.png").exists())
            self.assertTrue((project_path / "exports/rev-0001/bom.csv").exists())
            self.assertIn("manifest", result["artifacts"])
            export_project(str(project_path), formats=["pdf", "bom"], overwrite=True)
            self.assertTrue((project_path / "exports/rev-0001/pattern.pdf").exists())
            self.assertTrue((project_path / "exports/rev-0001/shopping-list.csv").exists())
            project = read_json(str(project_path / "project.json"))
            self.assertEqual(project["state"], "exported")

    def test_dual_board_58x58_split_merge_bom_and_manifest(self):
        spec = json.loads((ROOT / "fixtures" / "spec-dual-board.json").read_text(encoding="utf-8"))
        ppm = (ROOT / "fixtures" / "test-4x4.ppm").read_text(encoding="ascii")
        expected_bom_header = [
            "brand", "palette_id", "palette_version", "code", "name_zh", "name_en", "display_hex",
            "count_exact", "spare_rate", "count_with_spare", "stock_on_hand", "count_to_buy", "pack_size", "packs_to_buy",
        ]
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            spec_path = temp_root / "spec.json"
            input_path = temp_root / "source.ppm"
            project_path = temp_root / "project"
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            input_path.write_text(ppm, encoding="ascii")
            init_project(str(spec_path), str(project_path))
            fit_grid(str(project_path), str(input_path), "known-grid")
            quantize_project(str(project_path))
            analyze_project(str(project_path))
            approve_project(str(project_path), approve_warnings=True)
            export_project(str(project_path), formats=["svg", "png", "bom", "pdf"], approve_warnings=True)

            grid = read_json(str(project_path / "revisions/rev-0001/grid.json"))
            self.assertEqual(grid["dimensions"], {"width": 58, "height": 58})
            self.assertEqual(grid["board_layout"]["seam_boundaries"], {"x": [29], "y": [29]})
            for tile_y in range(2):
                for tile_x in range(2):
                    tile_index = tile_y * 2 + tile_x + 1
                    x0, x1 = tile_x * 29, (tile_x + 1) * 29
                    y0, y1 = tile_y * 29, (tile_y + 1) * 29
                    tile = [row[x0:x1] for row in grid["cells"][y0:y1]]
                    self.assertEqual(len(tile), 29)
                    self.assertTrue(all(len(row) == 29 for row in tile))
                    for y, row in enumerate(tile):
                        for x, code in enumerate(row):
                            self.assertEqual(code, grid["cells"][y0 + y][x0 + x])
                    for suffix in ("svg", "png", "pdf"):
                        self.assertTrue((project_path / f"exports/rev-0001/board-{tile_index:02d}.{suffix}").exists())
                    with Image.open(project_path / f"exports/rev-0001/board-{tile_index:02d}.png") as image:
                        self.assertEqual(image.size, (29 * 24, 29 * 24))

            with (project_path / "exports/rev-0001/bom.csv").open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(rows[0], expected_bom_header)
            non_null_cells = sum(code is not None for row in grid["cells"] for code in row)
            self.assertEqual(sum(int(row[7]) for row in rows[1:]), non_null_cells)

            manifest = read_json(str(project_path / "exports/rev-0001/manifest.json"))
            self.assertEqual(manifest["palette_ref"], grid["palette_ref"])
            self.assertEqual(manifest["board_profile_ref"], grid["board_layout"]["profile_ref"])
            self.assertRegex(manifest["quality_report_sha256"], r"^[0-9a-f]{64}$")
            artifact_paths = {item["path"] for item in manifest["artifacts"]}
            self.assertIn("exports/rev-0001/bom.csv", artifact_paths)
            self.assertNotIn("bom_counts", json.dumps(manifest, ensure_ascii=False))
            for item in manifest["artifacts"]:
                artifact_path = project_path / item["path"]
                self.assertTrue(artifact_path.exists(), item["path"])
                self.assertEqual(file_sha256(str(artifact_path)), item["sha256"], item["path"])

    def test_required_assignment_is_region_bound_and_survives_quantization(self):
        spec = json.loads((ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8"))
        spec["palette"]["max_colors"] = 2
        spec["palette"]["required_assignments"] = [{"assignment_id": "red-corner", "region_id": "top-left", "code": "R00", "min_cells": 1, "max_cells": None}]
        regions = json.loads((ROOT / "fixtures" / "protected-regions.json").read_text(encoding="utf-8"))
        ppm = """P3
4 4
255
255 0 0 255 0 0 0 255 0 0 255 0
255 0 0 255 0 0 0 255 0 0 255 0
0 0 255 0 0 255 255 255 255 255 255 255
0 0 255 0 0 255 255 255 255 255 255 255
"""
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            spec_path = temp_root / "spec.json"
            input_path = temp_root / "source.ppm"
            regions_path = temp_root / "regions.json"
            project_path = temp_root / "project"
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            input_path.write_text(ppm, encoding="ascii")
            regions_path.write_text(json.dumps(regions, ensure_ascii=False), encoding="utf-8")
            init_project(str(spec_path), str(project_path))
            fit_grid(str(project_path), str(input_path), "known-grid")
            attach_regions(str(project_path), str(regions_path))
            quantize_project(str(project_path))
            grid = read_json(str(project_path / "revisions/rev-0001/grid.json"))
            self.assertTrue(any(code == "R00" for row in grid["cells"][:6] for code in row[:6]))

    def test_exact_board_uses_continuous_sampling_contract(self):
        spec = json.loads((ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8"))
        spec["input"] = {"type": "photo", "sampling_mode": "continuous-dominant"}
        ppm = (ROOT / "fixtures" / "test-4x4.ppm").read_text(encoding="ascii")
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            spec_path = temp_root / "spec.json"
            input_path = temp_root / "source.ppm"
            project_path = temp_root / "project"
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            input_path.write_text(ppm, encoding="ascii")
            init_project(str(spec_path), str(project_path))
            fit_grid(str(project_path), str(input_path), "exact-board")
            meta = read_json(str(project_path / "intermediates/source-grid-0001.meta.json"))
            self.assertEqual(meta["sampling_mode"], "continuous-dominant")
            self.assertEqual(meta["dimensions"], {"width": 29, "height": 29})

    def test_style_packs_and_local_candidate_selection_flow(self):
        styles = list_style_packs()
        self.assertEqual([item["style_id"] for item in styles], ["chibi-bust", "faithful-flat", "pet-mascot", "retro-outline"])
        for item in styles:
            style, digest, path = load_style_pack(item["style_id"], item["version"])
            self.assertEqual(style["style_id"], item["style_id"])
            self.assertEqual(digest, item["payload_sha256"])
            self.assertTrue(path.exists())

        spec = json.loads((ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8"))
        spec["design"]["mode"] = "stylized"
        spec["design"]["style"] = {"style_id": "chibi-bust", "version": "1.0.0", "params": {}}
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            spec_path = temp_root / "spec.json"
            source_path = ROOT / "fixtures" / "test-4x4.ppm"
            candidate_input = temp_root / "candidate.png"
            project_path = temp_root / "project"
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            Image.new("RGB", (4, 4), (240, 30, 30)).save(candidate_input)
            init_project(str(spec_path), str(project_path))
            result = register_candidate(
                str(project_path),
                str(candidate_input),
                style_id="chibi-bust",
                source_path=str(source_path),
            )
            project = read_json(str(project_path / "project.json"))
            self.assertEqual(project["state"], "candidates_ready")
            self.assertTrue((project_path / result["artifacts"]["contact_sheet"]).exists())
            self.assertTrue((project_path / result["artifacts"]["palette_proxy"]).exists())
            quality = read_json(str(project_path / result["artifacts"]["quality_report"]))
            self.assertEqual(
                set(quality["metrics"]),
                {"feature_survival", "isolated_cells", "small_components", "color_count"},
            )
            self.assertLessEqual(quality["metrics"]["color_count"], spec["palette"]["max_colors"])
            self.assertTrue(quality["palette_proxy"]["approximate"])
            with self.assertRaises(ConstraintError):
                fit_grid(str(project_path), str(source_path), "known-grid")
            select_candidate(str(project_path), result["candidate_id"], selected_by="test-user")
            feature_map_path = temp_root / "features.json"
            feature_map_path.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0.0",
                        "candidate_id": result["candidate_id"],
                        "coordinate_space": "normalized-0-1-top-left",
                        "features": [
                            {
                                "feature_id": "left-eye",
                                "label": "左眼",
                                "priority": "critical",
                                "geometry": {"type": "point", "coordinates": [[0.35, 0.35]]},
                                "confidence": 1.0,
                                "user_confirmed": False,
                            },
                            {
                                "feature_id": "hair-shape",
                                "label": "发型轮廓",
                                "priority": "high",
                                "geometry": {"type": "polygon", "coordinates": [[0.2, 0.1], [0.8, 0.1], [0.7, 0.4]]},
                                "confidence": 0.9,
                                "user_confirmed": False,
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            attach_feature_map(str(project_path), str(feature_map_path))
            confirmed = confirm_features(str(project_path), confirm_all=True, confirmed_by="test-user")
            self.assertEqual(set(confirmed["confirmed_features"]), {"left-eye", "hair-shape"})
            self.assertEqual(read_json(str(project_path / "project.json"))["state"], "features_confirmed")
            candidate_path = project_path / result["artifacts"]["candidate"]
            fit_result = fit_grid(str(project_path), str(candidate_path), "known-grid")
            self.assertIn("feature_protected_regions", fit_result["artifacts"])
            candidate_set = read_json(str(project_path / result["artifacts"]["candidate_set"]))
            self.assertEqual(file_sha256(str(project_path / candidate_set["source"]["path"])), candidate_set["source"]["sha256"])
            candidate = candidate_set["candidates"][0]
            self.assertEqual(candidate["mime_type"], "image/png")
            self.assertIsNotNone(candidate["feature_map"])
            self.assertIsNotNone(candidate["proxies"]["palette_preview"])
            quantize_project(str(project_path))
            grid = read_json(str(project_path / "revisions/rev-0001/grid.json"))
            self.assertEqual(set(grid["protected_region_refs"]), {"feature-left-eye", "feature-hair-shape"})
            analyze_project(str(project_path))
            approve_project(str(project_path), approve_warnings=True, approved_by="test-user")
            export_project(str(project_path), formats=["png", "bom"], approve_warnings=True)
            project = read_json(str(project_path / "project.json"))
            self.assertEqual(project["state"], "exported")
            self.assertEqual(project["selected_candidate_id"], result["candidate_id"])
            events = [json.loads(line) for line in (project_path / "events/project-events.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(event.get("event") == "candidate_selected" for event in events))
            self.assertTrue(any(event.get("candidate_stage") == "selected" for event in events))

    def test_string_style_lock_is_enforced(self):
        spec = json.loads((ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8"))
        spec["design"]["mode"] = "stylized"
        spec["design"]["style"] = "chibi-bust@1.0.0"
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            spec_path = temp_root / "spec.json"
            candidate_path = temp_root / "candidate.png"
            project_path = temp_root / "project"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            Image.new("RGB", (8, 8), "red").save(candidate_path)
            init_project(str(spec_path), str(project_path))
            with self.assertRaises(ConstraintError):
                register_candidate(str(project_path), str(candidate_path), style_id="faithful-flat")

    def test_cli_main_module_guard_and_run_candidate_flow(self):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "packages" / "pindou-core")
        module = subprocess.run(
            [sys.executable, "-m", "pindou_core.cli.main", "style", "list", "--json"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(module.returncode, 0)
        self.assertEqual(json.loads(module.stdout)["status"], "success")

        spec = json.loads((ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8"))
        spec["design"]["mode"] = "stylized"
        spec["design"]["style"] = {"style_id": "chibi-bust", "version": "1.0.0", "params": {}}
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            spec_path = temp_root / "spec.json"
            candidate_path = temp_root / "candidate.png"
            project_path = temp_root / "project"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            Image.new("RGB", (12, 12), "blue").save(candidate_path)
            command = [
                sys.executable,
                "-m",
                "pindou_core",
                "run",
                "--spec",
                str(spec_path),
                "--out",
                str(project_path),
                "--input",
                str(ROOT / "fixtures" / "test-4x4.ppm"),
                "--candidate",
                str(candidate_path),
                "--style",
                "chibi-bust",
                "--mode",
                "known-grid",
                "--formats",
                "png,bom",
                "--approve-warnings",
                "--json",
            ]
            process = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(process.returncode, 0, process.stderr or process.stdout)
            self.assertEqual(json.loads(process.stdout)["status"], "success")
            project = read_json(str(project_path / "project.json"))
            self.assertEqual(project["state"], "exported")
            self.assertEqual(project["selected_candidate_id"], "candidate-0001")

    def test_cli_json_error_uses_constraint_exit_code(self):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "packages" / "pindou-core")
        process = subprocess.run([sys.executable, "-m", "pindou_core", "palette", "validate", "--palette", str(ROOT / "fixtures" / "missing.json"), "--json"], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", check=False)
        self.assertEqual(process.returncode, 4)
        envelope = json.loads(process.stdout)
        self.assertEqual(envelope["status"], "error")
        self.assertEqual(envelope["error"]["code"], 4)

    def test_cli_json_is_utf8_in_both_runtime_modes(self):
        base_env = os.environ.copy()
        base_env["PYTHONPATH"] = str(ROOT / "packages" / "pindou-core")
        command = [sys.executable, "-m", "pindou_core", "palette", "validate", "--palette", str(ROOT / "fixtures" / "missing.json"), "--json"]
        for python_utf8 in (None, "1"):
            env = base_env.copy()
            if python_utf8 is None:
                env.pop("PYTHONUTF8", None)
            else:
                env["PYTHONUTF8"] = python_utf8
            process = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=False, check=False)
            self.assertEqual(process.returncode, 4)
            envelope = json.loads(process.stdout.decode("utf-8"))
            self.assertEqual(envelope["error"]["code"], 4)


if __name__ == "__main__":
    unittest.main()
