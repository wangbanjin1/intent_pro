"""Data models for Static Business Ontology Graph and Intra-Sentence Relation Subgraph."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class OntologyNode:
    """Node in the static business ontology graph."""

    node_id: str
    node_type: str  # Source | Category | Entity | Goal | Metric | Scene | NegAction
    name: str
    attrs: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OntologyEdge:
    """Directed typed edge in the static business ontology graph."""

    src: str
    rel: str  # ALLOWS_SCENE | BELONGS_TO | SUPPORTS_GOAL | MEASURED_BY | ROUTES_TO | EXCLUDES
    dst: str
    attrs: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SpanHit:
    """Matched span from dictionary Trie or regex extractor."""

    kind: str  # entity | sub_service | metric | goal | time | action | negation | correction
    value: Any
    raw_text: str
    start: int
    end: int
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class SubgraphNode:
    """Node in an online intra-sentence relation subgraph."""

    node_id: str
    node_type: str  # Entity | SubService | Action | Negation | Metric | Goal | Condition
    value: Any
    raw_text: str
    span: tuple[int, int] = (0, 0)
    attrs: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "node_type": self.node_type,
            "value": self.value,
            "raw_text": self.raw_text,
            "span": list(self.span),
            "attrs": self.attrs,
        }


@dataclass
class SubgraphEdge:
    """Directed edge inside an intra-sentence relation subgraph."""

    src: str
    rel: str  # ACTION | TARGET | MODIFIES | CONSTRAINT | NEG_SCOPE | SHARED_COND | OVERRIDES
    dst: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SubIntentGraph:
    """One connected component representing an independent sub-intent."""

    sub_intent_id: str
    raw_clause: str
    entity_candidates: list[str] = field(default_factory=list)
    resolved_entity: str | None = None
    resolved_business_id: str | None = None
    actions: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    goals: list[str] = field(default_factory=list)
    shared_conditions: list[str] = field(default_factory=list)
    negation_scopes: list[dict[str, str]] = field(default_factory=list)
    overridden_slots: list[dict[str, Any]] = field(default_factory=list)
    unsupported_params: list[dict[str, Any]] = field(default_factory=list)
    candidate_scenes: list[str] = field(default_factory=list)
    excluded_scenes: list[str] = field(default_factory=list)
    nodes: list[SubgraphNode] = field(default_factory=list)
    edges: list[SubgraphEdge] = field(default_factory=list)
    is_closed: bool = True
    undetermined_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sub_intent_id": self.sub_intent_id,
            "raw_clause": self.raw_clause,
            "entity_candidates": self.entity_candidates,
            "resolved_entity": self.resolved_entity,
            "resolved_business_id": self.resolved_business_id,
            "actions": self.actions,
            "metrics": self.metrics,
            "goals": self.goals,
            "shared_conditions": self.shared_conditions,
            "negation_scopes": self.negation_scopes,
            "overridden_slots": self.overridden_slots,
            "unsupported_params": self.unsupported_params,
            "candidate_scenes": self.candidate_scenes,
            "excluded_scenes": self.excluded_scenes,
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            "is_closed": self.is_closed,
            "undetermined_reasons": self.undetermined_reasons,
        }


@dataclass
class PreprocessResult:
    """Top-level output of preprocessing + intra-sentence subgraph analysis."""

    raw_text: str
    normalized_text: str
    source: str
    speech_act: str  # execute | non_execute_consult
    sub_intents: list[SubIntentGraph] = field(default_factory=list)
    residual_text: str = ""
    has_undetermined: bool = False
    route_suggestion: str = "rule_matching"  # rule_matching | small_model_undetermined | non_execute

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "source": self.source,
            "speech_act": self.speech_act,
            "sub_intents": [s.to_dict() for s in self.sub_intents],
            "residual_text": self.residual_text,
            "has_undetermined": self.has_undetermined,
            "route_suggestion": self.route_suggestion,
        }
