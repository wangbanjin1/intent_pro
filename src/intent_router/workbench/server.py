"""Pure-stdlib HTTP server for the unified Rule Modeling, Testing & Maintenance Workbench."""

from __future__ import annotations

import json
import logging
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .config_store import WorkbenchConfigStore
from .graph_export import export_rule_graph, export_rules_overview
from .trace_runner import WorkbenchTraceRunner

logger = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent / "web"


class WorkbenchContext:
    """Shared hot-reloadable state for the HTTP server."""

    def __init__(self, configs_dir: Path, extra_samples_path: Path | None = None) -> None:
        self.store = WorkbenchConfigStore(configs_dir)
        self.runner = WorkbenchTraceRunner(self.store.bundle, extra_samples_path=extra_samples_path)

    def sync_runner(self) -> None:
        self.runner.update_bundle(self.store.bundle)


def _make_handler(ctx: WorkbenchContext) -> type[BaseHTTPRequestHandler]:
    class WorkbenchHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            logger.debug("HTTP %s - " + fmt, self.address_string(), *args)

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def _serve_static(self, rel_path: str) -> None:
            clean = "index.html" if rel_path in ("", "/") else rel_path.lstrip("/")
            target = (WEB_DIR / clean).resolve()
            if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return
            ctype, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            try:
                if parsed.path == "/api/overview":
                    self._send_json(
                        {
                            "version": ctx.store.bundle.version,
                            "stats": ctx.store.bundle.stats(),
                            "lint": ctx.store.lint_report.to_dict(),
                            "files": ctx.store.list_yaml_files(),
                        }
                    )
                elif parsed.path == "/api/graph":
                    dom = (qs.get("domain") or ["all"])[0]
                    self._send_json(export_rule_graph(ctx.store.bundle, domain_filter=dom))
                elif parsed.path == "/api/rules":
                    self._send_json(export_rules_overview(ctx.store.bundle))
                elif parsed.path == "/api/samples":
                    self._send_json({"samples": ctx.runner.get_samples()})
                elif parsed.path == "/api/config/file":
                    rel = (qs.get("path") or [""])[0]
                    self._send_json(ctx.store.read_file(rel))
                else:
                    self._serve_static(parsed.path)
            except Exception as exc:
                logger.warning("GET %s failed: %s", parsed.path, exc)
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                body = self._read_json()
                if parsed.path == "/api/trace":
                    self._send_json(ctx.runner.run_trace(body))
                elif parsed.path == "/api/config/validate":
                    res = ctx.store.validate_yaml(str(body.get("path", "")), str(body.get("content", "")))
                    self._send_json(res)
                elif parsed.path == "/api/config/save":
                    res = ctx.store.save_yaml(str(body.get("path", "")), str(body.get("content", "")))
                    if res.get("saved"):
                        ctx.sync_runner()
                    self._send_json(res)
                elif parsed.path == "/api/config/quick-mutate":
                    res = ctx.store.quick_mutate(str(body.get("action", "")), body.get("payload") or {})
                    if res.get("saved"):
                        ctx.sync_runner()
                    self._send_json(res)
                elif parsed.path == "/api/config/reload":
                    bundle, lint = ctx.store.reload()
                    ctx.sync_runner()
                    self._send_json({"version": bundle.version, "lint": lint.to_dict(), "stats": bundle.stats()})
                else:
                    self._send_json({"error": "Unknown endpoint"}, status=HTTPStatus.NOT_FOUND)
            except Exception as exc:
                logger.warning("POST %s failed: %s", parsed.path, exc)
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    return WorkbenchHandler


def create_workbench_server(
    configs_dir: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    extra_samples_path: Path | None = None,
) -> ThreadingHTTPServer:
    ctx = WorkbenchContext(configs_dir=configs_dir, extra_samples_path=extra_samples_path)
    server = ThreadingHTTPServer((host, port), _make_handler(ctx))
    logger.info("Rule Workbench listening on http://%s:%d (bundle=%s)", host, port, ctx.store.bundle.version)
    return server
