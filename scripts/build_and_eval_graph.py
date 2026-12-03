"""Compile Static Business Ontology Graph and evaluate on intent_pro/data/sessions/sessions.jsonl."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_graph import (  # noqa: E402
    DictionaryTrieMatcher,
    SentenceSubgraphBuilder,
    build_static_ontology_graph,
    save_ontology_graph,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

WHITELIST_DIR = Path(r"C:\lianjieagent\cross_data_gen\data\whitelist")
HYBRID_DEFAULT = Path(r"C:\lianjieagent\hybrid_memory_data\configs\default.json")
OVERRIDES_JSON = ROOT / "configs" / "ontology_overrides.json"
OUT_GRAPH_JSON = ROOT / "artifacts" / "static_ontology_graph.json"
SESSIONS_JSONL = ROOT / "data" / "sessions" / "sessions.jsonl"


def eval_on_sessions(builder: SentenceSubgraphBuilder, limit: int = 300) -> dict[str, int | float]:
    """Run real turn-1 evaluation on sessions.jsonl to measure entity/closure coverage."""
    total = 0
    entity_hit = 0
    closed_cnt = 0
    app_exact_match = 0
    with SESSIONS_JSONL.open("r", encoding="utf-8") as f:
        for line in f:
            if total >= limit:
                break
            rec = json.loads(line)
            turns = rec.get("event_sequence", [])
            intents = rec.get("intents", [])
            if not turns or not intents:
                continue
            utt = turns[0]["user"]["utterance"]
            gold_apps = {
                it.get("params", {}).get("application_name", {}).get("value", "")
                for it in intents
            }
            gold_apps.discard("")
            res = builder.analyze(utt, source="src:UE")
            total += 1
            pred_apps = set()
            for sub in res.sub_intents:
                if sub.resolved_entity:
                    pred_apps.add(builder.graph.nodes[sub.resolved_entity].attrs.get("app", ""))
                elif sub.entity_candidates:
                    pred_apps.add(builder.graph.nodes[sub.entity_candidates[0]].attrs.get("app", ""))
            if pred_apps:
                entity_hit += 1
            if gold_apps and (gold_apps & pred_apps):
                app_exact_match += 1
            if not res.has_undetermined and res.route_suggestion == "rule_matching":
                closed_cnt += 1

    return {
        "sampled_sessions": total,
        "entity_hit": entity_hit,
        "entity_hit_rate": round(entity_hit / max(total, 1), 4),
        "app_match_rate": round(app_exact_match / max(total, 1), 4),
        "fully_closed_rate": round(closed_cnt / max(total, 1), 4),
    }


def main() -> None:
    graph = build_static_ontology_graph(WHITELIST_DIR, HYBRID_DEFAULT, OVERRIDES_JSON)
    save_ontology_graph(graph, OUT_GRAPH_JSON)

    matcher = DictionaryTrieMatcher(graph)
    builder = SentenceSubgraphBuilder(graph, matcher)

    demo_text = "今晚8点到10点，把抖音开播画质保到720P，不对改成1080P；顺便保下王者抖动≤20ms、画质4K，别降档"
    demo_res = builder.analyze(demo_text, source="src:UE")
    logger.info("Demo analysis result:\n%s", json.dumps(demo_res.to_dict(), ensure_ascii=False, indent=2))

    if SESSIONS_JSONL.exists():
        metrics = eval_on_sessions(builder, limit=300)
        logger.info("Evaluation on sessions.jsonl (300 turns): %s", metrics)
        (ROOT / "artifacts" / "sessions_eval_summary.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
