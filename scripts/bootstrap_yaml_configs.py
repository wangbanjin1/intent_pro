"""Export existing static_ontology_graph.json into modular multi-domain YAML rule packs."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import yaml

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
GRAPH_JSON = ROOT / "artifacts" / "static_ontology_graph.json"
CONFIGS_DIR = ROOT / "configs"


def _dump_yaml(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=108)
    path.write_text(text, encoding="utf-8")
    logger.info("Wrote %s", path.relative_to(ROOT))


def _build_global_configs(graph: dict[str, Any]) -> None:
    meta = graph.get("metadata", {})
    syn = meta.get("syntax_lexicon", {})

    sources = [
        {"id": n["node_id"], "name": n["name"], "cn": n.get("attrs", {}).get("cn", n["name"])}
        for n in graph["nodes"]
        if n["node_type"] == "Source"
    ]
    _dump_yaml(CONFIGS_DIR / "global" / "sources.yaml", {"version": "1.0", "sources": sources})

    syntax_base = {
        "clause_splitters": syn.get("clause_splitters", []),
        "negation_words": syn.get("negation_words", []),
        "correction_markers": syn.get("correction_markers", []),
        "non_exec_markers": syn.get("non_exec_markers", []),
        "residual_risk_keywords": syn.get("residual_risk_keywords", []),
        "memory_reference_cues": [
            "老样子",
            "老时间",
            "按平时",
            "平时工作日",
            "按上次",
            "上周",
            "前天",
            "昨天那次",
            "顺畅那次",
            "常用的那个",
        ],
        "operation_cues": {
            "cancel": ["取消", "撤销", "停掉", "关掉", "不用保了", "算了不开了", "不要了"],
            "confirm": ["确认开启", "确认", "好的", "可以", "没问题", "就这样", "行"],
            "modify": ["改成", "改为", "换成", "调成", "调整到", "压到", "拉到", "改到", "修改"],
            "supplement": ["补充", "再加上", "顺便", "另外", "加上"],
            "create": ["保障", "保一下", "保下", "申请", "开启", "加速", "优化", "排查", "查一下", "帮我看看"],
        },
        "coreference_cues": {
            "pronouns": ["刚才那个", "上面那个", "之前那个", "那个", "这个", "它", "另一个", "这两个", "两个都要"],
            "ordinals": {"第一个": 0, "第1个": 0, "第二个": 1, "第2个": 1, "第三个": 2, "第3个": 2},
        },
        "filler_stopwords": [
            "帮我", "麻烦", "请问", "一下", "吧", "啊", "呢", "呀", "的", "把", "给",
            "我想", "我要", "需要", "希望", "尽量", "最好", "稍微", "务必", "一定", "千万",
            "顺便", "另外", "再", "也", "都", "就", "和", "跟", "与", "然后", "还有",
        ],
    }
    _dump_yaml(CONFIGS_DIR / "global" / "syntax_base.yaml", syntax_base)

    slot_patterns = {
        "comparison_operators": {
            "le": ["<=", "≤", "不超过", "以内", "以下", "低于", "小于等于", "不高于", "压到", "控制在"],
            "ge": [">=", "≥", "不低于", "以上", "高于", "大于等于", "至少", "拉到", "保到"],
            "eq": ["=", "等于", "设为", "改成", "调成"],
        },
        "time_range_regex": (
            r"(?:今天|明天|今晚|明晚|每日|每天|每周[一二三四五六日天]|"
            r"\d{1,2}月\d{1,2}[日号])?"
            r"(?:上午|下午|晚上|早间|凌晨|中午)?"
            r"\d{1,2}(?:[:时点]\d{0,2}|点半?)?\s*(?:到|至|-|~)\s*"
            r"(?:上午|下午|晚上|早间|凌晨|中午)?"
            r"\d{1,2}(?:[:时点]\d{0,2}|点半?)?"
        ),
        "duration_regex": r"(\d+(?:\.\d+)?)\s*(分钟|小时|个半小时|min|h)",
        "numeric_extractors": [
            {
                "slot_key": "resolution",
                "pattern": r"(?:画质|分辨率|清晰度)?\s*(4k|2k|2160p?|1080p?|720p?|540p?|480p?|360p?|270p?)",
                "unit": "p",
                "value_map": {"4k": 2160, "2k": 1440},
                "default_op": "ge",
            },
            {
                "slot_key": "jitter_ms",
                "pattern": r"抖动[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(ms|毫秒|s|秒)",
                "unit": "ms",
                "unit_scale": {"s": 1000, "秒": 1000, "ms": 1, "毫秒": 1},
                "default_op": "le",
            },
            {
                "slot_key": "rtt_ms",
                "pattern": r"(?:时延|延迟|rtt)[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(ms|毫秒|s|秒)",
                "unit": "ms",
                "unit_scale": {"s": 1000, "秒": 1000, "ms": 1, "毫秒": 1},
                "default_op": "le",
            },
            {
                "slot_key": "bitrate_kbps",
                "pattern": r"(?:码率|带宽)[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(mbps|kbps|m|k)",
                "unit": "kbps",
                "unit_scale": {"mbps": 1000, "m": 1000, "kbps": 1, "k": 1},
                "default_op": "ge",
            },
            {
                "slot_key": "loss_ratio",
                "pattern": r"丢包率?[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(%|％)",
                "unit": "%",
                "unit_scale": {"%": 1, "％": 1},
                "default_op": "le",
            },
        ],
    }
    _dump_yaml(CONFIGS_DIR / "global" / "slot_patterns.yaml", slot_patterns)


def _build_network_assurance_domain(graph: dict[str, Any]) -> None:
    nodes_by_id = {n["node_id"]: n for n in graph["nodes"]}
    edges = graph["edges"]
    meta = graph.get("metadata", {})
    syn = meta.get("syntax_lexicon", {})

    # Categories & Goals
    categories = []
    for n in graph["nodes"]:
        if n["node_type"] == "Category":
            categories.append(
                {
                    "id": n["node_id"],
                    "category_key": n["attrs"].get("business_id", ""),
                    "name": n["name"],
                    "attrs": {k: v for k, v in n["attrs"].items() if k != "business_id"},
                }
            )

    goal_to_metrics: dict[str, list[str]] = {}
    for e in edges:
        if e["rel"] == "MEASURED_BY":
            goal_to_metrics.setdefault(e["src"], []).append(e["dst"])

    goal_phrases_map: dict[str, list[str]] = {
        "openlive": ["直播保障", "推流保障", "保画质", "上行保障", "直播不卡", "开播流畅", "画质拉满"],
        "video": ["视频保障", "追剧保障", "观影流畅", "看剧不卡", "视频不卡", "高清观看"],
        "meeting": ["会议保障", "开会不卡", "汇报顺畅", "语音清晰", "共享屏幕流畅"],
        "game": ["游戏加速", "手游保障", "低时延", "降低抖动", "不跳ping", "排位稳定", "开加速"],
        "cloudgame": ["云游戏保障", "串流流畅", "云游低时延"],
        "voip": ["通话保障", "语音不卡", "视频通话清晰", "不掉线"],
        "download": ["下载加速", "传文件快点", "大文件传输保障", "提速上传"],
        "browsing": ["网页加速", "刷网页流畅", "加载快点"],
    }

    goals = []
    for n in graph["nodes"]:
        if n["node_type"] == "Goal":
            biz = n["attrs"].get("business_id", "")
            goals.append(
                {
                    "id": n["node_id"],
                    "name": n["name"],
                    "category_key": biz,
                    "phrases": goal_phrases_map.get(biz, [n["name"]]),
                    "slot_ids": goal_to_metrics.get(n["node_id"], []),
                }
            )

    slots = []
    for n in graph["nodes"]:
        if n["node_type"] == "Metric":
            a = dict(n.get("attrs", {}))
            slots.append(
                {
                    "id": n["node_id"],
                    "slot_key": a.pop("metric_key", n["name"]),
                    "name": n["name"],
                    "kind": "numeric_metric",
                    "required": bool(a.pop("required", False)),
                    "unit": a.pop("unit", ""),
                    "min_val": a.pop("min_val", None),
                    "max_val": a.pop("max_val", None),
                    "allowed_values": a.pop("allowed_values", None),
                    "synonyms": a.pop("synonyms", {}),
                    "extra": a,
                }
            )

    domain_doc = {
        "domain_id": "network_assurance",
        "name": "移动网络体验保障",
        "enabled": True,
        "intent_type_aliases": ["移动网络体验保障", "体验保障", "网络保障"],
        "positive_actions": list(dict.fromkeys(syn.get("positive_actions", []) + ["提速"])),
        "negatable_actions": syn.get("negatable_actions", []),
        "sub_service_category_map": meta.get("sub_service_business_map", {}),
        "slot_synonyms": meta.get("slot_synonyms", {}),
        "categories": categories,
        "goals": goals,
        "slots": slots,
    }
    _dump_yaml(CONFIGS_DIR / "domains" / "network_assurance" / "domain.yaml", domain_doc)

    # Entities
    entities = []
    for n in graph["nodes"]:
        if n["node_type"] != "Entity":
            continue
        a = n.get("attrs", {})
        entities.append(
            {
                "id": n["node_id"],
                "name": n["name"],
                "canonical_app": a.get("app", n["name"]),
                "sub_service": a.get("sub_service", ""),
                "category_key": a.get("business_id", ""),
                "aliases": a.get("aliases", []),
                "allowed_resolutions": a.get("resolutions", []),
            }
        )
    _dump_yaml(CONFIGS_DIR / "domains" / "network_assurance" / "entities.yaml", {"entities": entities})

    # Scene rules (generic declarative AND/OR/NOT schema)
    scene_sources: dict[str, list[str]] = {}
    scene_excl: dict[str, list[str]] = {}
    for e in edges:
        if e["rel"] == "ALLOWS_SCENE":
            scene_sources.setdefault(e["dst"], []).append(e["src"])
        elif e["rel"] == "EXCLUDES":
            neg_name = nodes_by_id[e["src"]]["name"]
            scene_excl.setdefault(e["dst"], []).append(neg_name)

    scene_rules = []
    for n in graph["nodes"]:
        if n["node_type"] != "Scene":
            continue
        sid = n["node_id"]
        a = n.get("attrs", {})
        biz = a.get("business_id", "")
        is_policy = biz == "policy"
        if is_policy:
            policy_act = "限速" if "throttle" in sid else "降档"
            cond: dict[str, Any] = {
                "all": [
                    {"has_action": policy_act},
                    {"not": {"has_negated_action": policy_act}},
                ]
            }
            target_cats: list[str] = []
            req_goals: list[str] = []
        else:
            goal_id = f"goal:{biz}"
            cond = {
                "all": [
                    {"category_in": [biz]},
                    {
                        "any": [
                            {"has_goal": goal_id},
                            {"has_valid_domain_slot": True},
                            {"has_positive_action": True},
                        ]
                    },
                ]
            }
            target_cats = [biz]
            req_goals = [goal_id]

        scene_rules.append(
            {
                "scene_id": sid,
                "name": n["name"],
                "domain_id": "network_assurance",
                "allowed_sources": sorted(scene_sources.get(sid, [])),
                "target_categories": target_cats,
                "supported_goals": req_goals,
                "required_slots": a.get("required_slots", []),
                "optional_slots": a.get("optional_slots", []),
                "confusable_scenes": a.get("confusable_scenes", []),
                "excluded_by_negations": sorted(scene_excl.get(sid, [])),
                "scene_switch_fields": ["entity", "sub_service", "category_key"],
                "match_condition": cond,
            }
        )
    _dump_yaml(CONFIGS_DIR / "domains" / "network_assurance" / "scene_rules.yaml", {"scenes": scene_rules})

    golden_cases = {
        "cases": [
            {
                "id": "na_rule_multi_closed",
                "text": "今晚8点到10点，把抖音开播画质保到720P，不对改成1080P；顺便保下王者抖动≤20ms、画质4K，别降档",
                "source": "src:UE",
                "expected_sub_decisions": [
                    {"decision": "DETERMINED_SCENE", "scene_id": "scene:openlive_qos"},
                    {"decision": "DETERMINED_SCENE", "scene_id": "scene:game_qos"},
                ],
            },
            {
                "id": "na_ambiguous_multi_scene_to_semantic",
                "text": "帮我给抖音提速一下，卡死了",
                "source": "src:UE",
                "expected_sub_decisions": [
                    {
                        "decision": "TO_SEMANTIC_MATCHING",
                        "unresolved_reason": "multiple_candidate_scenes_supported",
                    }
                ],
            },
            {
                "id": "na_non_exec_consult",
                "text": "如果给王者荣耀开加速，会多扣流量吗？",
                "source": "src:UE",
                "expected_route": "NON_EXECUTE",
            },
            {
                "id": "na_residual_cost_to_slm",
                "text": "把腾讯会议保到1080P，但如果超过10块钱就别开了",
                "source": "src:UE",
                "expected_route": "TO_SMALL_MODEL_UNDETERMINED",
            },
            {
                "id": "na_ood_no_hit_to_semantic",
                "text": "帮我查一下明天北京天气怎么样",
                "source": "src:UE",
                "expected_sub_decisions": [
                    {
                        "decision": "TO_SEMANTIC_MATCHING",
                        "unresolved_reason": "no_scene_rule_matched",
                    }
                ],
            },
            {
                "id": "na_unknown_entity_with_domain_metric_to_slm",
                "text": "把星辰直播Pro的画质保到1080P，时延不超过50ms",
                "source": "src:UE",
                "expected_route": "TO_SMALL_MODEL_UNDETERMINED",
            },
        ]
    }
    _dump_yaml(CONFIGS_DIR / "domains" / "network_assurance" / "golden_cases.yaml", golden_cases)


def _build_fault_diagnosis_domain() -> None:
    """Minimal second domain demonstrating domain-agnostic multi-domain isolation & cross-domain linting."""
    domain_doc = {
        "domain_id": "fault_diagnosis",
        "name": "网络故障排查",
        "enabled": True,
        "intent_type_aliases": ["网络故障排查", "故障排障", "排障"],
        "positive_actions": ["排查", "诊断", "查一下原因", "检测", "报修", "看看怎么回事"],
        "negatable_actions": ["重启基站"],
        "sub_service_category_map": {
            "卡顿排障": "lag_fault",
            "断网排障": "disconnect_fault",
        },
        "slot_synonyms": {},
        "categories": [
            {"id": "cat:lag_fault", "category_key": "lag_fault", "name": "网络卡顿故障", "attrs": {}},
            {"id": "cat:disconnect_fault", "category_key": "disconnect_fault", "name": "无法联网故障", "attrs": {}},
        ],
        "goals": [
            {
                "id": "goal:lag_fault",
                "name": "卡顿原因诊断",
                "category_key": "lag_fault",
                "phrases": ["怎么这么卡", "排查卡顿", "卡顿原因", "老是转圈怎么回事", "为什么一直卡"],
                "slot_ids": ["slot:fault:symptom"],
            },
            {
                "id": "goal:disconnect_fault",
                "name": "断网无信号排查",
                "category_key": "disconnect_fault",
                "phrases": ["连不上网", "完全没信号", "断网了怎么回事", "无法上网排查", "上不了网"],
                "slot_ids": ["slot:fault:symptom"],
            },
        ],
        "slots": [
            {
                "id": "slot:fault:symptom",
                "slot_key": "fault_symptom",
                "name": "fault.symptom",
                "kind": "enum_text",
                "required": True,
                "allowed_values": ["断网", "无信号", "连不上网", "频繁掉线", "严重卡顿"],
                "synonyms": {
                    "断网": {"good_expressions": ["断网了", "上不了网", "连不上网", "完全没网"]},
                    "无信号": {"good_expressions": ["没信号", "无服务", "信号格全空"]},
                    "严重卡顿": {"good_expressions": ["一直转圈", "卡得动不了", "卡顿原因"]},
                },
            }
        ],
    }
    _dump_yaml(CONFIGS_DIR / "domains" / "fault_diagnosis" / "domain.yaml", domain_doc)

    entities_doc = {
        "entities": [
            {
                "id": "ent:5G移动网络:断网排障",
                "name": "5G移动网络·断网排障",
                "canonical_app": "5G移动网络",
                "sub_service": "断网排障",
                "category_key": "disconnect_fault",
                "aliases": ["手机流量", "移动数据", "蜂窝网络", "5G流量"],
                "allowed_resolutions": [],
            },
            {
                "id": "ent:家庭宽带:卡顿排障",
                "name": "家庭宽带·卡顿排障",
                "canonical_app": "家庭宽带",
                "sub_service": "卡顿排障",
                "category_key": "lag_fault",
                "aliases": ["宽带", "家里wifi", "家庭宽带", "光猫"],
                "allowed_resolutions": [],
            },
        ]
    }
    _dump_yaml(CONFIGS_DIR / "domains" / "fault_diagnosis" / "entities.yaml", entities_doc)

    scenes_doc = {
        "scenes": [
            {
                "scene_id": "scene:fault_lag_diag",
                "name": "网络卡顿故障排查",
                "domain_id": "fault_diagnosis",
                "allowed_sources": ["src:UE", "src:NET"],
                "target_categories": ["lag_fault"],
                "supported_goals": ["goal:lag_fault"],
                "required_slots": ["entity", "fault_symptom"],
                "optional_slots": ["time_range", "location"],
                "confusable_scenes": ["scene:fault_disconnect_diag"],
                "excluded_by_negations": [],
                "scene_switch_fields": ["entity", "category_key"],
                "match_condition": {
                    "all": [
                        {"category_in": ["lag_fault"]},
                        {"any": [{"has_goal": "goal:lag_fault"}, {"has_slot": "fault_symptom"}]},
                    ]
                },
            },
            {
                "scene_id": "scene:fault_disconnect_diag",
                "name": "无法联网故障排查",
                "domain_id": "fault_diagnosis",
                "allowed_sources": ["src:UE", "src:NET"],
                "target_categories": ["disconnect_fault"],
                "supported_goals": ["goal:disconnect_fault"],
                "required_slots": ["entity", "fault_symptom"],
                "optional_slots": ["time_range", "location"],
                "confusable_scenes": ["scene:fault_lag_diag"],
                "excluded_by_negations": [],
                "scene_switch_fields": ["entity", "category_key"],
                "match_condition": {
                    "all": [
                        {"category_in": ["disconnect_fault"]},
                        {"any": [{"has_goal": "goal:disconnect_fault"}, {"has_slot": "fault_symptom"}]},
                    ]
                },
            },
        ]
    }
    _dump_yaml(CONFIGS_DIR / "domains" / "fault_diagnosis" / "scene_rules.yaml", scenes_doc)

    golden_doc = {
        "cases": [
            {
                "id": "fd_disconnect_rule_hit",
                "text": "手机流量完全没信号，连不上网，帮我排查一下",
                "source": "src:UE",
                "expected_sub_decisions": [
                    {"decision": "DETERMINED_SCENE", "scene_id": "scene:fault_disconnect_diag"}
                ],
            },
            {
                "id": "fd_lag_rule_hit",
                "text": "家里wifi老是转圈怎么回事，排查卡顿原因",
                "source": "src:UE",
                "expected_sub_decisions": [
                    {"decision": "DETERMINED_SCENE", "scene_id": "scene:fault_lag_diag"}
                ],
            },
        ]
    }
    _dump_yaml(CONFIGS_DIR / "domains" / "fault_diagnosis" / "golden_cases.yaml", golden_doc)


def main() -> None:
    graph = json.loads(GRAPH_JSON.read_text(encoding="utf-8"))
    _build_global_configs(graph)
    _build_network_assurance_domain(graph)
    _build_fault_diagnosis_domain()
    logger.info("Successfully exported multi-domain YAML rule packs to %s", CONFIGS_DIR)


if __name__ == "__main__":
    main()
