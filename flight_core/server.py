# -*- coding: utf-8 -*-
"""本地 HTTP 传输适配器：把 FlightService 暴露给浏览器控制台，默认只监听 127.0.0.1。

安全边界：
- POST 校验同源 Origin + Content-Type: application/json（防跨站表单/CSRF 打本地端口）；
- 请求体上限 2 MB；配置文件与密钥接口只走本机服务，密钥不会完整回传浏览器；
- 静态文件白名单 + resolve 目录校验，禁止目录穿越。
"""
from __future__ import annotations

import json
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from . import config as config_tool

MAX_BODY_BYTES = 2 * 1024 * 1024

MIME = {
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler_cls, service):
        self.service = service
        super().__init__(addr, handler_cls)


class _Handler(BaseHTTPRequestHandler):
    server_version = "FeibiFlightWatch/2.0"

    @property
    def service(self):
        return self.server.service

    def log_message(self, fmt, *args):  # 不把每次轮询刷满终端
        pass

    # ---------- 响应辅助 ----------

    def _send(self, status, body_bytes, content_type, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body_bytes)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body_bytes)

    def _json(self, status, obj):
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, payload, "application/json; charset=utf-8")

    def _file(self, path: Path):
        path = Path(path).resolve()
        if not path.is_file():
            self._json(404, {"ok": False, "error": "文件不存在"})
            return
        ctype = MIME.get(path.suffix.lower(), "application/octet-stream")
        headers = {}
        if path.name == "console.html":
            headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data:; "
                "style-src 'self' 'unsafe-inline' https://miaoda.feishu.cn; "
                "font-src 'self' data: https:; "
                "script-src 'unsafe-inline'; frame-src 'self'; connect-src 'self'"
            )
        self._send(200, path.read_bytes(), ctype, headers)

    # ---------- GET ----------

    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/ping":
                self._json(200, {"ok": True, "app": "feibi-flight-watch"})
                return
            if path in ("/", "/index.html"):
                self._file(self.service.console_html_path)
                return
            if path == "/board":
                self.send_response(302)
                self.send_header("Location", "/board/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path == "/board/":
                self._file(self.service.docs_dir / "index.html")
                return
            if path.startswith("/board/"):
                name = path[len("/board/"):]
                docs_root = self.service.docs_dir.resolve()
                target = (docs_root / name).resolve()
                if not name or not target.is_relative_to(docs_root):
                    self._json(400, {"ok": False, "error": "非法文件路径"})
                    return
                self._file(target)
                return
            if path == "/data.json":  # 兼容不带 /board/ 前缀时页面内的相对 fetch
                self._file(self.service.docs_dir / "data.json")
                return
            if path in ("/favicon.ico", "/favicon.svg"):
                icon_svg = self.service.docs_dir / "icons" / "icon.svg"
                self._file(icon_svg if icon_svg.exists() else self.service.docs_dir / "icons" / "icon-192.png")
                return
            if path == "/api/state":
                self._json(200, self.service.overview())
                return
            if path == "/api/chart":
                qs = parse_qs(parsed.query or "")
                mode = (qs.get("mode") or ["by_date"])[0]
                try:
                    range_days = int((qs.get("range") or ["0"])[0])
                except ValueError:
                    range_days = 0
                self._json(200, self.service.chart_series(mode=mode, range_days=range_days))
                return
            if path == "/api/flight-history":
                qs = parse_qs(parsed.query or "")
                try:
                    self._json(200, self.service.flight_history(
                        (qs.get("route") or [""])[0], (qs.get("date") or [""])[0]))
                except ValueError as exc:
                    self._json(400, {"ok": False, "error": str(exc), "fields": {}})
                return
            if path == "/api/schedule":
                self._json(200, self.service.schedule_status(force=False))
                return
            if path == "/api/matrix":
                qs = parse_qs(parsed.query or "")
                try:
                    self._json(200, self.service.roundtrip_matrix((qs.get("o") or [""])[0],
                                                                 (qs.get("d") or [""])[0]))
                except config_tool.ConfigError as exc:
                    self._json(400, {"ok": False, "error": str(exc), "fields": exc.fields})
                return
            if path == "/api/logs":
                qs = parse_qs(parsed.query or "")
                try:
                    since = int((qs.get("since") or ["0"])[0])
                except ValueError:
                    since = 0
                out = self.service.logs(since=since)
                out["ok"] = True
                out["fetch"] = self.service.fetch_status()
                self._json(200, out)
                return
            self._json(404, {"ok": False, "error": f"未知路径 {path}"})
        except BrokenPipeError:
            pass
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._json(500, {"ok": False, "error": str(exc)})

    # ---------- POST ----------

    def _guard_post(self):
        origin = self.headers.get("Origin")
        if origin:
            o = urlparse(origin)
            if o.scheme != "http" or o.hostname not in ("127.0.0.1", "localhost"):
                self._json(403, {"ok": False, "error": "拒绝跨站来源对本机控制台的请求"})
                return False
            host_hdr = self.headers.get("Host", "")
            if o.netloc != host_hdr and not (host_hdr.endswith(f":{self.server.server_port}") and o.port == self.server.server_port):
                self._json(403, {"ok": False, "error": "请求 Origin 与本机端口不一致"})
                return False
        ctype = (self.headers.get("Content-Type") or "").lower()
        if not ctype.startswith("application/json"):
            self._json(415, {"ok": False, "error": "POST 必须使用 application/json"})
            return False
        return True

    def do_POST(self):
        try:
            if not self._guard_post():
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY_BYTES:
                self._json(413, {"ok": False, "error": "请求体为空或超过 2MB 限制"})
                return
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._json(400, {"ok": False, "error": "请求体不是合法 JSON"})
                return
            if not isinstance(body, dict):
                self._json(400, {"ok": False, "error": "请求 JSON 顶层必须是对象"})
                return

            path = urlparse(self.path).path
            try:
                if path == "/api/preview-op":
                    known = {"config", "op"}
                    extra = {k: v for k, v in body.items() if k not in known}
                    out = self.service.preview_op(body.get("config"), body.get("op"), **extra)
                elif path == "/api/config":
                    if not isinstance(body.get("config"), dict):
                        raise config_tool.ConfigError("缺少 config 对象")
                    out = self.service.save_config(body["config"], body.get("secrets"), body.get("local"))
                elif path == "/api/local":
                    out = self.service.save_local_settings(body)
                elif path == "/api/profiles/save":
                    out = self.service.save_profile((body or {}).get("name"), (body or {}).get("config"))
                elif path == "/api/profiles/load":
                    out = self.service.load_profile((body or {}).get("name"))
                elif path == "/api/profiles/delete":
                    out = self.service.delete_profile((body or {}).get("name"))
                elif path == "/api/fetch":
                    try:
                        out = self.service.start_fetch()
                    except RuntimeError as exc:
                        self._json(409, {"ok": False, "error": str(exc)})
                        return
                elif path == "/api/cancel":
                    out = self.service.cancel_fetch()
                elif path == "/api/schedule":
                    try:
                        iv = int(body.get("interval_min") or 30)
                    except (TypeError, ValueError):
                        iv = 30
                    out = self.service.schedule_action(body.get("action"), iv)
                elif path == "/api/test-push":
                    try:
                        out = self.service.test_push(body.get("token"), body.get("webhook"))
                    except RuntimeError as exc:
                        self._json(502, {"ok": False, "error": str(exc)})
                        return
                elif path == "/api/git-push":
                    out = self.service.launch_git_push(body.get("remote_url"))
                else:
                    self._json(404, {"ok": False, "error": f"未知接口 {path}"})
                    return
                self._json(200, out)
            except config_tool.ConfigError as exc:
                self._json(400, {"ok": False, "error": str(exc), "fields": exc.fields})
            except ValueError as exc:
                self._json(400, {"ok": False, "error": str(exc), "fields": {}})
        except BrokenPipeError:
            pass
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._json(500, {"ok": False, "error": f"服务器内部错误：{exc}"})


def make_server(service, host="127.0.0.1", port=8765):
    return _Server((host, int(port)), _Handler, service)
