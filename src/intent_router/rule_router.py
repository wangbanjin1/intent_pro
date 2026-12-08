"""100% Domain-Agnostic L1-L5 Rule Matching Engine (PPT p70) with generic AND/OR/NOT evaluator."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .models import (
    LayerTrace,
    PreprocessedSubIntent,
    PreprocessOutput,
    RuleDecision,
    SemanticHandoffPackage,
)
from .rule_compiler import CompiledRuleBundle

logger = logging.getLogger(__name__)


def evaluate_condition(
    expr: dict[str, Any],
    sub: PreprocessedSubIntent,
    bundle: CompiledRuleBundle,
) -> bool:
    """Evaluate a generic declarative AND / OR / NOT condition tree over a sub-intent."""
    if not expr:
        return True
    if "all" in expr:
        return all(evaluate_condition(item, sub, bundle) for item in expr["all"])
    if "any" in expr:
        return any(evaluate_condition(item, sub, bundle) for item in expr["any"])
    if "not" in expr:
        return not evaluate_condition(expr["not"], sub, bundle)

    if "category_in" in expr:
        return bool(set(sub.category_candidates) & set(expr["category_in"]))
    if "has_goal" in expr:
        return expr["has_goal"] in sub.goal_ids
    if "has_slot" in expr:
        return expr["has_slot"] in sub.slots
    if "has_valid_domain_slot" in expr:
        has_dom = any(k not in ("time_range", "duration_min") for k in sub.slots)
        return has_dom is bool(expr["has_valid_domain_slot"])
    if "has_positive_action" in expr:
        return bool(sub.operation.positive_actions) is bool(expr["has_positive_action"])
    if "has_action" in expr:
        act = expr["has_action"]
        return act in sub.operation.positive_actions or act in sub.normalized_clause
    if "has_negated_action" in expr:
        neg_acts = {ns["action"] for ns in sub.operation.negation_scopes}
        return expr["has_negated_action"] in neg_acts
    return False


class RuleDecisionTreeRouter:
    """Executes PPT p70 L1-L5 tiered decision tree without any domain-specific hardcoding."""

    def __init__(
        self,
        bundle: CompiledRuleBundle,
        unresolved_log_path: Path | None = None,
    ) -> None:
        self.bundle = bundle
        self.unresolved_log_path = unresolved_log_path

    def _build_handoff(
        self,
        sub: PreprocessedSubIntent,
        allowed_scenes: list[str],
        cand_scenes: list[str],
        excluded_scenes: list[str],
        evidence: list[str],
        reason: str,
    ) -> SemanticHandoffPackage:
        return SemanticHandoffPackage(
            preprocess_summary={
                "source": sub.source,
                "raw_clause": sub.raw_clause,
                "normalized_clause": sub.normalized_clause,
                "entity_candidates": sub.entity_candidates,
                "resolved_entity": sub.resolved_entity,
                "category_candidates": sub.category_candidates,
                "goal_ids": sub.goal_ids,
                "slots": {k: v.to_dict() for k, v in sub.slots.items()},
                "negation_scopes": sub.operation.negation_scopes,
                "history_link": sub.history_link.to_dict(),
            },
            allowed_scenes=allowed_scenes,
            rule_candidate_scenes=cand_scenes,
            excluded_scenes=excluded_scenes,
            rule_evidence=evidence,
            unresolved_reason=reason,
        )

    def _log_unresolved(self, sub: PreprocessedSubIntent, decision: RuleDecision) -> None:
        if not self.unresolved_log_path:
            return
        self.unresolved_log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "bundle_version": self.bundle.version,
            "request_id": sub.request_id,
            "sub_intent_id": sub.sub_intent_id,
            "raw_clause": sub.raw_clause,
            "decision": decision.decision,
            "undetermined_reasons": sub.undetermined_reasons,
            "unresolved_reason": decision.semantic_handoff.unresolved_reason if decision.semantic_handoff else "",
            "entity_candidates": sub.entity_candidates,
            "goal_ids": sub.goal_ids,
            "slots": list(sub.slots.keys()),
        }
        with self.unresolved_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def route_sub_intent(self, sub: PreprocessedSubIntent) -> RuleDecision:
        """Route one preprocessed sub-intent through Watershed A -> L1 -> L2 -> L3 -> L4 -> L5."""
        if sub.route_after_preprocess == "TO_SMALL_MODEL_UNDETERMINED":
            dec = RuleDecision(
                sub_intent_id=sub.sub_intent_id,
                decision="TO_SMALL_MODEL_UNDETERMINED",
                reject_reason="; ".join(sub.undetermined_reasons),
            )
            self._log_unresolved(sub, dec)
            return dec

        traces: list[LayerTrace] = []
        allowed = sorted(self.bundle.allowed_scenes_for_source(sub.source))

        # --- L1: Historical Scene Reuse Judgment (PPT p70) ---
        hl = sub.history_link
        if hl.relation == "pending_disambiguation" and sub.operation.operation_type in ("modify", "cancel"):
            traces.append(LayerTrace("L1_HISTORY_REUSE", "short_circuit", hl.candidate_intent_ids, [], "历史任务指向不唯一，直接澄清协商"))
            return RuleDecision(
                sub_intent_id=sub.sub_intent_id,
                decision="CLARIFY",
                clarify_candidates=list(hl.candidate_intent_ids),
                clarify_fields=["history_intent_id"],
                traces=traces,
            )

        if hl.relation == "continue" and hl.confirmed_scene_id and hl.confirmed_scene_id in allowed:
            sc_cfg = self.bundle.scenes.get(hl.confirmed_scene_id, {})
            switch_fields = set(sc_cfg.get("scene_switch_fields", []))
            switched = bool(set(sub.operation.changed_fields) & switch_fields)
            if not switched:
                traces.append(
                    LayerTrace(
                        "L1_HISTORY_REUSE",
                        "short_circuit",
                        [hl.confirmed_scene_id],
                        [hl.confirmed_scene_id],
                        f"沿用历史已确认场景（变更字段 {sub.operation.changed_fields} 不触发切场景）",
                    )
                )
                return RuleDecision(
                    sub_intent_id=sub.sub_intent_id,
                    decision="DETERMINED_SCENE",
                    scene_id=hl.confirmed_scene_id,
                    domain_id=sc_cfg.get("domain_id"),
                    reused_history_intent_id=hl.linked_intent_id,
                    traces=traces,
                )
            traces.append(LayerTrace("L1_HISTORY_REUSE", "pass", [hl.confirmed_scene_id], [], "变更触发切场景，需重新匹配"))
        else:
            traces.append(LayerTrace("L1_HISTORY_REUSE", "pass", [], [], "新增诉求或历史未确认，需重新匹配"))

        # --- L2: Filter Candidate Scenes by Source ---
        traces.append(LayerTrace("L2_SOURCE_FILTER", "pass" if allowed else "conflict", [], allowed, f"来源 {sub.source} 允许 {len(allowed)} 个场景"))
        if not allowed:
            return RuleDecision(sub_intent_id=sub.sub_intent_id, decision="OOD_REJECT", reject_reason=f"source_no_allowed_scenes:{sub.source}", traces=traces)

        # --- L3: Recall Candidate Rules by Entity / Category ---
        c3: list[str] = []
        for sid in allowed:
            sc = self.bundle.scenes[sid]
            t_cats = set(sc.get("target_categories", []))
            if t_cats and (t_cats & set(sub.category_candidates)):
                c3.append(sid)
            elif not t_cats and evaluate_condition(sc.get("match_condition", {}), sub, self.bundle):
                c3.append(sid)

        traces.append(LayerTrace("L3_OBJECT_RECALL", "pass" if c3 else "unresolved", allowed, c3, f"按业务对象/大类召回 {len(c3)} 个候选"))
        if not c3:
            handoff = self._build_handoff(sub, allowed, [], [], ["L3规则候选为空"], "no_scene_rule_matched")
            dec = RuleDecision(sub_intent_id=sub.sub_intent_id, decision="TO_SEMANTIC_MATCHING", semantic_handoff=handoff, traces=traces)
            self._log_unresolved(sub, dec)
            return dec

        # --- L4: Match Business Object & Goal ---
        has_domain_slot = any(k not in ("time_range", "duration_min") for k in sub.slots)
        c4: list[str] = []
        for sid in c3:
            sc = self.bundle.scenes[sid]
            supp_goals = set(sc.get("supported_goals", []))
            goal_hit = bool(supp_goals & set(sub.goal_ids))
            if goal_hit or has_domain_slot or bool(sub.operation.positive_actions) or not supp_goals:
                c4.append(sid)

        traces.append(LayerTrace("L4_GOAL_MATCH", "pass" if c4 else "unresolved", c3, c4, f"目标与槽位匹配后保留 {len(c4)} 个候选"))
        if not c4:
            # Pure invalid param with zero valid slot/goal -> OOD reject; otherwise handoff to semantic matching
            if sub.unsupported_params and not sub.slots and not sub.goal_ids:
                return RuleDecision(
                    sub_intent_id=sub.sub_intent_id,
                    decision="OOD_REJECT",
                    reject_reason=f"unsupported_only_params:{sub.unsupported_params[0]['reason']}",
                    traces=traces,
                )
            handoff = self._build_handoff(sub, allowed, c3, [], ["对象已命中但目标判别未命中"], "entity_hit_goal_unmatched")
            dec = RuleDecision(sub_intent_id=sub.sub_intent_id, decision="TO_SEMANTIC_MATCHING", semantic_handoff=handoff, traces=traces)
            self._log_unresolved(sub, dec)
            return dec

        # --- L5: Validate Conditions (AND/OR/NOT) & Negation Scope Exclusion ---
        neg_acts = [ns["action"] for ns in sub.operation.negation_scopes]
        excluded = sorted(self.bundle.scenes_excluded_by_negations(neg_acts))
        c5: list[str] = []
        for sid in c4:
            if sid in excluded:
                continue
            sc = self.bundle.scenes[sid]
            if evaluate_condition(sc.get("match_condition", {}), sub, self.bundle):
                c5.append(sid)

        if len(c5) == 1:
            chosen = c5[0]
            traces.append(LayerTrace("L5_CONDITION_NEGATION", "short_circuit", c4, c5, f"唯一命中 {chosen}，否定排除 {excluded}"))
            return RuleDecision(
                sub_intent_id=sub.sub_intent_id,
                decision="DETERMINED_SCENE",
                scene_id=chosen,
                domain_id=self.bundle.scenes[chosen].get("domain_id"),
                traces=traces,
            )
        if len(c5) >= 2:
            traces.append(LayerTrace("L5_CONDITION_NEGATION", "unresolved", c4, c5, f"多个候选场景均有规则支持：{c5}"))
            handoff = self._build_handoff(
                sub,
                allowed,
                c5,
                excluded,
                [f"多候选规则同时支持:{c5}"],
                "multiple_candidate_scenes_supported",
            )
            dec = RuleDecision(sub_intent_id=sub.sub_intent_id, decision="TO_SEMANTIC_MATCHING", semantic_handoff=handoff, traces=traces)
            self._log_unresolved(sub, dec)
            return dec

        traces.append(LayerTrace("L5_CONDITION_NEGATION", "conflict", c4, [], f"候选被条件或否定范围 {excluded} 全部排除"))
        return RuleDecision(
            sub_intent_id=sub.sub_intent_id,
            decision="OOD_REJECT",
            reject_reason=f"all_candidates_excluded_or_conflict:{excluded}",
            traces=traces,
        )

    def route_turn(self, prep: PreprocessOutput) -> list[RuleDecision]:
        """Route every sub-intent produced for a turn."""
        if prep.speech_act == "NON_EXECUTE_CONSULT":
            return [RuleDecision(sub_intent_id="sub_0", decision="NON_EXECUTE", reject_reason="non_execute_consult")]
        return [self.route_sub_intent(sub) for sub in prep.sub_intents]
