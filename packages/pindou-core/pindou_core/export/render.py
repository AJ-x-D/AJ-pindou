from __future__ import annotations

import csv
import html
import math
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from pindou_core.analyze.report import analyze_project
from pindou_core.canonical import file_sha256, read_json, write_json_atomic
from pindou_core.errors import ExportError, QualityGateError
from pindou_core.palette import color_by_code, find_palette
from pindou_core.project.operations import (
    append_event,
    load_active_spec,
    load_project,
    update_project,
)
from pindou_core.project.state import transition_project
from pindou_core.quantize.engine import load_grid
from pindou_core.validation import validate


def _rgb_hex(rgb: Iterable[int]) -> str:
    return "#" + "".join(f"{int(value):02X}" for value in rgb)


def _render_png(grid: dict[str, Any], palette: dict[str, Any], *, cell_px: int = 24, diagnostic: bool = False) -> Image.Image:
    width, height = grid["dimensions"]["width"], grid["dimensions"]["height"]
    display = grid["background_display"]
    transparent = display["mode"] == "transparent"
    image = Image.new("RGBA" if transparent else "RGB", (width * cell_px, height * cell_px), (0, 0, 0, 0) if transparent else tuple(int(display["srgb_hex"][index:index + 2], 16) for index in (1, 3, 5)))
    draw = ImageDraw.Draw(image)
    colors = color_by_code(palette)
    font = ImageFont.load_default()
    for y, row in enumerate(grid["cells"]):
        for x, code in enumerate(row):
            left, top = x * cell_px, y * cell_px
            if code is None:
                fill = (0, 0, 0, 0) if transparent else image.getpixel((0, 0))
            else:
                rgb = tuple(colors[code]["display_rgb"])
                fill = (*rgb, 255) if transparent else rgb
            draw.rectangle([left, top, left + cell_px - 1, top + cell_px - 1], fill=fill, outline=(110, 110, 110, 255) if transparent else (110, 110, 110))
            if code is not None and cell_px >= 18:
                text_fill = (255, 255, 255, 255) if sum(colors[code]["display_rgb"]) < 350 else (0, 0, 0, 255)
                draw.text((left + 2, top + 2), code, fill=text_fill if transparent else text_fill[:3], font=font)
    if diagnostic:
        draw.rectangle([0, 0, image.width - 1, image.height - 1], outline=(220, 0, 0, 255) if transparent else (220, 0, 0), width=max(2, cell_px // 6))
        draw.text((8, 8), "DIAGNOSTIC ONLY", fill=(220, 0, 0, 255) if transparent else (220, 0, 0), font=font)
    return image


def _render_svg(grid: dict[str, Any], palette: dict[str, Any], *, cell_px: int = 24, cells: list[list[str | None]] | None = None, diagnostic: bool = False) -> str:
    values = cells if cells is not None else grid["cells"]
    height, width = len(values), len(values[0])
    colors = color_by_code(palette)
    display = grid["background_display"]
    background = "none" if display["mode"] == "transparent" else display["srgb_hex"]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width * cell_px}" height="{height * cell_px}" viewBox="0 0 {width * cell_px} {height * cell_px}">', f'<rect width="100%" height="100%" fill="{background}"/>']
    for y, row in enumerate(values):
        for x, code in enumerate(row):
            if code is None:
                continue
            rgb = _rgb_hex(colors[code]["display_rgb"])
            left, top = x * cell_px, y * cell_px
            parts.append(f'<rect x="{left}" y="{top}" width="{cell_px}" height="{cell_px}" fill="{rgb}" stroke="#777" stroke-width="1"/>')
            if cell_px >= 18:
                text_color = "#FFFFFF" if sum(colors[code]["display_rgb"]) < 350 else "#000000"
                parts.append(f'<text x="{left + 2}" y="{top + min(cell_px - 4, 14)}" font-size="10" fill="{text_color}">{html.escape(code)}</text>')
    if diagnostic:
        parts.append(f'<rect x="2" y="2" width="{width * cell_px - 4}" height="{height * cell_px - 4}" fill="none" stroke="#DD0000" stroke-width="4"/><text x="8" y="18" fill="#DD0000" font-size="14">DIAGNOSTIC ONLY</text>')
    parts.append("</svg>")
    return "".join(parts)


def _tile_cells(grid: dict[str, Any], tile_x: int, tile_y: int) -> list[list[str | None]]:
    # The dimensions and seam boundaries are already validated by quantization;
    # use the explicit boundaries rather than re-inferring tile sizes.
    x0 = 0 if tile_x == 0 else grid["board_layout"]["seam_boundaries"]["x"][tile_x - 1]
    x1 = grid["board_layout"]["seam_boundaries"]["x"][tile_x] if tile_x < grid["board_layout"]["tiles_x"] - 1 else grid["dimensions"]["width"]
    y0 = 0 if tile_y == 0 else grid["board_layout"]["seam_boundaries"]["y"][tile_y - 1]
    y1 = grid["board_layout"]["seam_boundaries"]["y"][tile_y] if tile_y < grid["board_layout"]["tiles_y"] - 1 else grid["dimensions"]["height"]
    return [row[x0:x1] for row in grid["cells"][y0:y1]]


def _count_grid_colors(grid: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in grid["cells"]:
        for code in row:
            if code is not None:
                counts[code] = counts.get(code, 0) + 1
    return counts


def _write_bom(path: Path, grid: dict[str, Any], palette: dict[str, Any], spec: dict[str, Any]) -> dict[str, int]:
    counts = _count_grid_colors(grid)
    spare_rate = float(spec["manufacturing"]["spare_rate"])
    colors = color_by_code(palette)
    palette_spec = spec["palette"]
    stock = palette_spec.get("stock", {})
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "brand",
            "palette_id",
            "palette_version",
            "code",
            "name_zh",
            "name_en",
            "display_hex",
            "count_exact",
            "spare_rate",
            "count_with_spare",
            "stock_on_hand",
            "count_to_buy",
            "pack_size",
            "packs_to_buy",
        ])
        for code in sorted(counts):
            color = colors[code]
            count_exact = counts[code]
            count_with_spare = math.ceil(count_exact * (1 + spare_rate))
            stock_on_hand = stock.get(code)
            count_to_buy = None if stock_on_hand is None else max(count_with_spare - int(stock_on_hand), 0)
            pack_size = color["pack_size"]
            packs_to_buy = None if pack_size is None or count_to_buy is None else math.ceil(count_to_buy / pack_size)
            writer.writerow([
                palette["brand"],
                palette["palette_id"],
                palette["version"],
                code,
                color["name_zh"],
                color["name_en"],
                _rgb_hex(color["display_rgb"]),
                count_exact,
                spare_rate,
                count_with_spare,
                stock_on_hand,
                count_to_buy,
                pack_size,
                packs_to_buy,
            ])
    return counts


