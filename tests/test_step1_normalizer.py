"""Unit tests for PPT p69 Step 1: DataNormalizer (5 operations + 3GPP Option 1)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_router import DataNormalizer, RawRequest, compile_rule_bundle, parse_cn_or_arabic_number  # noqa: E402

CONFIGS_DIR = ROOT / "configs"


def test_cn_and_arabic_number_parser() -> None:
    assert parse_cn_or_arabic_number("七") == 7.0
    assert parse_cn_or_arabic_number("十一") == 11.0
    assert parse_cn_or_arabic_number("三十五") == 35.0
    assert parse_cn_or_arabic_number("一个半") == 1.5
    assert parse_cn_or_arabic_number("半") == 0.5
    assert parse_cn_or_arabic_number("83") == 83.0


def test_step1_all_five_operations() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    norm = DataNormalizer(bundle)

    # 1. Fullwidth NFKC + abbreviation + context disambiguation + unit conversion + Chinese spoken clock
    req = RawRequest(
        request_id="t1",
        session_id="s1",
        turn=1,
        source="src:UE",
        request_time="2026-02-23 18:00:00",
        text="今晚七点半到九点，把ＤＹ上行画质拉到７２０Ｐ，抖动压到0.02秒以内",
    )
    res = norm.normalize(req)
    assert "DY" in res.normalized_text and "720P" in res.normalized_text
    assert len(res.abbreviation_matches) == 1
    assert res.abbreviation_matches[0].resolved_entity_id == "ent:抖音:开直播"
    assert any(m.slot_key == "resolution" and m.standard_value == 720 for m in res.numeric_matches)
    assert any(m.slot_key == "jitter_ms" and m.standard_value == 20 and m.standard_unit == "ms" for m in res.numeric_matches)
    assert len(res.time_matches) == 1
    t = res.time_matches[0]
    assert t.target_date == "2026-02-23"
    assert t.start_time == "19:30" and t.end_time == "21:00" and t.duration_min == 90

    # 2. Relative offset + Chinese duration anchored to request_time
    req_rel = RawRequest(
        request_id="t2",
        session_id="s2",
        turn=1,
        source="src:UE",
        request_time="2026-02-21 18:07:00",
        text="帮我预约一下B站的视频保障，今天大约83分钟后开始，需要一个半小时",
    )
    res_rel = norm.normalize(req_rel)
    assert res_rel.abbreviation_matches
    assert res_rel.abbreviation_matches[0].resolved_entity_id in ("ent:哔哩哔哩:视频", "ent:B站:视频点播")
    assert len(res_rel.time_matches) == 1

    # 2b. Colloquial quantifier-inserted verb-object sub-service ('开个直播')
    req_q = RawRequest(
        request_id="t2b",
        session_id="s2b",
        turn=1,
        request_time="2026年09月14日12时15分",
        text="今天中午12点半想用抖音开个直播，帮我安排一下网络保障。",
    )
    res_q = norm.normalize(req_q)
    assert res_q.alias_matches and res_q.alias_matches[0].resolved_entity_id == "ent:抖音:开直播"
    tr = res_rel.time_matches[0]
    assert tr.expr_type == "relative_offset_plus_duration"
    assert tr.target_date == "2026-02-21"
    assert tr.start_time == "19:30" and tr.end_time == "21:00" and tr.duration_min == 90

    # 3. ASCII word boundary protection: 'body' must not trigger 'dy'
    req_bound = RawRequest(request_id="t3", session_id="s3", turn=1, text="check everybody network status")
    res_bound = norm.normalize(req_bound)
    assert not res_bound.alias_matches and not res_bound.abbreviation_matches

    # 4. 3GPP Option 1 8-key validation & field normalization
    req_opt1 = RawRequest(
        request_id="t4",
        session_id="s4",
        turn=1,
        request_time="2026-02-23 08:54:00",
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
    res_opt1 = norm.normalize(req_opt1)
    assert not res_opt1.parse_errors
    assert res_opt1.domain_hint == "network_assurance"
    assert res_opt1.time_matches[0].start_time == "10:00" and res_opt1.time_matches[0].end_time == "11:00"
