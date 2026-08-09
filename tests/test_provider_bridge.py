from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "pindou-core"))
sys.path.insert(0, str(ROOT / "packages" / "pindou-ai"))

from pindou_ai.errors import ApprovalError
from pindou_ai.jobs import plan_job
from pindou_core.candidates.service import register_provider_output
from pindou_core.canonical import (
    canonical_sha256,
    file_sha256,
    read_json,
    write_json_atomic,
)
from pindou_core.project.operations import init_project


class ProviderBridgeTests(unittest.TestCase):
    def test_unreported_included_exhaustion_blocks_provider_plan(self):
        spec = json.loads(
            (ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8")
        )
        spec["design"]["mode"] = "stylized"
        spec["design"]["style"] = {
            "style_id": "chibi-bust",
            "version": "1.0.0",
            "params": {},
        }
        with tempfile.TemporaryDirectory() as temporary:
            temp = Path(temporary)
            spec_path = temp / "spec.json"
            source = temp / "source.png"
            project = temp / "project"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            Image.new("RGB", (48, 48), (30, 60, 180)).save(source)
            init_project(str(spec_path), str(project))

            with self.assertRaises(ApprovalError) as context:
                plan_job(
                    str(project),
                    str(source),
                    style_id="chibi-bust",
                    provider_id="openai-images",
                    included_generation_status="included_exhausted",
                    confirm_api_opt_in=True,
                )

            self.assertEqual(
                context.exception.category, "included_status_report_required"
            )
            self.assertFalse((project / "provider-jobs").exists())

    def test_external_output_enters_candidate_qc_without_writing_grid(self):
        spec = json.loads((ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8"))
        spec["design"]["mode"] = "stylized"
        spec["design"]["style"] = {
            "style_id": "chibi-bust",
            "version": "1.0.0",
            "params": {},
        }
        with tempfile.TemporaryDirectory() as temporary:
            temp = Path(temporary)
            spec_path = temp / "spec.json"
            source = temp / "source.png"
            output = temp / "provider-output.png"
            project = temp / "project"
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            Image.new("RGB", (48, 48), (30, 60, 180)).save(source)
            Image.new("RGB", (64, 64), (220, 120, 80)).save(output)
            init_project(str(spec_path), str(project))

            job_dir = project / "provider-jobs" / "job-0001"
            manifest_path = job_dir / "job.json"
            manifest = {
                "provider": "fake",
                "request_id": "fake-request-1",
                "source_sha256": file_sha256(str(source)),
                "output_sha256": file_sha256(str(output)),
            }
            write_json_atomic(str(manifest_path), manifest, overwrite=False)
            parameters = {"style": "chibi-bust", "count": 1}
            result = register_provider_output(
                str(project),
                str(output),
                style_id="chibi-bust",
                style_version="1.0.0",
                source_path=str(source),
                provider_job={
                    "provider": "fake",
                    "provider_version": "1",
                    "model": "fake-image",
                    "model_version": "test",
                    "attempt": 1,
                    "parameters_sha256": canonical_sha256(parameters),
                    "request_id": "fake-request-1",
                    "output_index": 0,
                    "billing_status": "not-billed",
                    "job_manifest": None,
                    "cost": {"currency": "USD", "amount": 0},
                },
                provider_job_manifest=str(manifest_path),
            )

            candidate_set = read_json(str(project / result["artifacts"]["candidate_set"]))
            candidate = candidate_set["candidates"][0]
            self.assertEqual(candidate["provider_job"]["provider"], "fake")
            self.assertEqual(candidate["provider_job"]["job_manifest"]["path"], "provider-jobs/job-0001/job.json")
            self.assertEqual(
                candidate["provider_job"]["job_manifest"]["sha256"],
                file_sha256(str(manifest_path)),
            )
            self.assertTrue((project / result["artifacts"]["grid_proxy"]).is_file())
            self.assertTrue((project / result["artifacts"]["palette_proxy"]).is_file())
            self.assertEqual(list((project / "revisions").glob("*/grid.json")), [])
            self.assertEqual(read_json(str(project / "project.json"))["state"], "candidates_ready")


if __name__ == "__main__":
    unittest.main()
