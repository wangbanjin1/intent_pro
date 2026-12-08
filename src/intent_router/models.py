"""Domain-agnostic data models aligned with PPT p68-p70 (preprocessing, session state, L1-L5 rules)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

REQUIRED_3GPP_OPT1_KEYS: tuple[str, ...] = (
    "Intent ID",
    "Issuer/Owner",
    "Intent Priority",
    "Intent type",
    "Intent Description",
    "Object",
    "Constraint",
    "target",
)


# ---------------------------------------------------------------------------
# 1. Historical Session State (PPT p68: 3 exact categories + loop counters)
# ---------------------------------------------------------------------------


@dataclass
class HistoryIntentRecord:
    """Single historical intent tracked in session state."""

    intent_id: str
    raw_summary: str
    is_active: bool = True
    is_recognized: bool = False
    scene_id: str | None = None
    domain_id: str | None = None
    entity_id: str | None = None
    category_key: str | None = None
    recognized_slots: dict[str, Any] = field(default_factory=dict)
    pending_slots: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SessionFocus:
    """Category 2 of p68 session state: active discussion focus and ordered entity mentions."""

    last_intent_id: str | None = None
    ordered_intent_ids: list[str] = field(default_factory=list)
    ordered_entities: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PendingClarification:
    """Category 3 of p68 session state: last system clarification turn and options."""

    prompt_text: str
    target_intent_id: str | None = None
    pending_fields: list[str] = field(default_factory=list)
    candidate_options: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SessionState:
    """Full multi-turn historical session state read before preprocessing and written back after routing."""

    session_id: str
    turn: int = 1
    history_intents: dict[str, HistoryIntentRecord] = field(default_factory=dict)
    focus: SessionFocus = field(default_factory=SessionFocus)
    pending_clarification: PendingClarification | None = None
    clarify_streak: int = 0
    ood_streak: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "turn": self.turn,
            "history_intents": {k: v.to_dict() for k, v in self.history_intents.items()},
            "focus": self.focus.to_dict(),
            "pending_clarification": self.pending_clarification.to_dict() if self.pending_clarification else None,
            "clarify_streak": self.clarify_streak,
            "ood_streak": self.ood_streak,
        }


# ---------------------------------------------------------------------------
# 2. Request Input (plain natural language OR exact 8-key 3GPP Option 1 JSON)
# ---------------------------------------------------------------------------


@dataclass
class RawRequest:
    """Unified request envelope supporting both natural_language and semi_structured_3gpp_opt1."""

    request_id: str
    session_id: str
    turn: int
    source: str = "src:UE"
    text: str = ""
    semi_structured_3gpp_opt1: dict[str, str] | None = None
    request_time: str | None = None

    @property
    def input_modality(self) -> str:
        return "semi_structured_3gpp_opt1" if self.semi_structured_3gpp_opt1 is not None else "natural_language"


# ---------------------------------------------------------------------------
# 3. Preprocessing Output (PPT p68 7 categories + 3 engineering supplements)
# ---------------------------------------------------------------------------


@dataclass
class ExtractedSlot:
    """Generic extracted constraint/metric/enum/time slot with comparison operator and raw span."""

    slot_key: str
    value: Any
    unit: str = ""
    op: str = "eq"  # le | ge | eq
    raw_text: str = ""
    span: tuple[int, int] = (0, 0)
    domain_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_key": self.slot_key,
            "value": self.value,
            "unit": self.unit,
            "op": self.op,
            "raw_text": self.raw_text,
            "span": list(self.span),
            "domain_id": self.domain_id,
        }


@dataclass
class HistoryLinkInfo:
    """Category 5 of p68 preprocessing output: new/continuing relation & linked history candidates."""

    relation: str = "new"  # new | continue | pending_disambiguation
    linked_intent_id: str | None = None
    candidate_intent_ids: list[str] = field(default_factory=list)
    confirmed_scene_id: str | None = None
    history_status: str | None = None
    known_slots: dict[str, Any] = field(default_factory=dict)
    matched_clarification: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OperationChangeInfo:
    """Category 6 of p68 preprocessing output: action type, negation scope, and slot changes."""

    operation_type: str = "create"  # create | supplement | modify | confirm | cancel
    positive_actions: list[str] = field(default_factory=list)
    negation_scopes: list[dict[str, str]] = field(default_factory=list)
    changed_fields: list[str] = field(default_factory=list)
    slot_changes: list[dict[str, Any]] = field(default_factory=list)
    overridden_slots: list[dict[str, Any]] = field(default_factory=list)
    polarity: str = "positive"  # positive | negative | mixed

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PreprocessedSubIntent:
    """One sub-intent output strictly carrying all 7 p68 categories + 3 supplements."""

    # Cat 1: Request & sub-intent IDs
    request_id: str
    session_id: str
    turn: int
    source: str
    sub_intent_id: str
    # Cat 2: Raw span & normalized text
    raw_clause: str
    normalized_clause: str
    char_span: tuple[int, int] = (0, 0)
    # Cat 3: Entities & goals
    entity_candidates: list[str] = field(default_factory=list)
    resolved_entity: str | None = None
    category_candidates: list[str] = field(default_factory=list)
    domain_candidates: list[str] = field(default_factory=list)
    goal_ids: list[str] = field(default_factory=list)
    goal_phrases: list[str] = field(default_factory=list)
    # Cat 4: Constraints & slots
    slots: dict[str, ExtractedSlot] = field(default_factory=dict)
    shared_conditions: list[str] = field(default_factory=list)
    condition_logic: str = "AND"  # AND | OR
    unsupported_params: list[dict[str, Any]] = field(default_factory=list)
    # Cat 5 & Cat 6
    history_link: HistoryLinkInfo = field(default_factory=HistoryLinkInfo)
    operation: OperationChangeInfo = field(default_factory=OperationChangeInfo)
    # Cat 7 (standardized undetermined reasons) + Supplement 1 (speech_act) + Supplement 3 (relations)
    speech_act: str = "EXECUTE"  # EXECUTE | CONFIRM_OR_ANSWER | NON_EXECUTE_CONSULT
    undetermined_reasons: list[str] = field(default_factory=list)
    memory_cues: list[str] = field(default_factory=list)
    residual_text: str = ""
    route_after_preprocess: str = "RULE_MATCHING"  # RULE_MATCHING | TO_SMALL_MODEL_UNDETERMINED | NON_EXECUTE

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "session_id": self.session_id,
            "turn": self.turn,
            "source": self.source,
            "sub_intent_id": self.sub_intent_id,
            "raw_clause": self.raw_clause,
            "normalized_clause": self.normalized_clause,
            "char_span": list(self.char_span),
            "entity_candidates": self.entity_candidates,
            "resolved_entity": self.resolved_entity,
            "category_candidates": self.category_candidates,
            "domain_candidates": self.domain_candidates,
            "goal_ids": self.goal_ids,
            "goal_phrases": self.goal_phrases,
            "slots": {k: v.to_dict() for k, v in self.slots.items()},
            "shared_conditions": self.shared_conditions,
            "condition_logic": self.condition_logic,
            "unsupported_params": self.unsupported_params,
            "history_link": self.history_link.to_dict(),
            "operation": self.operation.to_dict(),
            "speech_act": self.speech_act,
            "undetermined_reasons": self.undetermined_reasons,
            "memory_cues": self.memory_cues,
            "residual_text": self.residual_text,
            "route_after_preprocess": self.route_after_preprocess,
        }


@dataclass
class PreprocessOutput:
    """Turn-level preprocessing output containing 1+ sub-intents and inter-intent relation."""

    request_id: str
    session_id: str
    turn: int
    source: str
    input_modality: str
    raw_text: str
    normalized_text: str
    speech_act: str
    sub_intents: list[PreprocessedSubIntent] = field(default_factory=list)
    inter_intent_relation: str = "independent"  # independent | priority | conditional
    parse_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "session_id": self.session_id,
            "turn": self.turn,
            "source": self.source,
            "input_modality": self.input_modality,
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "speech_act": self.speech_act,
            "sub_intents": [s.to_dict() for s in self.sub_intents],
            "inter_intent_relation": self.inter_intent_relation,
            "parse_errors": self.parse_errors,
        }


# ---------------------------------------------------------------------------
# 4. L1-L5 Rule Matching Decision & Semantic Handoff (PPT p70)
# ---------------------------------------------------------------------------


@dataclass
class LayerTrace:
    """Explainable per-layer filter record for L1-L5 decision tree."""

    layer: str  # L1_HISTORY_REUSE | L2_SOURCE_FILTER | L3_OBJECT_RECALL | L4_GOAL_MATCH | L5_CONDITION_NEGATION
    status: str  # pass | short_circuit | unresolved | conflict
    candidates_in: list[str] = field(default_factory=list)
    candidates_out: list[str] = field(default_factory=list)
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SemanticHandoffPackage:
    """Exact 3-part handoff package defined in PPT p70 for Semantic Matching (p71)."""

    preprocess_summary: dict[str, Any]
    allowed_scenes: list[str]
    rule_candidate_scenes: list[str]
    excluded_scenes: list[str]
    rule_evidence: list[str]
    unresolved_reason: str  # no_scene_rule_matched | entity_hit_goal_unmatched | multiple_candidate_scenes_supported

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RuleDecision:
    """Final per-sub-intent output of the Rule Matching tier."""

    sub_intent_id: str
    decision: str  # DETERMINED_SCENE | CLARIFY | OOD_REJECT | TO_SEMANTIC_MATCHING | TO_SMALL_MODEL_UNDETERMINED | NON_EXECUTE
    scene_id: str | None = None
    domain_id: str | None = None
    reused_history_intent_id: str | None = None
    clarify_candidates: list[str] = field(default_factory=list)
    clarify_fields: list[str] = field(default_factory=list)
    reject_reason: str = ""
    semantic_handoff: SemanticHandoffPackage | None = None
    traces: list[LayerTrace] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sub_intent_id": self.sub_intent_id,
            "decision": self.decision,
            "scene_id": self.scene_id,
            "domain_id": self.domain_id,
            "reused_history_intent_id": self.reused_history_intent_id,
            "clarify_candidates": self.clarify_candidates,
            "clarify_fields": self.clarify_fields,
            "reject_reason": self.reject_reason,
            "semantic_handoff": self.semantic_handoff.to_dict() if self.semantic_handoff else None,
            "traces": [t.to_dict() for t in self.traces],
        }
