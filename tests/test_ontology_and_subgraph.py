"""Unit tests for Static Business Ontology Graph and Intra-Sentence Subgraph."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_graph import (  # noqa: E402
    DictionaryTrieMatcher,
    SentenceSubgraphBuilder,
    build_static_ontology_graph,
)

WHITELIST_DIR = Path(r"C:\lianjieagent\cross_data_gen\data\whitelist")
HYBRID_DEFAULT = Path(r"C:\lianjieagent\hybrid_memory_data\configs\default.json")
OVERRIDES_JSON = ROOT / "configs" / "ontology_overrides.json"


class TestOntologyAndSubgraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.graph = build_static_ontology_graph(WHITELIST_DIR, HYBRID_DEFAULT, OVERRIDES_JSON)
        cls.matcher = DictionaryTrieMatcher(cls.graph)
        cls.builder = SentenceSubgraphBuilder(cls.graph, cls.matcher)

    def test_ontology_stats_and_game_no_resolution(self) -> None:
        stats = self.graph.stats()
        self.assertGreater(stats["total_nodes"], 50)
        self.assertGreater(stats["total_edges"], 100)
        ok_jit, _ = self.graph.check_metric_valid("ent:王者荣耀:竞技手游", "jitter_ms", 20)
        ok_res, reason = self.graph.check_metric_valid("ent:王者荣耀:竞技手游", "resolution", 2160)
        self.assertTrue(ok_jit)
        self.assertFalse(ok_res)
        self.assertIn("unsupported_metric", reason)

    def test_hybrid_complex_multi_intent_sentence(self) -> None:
        text = "今晚8点到10点，把抖音开播画质保到720P，不对改成1080P；顺便保下王者抖动≤20ms、画质4K，别降档"
        res = self.builder.analyze(text, source="src:UE")
        self.assertEqual(res.speech_act, "execute")
        self.assertEqual(res.route_suggestion, "rule_matching")
        self.assertEqual(len(res.sub_intents), 2)

        sub1, sub2 = res.sub_intents
        self.assertEqual(sub1.resolved_business_id, "openlive")
        self.assertEqual(sub1.metrics.get("resolution"), 1080)
        self.assertEqual(len(sub1.overridden_slots), 1)
        self.assertEqual(sub1.overridden_slots[0]["old_value"], 720)
        self.assertIn("今晚8点到10点", sub1.shared_conditions)

        self.assertEqual(sub2.resolved_business_id, "game")
        self.assertEqual(sub2.metrics.get("jitter_ms"), 20.0)
        self.assertEqual(len(sub2.unsupported_params), 1)
        self.assertEqual(sub2.unsupported_params[0]["metric_key"], "resolution")
        self.assertEqual(sub2.negation_scopes[0]["action"], "降档")
        self.assertIn("scene:downgrade_policy", sub2.excluded_scenes)
        self.assertIn("今晚8点到10点", sub2.shared_conditions)

    def test_session_focus_inheritance_and_dy_disambiguation(self) -> None:
        text = "别改时长，顺便把DY开播画质拉到1080P"
        res = self.builder.analyze(text, source="src:UE", session_focus_entity="ent:抖音:观看直播")
        self.assertEqual(len(res.sub_intents), 2)
        self.assertEqual(res.sub_intents[0].resolved_entity, "ent:抖音:观看直播")
        self.assertEqual(res.sub_intents[0].negation_scopes[0]["action"], "改时长")
        self.assertEqual(res.sub_intents[1].resolved_business_id, "openlive")
        self.assertIn("scene:openlive_qos", res.sub_intents[1].candidate_scenes)

    def test_ambiguous_dy_without_subservice_triggers_undetermined(self) -> None:
        res = self.builder.analyze("帮我保一下DY 1080P", source="src:UE")
        self.assertTrue(res.has_undetermined)
        self.assertEqual(res.route_suggestion, "small_model_undetermined")
        self.assertIn("ambiguous_entity_subservice", res.sub_intents[0].undetermined_reasons)

    def test_ambiguous_self_correction_and_residual_cost_clause(self) -> None:
        res1 = self.builder.analyze("把抖音和腾讯会议都保720P，不对改成1080P", source="src:UE")
        self.assertTrue(res1.has_undetermined)
        self.assertIn("ambiguous_self_correction", res1.sub_intents[0].undetermined_reasons)

        res2 = self.builder.analyze("给王者荣耀加速，但超过10块钱就别开了", source="src:UE")
        self.assertTrue(res2.has_undetermined)
        self.assertEqual(res2.route_suggestion, "small_model_undetermined")

    def test_non_execute_consult_blocked(self) -> None:
        res = self.builder.analyze("如果给王者开加速，会多扣流量吗？", source="src:UE")
        self.assertEqual(res.speech_act, "non_execute_consult")
        self.assertEqual(res.route_suggestion, "non_execute")


if __name__ == "__main__":
    unittest.main()
