"""Runs live Step 1 -> Step 2 -> L1-L5 preview traces with character highlight spans & curated samples."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from ..extractor import ElementExtractor, ExtractionResult
from ..models import RawRequest, SessionState
from ..normalizer import DataNormalizer, NormalizationResult
from ..preprocessor import DomainAgnosticPreprocessor
from ..rule_compiler import CompiledRuleBundle
from ..rule_router import RuleDecisionTreeRouter

logger = logging.getLogger(__name__)


CURATED_BUILTIN_SAMPLES: list[dict[str, Any]] = [
    {
        "id": "hybrid/USER_004_T05_F3_POS",
        "dataset": "hybrid_memory_data",
        "label": "腾讯会议 + 画质/时延 + 记忆线索",
        "source": "src:UE",
        "input_modality": "natural_language",
        "request_time": "2026-02-20 17:43:00",
        "text": "哎我说，今天18:30在客户展区外场有个正式客户远程路演，帮我用腾讯会议开一下保障。画面得清晰不糊，起码720P高清，延迟别超50毫秒，别掉链子啊。时长就按上次办的那张保障单排，赶片呢先这样。",
    },
    {
        "id": "hybrid/USER_004_T06_M2_NEG",
        "dataset": "hybrid_memory_data",
        "label": "B站缩写消歧 + 相对偏移时间",
        "source": "src:UE",
        "input_modality": "natural_language",
        "request_time": "2026-02-21 18:07:00",
        "text": "哎我说，帮我预约一下B站的视频保障，今天大约83分钟后开始，需要一个半小时，在出差酒店房间用，别掉链子啊。",
    },
    {
        "id": "hybrid/USER_004_T04_F2_POS",
        "dataset": "hybrid_memory_data",
        "label": "半结构化输入 + 记忆指代（老时间/老规矩）",
        "source": "src:UE",
        "input_modality": "semi_structured_3gpp_opt1",
        "request_time": "2026-02-19 16:46:00",
        "semi_structured": {
            "Intent ID": "UE_DRAFT_F2_POS",
            "Issuer/Owner": "用户本人（钻石SVIP档）",
            "Intent Priority": "高（日常优先保障）",
            "Intent type": "移动网络体验保障",
            "Intent Description": "申请在指定时段对项目同步会做体验保障",
            "Object": "项目同步会",
            "Constraint": "今晚按平时工作日老时间，老规矩；地点：剪辑室工位",
            "target": "老规矩",
        },
    },
    {
        "id": "cross/S-USER_001-01",
        "dataset": "cross_memory_data",
        "label": "抖音开个直播（量词跳过 + 地点）",
        "source": "src:UE",
        "input_modality": "natural_language",
        "request_time": "2026-09-14 12:15:00",
        "text": "喂，我现在在露天高山滑雪训练基地，今天中午12点半想用抖音开个直播，帮我安排一下网络保障。",
    },
    {
        "id": "intent_pro/T1-1/gena-S-000248",
        "dataset": "intent_pro",
        "label": "咪咕视频 + 口语同义槽位（超清画质）",
        "source": "src:UE",
        "input_modality": "natural_language",
        "request_time": "2026-07-26 00:00:00",
        "text": "明天上午10点到10点半，帮我保障一下咪咕视频，超清画质，时延控制在50ms以内，可以吗？",
    },
    {
        "id": "edge/multi_neg_4k_energy",
        "dataset": "边界用例",
        "label": "多意图 + 自纠错 + 王者4K拦截 + 否定省电",
        "source": "src:UE",
        "input_modality": "natural_language",
        "request_time": "2026-02-23 18:00:00",
        "text": "我在高铁上，别改时长，顺便把DY上行保到720P，不对改成1080P；再保下王者抖动≤20ms、画质4K，别开省电",
    },
    {
        "id": "edge/consult_hypothetical",
        "dataset": "边界用例",
        "label": "假设问句（非执行咨询分流）",
        "source": "src:UE",
        "input_modality": "natural_language",
        "request_time": "2026-02-23 18:00:00",
        "text": "如果给王者荣耀开加速，会多扣流量吗？",
    },
    {
        "id": "edge/energy_saving_domain",
        "dataset": "端网节能域",
        "label": "第二业务域：开启双向省电模式",
        "source": "src:UE",
        "input_modality": "natural_language",
        "request_time": "2026-02-23 22:00:00",
        "text": "晚上帮我把手机端网节能开启深度省电模式，电量低于20%就省电",
    },
    {
        "id": "multiturn/l1_reuse_modify",
        "dataset": "多轮 Step3+L1",
        "label": "多轮复用：改刚才王者保障的抖动上限",
        "source": "src:UE",
        "input_modality": "natural_language",
        "request_time": "2026-02-23 18:05:00",
        "history_turns": [
            {"text": "今晚8点到10点，把抖音开播画质保到720P；顺便保下王者抖动≤20ms"}
        ],
        "text": "刚才那个王者的保障把抖动压到0.015秒以内",
    },
    {
        "id": "multiturn/l1_ambiguous_cancel",
        "dataset": "多轮 Step3+L1",
        "label": "多轮待定位：双活跃任务下模糊取消触发澄清",
        "source": "src:UE",
        "input_modality": "natural_language",
        "request_time": "2026-02-23 18:06:00",
        "history_turns": [
            {"text": "今晚8点到10点，把抖音开播画质保到720P；顺便保下王者抖动≤20ms"}
        ],
        "text": "把那个取消掉",
    },
]


def _collect_highlights(
    text: str,
    norm: NormalizationResult,
    ext: ExtractionResult,
) -> list[dict[str, Any]]:
    """Build non-overlapping highlight spans over normalized_text for UI rendering."""
    raw_spans: list[dict[str, Any]] = []
    for m in norm.alias_matches:
        raw_spans.append({"start": m.span[0], "end": m.span[1], "kind": "entity", "label": f"实体:{m.canonical_name}"})
    for m in norm.abbreviation_matches:
        raw_spans.append({"start": m.span[0], "end": m.span[1], "kind": "abbrev", "label": f"缩写消歧:{m.canonical_name}"})
    for sl in ext.slots:
        if sl.span[1] > sl.span[0]:
            kind = "time" if sl.slot_key in ("time_range", "duration_min") else "slot"
            raw_spans.append({"start": sl.span[0], "end": sl.span[1], "kind": kind, "label": f"{sl.slot_key}:{sl.value}{sl.unit}"})
    for up in ext.unsupported_params:
        raw = str(up.get("raw", ""))
        idx = text.find(raw) if raw else -1
        if idx >= 0:
            raw_spans.append({"start": idx, "end": idx + len(raw), "kind": "unsupported", "label": f"本体拦截:{up.get('reason', '')}"})
    for neg in ext.negation_scopes:
        raw = neg.get("raw", "")
        idx = text.find(raw) if raw else -1
        if idx >= 0:
            raw_spans.append({"start": idx, "end": idx + len(raw), "kind": "negation", "label": f"否定:{neg['negation']}→{neg['action']}"})
    for cue in ext.memory_cues:
        idx = text.find(cue)
        if idx >= 0:
            raw_spans.append({"start": idx, "end": idx + len(cue), "kind": "memory", "label": f"记忆线索:{cue}"})
    for sc in ext.syntax_cues:
        if sc.span[1] > sc.span[0]:
            raw_spans.append({"start": sc.span[0], "end": sc.span[1], "kind": "syntax", "label": f"句法:{sc.pattern_type}"})

    # Prioritize unsupported/entity/abbrev/negation before generic syntax, resolve overlaps cleanly
    prio = {"unsupported": 0, "entity": 1, "abbrev": 2, "negation": 3, "slot": 4, "time": 5, "memory": 6, "syntax": 7}
    raw_spans.sort(key=lambda x: (prio.get(x["kind"], 9), x["start"], -(x["end"] - x["start"])))
    chosen: list[dict[str, Any]] = []
    for sp in raw_spans:
        if sp["start"] < 0 or sp["end"] > len(text) or sp["start"] >= sp["end"]:
            continue
        if any(not (sp["end"] <= c["start"] or sp["start"] >= c["end"]) for c in chosen):
            continue
        chosen.append(sp)
    chosen.sort(key=lambda x: x["start"])
    return chosen


def _build_rule_hits_summary(bundle: CompiledRuleBundle, norm: NormalizationResult, ext: ExtractionResult) -> list[dict[str, str]]:
    """Summarize which YAML rule files were triggered and what they produced."""
    hits: list[dict[str, str]] = []
    if norm.alias_matches or norm.abbreviation_matches:
        doms = sorted({d for o in ext.objects for d in o.domain_ids}) or ["unknown"]
        hits.append(
            {
                "step": "Step 1 · 别名与缩写映射",
                "rule_file": ", ".join(f"domains/{d}/entities.yaml" for d in doms),
                "purpose": "将口语名称/简称映射到标准业务对象 ID 并沿上下文消歧",
                "result": "；".join(
                    f"{o.raw_text}→{o.resolved_entity_id or o.candidate_entity_ids}" for o in ext.objects
                ),
            }
        )
    if norm.numeric_matches:
        hits.append(
            {
                "step": "Step 1 · 数值与单位统一",
                "rule_file": "global/slot_patterns.yaml",
                "purpose": "提取数值指标、比较方向与标准单位换算",
                "result": "；".join(
                    f"{n.raw_text}→{n.slot_key} {n.comparison_op} {n.standard_value}{n.standard_unit}"
                    for n in norm.numeric_matches
                ),
            }
        )
    if ext.goals:
        hits.append(
            {
                "step": "Step 2 · 业务目标提取",
                "rule_file": "domains/*/domain.yaml (goals)",
                "purpose": "匹配目标短语或通过有效指标沿本体反推业务目标",
                "result": "；".join(f"{g.goal_name}({g.source}:{g.raw_trigger})" for g in ext.goals),
            }
        )
    if ext.unsupported_params:
        hits.append(
            {
                "step": "Step 2 · 本体槽位合法性校验",
                "rule_file": "domains/*/domain.yaml (slots & categories)",
                "purpose": "按对象所属大类拦截不支持或越界的参数，避免污染后续匹配",
                "result": "；".join(f"{u['raw']}→剥离({u['reason']})" for u in ext.unsupported_params),
            }
        )
    if ext.negation_scopes or ext.memory_cues or ext.syntax_cues or ext.speech_act != "EXECUTE":
        parts = []
        if ext.negation_scopes:
            parts.append("否定:" + ",".join(f"{n['negation']}→{n['action']}" for n in ext.negation_scopes))
        if ext.memory_cues:
            parts.append("记忆线索:" + ",".join(ext.memory_cues))
        if ext.syntax_cues:
            parts.append("句法:" + ",".join(f"{c.pattern_type}:{c.marker}" for c in ext.syntax_cues))
        if ext.speech_act != "EXECUTE":
            parts.append(f"话语行为:{ext.speech_act}")
        hits.append(
            {
                "step": "Step 2 · 操作/否定/记忆/句法规则",
                "rule_file": "global/syntax_base.yaml",
                "purpose": "识别否定作用域、跨会话记忆指代、多意图切分与非执行咨询分流",
                "result": " ｜ ".join(parts),
            }
        )
    return hits


class WorkbenchTraceRunner:
    """Executes live Step 1, Step 2, and preview L1-L5 traces against the current rule bundle."""

    def __init__(self, bundle: CompiledRuleBundle, extra_samples_path: Path | None = None) -> None:
        self.extra_samples_path = extra_samples_path
        self.update_bundle(bundle)

    def update_bundle(self, bundle: CompiledRuleBundle) -> None:
        self.bundle = bundle
        self.normalizer = DataNormalizer(bundle)
        self.extractor = ElementExtractor(bundle)
        self.preprocessor = DomainAgnosticPreprocessor(bundle)
        self.router = RuleDecisionTreeRouter(bundle)

    def get_samples(self) -> list[dict[str, Any]]:
        samples = list(CURATED_BUILTIN_SAMPLES)
        if self.extra_samples_path and self.extra_samples_path.exists():
            try:
                raw = json.loads(self.extra_samples_path.read_text(encoding="utf-8"))
                seen = {s["id"] for s in samples}
                for item in raw[:6]:
                    sid = str(item.get("sample_id", ""))
                    if sid and sid not in seen and item.get("input_modality") == "natural_language":
                        seen.add(sid)
                        samples.append(
                            {
                                "id": sid,
                                "dataset": sid.split("/")[0],
                                "label": f"审核抽样：{sid.split('/')[-1]}",
                                "source": "src:UE",
                                "input_modality": "natural_language",
                                "request_time": item.get("request_time", "2026-02-23 18:00:00"),
                                "text": item.get("raw_text", ""),
                            }
                        )
            except Exception as exc:
                logger.warning("Failed to load extra review samples: %s", exc)
        return samples

    def run_trace(self, payload: dict[str, Any]) -> dict[str, Any]:
        source = str(payload.get("source") or "src:UE")
        req_time = str(payload.get("request_time") or "2026-02-23 18:00:00")
        modality = str(payload.get("input_modality") or "natural_language")
        semi = payload.get("semi_structured") if modality != "natural_language" else None
        text = str(payload.get("text") or "")

        req = RawRequest(
            request_id="wb-live",
            session_id="wb-session",
            turn=1,
            source=source,
            request_time=req_time,
            text=text,
            semi_structured_3gpp_opt1=semi if isinstance(semi, dict) else None,
        )
        norm = self.normalizer.normalize(req)
        ext = self.extractor.extract(norm)

        # Complete 4-step preprocessing + L1-L5 rule routing (supports optional multi-turn history)
        state = self._build_session_state(payload.get("history_turns"))
        pre_out = self.preprocessor.process(req, state)
        decisions = self.router.route_turn(pre_out)

        # Graph node highlights for visual linkage
        active_nodes: set[str] = {source}
        excluded_nodes: set[str] = set()
        for o in ext.objects:
            for d in o.domain_ids:
                for ck in o.category_keys:
                    active_nodes.add(f"cat:{d}:{ck}")
        for g in ext.goals:
            active_nodes.add(g.goal_id)
        for dec in decisions:
            if dec.scene_id:
                active_nodes.add(dec.scene_id)
            if dec.semantic_handoff:
                for sc in dec.semantic_handoff.candidate_scenes:
                    active_nodes.add(sc)
                for sc in dec.semantic_handoff.excluded_scenes:
                    excluded_nodes.add(sc)
        for ns in ext.negation_scopes:
            excluded_nodes.add(f"neg:{ns['action']}")

        return {
            "bundle_version": self.bundle.version,
            "input": {
                "source": source,
                "input_modality": norm.input_modality,
                "request_time": req_time,
                "raw_text": norm.raw_text,
                "normalized_text": norm.normalized_text,
                "domain_hint": norm.domain_hint,
            },
            "highlights": _collect_highlights(norm.normalized_text, norm, ext),
            "rule_hits": _build_rule_hits_summary(self.bundle, norm, ext),
            "step1_normalizer": norm.to_dict(),
            "step2_extractor": ext.to_dict(),
            "step3_and_step4": {
                "speech_act": pre_out.speech_act,
                "inter_intent_relation": pre_out.inter_intent_relation,
                "session_before": state.to_dict(),
                "sub_intents": [s.to_dict() for s in pre_out.sub_intents],
            },
            "l1_l5_routing": {
                "decisions": [d.to_dict() for d in decisions],
            },
            "graph_highlight": {
                "active_nodes": sorted(active_nodes),
                "excluded_nodes": sorted(excluded_nodes),
            },
        }

    def _build_session_state(self, history_turns: Any) -> SessionState:
        """Optionally replay prior turns so users can live-test multi-turn Step 3 linking & L1 reuse."""
        from ..state_updater import update_session_state

        state = SessionState(session_id="wb-session")
        if not isinstance(history_turns, list):
            return state
        for idx, turn_item in enumerate(history_turns, start=1):
            if not isinstance(turn_item, dict):
                continue
            t_text = str(turn_item.get("text") or "").strip()
            if not t_text:
                continue
            t_req = RawRequest(
                request_id=f"wb-hist-{idx}",
                session_id="wb-session",
                turn=idx,
                source=str(turn_item.get("source") or "src:UE"),
                request_time=str(turn_item.get("request_time") or "2026-02-23 18:00:00"),
                text=t_text,
            )
            p_out = self.preprocessor.process(t_req, state)
            decs = self.router.route_turn(p_out)
            update_session_state(state, p_out.sub_intents, decs, self.bundle)
        return state
