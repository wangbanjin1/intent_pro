"""Unit tests for PPT p69 Step 3 (Intent Linking) and Step 4 (Splitting, Assembly & Category 7)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_router import (  # noqa: E402
    DomainAgnosticPreprocessor,
    RawRequest,
    RuleDecisionTreeRouter,
    SessionState,
    compile_rule_bundle,
    update_session_state,
)
from intent_router.models import HistoryIntentRecord, PendingClarification  # noqa: E402

CONFIGS_DIR = ROOT / "configs"


def test_step3_pending_clarification_bare_slot_and_ordinal_reply() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    prep = DomainAgnosticPreprocessor(bundle)

    # Case 1: Pending clarification waiting for resolution/duration -> bare value short reply binds cleanly
    session = SessionState(session_id="s_clar")
    session.history_intents["intent_1"] = HistoryIntentRecord(
        intent_id="intent_1",
        raw_summary="哔哩哔哩视频保障",
        scene_id="scene:video_qos",
        entity_id="ent:哔哩哔哩:视频",
        category_key="video",
        recognized_slots={"time_range": "2026-01-19 09:00-10:00"},
    )
    session.focus.last_intent_id = "intent_1"
    session.focus.ordered_intent_ids = ["intent_1"]
    session.pending_clarification = PendingClarification(
        prompt_text="请问画质和时延要求是多少？",
        target_intent_id="intent_1",
        pending_fields=["resolution", "rtt_ms"],
        candidate_options=[],
    )

    p_reply = prep.process(RawRequest("r2", "s_clar", 2, text="1080P超清，时延不超过60毫秒"), session)
    sub = p_reply.sub_intents[0]
    assert sub.speech_act == "CONFIRM_OR_ANSWER"
    assert sub.history_link.matched_clarification is True
    assert sub.history_link.linked_intent_id == "intent_1"
    assert sub.resolved_entity == "ent:哔哩哔哩:视频"
    assert sub.slots["resolution"].value == 1080
    assert sub.slots["rtt_ms"].value == 60

    # Case 2: Cross-turn sub-service switch triggers scene_switch_fields
    session2 = SessionState(session_id="s_sw")
    session2.history_intents["intent_dy"] = HistoryIntentRecord(
        intent_id="intent_dy",
        raw_summary="抖音看直播",
        scene_id="scene:watch_live_qos",
        entity_id="ent:抖音:看直播",
        category_key="watch_live",
        recognized_slots={"resolution": 1080},
    )
    session2.focus.last_intent_id = "intent_dy"
    session2.focus.ordered_intent_ids = ["intent_dy"]
    p_sw = prep.process(RawRequest("r_sw", "s_sw", 2, text="不对，改成抖音开直播"), session2)
    sub_sw = p_sw.sub_intents[0]
    assert sub_sw.history_link.linked_intent_id == "intent_dy"
    assert "category_key" in sub_sw.operation.changed_fields
    assert sub_sw.resolved_entity == "ent:抖音:开直播"


def test_step4_multi_intent_self_correction_and_category7_watershed() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    prep = DomainAgnosticPreprocessor(bundle)
    router = RuleDecisionTreeRouter(bundle)

    # 1. Multi-intent with shared leading time + same-sentence self-correction + 4K stripped on game
    req_multi = RawRequest(
        "m1",
        "sm1",
        1,
        request_time="2026-02-23 18:00:00",
        text="今晚8点到10点，把抖音开播画质保到720P，不对改成1080P；顺便保下王者抖动≤20ms、画质4K，别开省电",
    )
    out = prep.process(req_multi)
    assert len(out.sub_intents) == 2
    s1, s2 = out.sub_intents
    assert s1.route_after_preprocess == "RULE_MATCHING"
    assert s1.slots["resolution"].value == 1080
    assert len(s1.operation.overridden_slots) == 1
    assert "今晚8点到10点" in s1.shared_conditions
    assert s2.route_after_preprocess == "RULE_MATCHING"
    assert any(u["slot_key"] == "resolution" and u["value"] == 2160 for u in s2.unsupported_params)
    decs = router.route_turn(out)
    assert [d.scene_id for d in decs] == ["scene:openlive_qos", "scene:game_qos"]

    # 2. Memory cue with missing duration (hybrid USER_004_T05 pattern) -> Category 7 undetermined
    req_mem_dur = RawRequest(
        "m2",
        "sm2",
        1,
        request_time="2026-02-20 17:43:00",
        text="今天18:30帮我用腾讯会议开一下保障，720P高清，延迟别超50毫秒，时长就按上次办的那张保障单排。",
    )
    out_mem = prep.process(req_mem_dur)
    assert out_mem.sub_intents[0].route_after_preprocess == "TO_SMALL_MODEL_UNDETERMINED"
    assert any("memory_reference_required" in r for r in out_mem.sub_intents[0].undetermined_reasons)

    # 3. Unknown entity with explicit domain slot -> Category 7 undetermined (needs SLM NER)
    req_unk = RawRequest("m3", "sm3", 1, text="帮我给星际速连把时延压到30ms以内")
    out_unk = prep.process(req_unk)
    assert out_unk.sub_intents[0].route_after_preprocess == "TO_SMALL_MODEL_UNDETERMINED"
    assert "unknown_entity_with_domain_signal" in out_unk.sub_intents[0].undetermined_reasons

    # 4. Residual fee condition -> Category 7 undetermined
    req_fee = RawRequest("m4", "sm4", 1, text="把腾讯会议保到1080P，但如果超过10块钱就别开了")
    out_fee = prep.process(req_fee)
    assert out_fee.sub_intents[0].route_after_preprocess == "TO_SMALL_MODEL_UNDETERMINED"
    assert any("residual_unhandled_condition" in r for r in out_fee.sub_intents[0].undetermined_reasons)
