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
from pindou_core.candidates.features import attach_feature_map, confirm_features
from pindou_core.candidates.service import (
    list_candidates,
    rebuild_contact_sheet,
    register_candidate,
    select_candidate,
)
from pindou_core.errors import ArgumentError, PindouError
from pindou_core.export.render import export_project
from pindou_core.grid.fit import fit_grid
from pindou_core.palette import load_palette
from pindou_core.project.operations import approve_project, init_project
from pindou_core.quantize.engine import quantize_project
from pindou_core.studio import (
    commit_session,
    create_progress,
    create_server,
    create_session,
    draw_cell,
    erase_cell,
    list_sessions,
    load_progress,
    load_session,
    lock_region,
    mark_cell,
    mark_color,
    mark_tile,
    redo,
    replace_color,
    undo,
)
from pindou_core.style import list_style_packs, load_style_pack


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
    project_approve = project_commands.add_parser("approve", help="显式批准活动 revision 的质量报告")
    project_approve.add_argument("--project", required=True)
    project_approve.add_argument("--approve-warnings", action="store_true")
    project_approve.add_argument("--approved-by")
    _common(project_approve)

    style = commands.add_parser("style")
    style_commands = style.add_subparsers(dest="style_command", required=True)
    style_list = style_commands.add_parser("list", help="列出可用版本化 style pack")
    _common(style_list)
    style_show = style_commands.add_parser("show", help="查看 style pack 完整配置")
    style_show.add_argument("--style", required=True)
    style_show.add_argument("--version", default="1.0.0")
    _common(style_show)

    candidate = commands.add_parser("candidate")
    candidate_commands = candidate.add_subparsers(dest="candidate_command", required=True)
    candidate_register = candidate_commands.add_parser("register", help="登记本地/mock 候选并生成网格代理与 contact sheet")
    candidate_register.add_argument("--project", required=True)
    candidate_register.add_argument("--input", required=True)
    candidate_register.add_argument("--style", required=True)
    candidate_register.add_argument("--style-version", default="1.0.0")
    candidate_register.add_argument("--source")
    candidate_register.add_argument("--label")
    candidate_register.add_argument("--provider", choices=["local-file", "mock"], default="local-file")
    _common(candidate_register)
    candidate_list = candidate_commands.add_parser("list", help="列出活动 candidate set")
    candidate_list.add_argument("--project", required=True)
    _common(candidate_list)
    candidate_contact_sheet = candidate_commands.add_parser("contact-sheet", help="重建候选对照图")
    candidate_contact_sheet.add_argument("--project", required=True)
    _common(candidate_contact_sheet)
    candidate_select = candidate_commands.add_parser("select", help="由用户明确选择候选")
    candidate_select.add_argument("--project", required=True)
    candidate_select.add_argument("--candidate", required=True)
    candidate_select.add_argument("--selected-by", default="user")
    _common(candidate_select)

    features = commands.add_parser("features")
    features_commands = features.add_subparsers(dest="features_command", required=True)
    features_attach = features_commands.add_parser("attach", help="为已选择候选登记 feature map")
    features_attach.add_argument("--project", required=True)
    features_attach.add_argument("--file", required=True)
    _common(features_attach)
    features_confirm = features_commands.add_parser("confirm", help="确认需要保护的语义特征")
    features_confirm.add_argument("--project", required=True)
    features_confirm.add_argument("--feature", action="append", default=[])
    features_confirm.add_argument("--all", action="store_true")
    features_confirm.add_argument("--confirmed-by", default="user")
    _common(features_confirm)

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
    export.add_argument("--formats", default=None, help="逗号分隔: svg,png,bom,pdf")
    export.add_argument("--approve-warnings", action="store_true")
    export.add_argument("--diagnostic", action="store_true")
    export.add_argument("--overwrite", action="store_true")
    _common(export)

    studio = commands.add_parser("studio", help="本地逐格精修、revision 提交和制作进度")
    studio_commands = studio.add_subparsers(dest="studio_command", required=True)
    studio_start = studio_commands.add_parser("start", help="从 grid revision 创建可恢复编辑 session")
    studio_start.add_argument("--project", required=True)
    studio_start.add_argument("--revision")
    studio_start.add_argument("--actor")
    _common(studio_start)
    studio_list = studio_commands.add_parser("list", help="列出项目 Studio sessions")
    studio_list.add_argument("--project", required=True)
    _common(studio_list)
    studio_status = studio_commands.add_parser("status", help="读取 Studio session")
    studio_status.add_argument("--session", required=True)
    _common(studio_status)
    studio_draw = studio_commands.add_parser("draw", help="绘制一个 cell")
    studio_draw.add_argument("--session", required=True)
    studio_draw.add_argument("--x", required=True, type=int)
    studio_draw.add_argument("--y", required=True, type=int)
    studio_draw.add_argument("--code", required=True)
    studio_draw.add_argument("--actor")
    _common(studio_draw)
    studio_erase = studio_commands.add_parser("erase", help="擦除一个 cell")
    studio_erase.add_argument("--session", required=True)
    studio_erase.add_argument("--x", required=True, type=int)
    studio_erase.add_argument("--y", required=True, type=int)
    studio_erase.add_argument("--actor")
    _common(studio_erase)
    studio_replace = studio_commands.add_parser("replace", help="替换全部未锁定的同色 cell")
    studio_replace.add_argument("--session", required=True)
    studio_replace.add_argument("--old-code", required=True)
    studio_replace.add_argument("--new-code", required=True)
    studio_replace.add_argument("--actor")
    _common(studio_replace)
    for command_name, help_text in (("lock", "锁定 cell 或矩形区域"), ("unlock", "解除 cell 或矩形区域锁定")):
        lock_parser = studio_commands.add_parser(command_name, help=help_text)
        lock_parser.add_argument("--session", required=True)
        target = lock_parser.add_mutually_exclusive_group(required=True)
        target.add_argument("--cell", action="append", help="可重复，格式 x,y")
        target.add_argument("--rect", help="半开矩形，格式 x0,y0,x1,y1")
        lock_parser.add_argument("--label")
        lock_parser.add_argument("--actor")
        _common(lock_parser)
    for command_name in ("undo", "redo"):
        history_parser = studio_commands.add_parser(command_name)
        history_parser.add_argument("--session", required=True)
        _common(history_parser)
    studio_commit = studio_commands.add_parser("commit", help="提交为新的 grid revision")
    studio_commit.add_argument("--project", required=True)
    studio_commit.add_argument("--session", required=True)
    studio_commit.add_argument("--actor")
    _common(studio_commit)
    studio_serve = studio_commands.add_parser("serve", help="启动仅绑定 127.0.0.1 的本地 Studio")
    studio_serve.add_argument("--project", required=True)
    studio_serve.add_argument("--session")
    studio_serve.add_argument("--port", type=int, default=8765)
    _common(studio_serve)

    production = studio_commands.add_parser("production", help="按 cell、颜色或板块记录制作进度")
    production_commands = production.add_subparsers(dest="production_command", required=True)
    production_start = production_commands.add_parser("start")
    production_start.add_argument("--project", required=True)
    production_start.add_argument("--revision")
    _common(production_start)
    production_status = production_commands.add_parser("status")
    production_status.add_argument("--project", required=True)
    production_status.add_argument("--progress", required=True)
    _common(production_status)
    production_cell = production_commands.add_parser("cell")
    production_cell.add_argument("--project", required=True)
    production_cell.add_argument("--progress", required=True)
    production_cell.add_argument("--x", required=True, type=int)
    production_cell.add_argument("--y", required=True, type=int)
    production_cell.add_argument("--clear", action="store_true")
    _common(production_cell)
    production_color = production_commands.add_parser("color")
    production_color.add_argument("--project", required=True)
    production_color.add_argument("--progress", required=True)
    production_color.add_argument("--code", required=True)
    production_color.add_argument("--clear", action="store_true")
    _common(production_color)
    production_tile = production_commands.add_parser("tile")
    production_tile.add_argument("--project", required=True)
    production_tile.add_argument("--progress", required=True)
    production_tile.add_argument("--tile-x", required=True, type=int)
    production_tile.add_argument("--tile-y", required=True, type=int)
    production_tile.add_argument("--clear", action="store_true")
    _common(production_tile)

    run = commands.add_parser("run", help="串联 project init 到 export 的确定性流程")
    run.add_argument("--spec", required=True)
    run.add_argument("--out", required=True)
    run.add_argument("--input", required=True)
    run.add_argument("--candidate", help="已由用户选定的本地候选图片；提供后会走 register → select")
    run.add_argument("--style", help="--candidate 对应的版本化 style id")
    run.add_argument("--style-version", default="1.0.0")
    run.add_argument("--selected-by", default="user")
    run.add_argument("--mode", choices=["exact-board", "known-grid"], default="exact-board")
    run.add_argument("--formats", default="svg,png,bom")
    run.add_argument("--approve-warnings", action="store_true")
    run.add_argument("--accept-background-warning", action="store_true")
    _common(run)
    return parser


