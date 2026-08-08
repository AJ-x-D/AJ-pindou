from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

from pindou_core import __version__
from pindou_core.analyze.report import analyze_project
from pindou_core.errors import PindouError
from pindou_core.export.render import export_project
from pindou_core.grid.fit import fit_grid
from pindou_core.palette import load_palette
from pindou_core.project.operations import init_project
from pindou_core.quantize.engine import quantize_project


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="stdout 输出单个 JSON envelope")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pindou", description="AJ-pindou deterministic manufacturing core")
    commands = parser.add_subparsers(dest="command", required=True)

    doctor = commands.add_parser("doctor", help="检查版本、依赖、色板和运行条件")
    _common(doctor)

    project = commands.add_parser("project")
    project_commands = project.add_subparsers(dest="project_command", required=True)
    project_init = project_commands.add_parser("init", help="从 spec 创建不可覆盖项目")
    project_init.add_argument("--spec", required=True)
    project_init.add_argument("--out", required=True)
    _common(project_init)

    grid = commands.add_parser("grid")
    grid_commands = grid.add_subparsers(dest="grid_command", required=True)
    grid_fit = grid_commands.add_parser("fit")
    grid_fit.add_argument("--project", required=True)
    grid_fit.add_argument("--input", required=True)
    grid_fit.add_argument("--mode", choices=["exact-board", "known-grid"], required=True)
    grid_fit.add_argument("--accept-background-warning", action="store_true")
    _common(grid_fit)

    regions = commands.add_parser("regions")
    regions_commands = regions.add_subparsers(dest="regions_command", required=True)
    regions_attach = regions_commands.add_parser("attach")
    regions_attach.add_argument("--project", required=True)
    regions_attach.add_argument("--file", required=True)
    _common(regions_attach)

    palette = commands.add_parser("palette")
    palette_commands = palette.add_subparsers(dest="palette_command", required=True)
    palette_validate = palette_commands.add_parser("validate")
    palette_validate.add_argument("--palette", required=True)
    _common(palette_validate)
    palette_quantize = palette_commands.add_parser("quantize")
    palette_quantize.add_argument("--project", required=True)
    palette_quantize.add_argument("--palette")
    palette_quantize.add_argument("--protected-regions")
    _common(palette_quantize)

    analyze = commands.add_parser("analyze")
    analyze.add_argument("--project", required=True)
    analyze.add_argument("--revision")
    _common(analyze)

    export = commands.add_parser("export")
    export.add_argument("--project", required=True)
    export.add_argument("--revision")
    export.add_argument("--formats", default=None, help="逗号分隔: svg,png,bom")
    export.add_argument("--approve-warnings", action="store_true")
    export.add_argument("--diagnostic", action="store_true")
    export.add_argument("--overwrite", action="store_true")
    _common(export)

    run = commands.add_parser("run", help="串联 project init 到 export 的确定性流程")
    run.add_argument("--spec", required=True)
    run.add_argument("--out", required=True)
    run.add_argument("--input", required=True)
    run.add_argument("--mode", choices=["exact-board", "known-grid"], default="exact-board")
    run.add_argument("--formats", default="svg,png,bom")
    run.add_argument("--approve-warnings", action="store_true")
    run.add_argument("--accept-background-warning", action="store_true")
    _common(run)
    return parser


def _doctor() -> dict[str, Any]:
    from pindou_core.resources import board_profile_dir, palette_dir, repository_root

    dependencies = {
        "numpy": importlib.util.find_spec("numpy") is not None,
        "Pillow": importlib.util.find_spec("PIL") is not None,
        "jsonschema": importlib.util.find_spec("jsonschema") is not None,
    }
    palettes = sorted(path.name for path in palette_dir().glob("*.json")) if palette_dir().exists() else []
    profiles = sorted(path.name for path in board_profile_dir().glob("*.json")) if board_profile_dir().exists() else []
    warnings = []
    if any("test" in item for item in palettes):
        warnings.append("当前发现的是 synthetic/test palette；不得宣称为官方品牌精确色板")
    if not all(dependencies.values()):
        warnings.append("核心依赖不完整")
    root = repository_root()
    configured_skill_root = Path(os.environ["PINDOU_SKILL_ROOT"]) if os.environ.get("PINDOU_SKILL_ROOT") else None
    skill_root = configured_skill_root if configured_skill_root and (configured_skill_root / "SKILL.md").is_file() else root / "skills/make-pindou-pattern"
    skill_paths = {
        "canonical_skill": skill_root / "SKILL.md",
        "codex_metadata": skill_root / "agents/openai.yaml",
    }
    skill_checks = {name: path.exists() for name, path in skill_paths.items()}
    if not all(skill_checks.values()):
        warnings.append("Codex/Claude Code Skill 入口不完整")
    return {"status": "success", "command": "doctor", "artifacts": {}, "warnings": warnings, "core_version": __version__, "python": sys.version.split()[0], "repository_root": str(root), "dependencies": dependencies, "palettes": palettes, "board_profiles": profiles, "skill_checks": skill_checks, "writable_current_directory": os.access(Path.cwd(), os.W_OK)}


