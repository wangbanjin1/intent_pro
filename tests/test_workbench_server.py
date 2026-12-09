"""Automated API tests for the unified Rule Modeling, Live Testing & Maintenance Workbench."""

from __future__ import annotations

import json
import shutil
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_router.workbench import create_workbench_server  # noqa: E402

CONFIGS_DIR = ROOT / "configs"


def _http_json(url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if payload is None:
        req = urllib.request.Request(url, method="GET")
    else:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_workbench_apis_and_sandbox_maintenance(tmp_path: Path) -> None:
    tmp_cfg = tmp_path / "configs"
    shutil.copytree(CONFIGS_DIR, tmp_cfg)

    server = create_workbench_server(configs_dir=tmp_cfg, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # 1. Overview, graph, rules, samples
        ov = _http_json(f"{base}/api/overview")
        assert ov["lint"]["passed"] is True
        assert ov["stats"]["total_scenes"] == 13

        gr = _http_json(f"{base}/api/graph?domain=network_assurance")
        assert len(gr["nodes"]) > 10 and len(gr["edges"]) > 10

        rules = _http_json(f"{base}/api/rules")
        assert len(rules["domains"]) == 2

        samples = _http_json(f"{base}/api/samples")
        assert len(samples["samples"]) >= 8

        # 2. Live trace (single-turn complex + multi-turn L1 reuse)
        tr = _http_json(
            f"{base}/api/trace",
            {
                "source": "src:UE",
                "request_time": "2026-02-23 18:00:00",
                "input_modality": "natural_language",
                "text": "今晚8点到10点，把抖音开播画质保到720P，不对改成1080P；顺便保下王者抖动≤20ms、画质4K，别开省电",
            },
        )
        assert len(tr["step3_and_step4"]["sub_intents"]) == 2
        assert [d["scene_id"] for d in tr["l1_l5_routing"]["decisions"]] == ["scene:openlive_qos", "scene:game_qos"]
        assert any(h["kind"] == "unsupported" for h in tr["highlights"])

        tr_mt = _http_json(
            f"{base}/api/trace",
            {
                "source": "src:UE",
                "request_time": "2026-02-23 18:05:00",
                "input_modality": "natural_language",
                "history_turns": [{"text": "今晚8点到10点，把抖音开播画质保到720P；顺便保下王者抖动≤20ms"}],
                "text": "刚才那个王者的保障把抖动压到0.015秒以内",
            },
        )
        assert tr_mt["l1_l5_routing"]["decisions"][0]["reused_history_intent_id"] is not None

        # 3. Sandbox quick-mutate: valid alias succeeds & hot-reloads
        old_ver = ov["version"]
        mut_ok = _http_json(
            f"{base}/api/config/quick-mutate",
            {
                "action": "add_entity_alias",
                "payload": {
                    "domain_id": "network_assurance",
                    "entity_id": "ent:抖音:开直播",
                    "alias": "抖播测试词",
                },
            },
        )
        assert mut_ok["saved"] is True
        assert mut_ok["version"] != old_ver

        # Immediately usable in live trace after hot-reload!
        tr_new = _http_json(f"{base}/api/trace", {"text": "帮我给抖播测试词保到1080P"})
        assert tr_new["l1_l5_routing"]["decisions"][0]["scene_id"] == "scene:openlive_qos"

        # 4. Sandbox rejects cross-domain alias collision cleanly
        mut_bad = _http_json(
            f"{base}/api/config/quick-mutate",
            {
                "action": "add_entity_alias",
                "payload": {
                    "domain_id": "energy_saving",
                    "entity_id": "ent:终端设备:双向省电",
                    "alias": "王者荣耀",
                },
            },
        )
        assert mut_bad["saved"] is False
        assert mut_bad["lint"]["error_count"] >= 1
    finally:
        server.shutdown()
        server.server_close()