def _doctor() -> dict[str, Any]:
    from pindou_core.resources import (
        board_profile_dir,
        palette_dir,
        repository_root,
        style_pack_dir,
    )

    dependencies = {
        "numpy": importlib.util.find_spec("numpy") is not None,
        "Pillow": importlib.util.find_spec("PIL") is not None,
        "jsonschema": importlib.util.find_spec("jsonschema") is not None,
        "pindou_ai_optional": importlib.util.find_spec("pindou_ai") is not None,
    }
    palettes = sorted(path.name for path in palette_dir().glob("*.json")) if palette_dir().exists() else []
    profiles = sorted(path.name for path in board_profile_dir().glob("*.json")) if board_profile_dir().exists() else []
    style_packs = sorted(path.name for path in style_pack_dir().glob("*.json")) if style_pack_dir().exists() else []
    warnings = []
    if any("test" in item for item in palettes):
        warnings.append("当前发现的是 synthetic/test palette；不得宣称为官方品牌精确色板")
    if not all(value for key, value in dependencies.items() if key != "pindou_ai_optional"):
        warnings.append("核心依赖不完整")
    if not dependencies["pindou_ai_optional"]:
        warnings.append("可选 pindou-ai Provider 包未安装；确定性核心与 Studio 仍可用")
    if not style_packs:
        warnings.append("未发现 style pack；stylized 候选路径不可用")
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
    return {"status": "success", "command": "doctor", "artifacts": {}, "warnings": warnings, "core_version": __version__, "python": sys.version.split()[0], "repository_root": str(root), "dependencies": dependencies, "palettes": palettes, "board_profiles": profiles, "style_packs": style_packs, "skill_checks": skill_checks, "writable_current_directory": os.access(Path.cwd(), os.W_OK)}


