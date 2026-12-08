"""Unit tests for the interactive Ontology & Subgraph Visualizer HTTP server."""

from __future__ import annotations

import json
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_graph.visualizer import create_visualizer_server  # noqa: E402


def _http_get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as resp:
        assert resp.status == 200
        return json.loads(resp.read().decode("utf-8"))


def _http_post_json(url: str, payload: dict) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200
        return json.loads(resp.read().decode("utf-8"))


def test_visualizer_endpoints_and_highlight() -> None:
    graph_path = ROOT / "artifacts" / "static_ontology_graph.json"
    sessions_path = ROOT / "data" / "sessions" / "sessions.jsonl"
    server = create_visualizer_server(
        graph_path=graph_path,
        sessions_path=sessions_path if sessions_path.exists() else None,
        host="127.0.0.1",
        port=0,
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        health = _http_get_json(f"{base}/api/health")
        assert health["status"] == "ok"
        assert health["stats"]["total_nodes"] == 140

        graph = _http_get_json(f"{base}/api/graph")
        assert len(graph["nodes"]) == 140
        assert len(graph["edges"]) == 284

        samples = _http_get_json(f"{base}/api/samples")
        assert len(samples["samples"]) >= 5

        with urllib.request.urlopen(f"{base}/", timeout=5) as html_resp:
            html = html_resp.read().decode("utf-8")
            assert "静态业务本体图谱" in html

        res = _http_post_json(
            f"{base}/api/analyze",
            {
                "text": "今晚8点到10点，把抖音开播画质保到720P，不对改成1080P；顺便保下王者抖动≤20ms、画质4K，别降档",
                "source": "src:UE",
            },
        )
        analysis = res["analysis"]
        hl = res["ontology_highlight"]
        assert analysis["route_suggestion"] == "rule_matching"
        assert len(analysis["sub_intents"]) == 2
        assert "scene:openlive_qos" in hl["active_nodes"]
        assert "scene:game_qos" in hl["active_nodes"]
        assert "neg:降档" in hl["excluded_nodes"]
        assert "scene:downgrade_policy" in hl["excluded_nodes"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