def _write_shopping_list(path: Path, counts: dict[str, int], palette: dict[str, Any], spare_rate: float) -> None:
    colors = color_by_code(palette)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["code", "name_zh", "bead_count", "spare_count", "pack_size", "recommended_packs"])
        for code in sorted(counts):
            pack_size = colors[code]["pack_size"]
            spare_count = math.ceil(counts[code] * (1 + spare_rate))
            packs = None if pack_size is None else math.ceil(spare_count / pack_size)
            writer.writerow([code, colors[code]["name_zh"], counts[code], spare_count, pack_size, packs])


def _load_quality(root: Path, project: dict[str, Any], revision_id: str, grid_hash: str) -> dict[str, Any]:
    path = root / f"revisions/{revision_id}/quality-report.json"
    if not path.exists():
        analyze_project(str(root), revision_id)
    if not path.exists():
        raise QualityGateError("quality report 缺失，无法导出")
    report = read_json(str(path))
    validate(report, "quality-report.schema.json", subject="quality report")
    if report["grid_payload_sha256"] != grid_hash:
        analyze_project(str(root), revision_id)
        report = read_json(str(path))
    if report["grid_payload_sha256"] != grid_hash:
        raise QualityGateError("quality report 与目标 revision hash 不匹配")
    return report


def _artifact_record(root: Path, path: Path, output_format: str, purpose: str) -> dict[str, str]:
    return {
        "path": path.relative_to(root).as_posix(),
        "format": output_format,
        "sha256": file_sha256(str(path)),
        "purpose": purpose,
    }


