from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "pindou-core"))

from pindou_core.canonical import read_json
from pindou_core.errors import ConstraintError
from pindou_core.grid.fit import fit_grid
from pindou_core.project.operations import init_project, load_project
from pindou_core.quantize.engine import load_grid, quantize_project
from pindou_core.studio import (
    commit_session,
    create_progress,
    create_server,
    create_session,
    draw_cell,
    erase_cell,
    load_progress,
    load_session,
    lock_cells,
    lock_region,
    mark_cell,
    mark_color,
    mark_tile,
    redo,
    replace_color,
    undo,
    unlock_cells,
)

PPM = """P3
4 4
255
255 0 0 255 0 0 0 255 0 0 255 0
255 0 0 255 0 0 0 255 0 0 255 0
0 0 255 0 0 255 255 255 255 255 255 255
0 0 255 0 0 255 255 255 255 255 255 255
"""


def make_project(temp_root: Path) -> Path:
    spec = json.loads((ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8"))
    spec_path = temp_root / "spec.json"
    source_path = temp_root / "source.ppm"
    project_path = temp_root / "project"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    source_path.write_text(PPM, encoding="ascii")
    init_project(str(spec_path), str(project_path))
    fit_grid(str(project_path), str(source_path), "known-grid")
    quantize_project(str(project_path))
    return project_path


def artifact_path(project_path: Path, result: dict, key: str) -> Path:
    return project_path / result["artifacts"][key]


class StudioSchemaTests(unittest.TestCase):
    def test_package_schema_copies_match_root(self):
        for name in ("studio-session.schema.json", "production-progress.schema.json"):
            root_schema = json.loads((ROOT / "schemas" / name).read_text(encoding="utf-8"))
            package_schema = json.loads(
                (ROOT / "packages" / "pindou-core" / "pindou_core" / "resources" / "schemas" / name).read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(root_schema, package_schema, name)


class StudioSessionTests(unittest.TestCase):
    def test_edit_lock_history_branch_and_persistence(self):
        with tempfile.TemporaryDirectory() as temp:
            project_path = make_project(Path(temp))
            created = create_session(str(project_path), actor="test")
            session_path = artifact_path(project_path, created, "session")
            session = load_session(session_path)
            original = session["cells"][0][0]
            replacement = next(code for code in session["allowed_palette_codes"] if code != original)

            draw_cell(session_path, 0, 0, replacement, actor="test")
            erase_cell(session_path, 1, 0, actor="test")
            lock_cells(session_path, [(0, 0)], label="face")
            with self.assertRaises(ConstraintError):
                draw_cell(session_path, 0, 0, original)
            unlocked = unlock_cells(session_path, [{"x": 0, "y": 0}])
            self.assertNotIn({"x": 0, "y": 0}, unlocked["locked_cells"])

            undone = undo(session_path)
            self.assertIn({"x": 0, "y": 0}, undone["locked_cells"])
            redone = redo(session_path)
            self.assertNotIn({"x": 0, "y": 0}, redone["locked_cells"])
            undo(session_path)
            branched = lock_region(session_path, rect={"x0": 1, "y0": 1, "x1": 3, "y1": 3}, label="region")
            self.assertEqual(branched["cursor"], len(branched["history"]))
            self.assertEqual(redo(session_path)["cursor"], branched["cursor"])
            self.assertTrue(all({"x": x, "y": y} in branched["locked_cells"] for y in (1, 2) for x in (1, 2)))
            persisted = load_session(session_path)
            self.assertEqual(persisted, branched)

    def test_replace_skips_locked_cells_and_commit_creates_revision(self):
        with tempfile.TemporaryDirectory() as temp:
            project_path = make_project(Path(temp))
            created = create_session(str(project_path))
            session_path = artifact_path(project_path, created, "session")
            session = load_session(session_path)
            old_code = next(code for row in session["cells"] for code in row if code is not None)
            new_code = next(code for code in session["allowed_palette_codes"] if code != old_code)
            matching = [(x, y) for y, row in enumerate(session["cells"]) for x, code in enumerate(row) if code == old_code]
            locked = matching[0]
            lock_cells(session_path, [locked])
            changed = replace_color(session_path, old_code, new_code)
            self.assertEqual(changed["cells"][locked[1]][locked[0]], old_code)
            self.assertFalse(
                any(
                    changed["cells"][y][x] == old_code
                    for x, y in matching[1:]
                )
            )

            committed = commit_session(str(project_path), session_path, actor="test")
            self.assertEqual(committed["revision_id"], "rev-0002")
            root, project = load_project(str(project_path))
            self.assertEqual(project["active_revision_id"], "rev-0002")
            self.assertEqual(project["state"], "palette_locked")
            self.assertIsNone(project["artifacts"]["active_quality_report"])
            self.assertIsNone(project["active_approval"])
            grid, digest = load_grid(root, project, "rev-0002")
            self.assertEqual(digest, committed["grid_payload_sha256"])
            self.assertEqual(grid["parent_revision_id"], "rev-0001")
            self.assertEqual(grid["provenance"]["algorithm_id"], "studio-manual-edit-v1")
            self.assertEqual(grid["cells"], changed["cells"])
            self.assertEqual(load_session(session_path)["status"], "committed")
            repeated = commit_session(str(project_path), session_path)
            self.assertEqual(repeated["revision_id"], "rev-0002")
            self.assertEqual(len(read_json(str(project_path / "project.json"))["revisions"]), 2)


class ProductionProgressTests(unittest.TestCase):
    def test_progress_by_cell_color_and_tile_is_derived_and_persistent(self):
        with tempfile.TemporaryDirectory() as temp:
            project_path = make_project(Path(temp))
            root, project = load_project(str(project_path))
            grid, _ = load_grid(root, project)
            created = create_progress(str(project_path))
            progress_path = artifact_path(project_path, created, "progress")
            first_x, first_y, first_code = next(
                (x, y, code)
                for y, row in enumerate(grid["cells"])
                for x, code in enumerate(row)
                if code is not None
            )

            cell_progress = mark_cell(str(project_path), progress_path, first_x, first_y)
            self.assertEqual(cell_progress["summary"]["placed"], 1)
            self.assertEqual(cell_progress["status"], "in_progress")
            color_progress = mark_color(str(project_path), progress_path, first_code)
            self.assertEqual(
                color_progress["color_progress"][first_code]["placed"],
                color_progress["color_progress"][first_code]["total"],
            )
            tile_progress = mark_tile(str(project_path), progress_path, 0, 0)
            self.assertEqual(tile_progress["tiles"][0]["remaining"], 0)
            self.assertEqual(load_progress(progress_path, project_path), tile_progress)

            cleared = mark_cell(str(project_path), progress_path, first_x, first_y, placed=False)
            self.assertNotIn({"x": first_x, "y": first_y}, cleared["placed_cells"])
            restored = create_progress(str(project_path))
            self.assertTrue(restored["warnings"])
            self.assertEqual(restored["progress"], load_progress(progress_path, project_path))


class StudioServerTests(unittest.TestCase):
    def test_loopback_api_edits_and_rejects_nonlocal_host(self):
        with tempfile.TemporaryDirectory() as temp:
            project_path = make_project(Path(temp))
            with self.assertRaises(ConstraintError):
                create_server(str(project_path), host="0.0.0.0")
            server = create_server(str(project_path), port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                opener = build_opener(ProxyHandler({}))
                with opener.open(f"{base}/api/state", timeout=5) as response:
                    state = json.loads(response.read().decode("utf-8"))
                self.assertFalse(state["can_undo"])
                session = state["session"]
                original = session["cells"][0][0]
                replacement = next(code for code in session["allowed_palette_codes"] if code != original)
                body = json.dumps({"action": "draw", "x": 0, "y": 0, "code": replacement}).encode("utf-8")
                request = Request(f"{base}/api/edit", data=body, headers={"Content-Type": "application/json"})
                with opener.open(request, timeout=5) as response:
                    edited = json.loads(response.read().decode("utf-8"))
                self.assertEqual(edited["session"]["cells"][0][0], replacement)
                with opener.open(f"{base}/api/state", timeout=5) as response:
                    self.assertTrue(json.loads(response.read().decode("utf-8"))["can_undo"])

                rejected = Request(f"{base}/api/state", headers={"Host": "example.com"})
                with self.assertRaises(HTTPError) as raised:
                    opener.open(rejected, timeout=5)
                self.assertEqual(raised.exception.code, 403)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