def _dispatch(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "doctor":
        return _doctor()
    if args.command == "project" and args.project_command == "init":
        project = init_project(args.spec, args.out)
        return {"status": "success", "command": "project init", "artifacts": {"project": str(Path(args.out).resolve() / "project.json")}, "warnings": [], "project_id": project["project_id"]}
    if args.command == "grid" and args.grid_command == "fit":
        return fit_grid(args.project, args.input, args.mode, accept_background_warning=args.accept_background_warning)
    if args.command == "regions" and args.regions_command == "attach":
        from pindou_core.project.regions import attach_regions
        return attach_regions(args.project, args.file)
    if args.command == "palette" and args.palette_command == "validate":
        palette, digest, path = load_palette(args.palette)
        return {"status": "success", "command": "palette validate", "artifacts": {"palette": str(path.resolve())}, "warnings": [], "brand": palette["brand"], "palette_id": palette["palette_id"], "version": palette["version"], "palette_payload_sha256": digest, "color_count": len(palette["colors"])}
    if args.command == "palette" and args.palette_command == "quantize":
        return quantize_project(args.project, args.palette, args.protected_regions)
    if args.command == "analyze":
        return analyze_project(args.project, args.revision)
    if args.command == "export":
        formats = args.formats.split(",") if args.formats else None
        return export_project(args.project, args.revision, formats, approve_warnings=args.approve_warnings, diagnostic=args.diagnostic, overwrite=args.overwrite)
    if args.command == "run":
        init_project(args.spec, args.out)
        fit_grid(args.out, args.input, args.mode, accept_background_warning=args.accept_background_warning)
        quantize_project(args.out)
        analyze_project(args.out)
        return export_project(args.out, formats=args.formats.split(","), approve_warnings=args.approve_warnings)
    raise RuntimeError("unhandled command")


def _emit(result: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    else:
        warnings = result.get("warnings") or []
        print(f"[ok] {result.get('command', 'pindou')}", file=sys.stderr)
        for warning in warnings:
            print(f"[warning] {warning}", file=sys.stderr)
        artifacts = result.get("artifacts") or {}
        for key, value in artifacts.items():
            if isinstance(value, (str, int, float)):
                print(f"[artifact] {key}: {value}", file=sys.stderr)


def _force_utf8_streams() -> None:
    """Keep JSON envelopes stable across Windows locale/code-page settings."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="strict")
        except (OSError, ValueError):
            # Embedded hosts may expose a non-reconfigurable stream. The CLI
            # remains usable there, but regular Python/Windows streams are fixed.
            continue


def main(argv: list[str] | None = None) -> int:
    _force_utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json", False))
    try:
        result = _dispatch(args)
        _emit(result, as_json=as_json)
        return 0
    except PindouError as exc:
        envelope: dict[str, Any] = {"status": "error", "command": " ".join(part for part in [getattr(args, "command", "pindou"), getattr(args, "project_command", None), getattr(args, "grid_command", None), getattr(args, "regions_command", None), getattr(args, "palette_command", None)] if part), "artifacts": {}, "warnings": [], "error": {"code": exc.exit_code, "message": exc.message}}
        if exc.details is not None:
            envelope["error"]["details"] = exc.details
        if as_json:
            print(json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        else:
            print(f"[error {exc.exit_code}] {exc.message}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # pragma: no cover - final safety boundary  # noqa: BLE001
        envelope = {"status": "error", "command": getattr(args, "command", "pindou"), "artifacts": {}, "warnings": [], "error": {"code": 8, "message": str(exc)}}
        if as_json:
            print(json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        else:
            print(f"[error 8] {exc}", file=sys.stderr)
        return 8
