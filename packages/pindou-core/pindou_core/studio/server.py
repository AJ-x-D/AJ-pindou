from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pindou_core.errors import ConstraintError, InputError, PindouError
from pindou_core.palette import find_palette
from pindou_core.project.operations import load_project
from pindou_core.quantize.engine import load_grid
from pindou_core.studio.progress import (
    create_progress,
    load_progress,
    mark_cell,
    mark_color,
    mark_tile,
)
from pindou_core.studio.session import (
    commit_session,
    create_session,
    draw_cell,
    erase_cell,
    list_sessions,
    load_session,
    lock_region,
    redo,
    replace_color,
    undo,
)

_MAX_REQUEST_BYTES = 1_048_576


def _inside(root: Path, candidate: str | Path) -> Path:
    path = Path(candidate)
    resolved = (root / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise ConstraintError("Studio 文件必须位于项目目录内") from exc
    return resolved


def _resolve_session(root: Path, project_path: str, session_path: str | Path | None) -> Path:
    if session_path is not None:
        resolved = _inside(root, session_path)
        session = load_session(resolved)
        _, project = load_project(project_path)
        if session["project_id"] != project["project_id"]:
            raise ConstraintError("Studio session 与项目不匹配")
        return resolved
    sessions = list_sessions(project_path)
    open_sessions = [item for item in sessions if item["status"] == "open"]
    if open_sessions:
        return _inside(root, open_sessions[-1]["path"])
    if sessions:
        return _inside(root, sessions[-1]["path"])
    result = create_session(project_path)
    return _inside(root, result["artifacts"]["session"])


def _html() -> bytes:
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AJ Pindou Studio</title>
<style>
:root{font-family:system-ui,sans-serif;color:#182230;background:#f5f7fb}body{margin:0}header{position:sticky;top:0;z-index:2;background:#fff;border-bottom:1px solid #d8dee9;padding:10px 16px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}button,select{padding:7px;border:1px solid #aeb8c7;border-radius:6px;background:#fff}button:hover{background:#eef3fa}button:disabled,select:disabled{opacity:.42;cursor:not-allowed}.primary{background:#1769e0;color:#fff}.danger{background:#a82626;color:#fff}main{padding:16px}.status{font-size:13px;color:#52606f}.grid{display:grid;gap:1px;background:#aeb8c7;padding:1px;width:max-content;max-width:100%;overflow:auto}.cell{width:24px;height:24px;padding:0;border:0;border-radius:0;font-size:7px;overflow:hidden}.cell.empty{background:#edf0f4!important}.cell.locked{box-shadow:inset 0 0 0 3px #e74c3c}.cell.placed{opacity:.28}.legend{margin:10px 0;display:flex;gap:8px;flex-wrap:wrap}.legend span{border:1px solid #d8dee9;border-radius:4px;padding:4px 7px}dialog{border:0;border-radius:8px;box-shadow:0 10px 40px #0004}</style></head>
<body><header><strong>AJ Pindou Studio</strong><select id="mode"><option value="draw">画笔</option><option value="erase">擦除</option><option value="lock">锁定</option><option value="unlock">解锁</option><option value="progress">标记已拼</option><option value="progress-clear">取消已拼</option></select><select id="color"></select><button id="undo">撤销</button><button id="redo">重做</button><select id="oldColor"></select><button id="replace">同色替换</button><select id="tile"></select><button id="markColor">完成当前颜色</button><button id="markTile">完成当前板</button><button id="commit" class="primary">提交新 revision</button><span id="status" class="status"></span><span id="production" class="status"></span></header><main><div id="legend" class="legend"></div><div id="grid" class="grid"></div></main>
<script>
let state=null;const $=id=>document.getElementById(id);
async function api(path,body){const r=await fetch(path,{method:body?'POST':'GET',headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined});const data=await r.json();if(!r.ok)throw Error(data.error||r.statusText);return data}
function options(el,codes){const value=el.value;el.innerHTML=codes.map(c=>`<option>${c}</option>`).join('');if(codes.includes(value))el.value=value}
function render(){const s=state.session,codes=s.allowed_palette_codes,p=state.progress;options($('color'),codes);options($('oldColor'),codes);$('undo').disabled=!state.can_undo;$('redo').disabled=!state.can_redo;$('commit').disabled=s.status!=='open';$('markColor').disabled=!p;$('markTile').disabled=!p;$('tile').disabled=!p;$('status').textContent=`${s.session_id} | ${s.status} | history ${s.cursor}/${s.history.length}`;$('production').textContent=p?`制作 ${p.summary.placed}/${p.summary.total}`:'提交 revision 后可记录制作进度';$('tile').innerHTML=p?p.tiles.map(t=>`<option value="${t.tile_x},${t.tile_y}">板 ${t.tile_index} (${t.placed}/${t.total})</option>`).join(''):'';$('legend').innerHTML=codes.map(c=>{const v=state.palette[c];return `<span style="background:${v.hex};color:${v.text}">${c} ${v.name}</span>`}).join('');const locked=new Set(s.locked_cells.map(p=>`${p.x},${p.y}`)),placed=new Set((p?p.placed_cells:[]).map(p=>`${p.x},${p.y}`));const grid=$('grid');grid.style.gridTemplateColumns=`repeat(${s.dimensions.width},24px)`;grid.innerHTML='';s.cells.forEach((row,y)=>row.forEach((code,x)=>{const b=document.createElement('button'),v=code?state.palette[code]:null,key=`${x},${y}`;b.className='cell'+(code?'':' empty')+(locked.has(key)?' locked':'')+(placed.has(key)?' placed':'');if(v){b.style.background=v.hex;b.style.color=v.text}b.textContent=code||'';b.title=`(${x},${y}) ${code||'empty'}`;b.onclick=()=>cellClick(x,y);grid.appendChild(b)}))}
async function refresh(){state=await api('/api/state');render()}
async function cellClick(x,y){try{const mode=$('mode').value;if(mode.startsWith('progress')){await api('/api/progress/cell',{x,y,placed:mode==='progress'})}else{await api('/api/edit',{action:mode,x,y,code:$('color').value})}await refresh()}catch(e){alert(e.message)}}
$('undo').onclick=async()=>{await api('/api/undo',{});await refresh()};$('redo').onclick=async()=>{await api('/api/redo',{});await refresh()};$('replace').onclick=async()=>{try{await api('/api/edit',{action:'replace',old_code:$('oldColor').value,new_code:$('color').value});await refresh()}catch(e){alert(e.message)}};$('markColor').onclick=async()=>{try{await api('/api/progress/color',{code:$('color').value,placed:true});await refresh()}catch(e){alert(e.message)}};$('markTile').onclick=async()=>{try{const [tile_x,tile_y]=$('tile').value.split(',').map(Number);await api('/api/progress/tile',{tile_x,tile_y,placed:true});await refresh()}catch(e){alert(e.message)}};$('commit').onclick=async()=>{if(confirm('提交将创建新的 grid revision，并要求重新 analyze/approve。继续？')){try{const r=await api('/api/commit',{});alert(`已创建 ${r.revision_id}`);await refresh()}catch(e){alert(e.message)}}};refresh().catch(e=>alert(e.message));
</script></body></html>""".encode()


class _StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], handler: type[BaseHTTPRequestHandler], *, project_root: Path, project_path: str, session_path: Path):
        self.project_root = project_root
        self.project_path = project_path
        self.session_path = session_path
        super().__init__(server_address, handler)

    def progress_path(self) -> Path:
        session = load_session(self.session_path)
        revision_id = session["committed_revision_id"]
        if revision_id is None:
            raise ConstraintError("请先提交 Studio revision，再记录制作进度")
        result = create_progress(self.project_path, revision_id)
        return _inside(self.project_root, result["artifacts"]["progress"])


class _Handler(BaseHTTPRequestHandler):
    server: _StudioServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _request_allowed(self) -> bool:
        host = self.headers.get("Host", "")
        try:
            host_name = urlsplit(f"//{host}").hostname
        except ValueError:
            host_name = None
        if host_name not in {"127.0.0.1", "localhost"}:
            self._json(HTTPStatus.FORBIDDEN, {"error": "Studio API 只接受本机 Host"})
            return False
        origin = self.headers.get("Origin")
        if origin:
            try:
                origin_host = urlsplit(origin).hostname
            except ValueError:
                origin_host = None
            if origin_host not in {"127.0.0.1", "localhost"}:
                self._json(HTTPStatus.FORBIDDEN, {"error": "Studio API 拒绝非本机 Origin"})
                return False
        return True

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; connect-src 'self'")
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise InputError("无效的 Content-Length") from exc
        if not (0 <= length <= _MAX_REQUEST_BYTES):
            raise InputError("Studio API 请求体过大")
        if length == 0:
            return {}
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InputError("Studio API 请求体必须是 UTF-8 JSON") from exc
        if not isinstance(payload, dict):
            raise InputError("Studio API 请求体必须是 JSON object")
        return payload

    def _state(self) -> dict[str, Any]:
        session = load_session(self.server.session_path)
        _, project = load_project(self.server.project_path)
        revision_id = session["committed_revision_id"] or session["base_revision_id"]
        grid, _ = load_grid(self.server.project_root, project, revision_id)
        palette_ref = grid["palette_ref"]
        palette, _, _ = find_palette(
            palette_ref["brand"], palette_ref["palette_id"], palette_ref["version"]
        )
        allowed = set(session["allowed_palette_codes"])
        palette_view = {}
        for color in palette["colors"]:
            if color["code"] not in allowed:
                continue
            red, green, blue = color["display_rgb"]
            palette_view[color["code"]] = {
                "hex": f"#{red:02X}{green:02X}{blue:02X}",
                "text": "#FFFFFF" if red + green + blue < 350 else "#000000",
                "name": color.get("name_zh") or color.get("name_en") or color["code"],
            }
        progress = None
        if session["committed_revision_id"] is not None:
            progress_path = self.server.progress_path()
            progress = load_progress(progress_path, self.server.project_path)
        return {
            "session": session,
            "can_undo": session["status"] == "open" and session["cursor"] > 0,
            "can_redo": session["status"] == "open" and session["cursor"] < len(session["history"]),
            "palette": palette_view,
            "progress": progress,
        }

    def _dispatch_get(self, path: str) -> None:
        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            return
        if path == "/api/state":
            self._json(HTTPStatus.OK, self._state())
            return
        if path == "/api/progress":
            progress_path = self.server.progress_path()
            self._json(HTTPStatus.OK, {"progress": load_progress(progress_path, self.server.project_path)})
            return
        if path == "/" or path == "/index.html":
            data = _html()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; connect-src 'self'")
            self.end_headers()
            self.wfile.write(data)
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def _dispatch_post(self, path: str, body: dict[str, Any]) -> None:
        session_path = self.server.session_path
        if path == "/api/edit":
            action = body.get("action")
            if action == "draw":
                session = draw_cell(session_path, body.get("x"), body.get("y"), body.get("code"), actor="local-ui")
            elif action == "erase":
                session = erase_cell(session_path, body.get("x"), body.get("y"), actor="local-ui")
            elif action == "replace":
                session = replace_color(session_path, body.get("old_code"), body.get("new_code"), actor="local-ui")
            elif action in {"lock", "unlock"}:
                locked = action == "lock"
                if "rect" in body:
                    session = lock_region(session_path, rect=body["rect"], locked=locked, actor="local-ui")
                else:
                    cells = body.get("cells")
                    if cells is None and "x" in body and "y" in body:
                        cells = [{"x": body["x"], "y": body["y"]}]
                    session = lock_region(session_path, cells=cells, locked=locked, actor="local-ui")
            else:
                raise InputError(f"未知 Studio edit action: {action}")
            self._json(HTTPStatus.OK, {"session": session})
            return
        if path == "/api/undo":
            self._json(HTTPStatus.OK, {"session": undo(session_path)})
            return
        if path == "/api/redo":
            self._json(HTTPStatus.OK, {"session": redo(session_path)})
            return
        if path == "/api/commit":
            self._json(HTTPStatus.OK, commit_session(self.server.project_path, session_path, actor="local-ui"))
            return
        if path.startswith("/api/progress/"):
            progress_path = self.server.progress_path()
            placed = body.get("placed", True)
            if not isinstance(placed, bool):
                raise InputError("progress placed 必须是 boolean")
            if path == "/api/progress/cell":
                progress = mark_cell(self.server.project_path, progress_path, body.get("x"), body.get("y"), placed=placed)
            elif path == "/api/progress/color":
                progress = mark_color(self.server.project_path, progress_path, body.get("code"), placed=placed)
            elif path == "/api/progress/tile":
                progress = mark_tile(
                    self.server.project_path,
                    progress_path,
                    body.get("tile_x"),
                    body.get("tile_y"),
                    placed=placed,
                )
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return
            self._json(HTTPStatus.OK, {"progress": progress})
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_GET(self) -> None:
        if not self._request_allowed():
            return
        try:
            self._dispatch_get(urlsplit(self.path).path)
        except PindouError as exc:
            self._json(HTTPStatus.CONFLICT if isinstance(exc, ConstraintError) else HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except (KeyError, OSError, TypeError, ValueError):
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Studio API 内部错误"})

    def do_POST(self) -> None:
        if not self._request_allowed():
            return
        try:
            self._dispatch_post(urlsplit(self.path).path, self._body())
        except PindouError as exc:
            self._json(HTTPStatus.CONFLICT if isinstance(exc, ConstraintError) else HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except (KeyError, OSError, TypeError, ValueError):
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Studio API 内部错误"})


def create_server(
    project_path: str,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    session_path: str | Path | None = None,
) -> ThreadingHTTPServer:
    if host != "127.0.0.1":
        raise ConstraintError("Studio 服务只允许绑定 127.0.0.1")
    if isinstance(port, bool) or not isinstance(port, int) or not (0 <= port <= 65535):
        raise ConstraintError("Studio port 必须是 0..65535 的整数")
    root, _ = load_project(project_path)
    resolved_session = _resolve_session(root, project_path, session_path)
    return _StudioServer((host, port), _Handler, project_root=root, project_path=str(root), session_path=resolved_session)


def serve(
    project_path: str,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    session_path: str | Path | None = None,
) -> None:
    server = create_server(project_path, host=host, port=port, session_path=session_path)
    try:
        server.serve_forever()
    finally:
        server.server_close()
