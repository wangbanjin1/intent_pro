"""Comprehensive tests for domain-agnostic Tiered Intent Router MVP (PPT p68-p70 + evolution)."""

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
    lint_rule_bundle,
    propose_patches_from_feedback,
    run_golden_regression,
    update_session_state,
    verify_patches_in_sandbox,
)

CONFIGS_DIR = ROOT / "configs"


def test_compile_lint_and_multi_domain_golden_regression() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    assert "network_assurance" in bundle.domains
    assert "energy_saving" in bundle.domains
    assert len(bundle.scenes) == 12  # 11 network_assurance + 1 energy_saving

    lint = lint_rule_bundle(bundle)
    assert lint.passed, f"Unexpected lint errors: {lint.to_dict()}"

    reg = run_golden_regression(bundle)
    assert reg.passed, f"Golden regression failures: {reg.to_dict()}"
    assert reg.total_cases >= 8


def test_linter_catches_cross_domain_alias_collision() -> None:
    bad_patch = [
        {
            "patch_type": "ADD_ALIAS",
            "domain_id": "energy_saving",
            "entity_id": "ent:终端设备:双向省电",
            "alias": "王者荣耀",
        }
    ]
    patched = compile_rule_bundle(CONFIGS_DIR, extra_patches=bad_patch)
    lint = lint_rule_bundle(patched)
    assert not lint.passed
    assert any(i.code == "CROSS_DOMAIN_ALIAS_COLLISION" for i in lint.issues)


def test_3gpp_option1_explicit_and_memory_fuzzy_inputs() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    prep = DomainAgnosticPreprocessor(bundle)
    router = RuleDecisionTreeRouter(bundle)

    # 1. Explicit 3GPP Option 1 -> Rule Matching DETERMINED_SCENE
    explicit_req = RawRequest(
        request_id="req_opt1_ok",
        session_id="s_opt1",
        turn=1,
        source="src:UE",
        semi_structured_3gpp_opt1={
            "Intent ID": "UE_DRAFT_001",
            "Issuer/Owner": "用户本人（钻石SVIP档）",
            "Intent Priority": "高（日常优先保障）",
            "Intent type": "移动网络体验保障",
            "Intent Description": "申请在指定时段对优酷·视频点播做体验保障",
            "Object": "优酷·视频点播",
            "Constraint": "今天 10:00-11:00（约60分钟）；地点：高铁上",
            "target": "1080P超清；时延不超过60毫秒",
        },
    )
    p1 = prep.process(explicit_req)
    assert not p1.parse_errors
    d1 = router.route_turn(p1)
    assert len(d1) == 1
    assert d1[0].decision == "DETERMINED_SCENE"
    assert d1[0].scene_id == "scene:video_qos"

    # 2. Fuzzy memory-dependent 3GPP Option 1 (like USER_003_T01_F2_POS) -> TO_SMALL_MODEL_UNDETERMINED with memory cues
    fuzzy_req = RawRequest(
        request_id="req_opt1_mem",
        session_id="s_opt1_mem",
        turn=1,
        source="src:UE",
        semi_structured_3gpp_opt1={
            "Intent ID": "UE_DRAFT_F2_POS",
            "Issuer/Owner": "用户本人（钻石SVIP档）",
            "Intent Priority": "高（日常优先保障）",
            "Intent type": "移动网络体验保障",
            "Intent Description": "申请在指定时段对追剧软件做体验保障",
            "Object": "追剧软件",
            "Constraint": "今天按平时工作日老时间；地点：高铁上",
            "target": "按平时老样子规格",
        },
    )
    p2 = prep.process(fuzzy_req)
    assert not p2.parse_errors
    d2 = router.route_turn(p2)
    assert d2[0].decision == "TO_SMALL_MODEL_UNDETERMINED"
    assert any("memory_reference_required" in r for r in p2.sub_intents[0].undetermined_reasons)


