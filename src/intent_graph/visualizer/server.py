"""Lightweight zero-dependency HTTP server for interactive graph visualization & live analysis."""

from __future__ import annotations

import json
import logging
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..models import PreprocessResult
from ..ontology_graph import StaticOntologyGraph
from ..sentence_subgraph import SentenceSubgraphBuilder
from ..trie_matcher import DictionaryTrieMatcher

logger = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent / "web"

CURATED_SAMPLES: list[dict[str, str]] = [
    {
        "label": "多意图 + 自纠错 + 否定 + 不支持参数",
        "source": "src:UE",
        "text": "今晚8点到10点，把抖音开播画质保到720P，不对改成1080P；顺便保下王者抖动≤20ms、画质4K，别降档",
    },
    {
        "label": "直播单意图高画质",
        "source": "src:UE",
        "text": "帮我把快手直播画质保到1080P，时延控制在50ms以内",
    },
    {
        "label": "多子业务歧义（需消歧）",
        "source": "src:UE",
        "text": "帮我给抖音提速一下，卡死了",
    },
    {
        "label": "假设咨询（非执行分流）",
        "source": "src:UE",
        "text": "如果给王者荣耀开加速，会额外多扣流量吗？",
    },
    {
        "label": "残余费用条件（送小模型）",
        "source": "src:UE",
        "text": "把腾讯会议保到1080P，但如果超过10块钱就别开了",
    },
]


def compute_ontology_highlight(
    graph: StaticOntologyGraph,
    result: PreprocessResult,
) -> dict[str, Any]:
    """Map PreprocessResult back to StaticOntologyGraph nodes and edges for visual linkage."""
    active_nodes: set[str] = {result.source} if result.source in graph.nodes else set()
    candidate_nodes: set[str] = set()
    excluded_nodes: set[str] = set()
    active_edges: list[dict[str, str]] = []
    excluded_edges: list[dict[str, str]] = []

    def _add_edge(target: list[dict[str, str]], src: str, rel: str, dst: str) -> None:
        item = {"src": src, "rel": rel, "dst": dst}
        if item not in target:
            target.append(item)

    for sub in result.sub_intents:
        ent_ids = [sub.resolved_entity] if sub.resolved_entity else list(sub.entity_candidates)
        for eid in ent_ids:
            if eid not in graph.nodes:
                continue
            (active_nodes if sub.resolved_entity else candidate_nodes).add(eid)
            for edge in graph.out_edges.get(eid, []):
                if edge.rel in ("BELONGS_TO", "SUPPORTS_GOAL"):
                    active_nodes.add(edge.dst)
                    _add_edge(active_edges, edge.src, edge.rel, edge.dst)
                elif edge.rel == "ROUTES_TO" and edge.dst in sub.candidate_scenes:
                    active_nodes.add(edge.dst)
                    _add_edge(active_edges, edge.src, edge.rel, edge.dst)
            for m_key in sub.metrics:
                m_node = graph.supported_metrics(eid).get(m_key)
                if m_node:
                    active_nodes.add(m_node.node_id)
                    for in_e in graph.in_edges.get(m_node.node_id, []):
                        if in_e.rel == "MEASURED_BY" and in_e.src in active_nodes:
                            _add_edge(active_edges, in_e.src, in_e.rel, in_e.dst)

        for scene_id in sub.candidate_scenes:
            if scene_id in graph.nodes:
                active_nodes.add(scene_id)
                _add_edge(active_edges, result.source, "ALLOWS_SCENE", scene_id)

        for ns in sub.negation_scopes:
            neg_id = f"neg:{ns['action']}"
            if neg_id in graph.nodes:
                excluded_nodes.add(neg_id)
                for edge in graph.out_edges.get(neg_id, []):
                    if edge.rel == "EXCLUDES":
                        excluded_nodes.add(edge.dst)
                        _add_edge(excluded_edges, edge.src, edge.rel, edge.dst)

    return {
        "active_nodes": sorted(active_nodes),
        "candidate_nodes": sorted(candidate_nodes - active_nodes),
        "excluded_nodes": sorted(excluded_nodes),
        "active_edges": active_edges,
        "excluded_edges": excluded_edges,
    }


