"""Multi-turn intent linking (PPT p69 Step 3): clarification binding, coreference, and slot diff."""

from __future__ import annotations

import logging
from typing import Any

from .models import (
    HistoryIntentRecord,
    HistoryLinkInfo,
    PreprocessedSubIntent,
    SessionState,
)
from .rule_compiler import CompiledRuleBundle

logger = logging.getLogger(__name__)


def _detect_operation_type(text: str, bundle: CompiledRuleBundle) -> str:
    cues = bundle.syntax_base.get("operation_cues", {})
    for op_name in ("cancel", "modify", "confirm", "supplement", "create"):
        for kw in cues.get(op_name, []):
            if kw in text:
                # Guard short confirm words against colliding with longer create/modify clauses
                if op_name == "confirm" and len(text) > 12:
                    continue
                return op_name
    return "create"


def _resolve_ordinal_or_pronoun(
    clause: str,
    session: SessionState,
    bundle: CompiledRuleBundle,
) -> tuple[str | None, list[str], bool]:
    """Return (matched_intent_id, candidate_ids, has_coref_cue)."""
    coref = bundle.syntax_base.get("coreference_cues", {})
    active_ordered = [
        iid
        for iid in session.focus.ordered_intent_ids
        if iid in session.history_intents and session.history_intents[iid].is_active
    ]
    if not active_ordered:
        active_ordered = [iid for iid, rec in session.history_intents.items() if rec.is_active]

    for word, idx in (coref.get("ordinals") or {}).items():
        if word in clause:
            if 0 <= idx < len(active_ordered):
                return active_ordered[idx], [active_ordered[idx]], True
            return None, active_ordered, True

    for pron in coref.get("pronouns", []):
        if pron in clause:
            if pron in ("刚才那个", "上面那个", "之前那个", "它") and session.focus.last_intent_id:
                last_id = session.focus.last_intent_id
                if last_id in session.history_intents and session.history_intents[last_id].is_active:
                    return last_id, [last_id], True
            if len(active_ordered) == 1:
                return active_ordered[0], [active_ordered[0]], True
            return None, active_ordered, True

    return None, active_ordered, False


def _match_history_by_entity(
    sub: PreprocessedSubIntent,
    session: SessionState,
) -> list[HistoryIntentRecord]:
    if not sub.entity_candidates:
        return []
    cand_set = set(sub.entity_candidates)
    matched: list[HistoryIntentRecord] = []
    for rec in session.history_intents.values():
        if not rec.is_active:
            continue
        if rec.entity_id and rec.entity_id in cand_set:
            matched.append(rec)
    return matched


def _compute_slot_diff(
    sub: PreprocessedSubIntent,
    hist: HistoryIntentRecord,
    bundle: CompiledRuleBundle,
) -> tuple[list[str], list[dict[str, Any]]]:
    changed_fields: list[str] = []
    diffs: list[dict[str, Any]] = []

    if sub.resolved_entity and hist.entity_id and sub.resolved_entity != hist.entity_id:
        changed_fields.append("entity")
        diffs.append({"field": "entity", "old": hist.entity_id, "new": sub.resolved_entity, "mode": "replace"})
        new_ent = bundle.entities.get(sub.resolved_entity, {})
        if new_ent.get("category_key") and new_ent.get("category_key") != hist.category_key:
            changed_fields.append("category_key")
        if new_ent.get("sub_service"):
            changed_fields.append("sub_service")

    for skey, sl in sub.slots.items():
        old_val = hist.recognized_slots.get(skey)
        if old_val != sl.value:
            changed_fields.append(skey)
            diffs.append({"field": skey, "old": old_val, "new": sl.value, "mode": "replace" if old_val is not None else "add"})

    return list(dict.fromkeys(changed_fields)), diffs


