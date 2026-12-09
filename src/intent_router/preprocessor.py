"""Domain-agnostic Intent Preprocessor (PPT p68-p69) chaining Steps 1 -> 2 -> 3 -> 4 cleanly."""

from __future__ import annotations

import logging
import re
from typing import Any

from .extractor import ElementExtractor, ExtractionResult
from .intent_linker import link_sub_intent_with_history
from .models import (
    ExtractedSlot,
    PreprocessedSubIntent,
    PreprocessOutput,
    RawRequest,
    SessionState,
)
from .normalizer import DataNormalizer, NormalizationResult
from .rule_compiler import CompiledRuleBundle

logger = logging.getLogger(__name__)


class DomainAgnosticPreprocessor:
    """Orchestrates PPT p69 4 steps: DataNormalizer -> ElementExtractor -> IntentLinker -> Split & Assembly."""

    def __init__(self, bundle: CompiledRuleBundle) -> None:
        self.bundle = bundle
        self.normalizer = DataNormalizer(bundle)
        self.extractor = ElementExtractor(bundle)

    def _apply_self_correction(
        self,
        clause: str,
        slots: list[ExtractedSlot],
        distinct_apps: int,
    ) -> tuple[list[ExtractedSlot], list[dict[str, Any]], list[str]]:
        markers = sorted(self.bundle.syntax_base.get("correction_markers", []), key=len, reverse=True)
        m_pos, used_mk = -1, ""
        for mk in markers:
            idx = clause.find(mk)
            if idx >= 0:
                m_pos, used_mk = idx, mk
                break
        if m_pos < 0:
            return slots, [], []
        if distinct_apps >= 2:
            return slots, [], ["ambiguous_self_correction"]

        by_key: dict[str, list[ExtractedSlot]] = {}
        for s in sorted(slots, key=lambda x: x.span[0]):
            by_key.setdefault(s.slot_key, []).append(s)

        kept: list[ExtractedSlot] = []
        overridden: list[dict[str, Any]] = []
        for skey, group in by_key.items():
            before = [s for s in group if s.span[0] < m_pos]
            after = [s for s in group if s.span[0] >= m_pos]
            if before and after:
                kept.append(after[-1])
                for old in before:
                    overridden.append(
                        {"slot_key": skey, "old_value": old.value, "new_value": after[-1].value, "marker": used_mk}
                    )
            else:
                kept.extend(group)
        return kept, overridden, []

    def _split_clauses(
        self,
        full_norm: NormalizationResult,
        full_ext: ExtractionResult,
    ) -> tuple[list[str], str, list[str]]:
        """Step 4.1: Extract leading shared conditions, split independent clauses, detect inter-intent relation."""
        text = full_norm.normalized_text
        if full_norm.input_modality != "natural_language":
            return [text], "independent", []

        shared_conds: list[str] = []
        body = text
        if full_norm.time_matches and full_norm.time_matches[0].span[0] <= 2:
            first_t = full_norm.time_matches[0]
            after = text[first_t.span[1] :].lstrip(" ，,")
            if len(after) >= 4:
                shared_conds.append(first_t.raw_text)
                body = after

        if full_ext.locations:
            first_loc = full_ext.locations[0]
            loc_idx = text.find(first_loc)
            if 0 <= loc_idx <= 12 and f"地点:{first_loc}" not in shared_conds:
                shared_conds.append(f"地点:{first_loc}")

        inter_rel = "independent"
        if any(c.pattern_type == "priority" for c in full_ext.syntax_cues):
            inter_rel = "priority"
        elif any(c.pattern_type == "conditional" for c in full_ext.syntax_cues):
            inter_rel = "conditional"

        splitters = sorted(self.bundle.syntax_base.get("clause_splitters", []), key=len, reverse=True)
        if not splitters:
            raw_parts = [body]
        else:
            pat = "|".join(re.escape(s) for s in splitters)
            raw_parts = re.split(f"(?:{pat})", body)

        clauses: list[str] = []
        for part in raw_parts:
            clean = part.strip(" ，,。！？!?:：")
            if not clean:
                continue
            sub_body = clean
            if ":" in clean or "：" in clean:
                head, tail = re.split(r"[:：]", clean, maxsplit=1)
                head_norm = self.normalizer.normalize(
                    RawRequest("tmp", "tmp", 1, request_time=full_norm.request_time, text=head)
                )
                for tm in head_norm.time_matches:
                    if tm.raw_text not in shared_conds:
                        shared_conds.append(tm.raw_text)
                if len(tail.strip()) >= 6:
                    tail_norm = self.normalizer.normalize(
                        RawRequest("tmp", "tmp", 1, request_time=full_norm.request_time, text=tail)
                    )
                    if tail_norm.alias_matches or tail_norm.abbreviation_matches:
                        sub_body = tail.strip()

            comma_parts = [p.strip(" ，,。！？!?") for p in re.split(r"[，,]", sub_body) if p.strip(" ，,。！？!?")]
            if len(comma_parts) >= 2:
                ent_seg_count = sum(
                    1
                    for cp in comma_parts
                    if (
                        (cn := self.normalizer.normalize(RawRequest("tmp", "tmp", 1, text=cp))).alias_matches
                        or cn.abbreviation_matches
                    )
                )
                if ent_seg_count >= 2:
                    clauses.extend(comma_parts)
                    continue
            clauses.append(clean)

        return (clauses or [body]), inter_rel, shared_conds

    def _assemble_sub_intent(
        self,
        req: RawRequest,
        idx: int,
        clause: str,
        shared_conds: list[str],
        session: SessionState | None,
        domain_hint: str | None,
        reuse_norm_ext: tuple[NormalizationResult, ExtractionResult] | None = None,
    ) -> PreprocessedSubIntent:
        if reuse_norm_ext is not None:
            norm, ext = reuse_norm_ext
        else:
            clause_req = RawRequest(
                request_id=req.request_id,
                session_id=req.session_id,
                turn=req.turn,
                source=req.source,
                request_time=req.request_time,
                text=clause,
            )
            norm = self.normalizer.normalize(clause_req)
            ext = self.extractor.extract(norm)

        candidates: list[str] = []
        resolved_ent: str | None = None
        cat_cands: list[str] = []
        dom_cands: list[str] = []
        for obj in ext.objects:
            for eid in obj.candidate_entity_ids:
                if eid not in candidates:
                    candidates.append(eid)
            if obj.resolved_entity_id and resolved_ent is None:
                resolved_ent = obj.resolved_entity_id
            for ck in obj.category_keys:
                if ck not in cat_cands:
                    cat_cands.append(ck)
            for dk in obj.domain_ids:
                if dk not in dom_cands:
                    dom_cands.append(dk)

        distinct_apps = len({self.bundle.entities[e].get("canonical_app", e) for e in candidates if e in self.bundle.entities})
        if len(cat_cands) == 1 and candidates and resolved_ent is None:
            resolved_ent = candidates[0]
        if domain_hint and not dom_cands:
            dom_cands = [domain_hint]

        kept_slots, overridden, corr_reasons = self._apply_self_correction(clause, list(ext.slots), distinct_apps)
        slot_map: dict[str, ExtractedSlot] = {sl.slot_key: sl for sl in kept_slots}

        sub = PreprocessedSubIntent(
            request_id=req.request_id,
            session_id=req.session_id,
            turn=req.turn,
            source=req.source,
            sub_intent_id=f"sub_{idx}",
            raw_clause=clause,
            normalized_clause=norm.normalized_text,
            entity_candidates=candidates,
            resolved_entity=resolved_ent,
            category_candidates=cat_cands,
            domain_candidates=dom_cands,
            goal_ids=[g.goal_id for g in ext.goals],
            goal_phrases=[g.raw_trigger for g in ext.goals if g.source == "explicit_phrase"],
            slots=slot_map,
            shared_conditions=list(shared_conds),
            condition_logic=ext.condition_logic,
            unsupported_params=list(ext.unsupported_params),
            speech_act=ext.speech_act,
            memory_cues=list(ext.memory_cues),
            undetermined_reasons=list(corr_reasons),
        )
        sub.operation.operation_type = ext.operation_type
        sub.operation.positive_actions = list(ext.positive_actions)
        sub.operation.negation_scopes = list(ext.negation_scopes)
        sub.operation.overridden_slots = overridden
        sub.operation.polarity = ext.polarity

        # Step 3: Multi-turn intent linking
        link_sub_intent_with_history(sub, session, self.bundle)

        # Step 4.4: Watershed A undetermined checks -> Category 7
        self._apply_undetermined_checks(sub, ext)
        return sub

    def _apply_undetermined_checks(self, sub: PreprocessedSubIntent, ext: ExtractionResult) -> None:
        clause = sub.normalized_clause
        res_cues = [kw for kw in self.bundle.syntax_base.get("residual_risk_keywords", []) if kw in clause]
        complex_anaphora = [c["raw"] for c in ext.coreferences if c.get("kind") == "complex_anaphora"]
        has_domain_slot = any(k not in ("time_range", "duration_min") for k in sub.slots)
        has_any_domain_signal = bool(
            sub.entity_candidates or sub.goal_ids or has_domain_slot or sub.history_link.linked_intent_id
        )

        if res_cues and has_any_domain_signal:
            sub.residual_text = ",".join(res_cues)
            sub.undetermined_reasons.append(f"residual_unhandled_condition:{sub.residual_text}")

        if complex_anaphora:
            sub.undetermined_reasons.append(f"complex_anaphora_or_multi_intent:{','.join(complex_anaphora)}")

        if ext.memory_cues:
            missing_entity = not sub.resolved_entity
            missing_metric = not has_domain_slot
            missing_duration_with_cue = ("duration_min" not in sub.slots) and any(
                k in ext.memory_cues for k in ("按上次", "上次办的那张", "老时间", "按平时", "平时工作日")
            )
            if missing_entity or missing_metric or missing_duration_with_cue:
                sub.undetermined_reasons.append(f"memory_reference_required:{','.join(ext.memory_cues)}")

        if (
            not sub.entity_candidates
            and not sub.history_link.linked_intent_id
            and sub.history_link.relation != "pending_disambiguation"
            and (has_domain_slot or sub.goal_ids)
        ):
            sub.undetermined_reasons.append("unknown_entity_with_domain_signal")

        sub.route_after_preprocess = (
            "TO_SMALL_MODEL_UNDETERMINED" if sub.undetermined_reasons else "RULE_MATCHING"
        )

    def process(self, req: RawRequest, session: SessionState | None = None) -> PreprocessOutput:
        """Run complete 4-step PPT p69 preprocessing for natural language or semi-structured input."""
        full_norm = self.normalizer.normalize(req)
        full_ext = self.extractor.extract(full_norm)

        if full_ext.speech_act == "NON_EXECUTE_CONSULT":
            return PreprocessOutput(
                request_id=req.request_id,
                session_id=req.session_id,
                turn=req.turn,
                source=req.source,
                input_modality=full_norm.input_modality,
                raw_text=full_norm.raw_text,
                normalized_text=full_norm.normalized_text,
                speech_act="NON_EXECUTE_CONSULT",
                sub_intents=[],
                parse_errors=list(full_norm.parse_errors),
            )

        clauses, inter_rel, shared_conds = self._split_clauses(full_norm, full_ext)
        reuse_single = (full_norm, full_ext) if len(clauses) == 1 and clauses[0] == full_norm.normalized_text else None
        sub_intents = [
            self._assemble_sub_intent(
                req=req,
                idx=idx + 1,
                clause=cl,
                shared_conds=shared_conds if len(clauses) > 1 or shared_conds else [],
                session=session,
                domain_hint=full_norm.domain_hint,
                reuse_norm_ext=reuse_single if idx == 0 else None,
            )
            for idx, cl in enumerate(clauses)
        ]

        top_speech = sub_intents[0].speech_act if sub_intents else full_ext.speech_act
        return PreprocessOutput(
            request_id=req.request_id,
            session_id=req.session_id,
            turn=req.turn,
            source=req.source,
            input_modality=full_norm.input_modality,
            raw_text=full_norm.raw_text,
            normalized_text=full_norm.normalized_text,
            speech_act=top_speech,
            sub_intents=sub_intents,
            inter_intent_relation=inter_rel,
            parse_errors=list(full_norm.parse_errors),
        )