def test_multiturn_l1_reuse_switch_and_clarify_with_state_writeback() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    prep = DomainAgnosticPreprocessor(bundle)
    router = RuleDecisionTreeRouter(bundle)
    session = SessionState(session_id="s_mt")

    # Turn 1: establish two active intents (openlive + game)
    req1 = RawRequest(
        request_id="r1",
        session_id="s_mt",
        turn=1,
        source="src:UE",
        text="今晚8点到10点，把抖音开播画质保到720P；顺便保下王者抖动≤20ms",
    )
    p1 = prep.process(req1, session)
    d1 = router.route_turn(p1)
    assert [d.scene_id for d in d1] == ["scene:openlive_qos", "scene:game_qos"]
    update_session_state(session, p1.sub_intents, d1, bundle)
    assert len(session.history_intents) == 2

    # Turn 2: L1 Reuse (modify parameter on last active intent without switching scene)
    req2 = RawRequest(
        request_id="r2",
        session_id="s_mt",
        turn=2,
        source="src:UE",
        text="刚才那个王者的保障把抖动压到0.015秒以内",
    )
    p2 = prep.process(req2, session)
    d2 = router.route_turn(p2)
    assert d2[0].decision == "DETERMINED_SCENE"
    assert d2[0].scene_id == "scene:game_qos"
    assert d2[0].reused_history_intent_id is not None
    assert d2[0].traces[0].layer == "L1_HISTORY_REUSE"
    assert d2[0].traces[0].status == "short_circuit"
    assert p2.sub_intents[0].slots["jitter_ms"].value == 15
    update_session_state(session, p2.sub_intents, d2, bundle)

    # Turn 3: L1 Clarify (ambiguous cancel across 2 active intents)
    req3 = RawRequest(
        request_id="r3",
        session_id="s_mt",
        turn=3,
        source="src:UE",
        text="把那个取消掉",
    )
    p3 = prep.process(req3, session)
    d3 = router.route_turn(p3)
    assert d3[0].decision == "CLARIFY"
    assert len(d3[0].clarify_candidates) == 2
    update_session_state(session, p3.sub_intents, d3, bundle)
    assert session.clarify_streak == 1
    assert session.pending_clarification is not None

    # Turn 4: OOD must not pollute session focus
    focus_before = list(session.focus.ordered_intent_ids)
    req4 = RawRequest(request_id="r4", session_id="s_mt", turn=4, source="src:UE", text="如果开加速会多扣钱吗？")
    p4 = prep.process(req4, session)
    d4 = router.route_turn(p4)
    assert d4[0].decision == "NON_EXECUTE"
    update_session_state(session, p4.sub_intents, d4, bundle)
    assert session.focus.ordered_intent_ids == focus_before
    assert session.ood_streak == 1


def test_source_filter_l2_and_negation_exclusion_l5() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    prep = DomainAgnosticPreprocessor(bundle)
    router = RuleDecisionTreeRouter(bundle)

    # AF cannot access browsing_qos (only UE and NET allowed) -> L3 empty -> Semantic or OOD
    req_af = RawRequest("r_af", "s_af", 1, source="src:AF", text="给Chrome网页浏览加速一下")
    d_af = router.route_turn(prep.process(req_af))
    assert d_af[0].decision == "TO_SEMANTIC_MATCHING"
    assert "scene:browsing_qos" not in d_af[0].semantic_handoff.allowed_scenes

    # Negation excludes throttle_policy cleanly
    req_neg = RawRequest("r_neg", "s_neg", 1, source="src:AF", text="不要对抖音开播限速，保到1080P")
    d_neg = router.route_turn(prep.process(req_neg))
    assert d_neg[0].decision == "DETERMINED_SCENE"
    assert d_neg[0].scene_id == "scene:openlive_qos"


def test_self_evolution_proposer_and_sandbox_validation() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    feedback = [
        {"surface_alias": "抖播", "resolved_entity_id": "ent:抖音:开直播"},
        {"surface_alias": "抖播", "resolved_entity_id": "ent:抖音:开直播"},
        {"goal_phrase": "直播稳住", "goal_id": "goal:openlive"},
        {"goal_phrase": "直播稳住", "goal_id": "goal:openlive"},
        {"new_scene_cluster": "package_upgrade_consult"},
        {"new_scene_cluster": "package_upgrade_consult"},
    ]
    patches = propose_patches_from_feedback(feedback, bundle, min_freq=2)
    types = {p["patch_type"] for p in patches}
    assert types == {"ADD_ALIAS", "ADD_GOAL_PHRASE", "NEW_SCENE_DRAFT"}

    eval_cases = [
        {"text": "今晚8点把抖播画质拉到1080P", "expected_scene_id": "scene:openlive_qos"},
        {"text": "帮我让抖播直播稳住", "expected_scene_id": "scene:openlive_qos"},
    ]
    report = verify_patches_in_sandbox(CONFIGS_DIR, patches, eval_utterances=eval_cases)
    assert report.approved, f"Sandbox validation failed: {report.to_dict()}"
    assert report.feedback_resolved_before == 0
    assert report.feedback_resolved_after == 2
