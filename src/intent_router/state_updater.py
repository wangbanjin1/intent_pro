"""Session state write-back rules (aligned with Doc Sec 1.2 & PPT p68)."""

from __future__ import annotations

import logging

from .models import (
    HistoryIntentRecord,
    PendingClarification,
    PreprocessedSubIntent,
    RuleDecision,
    SessionState,
)
from .rule_compiler import CompiledRuleBundle

logger = logging.getLogger(__name__)


def update_session_state(
    session: SessionState,
    sub_intents: list[PreprocessedSubIntent],
    decisions: list[RuleDecision],
    bundle: CompiledRuleBundle,
) -> SessionState:
    """Apply Sec 1.2 write-back rules so OOD/cancel/clarify never pollute session focus."""
    sub_by_id = {s.sub_intent_id: s for s in sub_intents}

    for dec in decisions:
        sub = sub_by_id.get(dec.sub_intent_id)
        if dec.decision == "DETERMINED_SCENE" and sub is not None:
            session.clarify_streak = 0
            session.ood_streak = 0
            session.pending_clarification = None

            if sub.operation.operation_type == "cancel" and dec.reused_history_intent_id:
                rec = session.history_intents.get(dec.reused_history_intent_id)
                if rec:
                    rec.is_active = False
                if dec.reused_history_intent_id in session.focus.ordered_intent_ids:
                    session.focus.ordered_intent_ids.remove(dec.reused_history_intent_id)
                if session.focus.last_intent_id == dec.reused_history_intent_id:
                    session.focus.last_intent_id = session.focus.ordered_intent_ids[-1] if session.focus.ordered_intent_ids else None
                continue

            iid = dec.reused_history_intent_id or f"intent_t{session.turn}_{sub.sub_intent_id}"
            existing = session.history_intents.get(iid)
            merged_slots = dict(existing.recognized_slots) if existing else {}
            # Clean invalid old slots if entity/category changed
            if existing and sub.resolved_entity and existing.entity_id != sub.resolved_entity:
                merged_slots = {
                    k: v
                    for k, v in merged_slots.items()
                    if k in ("time_range", "duration_min") or bundle.validate_slot_for_entity(sub.resolved_entity, k, v)[0]
                }
            for skey, sl in sub.slots.items():
                merged_slots[skey] = sl.value

            ent_id = sub.resolved_entity or (existing.entity_id if existing else None)
            cat_k = bundle.entities[ent_id]["category_key"] if ent_id and ent_id in bundle.entities else (existing.category_key if existing else None)
            session.history_intents[iid] = HistoryIntentRecord(
                intent_id=iid,
                raw_summary=sub.raw_clause,
                is_active=True,
                is_recognized=True,
                scene_id=dec.scene_id,
                domain_id=dec.domain_id,
                entity_id=ent_id,
                category_key=cat_k,
                recognized_slots=merged_slots,
            )
            session.focus.last_intent_id = iid
            if iid not in session.focus.ordered_intent_ids:
                session.focus.ordered_intent_ids.append(iid)
            if ent_id and ent_id not in session.focus.ordered_entities:
                session.focus.ordered_entities.append(ent_id)

        elif dec.decision == "CLARIFY":
            session.clarify_streak += 1
            session.pending_clarification = PendingClarification(
                prompt_text=f"请确认需要操作的目标任务：{', '.join(dec.clarify_candidates)}",
                target_intent_id=dec.clarify_candidates[0] if len(dec.clarify_candidates) == 1 else None,
                pending_fields=list(dec.clarify_fields),
                candidate_options=list(dec.clarify_candidates),
            )

        elif dec.decision in ("OOD_REJECT", "NON_EXECUTE"):
            # Never pollute session focus or active history intents
            session.ood_streak += 1

    session.turn += 1
    return session
