from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from pindou_ai.canonical import canonical_sha256, read_json
from pindou_ai.errors import ApprovalError, ProviderError, ProviderHTTPError
from pindou_ai.jobs import (
    execute_job,
    plan_job,
    register_job_outputs,
    validate_manifest,
)
from pindou_ai.providers.base import HTTPResponse
from pindou_ai.providers.openai_images import OpenAIImagesProvider

ROOT = Path(__file__).resolve().parents[3]
STYLE = ROOT / "data" / "style-packs" / "chibi-bust-1.0.0.json"
CORE_PACKAGE = ROOT / "packages" / "pindou-core"


def _png_base64(color: str) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 24), color).save(buffer, format="PNG", optimize=False)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


class SequenceTransport:
    def __init__(self, responses: list[HTTPResponse]):
        self.responses = responses
        self.calls: list[dict[str, object]] = []

    def post_multipart(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


class TimeoutTransport:
    def __init__(self):
        self.calls = 0

    def post_multipart(self, **kwargs):
        self.calls += 1
        raise ProviderError(
            "timed out after request was sent",
            category="provider_timeout",
            details={"retryable": False, "billing_status": "unknown"},
        )


class ProviderTests(unittest.TestCase):
    def _project(self, root: Path) -> tuple[Path, Path]:
        project = root / "project"
        project.mkdir()
        spec_hash = "a" * 64
        payload = {
            "schema_version": "1.0.0",
            "project_id": "provider-test",
            "state": "spec_locked",
            "active_spec_revision_id": "spec-0001",
            "spec_revisions": [
                {
                    "spec_revision_id": "spec-0001",
                    "path": "specs/spec-0001.json",
                    "spec_payload_sha256": spec_hash,
                }
            ],
            "board": {"grid_w": 29, "grid_h": 29},
        }
        (project / "project.json").write_text(json.dumps(payload), encoding="utf-8")
        source = root / "source.png"
        Image.new("RGB", (80, 100), "navy").save(source)
        return project, source

    def _plan_openai(self, project: Path, source: Path, *, count: int = 2) -> dict:
        return plan_job(
            str(project),
            str(source),
            str(STYLE),
            provider_id="openai-images",
            count=count,
            max_retries=1,
            included_generation_status="included_unknown",
            confirm_api_opt_in=True,
            now=lambda: "2026-08-09T00:00:00Z",
        )

    def test_api_plan_requires_explicit_opt_in_before_creating_job(self):
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            with self.assertRaises(ApprovalError) as context:
                plan_job(
                    str(project),
                    str(source),
                    str(STYLE),
                    provider_id="openai-images",
                )
            self.assertEqual(context.exception.category, "api_opt_in_required")
            self.assertFalse((project / "provider-jobs").exists())

    def test_unreported_included_exhaustion_blocks_plan_before_job_creation(self):
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            with self.assertRaises(ApprovalError) as context:
                plan_job(
                    str(project),
                    str(source),
                    str(STYLE),
                    provider_id="openai-images",
                    included_generation_status="included_exhausted",
                    confirm_api_opt_in=True,
                )
            self.assertEqual(
                context.exception.category, "included_status_report_required"
            )
            self.assertFalse((project / "provider-jobs").exists())

    def test_reported_exhaustion_and_explicit_opt_in_allow_local_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            result = plan_job(
                str(project),
                str(source),
                str(STYLE),
                provider_id="openai-images",
                included_generation_status="included_exhausted",
                included_status_reported=True,
                confirm_api_opt_in=True,
                now=lambda: "2026-08-09T00:00:00Z",
            )
            manifest = read_json(project / result["artifacts"]["provider_job_manifest"])
            self.assertEqual(
                manifest["included_generation"],
                {
                    "status": "included_exhausted",
                    "status_reported": True,
                    "api_opt_in_confirmed": True,
                },
            )
            self.assertEqual(manifest["attempts"], [])

    def test_plan_is_no_network_and_records_hash_privacy_and_output_only_cost(self):
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            result = self._plan_openai(project, source)
            manifest = read_json(project / result["artifacts"]["provider_job_manifest"])
            validate_manifest(manifest)
            self.assertEqual(manifest["status"], "planned")
            self.assertTrue(manifest["privacy"]["remote_upload"])
            self.assertFalse(
                manifest["cost"]["estimate"]["input_text_and_image_cost_included"]
            )
            self.assertFalse(manifest["cost"]["estimate"]["billing_hard_cap"])
            self.assertEqual(manifest["cost"]["estimate"]["maximum_output_usd"], 0.212)
            self.assertEqual(
                manifest["style_ref"]["payload_sha256"],
                canonical_sha256(json.loads(STYLE.read_text(encoding="utf-8"))),
            )
            self.assertEqual(manifest["attempts"], [])
            self.assertEqual(
                manifest["included_generation"]["status"], "included_unknown"
            )
            self.assertTrue(
                manifest["included_generation"]["api_opt_in_confirmed"]
            )
            self.assertEqual(result["billing_mode"], "platform-api")
            self.assertEqual(
                result["fallback_policy"], "explicit-user-opt-in-only"
            )
            self.assertTrue(
                any(
                    "candidate register" in warning
                    and "Platform API billing" in warning
                    for warning in result["warnings"]
                )
            )
            self.assertTrue(
                any(
                    "never an automatic fallback" in warning
                    for warning in result["warnings"]
                )
            )

    def test_plan_resolves_bundled_style_without_checkout_path(self):
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            result = plan_job(
                str(project),
                str(source),
                style_id="chibi-bust",
                style_version="1.0.0",
                provider_id="fake",
                count=1,
                max_retries=0,
                now=lambda: "2026-08-09T00:00:00Z",
            )
            manifest = read_json(project / result["artifacts"]["provider_job_manifest"])
            self.assertEqual(manifest["style_ref"]["style_id"], "chibi-bust")
            self.assertEqual(manifest["style_ref"]["version"], "1.0.0")
            self.assertEqual(result["billing_mode"], "offline-test")
            self.assertEqual(result["fallback_policy"], "not-applicable")
            self.assertFalse(manifest["privacy"]["remote_upload"])
            self.assertNotIn("remote provider", manifest["privacy"]["notice"])

    def test_execute_requires_upload_and_cost_approval_before_transport(self):
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            plan = self._plan_openai(project, source)
            transport = SequenceTransport([])
            provider = OpenAIImagesProvider(transport, sleep_fn=lambda _seconds: None)
            with self.assertRaises(ApprovalError):
                execute_job(
                    str(project),
                    plan["provider_job_id"],
                    approve_upload=False,
                    approved_max_cost_usd=1.0,
                    approved_by="tester",
                    api_key="secret-key",
                    provider_override=provider,
                )
            self.assertEqual(transport.calls, [])

    def test_openai_success_writes_hashed_candidates_manifest_and_no_grid(self):
        body = json.dumps(
            {
                "data": [
                    {"b64_json": _png_base64("red")},
                    {"b64_json": _png_base64("blue")},
                ],
                "usage": {"input_tokens": 11, "output_tokens": 22, "total_tokens": 33},
            }
        ).encode()
        transport = SequenceTransport(
            [HTTPResponse(200, {"x-request-id": "req_success"}, body)]
        )
        provider = OpenAIImagesProvider(transport, sleep_fn=lambda _seconds: None)
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            plan = self._plan_openai(project, source)
            result = execute_job(
                str(project),
                plan["provider_job_id"],
                approve_upload=True,
                approved_max_cost_usd=0.5,
                approved_by="tester",
                api_key="secret-key",
                provider_override=provider,
                now=lambda: "2026-08-09T00:01:00Z",
            )
            manifest_path = project / result["artifacts"]["provider_job_manifest"]
            manifest = read_json(manifest_path)
            validate_manifest(manifest)
            self.assertEqual(manifest["status"], "succeeded")
            self.assertEqual(len(manifest["outputs"]), 2)
            self.assertEqual(manifest["attempts"][0]["request_id"], "req_success")
            self.assertIsNone(manifest["cost"]["actual"]["amount"])
            self.assertFalse(manifest["cost"]["actual"]["billing_confirmed"])
            self.assertNotIn("secret-key", manifest_path.read_text(encoding="utf-8"))
            for output in manifest["outputs"]:
                self.assertTrue((project / output["path"]).is_file())
            self.assertEqual(list(project.rglob("grid.json")), [])
            self.assertEqual(
                result["handoff"]["manifest_sha256"], canonical_sha256(manifest)
            )

    def test_retry_happens_at_most_once_for_rate_limit(self):
        rate_limit = HTTPResponse(
            429,
            {"x-request-id": "req_rate"},
            json.dumps(
                {"error": {"code": "rate_limit_exceeded", "message": "slow down"}}
            ).encode(),
        )
        success = HTTPResponse(
            200,
            {"x-request-id": "req_retry"},
            json.dumps(
                {
                    "data": [{"b64_json": _png_base64("green")}],
                    "usage": {"total_tokens": 5},
                }
            ).encode(),
        )
        transport = SequenceTransport([rate_limit, success])
        provider = OpenAIImagesProvider(transport, sleep_fn=lambda _seconds: None)
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            plan = self._plan_openai(project, source, count=1)
            result = execute_job(
                str(project),
                plan["provider_job_id"],
                approve_upload=True,
                approved_max_cost_usd=1.0,
                approved_by="tester",
                api_key="secret-key",
                provider_override=provider,
            )
            manifest = read_json(project / result["artifacts"]["provider_job_manifest"])
            self.assertEqual(len(transport.calls), 2)
            self.assertEqual(
                [item["status"] for item in manifest["attempts"]],
                ["failed", "succeeded"],
            )

    def test_auth_failure_is_classified_and_not_retried(self):
        unauthorized = HTTPResponse(
            401,
            {"x-request-id": "req_auth"},
            json.dumps(
                {"error": {"code": "invalid_api_key", "message": "bad key"}}
            ).encode(),
        )
        transport = SequenceTransport([unauthorized])
        provider = OpenAIImagesProvider(transport, sleep_fn=lambda _seconds: None)
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            plan = self._plan_openai(project, source, count=1)
            with self.assertRaises(ProviderHTTPError) as context:
                execute_job(
                    str(project),
                    plan["provider_job_id"],
                    approve_upload=True,
                    approved_max_cost_usd=1.0,
                    approved_by="tester",
                    api_key="bad-key",
                    provider_override=provider,
                )
            self.assertEqual(context.exception.category, "provider_auth")
            self.assertEqual(len(transport.calls), 1)
            manifest = read_json(project / plan["artifacts"]["provider_job_manifest"])
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(manifest["failure"]["category"], "provider_auth")
            self.assertEqual(len(manifest["attempts"]), 1)

    def test_ambiguous_timeout_is_not_retried(self):
        transport = TimeoutTransport()
        provider = OpenAIImagesProvider(transport, sleep_fn=lambda _seconds: None)
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            plan = self._plan_openai(project, source, count=1)
            with self.assertRaises(ProviderError):
                execute_job(
                    str(project),
                    plan["provider_job_id"],
                    approve_upload=True,
                    approved_max_cost_usd=1.0,
                    approved_by="tester",
                    api_key="secret-key",
                    provider_override=provider,
                )
            self.assertEqual(transport.calls, 1)
            manifest = read_json(project / plan["artifacts"]["provider_job_manifest"])
            self.assertEqual(manifest["attempts"][0]["billing_status"], "unknown")

    def test_fake_provider_is_offline_ci_path(self):
        with tempfile.TemporaryDirectory() as temp:
            project, source = self._project(Path(temp))
            plan = plan_job(
                str(project), str(source), str(STYLE), provider_id="fake", count=3
            )
            result = execute_job(
                str(project),
                plan["provider_job_id"],
                approve_upload=False,
                approved_max_cost_usd=0.0,
                approved_by="ci",
            )
            manifest = read_json(project / result["artifacts"]["provider_job_manifest"])
            self.assertEqual(len(manifest["outputs"]), 3)
            self.assertEqual(manifest["cost"]["actual"]["amount"], 0.0)
            self.assertEqual(manifest["attempts"][0]["billing_status"], "not_charged")

    def test_register_bridge_runs_core_qc_without_selecting_or_writing_grid(self):
        if str(CORE_PACKAGE) not in sys.path:
            sys.path.insert(0, str(CORE_PACKAGE))
        from pindou_core.candidates.service import list_candidates
        from pindou_core.project.operations import init_project

        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            source = temp_root / "source.png"
            Image.new("RGB", (80, 100), "purple").save(source)
            base_spec = json.loads(
                (ROOT / "fixtures" / "spec-basic.json").read_text(encoding="utf-8")
            )
            base_spec["project_slug"] = "provider-register-test"
            base_spec["design"]["mode"] = "stylized"
            base_spec["design"]["style"] = {
                "style_id": "chibi-bust",
                "version": "1.0.0",
                "params": {},
            }
            spec_path = temp_root / "spec.json"
            spec_path.write_text(json.dumps(base_spec), encoding="utf-8")
            project = temp_root / "project"
            init_project(str(spec_path), str(project))
            plan = plan_job(
                str(project), str(source), str(STYLE), provider_id="fake", count=2
            )
            execute_job(
                str(project),
                plan["provider_job_id"],
                approve_upload=False,
                approved_max_cost_usd=0.0,
                approved_by="ci",
            )
            registered = register_job_outputs(str(project), plan["provider_job_id"])
            self.assertEqual(len(registered["registrations"]), 2)
            candidate_list = list_candidates(str(project))
            self.assertEqual(candidate_list["state"], "candidates_ready")
            self.assertIsNone(candidate_list["selection"])
            self.assertEqual(len(candidate_list["candidates"]), 2)
            self.assertEqual(
                [
                    candidate["provider_job"]["output_index"]
                    for candidate in candidate_list["candidates"]
                ],
                [1, 2],
            )
            for candidate in candidate_list["candidates"]:
                self.assertIsNotNone(candidate["proxies"]["grid_preview"])
                self.assertIsNotNone(candidate["proxies"]["palette_preview"])
                self.assertIsNotNone(candidate["proxies"]["quality_report"])
                self.assertIsNotNone(candidate["provider_job"]["job_manifest"])
            self.assertTrue(
                (project / candidate_list["artifacts"]["contact_sheet"]).is_file()
            )
            self.assertEqual(list(project.rglob("grid.json")), [])

            repeated = register_job_outputs(str(project), plan["provider_job_id"])
            self.assertEqual(len(repeated["registrations"]), 2)
            self.assertEqual(len(list_candidates(str(project))["candidates"]), 2)


if __name__ == "__main__":
    unittest.main()
