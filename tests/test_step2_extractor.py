"""Unit tests for PPT p69 Step 2: ElementExtractor (all 6 extraction operations)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_router import DataNormalizer, ElementExtractor, RawRequest, compile_rule_bundle  # noqa: E402

CONFIGS_DIR = ROOT / "configs"


def test_step2_all_six_operations() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    normalizer = DataNormalizer(bundle)
    extractor = ElementExtractor(bundle)

    # 1. Complex multi-object + self-correction + unsupported 4K stripping + negation + location
    req = RawRequest(
        request_id="e1",
        session_id="s1",
        turn=1,
        request_time="2026-02-23 18:00:00",
        text="我在出差酒店房间，别改时长，顺便把DY上行画质保到720P，不对改成1080P；再保下王者抖动≤20ms、画质4K，别开省电",
    )
    res = extractor.extract(normalizer.normalize(req))
    assert len(res.objects) == 2
    assert res.objects[0].resolved_entity_id == "ent:抖音:开直播"
    assert res.objects[1].resolved_entity_id == "ent:王者荣耀:游戏"
    assert "出差酒店房间" in res.locations
    assert any(u["slot_key"] == "resolution" and u["value"] == 2160 for u in res.unsupported_params)
    assert not any(u["slot_key"] == "resolution" and u["value"] == 1080 for u in res.unsupported_params)
    assert any(s.slot_key == "resolution" and s.value == 1080 for s in res.slots)
    assert "省电" not in res.positive_actions
    assert any(s.slot_key == "jitter_ms" and s.value == 20 for s in res.slots)
    assert {g.goal_id for g in res.goals} >= {"goal:openlive", "goal:game"}
    assert {n["action"] for n in res.negation_scopes} >= {"改时长", "省电"}
    assert res.polarity == "mixed"
    assert any(c.pattern_type == "self_correction" for c in res.syntax_cues)
    assert res.speech_act == "EXECUTE"

    # 2. Colloquial synonym slot ('超清画质' -> 1080p) + goal reverse inference
    req_syn = RawRequest(
        request_id="e2",
        session_id="s2",
        turn=1,
        request_time="2026-07-26 00:00:00",
        text="明天上午10点到10点半，帮我保障一下咪咕视频，超清画质，时延控制在50ms以内",
    )
    res_syn = extractor.extract(normalizer.normalize(req_syn))
    assert any(s.slot_key == "resolution" and s.value == 1080 and s.raw_text == "超清画质" for s in res_syn.slots)
    assert any(g.goal_id == "goal:video" for g in res_syn.goals)

    # 3. Cross-session memory cues & coreference in semi-structured input
    req_mem = RawRequest(
        request_id="e3",
        session_id="s3",
        turn=1,
        request_time="2026-02-19 16:46:00",
        semi_structured_3gpp_opt1={
            "Intent ID": "UE_DRAFT_F2_POS",
            "Issuer/Owner": "用户本人（标准档）",
            "Intent Priority": "普通",
            "Intent type": "移动网络体验保障",
            "Intent Description": "申请在指定时段对项目同步会做体验保障",
            "Object": "项目同步会",
            "Constraint": "今晚按平时工作日老时间；地点：剪辑室工位",
            "target": "老规矩",
        },
    )
    res_mem = extractor.extract(normalizer.normalize(req_mem))
    assert "剪辑室工位" in res_mem.locations
    assert set(res_mem.memory_cues) >= {"老时间", "平时工作日", "老规矩"}
    assert not any(c.pattern_type == "parallel" and c.marker in (";", "；") for c in res_mem.syntax_cues)

    # 4. Non-execute hypothetical consultation speech act
    req_q = RawRequest(request_id="e4", session_id="s4", turn=1, text="如果给王者荣耀开加速，会多扣流量吗？")
    res_q = extractor.extract(normalizer.normalize(req_q))
    assert res_q.speech_act == "NON_EXECUTE_CONSULT"
    assert any(c.pattern_type == "conditional" for c in res_q.syntax_cues)