def export_project(project_path: str, revision_id: str | None = None, formats: list[str] | None = None, *, approve_warnings: bool = False, diagnostic: bool = False, overwrite: bool = False) -> dict[str, Any]:
    root, project = load_project(project_path)
    spec = load_active_spec(root, project)
    grid, grid_hash = load_grid(root, project, revision_id)
    target_revision = grid["revision_id"]
    report = _load_quality(root, project, target_revision, grid_hash)
    if report["summary"]["error_count"] > 0 and not diagnostic:
        raise QualityGateError(f"质量门禁失败: {report['summary']['error_count']} 个 error")
    if report["summary"]["warning_count"] > 0 and not approve_warnings and not diagnostic:
        approval = project.get("active_approval")
        if not approval or not approval.get("warnings_approved"):
            raise QualityGateError("质量报告存在 warning；请先执行 project approve --approve-warnings")
    approval = project.get("active_approval")
    if not diagnostic:
        if project["state"] not in {"approved", "exported"} or not approval:
            raise QualityGateError("正式导出前必须显式执行 project approve")
        if approval["revision_id"] != target_revision or approval["grid_payload_sha256"] != grid_hash:
            raise QualityGateError("活动批准记录与目标 revision/hash 不匹配")
    selected = formats or spec["export"]["default_formats"]
    selected = list(dict.fromkeys(item.strip().lower() for item in selected if item.strip()))
    unsupported = set(selected) - {"svg", "png", "bom", "pdf"}
    if unsupported:
        raise ExportError(f"不支持的导出格式: {', '.join(sorted(unsupported))}")
    if diagnostic:
        selected = [item for item in selected if item in {"svg", "png"}]
    palette, palette_hash, _ = find_palette(spec["palette"]["brand"], spec["palette"]["palette_id"], spec["palette"]["palette_version"])
    if grid["palette_ref"]["payload_sha256"] != palette_hash:
        raise ExportError("grid 锁定的 palette hash 与当前 palette 不一致")
    output = root / f"exports/{target_revision}"
    if output.exists() and any(output.iterdir()) and not overwrite:
        raise ExportError(f"导出目录已存在，不覆盖: {output}")
    output.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, Any] = {}
    manifest_artifacts: list[dict[str, str]] = []
    if "svg" in selected:
        full_svg = output / "pattern.svg"
        full_svg.write_text(_render_svg(grid, palette, diagnostic=diagnostic), encoding="utf-8")
        artifacts["pattern_svg"] = full_svg.relative_to(root).as_posix()
        manifest_artifacts.append(_artifact_record(root, full_svg, "svg", "full_pattern"))
        index = 1
        for tile_y in range(grid["board_layout"]["tiles_y"]):
            for tile_x in range(grid["board_layout"]["tiles_x"]):
                path = output / f"board-{index:02d}.svg"
                path.write_text(_render_svg(grid, palette, cells=_tile_cells(grid, tile_x, tile_y), diagnostic=diagnostic), encoding="utf-8")
                artifacts[f"board_{index:02d}_svg"] = path.relative_to(root).as_posix()
                manifest_artifacts.append(_artifact_record(root, path, "svg", "board_pattern"))
                index += 1
    if "png" in selected:
        image = _render_png(grid, palette, diagnostic=diagnostic)
        path = output / "pattern.png"
        image.save(path)
        artifacts["pattern_png"] = path.relative_to(root).as_posix()
        manifest_artifacts.append(_artifact_record(root, path, "png", "full_pattern"))
        index = 1
        for tile_y in range(grid["board_layout"]["tiles_y"]):
            for tile_x in range(grid["board_layout"]["tiles_x"]):
                tile = {**grid, "cells": _tile_cells(grid, tile_x, tile_y), "dimensions": {"width": len(_tile_cells(grid, tile_x, tile_y)[0]), "height": len(_tile_cells(grid, tile_x, tile_y))}}
                tile_image = _render_png(tile, palette, diagnostic=diagnostic)
                path = output / f"board-{index:02d}.png"
                tile_image.save(path)
                artifacts[f"board_{index:02d}_png"] = path.relative_to(root).as_posix()
                manifest_artifacts.append(_artifact_record(root, path, "png", "board_pattern"))
                index += 1
    if "pdf" in selected:
        image = _render_png(grid, palette, cell_px=28, diagnostic=False).convert("RGB")
        path = output / "pattern.pdf"
        image.save(path, format="PDF", resolution=150.0)
        artifacts["pattern_pdf"] = path.relative_to(root).as_posix()
        manifest_artifacts.append(_artifact_record(root, path, "pdf", "full_pattern_print"))
        index = 1
        for tile_y in range(grid["board_layout"]["tiles_y"]):
            for tile_x in range(grid["board_layout"]["tiles_x"]):
                tile_cells = _tile_cells(grid, tile_x, tile_y)
                tile = {**grid, "cells": tile_cells, "dimensions": {"width": len(tile_cells[0]), "height": len(tile_cells)}}
                tile_image = _render_png(tile, palette, cell_px=28, diagnostic=False).convert("RGB")
                path = output / f"board-{index:02d}.pdf"
                tile_image.save(path, format="PDF", resolution=150.0)
                artifacts[f"board_{index:02d}_pdf"] = path.relative_to(root).as_posix()
                manifest_artifacts.append(_artifact_record(root, path, "pdf", "board_pattern_print"))
                index += 1
    counts: dict[str, int] | None = None
    if "bom" in selected:
        path = output / "bom.csv"
        counts = _write_bom(path, grid, palette, spec)
        artifacts["bom_csv"] = path.relative_to(root).as_posix()
        artifacts["bom_counts"] = counts
        manifest_artifacts.append(_artifact_record(root, path, "csv", "bill_of_materials"))
    if "pdf" in selected:
        if counts is None:
            counts = _count_grid_colors(grid)
            artifacts["bom_counts"] = counts
        shopping_path = output / "shopping-list.csv"
        _write_shopping_list(shopping_path, artifacts["bom_counts"], palette, float(spec["manufacturing"]["spare_rate"]))
        artifacts["shopping_list_csv"] = shopping_path.relative_to(root).as_posix()
        manifest_artifacts.append(_artifact_record(root, shopping_path, "csv", "shopping_list"))
    quality_report_path = root / f"revisions/{target_revision}/quality-report.json"
    if diagnostic:
        approved_by, approved_at = None, None
    else:
        approved_by, approved_at = approval["approved_by"], approval["approved_at"]
    manifest = {
        "schema_version": "1.0.0",
        "project_id": project["project_id"],
        "revision_id": target_revision,
        "grid_payload_sha256": grid_hash,
        "quality_report_sha256": file_sha256(str(quality_report_path)),
        "palette_ref": grid["palette_ref"],
        "board_profile_ref": grid["board_layout"]["profile_ref"],
        "approved_by": approved_by,
        "approved_at": approved_at,
        "artifacts": manifest_artifacts,
        "quality_report": report["summary"],
        "diagnostic": diagnostic,
        "formats": selected,
    }
    validate(manifest, "manifest.schema.json", subject="manifest")
    manifest_path = output / "manifest.json"
    write_json_atomic(str(manifest_path), manifest, overwrite=True)
    artifacts["manifest"] = manifest_path.relative_to(root).as_posix()
    if not diagnostic:
        project["artifacts"]["exports_by_revision"][target_revision] = manifest_path.relative_to(root).as_posix()
        if target_revision == project.get("active_revision_id"):
            transition = transition_project(
                project,
                "exported",
                allowed_from={"approved", "exported"},
                reason="approved_revision_exported",
            )
        else:
            transition = {}
        update_project(root, project)
        append_event(root, {"event": "exported", "revision_id": target_revision, "formats": selected, "approved_warnings": bool(approval and approval.get("warnings_approved")), **transition})
    return {"status": "success", "command": "export", "artifacts": artifacts, "warnings": [] if report["summary"]["warning_count"] == 0 else ["已显式处理质量 warning"], "revision_id": target_revision}
