from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from pindou_ai.errors import PindouAIError
from pindou_ai.jobs import (
    INCLUDED_GENERATION_STATUSES,
    execute_job,
    plan_job,
    register_job_outputs,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pindou-ai",
        description=(
            "AJ-pindou optional metered API candidate providers; built-in "
            "ChatGPT/Codex images should use the core local-file flow"
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)
    provider = commands.add_parser("provider")
    provider_commands = provider.add_subparsers(dest="provider_command", required=True)

    plan = provider_commands.add_parser(
        "plan",
        help="Plan an optional API-billed provider call without making a network request",
    )
    plan.add_argument("--project", required=True)
    plan.add_argument("--source", required=True)
    style_source = plan.add_mutually_exclusive_group(required=True)
    style_source.add_argument("--style-pack", help="explicit style-pack JSON path")
    style_source.add_argument("--style", help="bundled versioned style id")
    plan.add_argument("--style-version", default="1.0.0")
    plan.add_argument(
        "--provider", choices=["openai-images", "fake"], default="openai-images"
    )
    plan.add_argument("--model", default="gpt-image-2")
    plan.add_argument("--model-snapshot", default="gpt-image-2-2026-04-21")
    plan.add_argument("--count", type=int, default=3)
    plan.add_argument(
        "--size", choices=["1024x1024", "1024x1536", "1536x1024"], default="1024x1024"
    )
    plan.add_argument("--quality", choices=["low", "medium", "high"], default="medium")
    plan.add_argument("--timeout-seconds", type=int, default=300)
    plan.add_argument("--max-retries", type=int, choices=[0, 1], default=1)
    plan.add_argument(
        "--included-generation-status",
        choices=INCLUDED_GENERATION_STATUSES,
        default="included_unknown",
        help="observed ChatGPT/Codex included-image status before choosing Platform API",
    )
    plan.add_argument(
        "--included-status-reported",
        action="store_true",
        help="confirm an exhausted/rate-limited/unavailable status was reported to the user",
    )
    plan.add_argument(
        "--confirm-api-opt-in",
        action="store_true",
        help="confirm the user explicitly selected separately billed Platform API planning",
    )
    plan.add_argument("--json", action="store_true")

    execute = provider_commands.add_parser(
        "execute", help="Execute one approved provider plan"
    )
    execute.add_argument("--project", required=True)
    execute.add_argument("--job", required=True)
    execute.add_argument("--approve-upload", action="store_true")
    execute.add_argument("--approve-max-cost-usd", type=float, required=True)
    execute.add_argument("--approved-by", required=True)
    execute.add_argument("--json", action="store_true")

    register = provider_commands.add_parser(
        "register", help="Register succeeded job outputs through deterministic core QC"
    )
    register.add_argument("--project", required=True)
    register.add_argument("--job", required=True)
    register.add_argument("--json", action="store_true")
    return parser


def _emit(result: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(
            json.dumps(
                result, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
        )
        return
    print(f"[ok] {result['command']}", file=sys.stderr)
    for warning in result.get("warnings", []):
        print(f"[warning] {warning}", file=sys.stderr)
    for name, value in result.get("artifacts", {}).items():
        print(f"[artifact] {name}: {value}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(args.json)
    try:
        if args.provider_command == "plan":
            result = plan_job(
                args.project,
                args.source,
                args.style_pack,
                style_id=args.style,
                style_version=args.style_version,
                provider_id=args.provider,
                model=args.model,
                model_snapshot=args.model_snapshot,
                count=args.count,
                size=args.size,
                quality=args.quality,
                timeout_seconds=args.timeout_seconds,
                max_retries=args.max_retries,
                included_generation_status=args.included_generation_status,
                included_status_reported=args.included_status_reported,
                confirm_api_opt_in=args.confirm_api_opt_in,
            )
        elif args.provider_command == "execute":
            result = execute_job(
                args.project,
                args.job,
                approve_upload=args.approve_upload,
                approved_max_cost_usd=args.approve_max_cost_usd,
                approved_by=args.approved_by,
                api_key=os.environ.get("OPENAI_API_KEY"),
            )
        else:
            result = register_job_outputs(args.project, args.job)
        _emit(result, as_json=as_json)
        return 0
    except PindouAIError as exc:
        envelope = {
            "status": "error",
            "command": f"provider {args.provider_command}",
            "artifacts": {},
            "warnings": [],
            "error": {
                "code": exc.exit_code,
                "category": exc.category,
                "message": exc.message,
                "details": exc.details,
            },
        }
        if as_json:
            print(
                json.dumps(
                    envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                )
            )
        else:
            print(
                f"[error {exc.exit_code}] {exc.category}: {exc.message}",
                file=sys.stderr,
            )
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