def load_session_samples(sessions_path: Path | None, limit: int = 10) -> list[dict[str, str]]:
    """Sample diverse turn-1 utterances from sessions.jsonl if available."""
    samples: list[dict[str, str]] = list(CURATED_SAMPLES)
    if not sessions_path or not sessions_path.exists():
        return samples
    seen_apps: set[str] = set()
    try:
        with sessions_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if len(samples) >= len(CURATED_SAMPLES) + limit:
                    break
                rec = json.loads(line)
                turns = rec.get("event_sequence", [])
                intents = rec.get("intents", [])
                if not turns:
                    continue
                utt = turns[0].get("user", {}).get("utterance", "").strip()
                app = intents[0].get("params", {}).get("application_name", {}).get("value", "") if intents else ""
                if not utt or (app and app in seen_apps):
                    continue
                if app:
                    seen_apps.add(app)
                samples.append({"label": f"真实样本 · {app or rec.get('session_id', 'session')}", "source": "src:UE", "text": utt})
    except OSError as exc:
        logger.warning("Failed to load session samples from %s: %s", sessions_path, exc)
    return samples


class GraphWorkbenchState:
    """Holds compiled ontology graph, Trie matcher, subgraph builder, and cached samples."""

    def __init__(self, graph_path: Path, sessions_path: Path | None = None) -> None:
        self.graph_path = graph_path
        self.graph = StaticOntologyGraph.load_json(graph_path)
        self.matcher = DictionaryTrieMatcher(self.graph)
        self.builder = SentenceSubgraphBuilder(self.graph, self.matcher)
        self.samples = load_session_samples(sessions_path, limit=10)
        logger.info("Loaded StaticOntologyGraph from %s (%s)", graph_path, self.graph.stats())

    def analyze_utterance(
        self,
        text: str,
        source: str = "src:UE",
        session_focus_entity: str | None = None,
    ) -> dict[str, Any]:
        result = self.builder.analyze(text, source=source, session_focus_entity=session_focus_entity or None)
        return {
            "analysis": result.to_dict(),
            "ontology_highlight": compute_ontology_highlight(self.graph, result),
        }


def _make_handler(state: GraphWorkbenchState) -> type[BaseHTTPRequestHandler]:
    class VisualizerHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            logger.debug("HTTP %s - " + format, self.address_string(), *args)

        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _serve_file(self, file_path: Path) -> None:
            resolved = file_path.resolve()
            if not resolved.is_file() or WEB_DIR.resolve() not in resolved.parents:
                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(resolved))
            data = resolved.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                self._serve_file(WEB_DIR / "index.html")
            elif parsed.path.startswith("/assets/"):
                rel = parsed.path[len("/assets/") :]
                self._serve_file(WEB_DIR / rel)
            elif parsed.path == "/api/graph":
                self._send_json(state.graph.to_dict())
            elif parsed.path == "/api/samples":
                self._send_json({"samples": state.samples})
            elif parsed.path == "/api/health":
                self._send_json({"status": "ok", "stats": state.graph.stats()})
            else:
                self._send_json({"error": "Unknown endpoint"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/analyze":
                self._send_json({"error": "Unknown endpoint"}, HTTPStatus.NOT_FOUND)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            except (ValueError, UnicodeDecodeError) as exc:
                self._send_json({"error": f"Invalid JSON body: {exc}"}, HTTPStatus.BAD_REQUEST)
                return
            text = str(body.get("text", "")).strip()
            if not text:
                self._send_json({"error": "text must not be empty"}, HTTPStatus.BAD_REQUEST)
                return
            source = str(body.get("source", "src:UE")).strip() or "src:UE"
            focus = body.get("session_focus_entity") or None
            self._send_json(state.analyze_utterance(text, source=source, session_focus_entity=focus))

    return VisualizerHandler


def create_visualizer_server(
    graph_path: Path,
    sessions_path: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    """Instantiate a configured ThreadingHTTPServer ready to serve requests."""
    state = GraphWorkbenchState(graph_path=graph_path, sessions_path=sessions_path)
    return ThreadingHTTPServer((host, port), _make_handler(state))


def run_visualizer_server(
    graph_path: Path,
    sessions_path: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> None:
    """Start the blocking local visualization workbench server."""
    server = create_visualizer_server(graph_path=graph_path, sessions_path=sessions_path, host=host, port=port)
    actual_port = server.server_address[1]
    logger.info("Intent Graph Visualizer running at http://%s:%d", host, actual_port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down Intent Graph Visualizer.")
    finally:
        server.server_close()
