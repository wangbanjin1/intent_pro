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
                if op_name == "confirm" and len(text) > 12:
                    continue
                return op_name
    return "create"


def _active_ordered_ids(session: SessionState) -> list[str]:
    ordered = [
        iid
        for iid in session.focus.ordered_intent_ids
        if iid in session.history_intents and session.history_intents[iid].is_active
    ]
    if not ordered:
        ordered = [iid for iid, rec in session.history_intents.items() if rec.is_active]
    return ordered


def _resolve_ordinal_or_pronoun(
    clause: str,
    session: SessionState,
    bundle: CompiledRuleBundle,
) -> tuple[str | None, list[str], bool]:
    """Return (matched_intent_id, candidate_ids, has_coref_cue)."""
    coref = bundle.syntax_base.get("coreference_cues", {})
    active_ordered = _active_ordered_ids(session)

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
    bundle: CompiledRuleBundle,
) -> list[HistoryIntentRecord]:
    if not sub.entity_candidates:
        return []
    cand_set = set(sub.entity_candidates)
    cand_apps = {
        bundle.entities[e].get("canonical_app", "")
        for e in sub.entity_candidates
        if e in bundle.entities
    }
    exact: list[HistoryIntentRecord] = []
    same_app: list[HistoryIntentRecord] = []
    for rec in session.history_intents.values():
        if not rec.is_active or not rec.entity_id:
            continue
        if rec.entity_id in cand_set:
            exact.append(rec)
        else:
            rec_app = bundle.entities.get(rec.entity_id, {}).get("canonical_app", "")
            if rec_app and rec_app in cand_apps:
                same_app.append(rec)
    return exact or same_app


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
            diffs.append(
                {
                    "field": skey,
                    "old": old_val,
                    "new": sl.value,
                    "mode": "replace" if old_val is not None else "add",
                }
            )

    return list(dict.fromkeys(changed_fields)), diffs


def _bind_to_record(
    sub: PreprocessedSubIntent,
    rec: HistoryIntentRecord,
    bundle: CompiledRuleBundle,
    matched_clarification: bool = False,
    inherit_entity: bool = True,
) -> None:
    changed, diffs = _compute_slot_diff(sub, rec, bundle)
    sub.operation.changed_fields = changed
    sub.operation.slot_changes = diffs
    sub.history_link = HistoryLinkInfo(
        relation="continue",
        linked_intent_id=rec.intent_id,
        candidate_intent_ids=[rec.intent_id],
        confirmed_scene_id=rec.scene_id,
        history_status="active" if rec.is_active else "inactive",
        known_slots=dict(rec.recognized_slots),
        matched_clarification=matched_clarification,
    )
    if inherit_entity and not sub.resolved_entity and rec.entity_id:
        sub.resolved_entity = rec.entity_id
        sub.entity_candidates = [rec.entity_id]
        ent_obj = bundle.entities.get(rec.entity_id)
        if ent_obj:
            sub.category_candidates = [ent_obj["category_key"]]
            sub.domain_candidates = [ent_obj["domain_id"]]


def _try_bind_pending_clarification(
    sub: PreprocessedSubIntent,
    session: SessionState,
    bundle: CompiledRuleBundle,
    op_type: str,
) -> bool:
    pc = session.pending_clarification
    if not pc:
        return False

    # Case A: Clarifying among multiple candidate intent IDs (e.g. L1 ambiguous cancel)
    if not pc.target_intent_id and len(pc.candidate_options) >= 2:
        matched_id, _, _ = _resolve_ordinal_or_pronoun(sub.normalized_clause, session, bundle)
        if matched_id and matched_id in session.history_intents:
            sub.speech_act = "CONFIRM_OR_ANSWER"
            _bind_to_record(sub, session.history_intents[matched_id], bundle, matched_clarification=True)
            return True
        ent_matches = _match_history_by_entity(sub, session, bundle)
        if len(ent_matches) == 1:
            sub.speech_act = "CONFIRM_OR_ANSWER"
            _bind_to_record(sub, ent_matches[0], bundle, matched_clarification=True)
            return True

    # Case B: Clarifying pending slots or options on a known target intent
    target_rec = session.history_intents.get(pc.target_intent_id or "")
    if not target_rec:
        return False

    opt_hit = next((opt for opt in pc.candidate_options if opt and opt in sub.normalized_clause), None)
    supplies_pending_slot = bool(
        pc.pending_fields and (set(sub.slots.keys()) & set(pc.pending_fields) or ("entity" in pc.pending_fields and sub.entity_candidates))
    )
    is_short_slot_reply = len(sub.normalized_clause) <= 32 and bool(sub.slots or sub.entity_candidates)

    if opt_hit or supplies_pending_slot or is_short_slot_reply or op_type in ("confirm", "modify", "supplement"):
        sub.speech_act = "CONFIRM_OR_ANSWER"
        _bind_to_record(sub, target_rec, bundle, matched_clarification=True)
        return True
    return False


def link_sub_intent_with_history(
    sub: PreprocessedSubIntent,
    session: SessionState | None,
    bundle: CompiledRuleBundle,
) -> None:
    """Populate HistoryLinkInfo and OperationChangeInfo on sub in place (PPT p69 Step 3)."""
    op_type = _detect_operation_type(sub.normalized_clause, bundle)
    sub.operation.operation_type = op_type
    if not session or not session.history_intents:
        return

    # 1. Pending clarification short reply binding
    if _try_bind_pending_clarification(sub, session, bundle, op_type):
        return

    # 2. Explicit entity / same-app sub-service switch match against active history intents
    ent_matches = _match_history_by_entity(sub, session, bundle)
    if len(ent_matches) == 1 and op_type in ("modify", "cancel", "confirm", "supplement"):
        _bind_to_record(sub, ent_matches[0], bundle, inherit_entity=False)
        return

    # 3. Pronoun / ordinal coreference
    matched_id, active_cands, has_coref = _resolve_ordinal_or_pronoun(sub.normalized_clause, session, bundle)
    if matched_id:
        _bind_to_record(sub, session.history_intents[matched_id], bundle, inherit_entity=True)
        return

    # 4. Bare modify/cancel without explicit entity
    if (op_type in ("modify", "cancel") or has_coref) and not sub.entity_candidates:
        if len(active_cands) >= 2:
            sub.history_link = HistoryLinkInfo(
                relation="pending_disambiguation",
                linked_intent_id=None,
                candidate_intent_ids=active_cands,
                history_status="active",
            )
        elif len(active_cands) == 1:
            _bind_to_record(sub, session.history_intents[active_cands[0]], bundle, inherit_entity=True)