def _session_envelope(command: str, session_path: str, session: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "success",
        "command": command,
        "artifacts": {"session": str(Path(session_path))},
        "warnings": [],
        "session_id": session["session_id"],
        "session_status": session["status"],
        "cursor": session["cursor"],
        "history_length": len(session["history"]),
        "committed_revision_id": session["committed_revision_id"],
    }


def _comma_ints(value: str, count: int, label: str) -> tuple[int, ...]:
    try:
        parts = tuple(int(part.strip()) for part in value.split(","))
    except ValueError as exc:
        raise ArgumentError(f"{label} 必须是逗号分隔整数") from exc
    if len(parts) != count:
        raise ArgumentError(f"{label} 需要 {count} 个逗号分隔整数")
    return parts


def _progress_path(project_path: str, progress_path: str) -> str:
    value = Path(progress_path)
    return str(value if value.is_absolute() else Path(project_path) / value)


def _dispatch(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "doctor":
        return _doctor()
    if args.command == "project" and args.project_command == "init":
        project = init_project(args.spec, args.out)
        return {"status": "success", "command": "project init", "artifacts": {"project": str(Path(args.out).resolve() / "project.json")}, "warnings": [], "project_id": project["project_id"]}
    if args.command == "project" and args.project_command == "approve":
        return approve_project(args.project, approve_warnings=args.approve_warnings, approved_by=args.approved_by)
    if args.command == "style" and args.style_command == "list":
        return {"status": "success", "command": "style list", "artifacts": {}, "warnings": [], "styles": list_style_packs()}
    if args.command == "style" and args.style_command == "show":
        style_pack, digest, path = load_style_pack(args.style, args.version)
        return {"status": "success", "command": "style show", "artifacts": {"style_pack": str(path.resolve())}, "warnings": [], "style": style_pack, "style_pack_payload_sha256": digest}
    if args.command == "candidate" and args.candidate_command == "register":
        return register_candidate(args.project, args.input, style_id=args.style, style_version=args.style_version, source_path=args.source, label=args.label, provider=args.provider)
    if args.command == "candidate" and args.candidate_command == "list":
        return list_candidates(args.project)
    if args.command == "candidate" and args.candidate_command == "contact-sheet":
        return rebuild_contact_sheet(args.project)
    if args.command == "candidate" and args.candidate_command == "select":
        return select_candidate(args.project, args.candidate, selected_by=args.selected_by)
    if args.command == "features" and args.features_command == "attach":
        return attach_feature_map(args.project, args.file)
    if args.command == "features" and args.features_command == "confirm":
        return confirm_features(
            args.project,
            feature_ids=args.feature,
            confirm_all=args.all,
            confirmed_by=args.confirmed_by,
        )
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
    if args.command == "studio" and args.studio_command == "start":
        return create_session(args.project, args.revision, actor=args.actor)
    if args.command == "studio" and args.studio_command == "list":
        return {
            "status": "success",
            "command": "studio list",
            "artifacts": {},
            "warnings": [],
            "sessions": list_sessions(args.project),
        }
    if args.command == "studio" and args.studio_command == "status":
        return _session_envelope("studio status", args.session, load_session(args.session))
    if args.command == "studio" and args.studio_command == "draw":
        session = draw_cell(args.session, args.x, args.y, args.code, actor=args.actor)
        return _session_envelope("studio draw", args.session, session)
    if args.command == "studio" and args.studio_command == "erase":
        session = erase_cell(args.session, args.x, args.y, actor=args.actor)
        return _session_envelope("studio erase", args.session, session)
    if args.command == "studio" and args.studio_command == "replace":
        session = replace_color(args.session, args.old_code, args.new_code, actor=args.actor)
        return _session_envelope("studio replace", args.session, session)
    if args.command == "studio" and args.studio_command in {"lock", "unlock"}:
        if args.rect:
            x0, y0, x1, y1 = _comma_ints(args.rect, 4, "--rect")
            session = lock_region(
                args.session,
                rect={"x0": x0, "y0": y0, "x1": x1, "y1": y1},
                locked=args.studio_command == "lock",
                actor=args.actor,
                label=args.label,
            )
        else:
            cells = [_comma_ints(value, 2, "--cell") for value in args.cell]
            session = lock_region(
                args.session,
                cells=cells,
                locked=args.studio_command == "lock",
                actor=args.actor,
                label=args.label,
            )
        return _session_envelope(f"studio {args.studio_command}", args.session, session)
    if args.command == "studio" and args.studio_command == "undo":
        return _session_envelope("studio undo", args.session, undo(args.session))
    if args.command == "studio" and args.studio_command == "redo":
        return _session_envelope("studio redo", args.session, redo(args.session))
    if args.command == "studio" and args.studio_command == "commit":
        return commit_session(args.project, args.session, actor=args.actor)
    if args.command == "studio" and args.studio_command == "serve":
        server = create_server(args.project, port=args.port, session_path=args.session)
        host, port = server.server_address
        print(f"[studio] http://{host}:{port}/", file=sys.stderr)
        try:
            server.serve_forever()
        finally:
            server.server_close()
        return {"status": "success", "command": "studio serve", "artifacts": {}, "warnings": []}
    if args.command == "studio" and args.studio_command == "production":
        if args.production_command == "start":
            return create_progress(args.project, args.revision)
        progress_path = _progress_path(args.project, args.progress)
        if args.production_command == "status":
            progress = load_progress(progress_path, args.project)
        elif args.production_command == "cell":
            progress = mark_cell(args.project, progress_path, args.x, args.y, placed=not args.clear)
        elif args.production_command == "color":
            progress = mark_color(args.project, progress_path, args.code, placed=not args.clear)
        else:
            progress = mark_tile(
                args.project,
                progress_path,
                args.tile_x,
                args.tile_y,
                placed=not args.clear,
            )
        return {
            "status": "success",
            "command": f"studio production {args.production_command}",
            "artifacts": {"progress": str(Path(progress_path))},
            "warnings": [],
            "progress": progress,
        }
    if args.command == "run":
        init_project(args.spec, args.out)
        fit_input = args.input
        if args.candidate:
            if not args.style:
                raise ArgumentError("run 使用 --candidate 时必须同时提供 --style")
            registered = register_candidate(
                args.out,
                args.candidate,
                style_id=args.style,
                style_version=args.style_version,
                source_path=args.input,
            )
            select_candidate(args.out, registered["candidate_id"], selected_by=args.selected_by)
            fit_input = str(Path(args.out) / registered["artifacts"]["candidate"])
        elif args.style:
            raise ArgumentError("run 的 --style 只能与 --candidate 一起使用")
        fit_grid(args.out, fit_input, args.mode, accept_background_warning=args.accept_background_warning)
        quantize_project(args.out)
        analyze_project(args.out)
        approve_project(args.out, approve_warnings=args.approve_warnings)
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
        envelope: dict[str, Any] = {"status": "error", "command": " ".join(part for part in [getattr(args, "command", "pindou"), getattr(args, "project_command", None), getattr(args, "style_command", None), getattr(args, "candidate_command", None), getattr(args, "features_command", None), getattr(args, "grid_command", None), getattr(args, "regions_command", None), getattr(args, "palette_command", None), getattr(args, "studio_command", None), getattr(args, "production_command", None)] if part), "artifacts": {}, "warnings": [], "error": {"code": exc.exit_code, "message": exc.message}}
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


if __name__ == "__main__":
    raise SystemExit(main())