def link_sub_intent_with_history(
    sub: PreprocessedSubIntent,
    session: SessionState | None,
    bundle: CompiledRuleBundle,
) -> None:
    """Populate HistoryLinkInfo and OperationChangeInfo on sub in place."""
    op_type = _detect_operation_type(sub.normalized_clause, bundle)
    sub.operation.operation_type = op_type
    if not session or not session.history_intents:
        return

    # 1. Pending clarification short reply binding
    if session.pending_clarification:
        pc = session.pending_clarification
        target_rec = session.history_intents.get(pc.target_intent_id or "")
        # Short reply matching one of candidate options or answering pending fields
        opt_hit = next((opt for opt in pc.candidate_options if opt in sub.normalized_clause), None)
        if opt_hit or (op_type in ("confirm", "modify", "supplement") and target_rec):
            if target_rec:
                sub.speech_act = "CONFIRM_OR_ANSWER"
                changed, diffs = _compute_slot_diff(sub, target_rec, bundle)
                sub.operation.changed_fields = changed
                sub.operation.slot_changes = diffs
                sub.history_link = HistoryLinkInfo(
                    relation="continue",
                    linked_intent_id=target_rec.intent_id,
                    candidate_intent_ids=[target_rec.intent_id],
                    confirmed_scene_id=target_rec.scene_id,
                    history_status="active" if target_rec.is_active else "inactive",
                    known_slots=dict(target_rec.recognized_slots),
                    matched_clarification=True,
                )
                if not sub.resolved_entity and target_rec.entity_id:
                    sub.resolved_entity = target_rec.entity_id
                    sub.entity_candidates = [target_rec.entity_id]
                return

    # 2. Explicit entity match against active history intents
    ent_matches = _match_history_by_entity(sub, session)
    if len(ent_matches) == 1 and op_type in ("modify", "cancel", "confirm", "supplement"):
        rec = ent_matches[0]
        changed, diffs = _compute_slot_diff(sub, rec, bundle)
        sub.operation.changed_fields = changed
        sub.operation.slot_changes = diffs
        sub.history_link = HistoryLinkInfo(
            relation="continue",
            linked_intent_id=rec.intent_id,
            candidate_intent_ids=[rec.intent_id],
            confirmed_scene_id=rec.scene_id,
            history_status="active",
            known_slots=dict(rec.recognized_slots),
        )
        return

    # 3. Pronoun / ordinal coreference or bare modify/cancel
    matched_id, active_cands, has_coref = _resolve_ordinal_or_pronoun(sub.normalized_clause, session, bundle)
    if matched_id:
        rec = session.history_intents[matched_id]
        changed, diffs = _compute_slot_diff(sub, rec, bundle)
        sub.operation.changed_fields = changed
        sub.operation.slot_changes = diffs
        sub.history_link = HistoryLinkInfo(
            relation="continue",
            linked_intent_id=rec.intent_id,
            candidate_intent_ids=[rec.intent_id],
            confirmed_scene_id=rec.scene_id,
            history_status="active",
            known_slots=dict(rec.recognized_slots),
        )
        if not sub.resolved_entity and rec.entity_id:
            sub.resolved_entity = rec.entity_id
            sub.entity_candidates = [rec.entity_id]
            ent_obj = bundle.entities.get(rec.entity_id)
            if ent_obj:
                sub.category_candidates = [ent_obj["category_key"]]
                sub.domain_candidates = [ent_obj["domain_id"]]
        return

    # 4. Bare modify/cancel with >=2 active intents -> leave candidates for L1 Clarify!
    if (op_type in ("modify", "cancel") or has_coref) and not sub.entity_candidates and len(active_cands) >= 2:
        sub.history_link = HistoryLinkInfo(
            relation="pending_disambiguation",
            linked_intent_id=None,
            candidate_intent_ids=active_cands,
            history_status="active",
        )
    elif (op_type in ("modify", "cancel") or has_coref) and not sub.entity_candidates and len(active_cands) == 1:
        rec = session.history_intents[active_cands[0]]
        changed, diffs = _compute_slot_diff(sub, rec, bundle)
        sub.operation.changed_fields = changed
        sub.operation.slot_changes = diffs
        sub.history_link = HistoryLinkInfo(
            relation="continue",
            linked_intent_id=rec.intent_id,
            candidate_intent_ids=[rec.intent_id],
            confirmed_scene_id=rec.scene_id,
            history_status="active",
            known_slots=dict(rec.recognized_slots),
        )
        if rec.entity_id:
            sub.resolved_entity = rec.entity_id
            sub.entity_candidates = [rec.entity_id]
            ent_obj = bundle.entities.get(rec.entity_id)
            if ent_obj:
                sub.category_candidates = [ent_obj["category_key"]]
                sub.domain_candidates = [ent_obj["domain_id"]]
