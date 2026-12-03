"""In-memory directed Static Business Ontology Graph with fast adjacency queries."""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from pathlib import Path
from typing import Any

from .models import OntologyEdge, OntologyNode

logger = logging.getLogger(__name__)


class StaticOntologyGraph:
    """Lightweight in-memory directed graph compiled from business configs."""

    def __init__(self, metadata: dict[str, Any] | None = None) -> None:
        self.metadata: dict[str, Any] = metadata or {}
        self.nodes: dict[str, OntologyNode] = {}
        self.edges: list[OntologyEdge] = []
        self._edge_keys: set[tuple[str, str, str]] = set()
        self.out_edges: dict[str, list[OntologyEdge]] = defaultdict(list)
        self.in_edges: dict[str, list[OntologyEdge]] = defaultdict(list)
        self.alias_to_entities: dict[str, list[str]] = defaultdict(list)

    def add_node(self, node: OntologyNode) -> None:
        if node.node_id in self.nodes:
            existing = self.nodes[node.node_id]
            for k, v in node.attrs.items():
                if k == "aliases" and isinstance(v, list):
                    merged = list(dict.fromkeys(existing.attrs.get("aliases", []) + v))
                    existing.attrs["aliases"] = merged
                elif k not in existing.attrs or existing.attrs[k] in (None, [], {}):
                    existing.attrs[k] = v
            self._index_aliases(existing)
            return
        self.nodes[node.node_id] = node
        self._index_aliases(node)

    def _index_aliases(self, node: OntologyNode) -> None:
        if node.node_type != "Entity":
            return
        for alias in node.attrs.get("aliases", []):
            key = alias.strip().lower()
            if key and node.node_id not in self.alias_to_entities[key]:
                self.alias_to_entities[key].append(node.node_id)

    def add_edge(self, edge: OntologyEdge) -> None:
        key = (edge.src, edge.rel, edge.dst)
        if key in self._edge_keys:
            return
        self._edge_keys.add(key)
        self.edges.append(edge)
        self.out_edges[edge.src].append(edge)
        self.in_edges[edge.dst].append(edge)

    def allowed_scenes(self, source_id: str) -> set[str]:
        return {e.dst for e in self.out_edges.get(source_id, []) if e.rel == "ALLOWS_SCENE"}

    def lookup_entities_by_alias(self, alias: str) -> list[str]:
        return list(self.alias_to_entities.get(alias.strip().lower(), []))

    def supported_goals(self, entity_id: str) -> list[str]:
        return [e.dst for e in self.out_edges.get(entity_id, []) if e.rel == "SUPPORTS_GOAL"]

    def supported_metrics(self, entity_id: str) -> dict[str, OntologyNode]:
        """Return {metric_key: MetricNode} reachable via Entity -> Goal -> Metric."""
        metrics: dict[str, OntologyNode] = {}
        for goal_id in self.supported_goals(entity_id):
            for e in self.out_edges.get(goal_id, []):
                if e.rel == "MEASURED_BY" and e.dst in self.nodes:
                    m_node = self.nodes[e.dst]
                    m_key = m_node.attrs.get("metric_key", m_node.name)
                    metrics[m_key] = m_node
        return metrics

    def check_metric_valid(self, entity_id: str, metric_key: str, numeric_val: float | None = None) -> tuple[bool, str]:
        """Validate whether entity supports metric_key and optional numeric bound."""
        metrics = self.supported_metrics(entity_id)
        if metric_key not in metrics:
            return False, f"entity_unsupported_metric:{metric_key}"
        node = metrics[metric_key]
        if metric_key == "resolution":
            allowed_res = self.nodes[entity_id].attrs.get("resolutions") or node.attrs.get("allowed_values", [])
            if not allowed_res:
                return False, "entity_no_resolution_supported"
            if numeric_val is not None and int(numeric_val) not in [int(r) for r in allowed_res]:
                return False, f"resolution_out_of_allowed:{int(numeric_val)}p_not_in_{allowed_res}"
        if numeric_val is not None:
            lo = node.attrs.get("min_val")
            hi = node.attrs.get("max_val")
            if lo is not None and numeric_val < lo:
                return False, f"metric_below_min:{metric_key}<{lo}"
            if hi is not None and numeric_val > hi:
                return False, f"metric_above_max:{metric_key}>{hi}"
        return True, "ok"

    def reverse_goals_from_metric(self, entity_id: str, metric_key: str) -> list[str]:
        """Infer goal names from a metric via incoming MEASURED_BY edges filtered by entity."""
        allowed_goals = set(self.supported_goals(entity_id))
        inferred: list[str] = []
        for nid, node in self.nodes.items():
            if node.node_type == "Metric" and node.attrs.get("metric_key") == metric_key:
                for e in self.in_edges.get(nid, []):
                    if e.rel == "MEASURED_BY" and e.src in allowed_goals:
                        inferred.append(self.nodes[e.src].name)
        return list(dict.fromkeys(inferred))

    def scenes_for_entity(self, entity_id: str, source_id: str = "src:UE") -> list[str]:
        allowed = self.allowed_scenes(source_id)
        direct = {e.dst for e in self.out_edges.get(entity_id, []) if e.rel == "ROUTES_TO"}
        return sorted(direct & allowed) if allowed else sorted(direct)

    def excluded_scenes_for_negations(self, negated_actions: list[str]) -> list[str]:
        excluded: set[str] = set()
        for act in negated_actions:
            neg_id = f"neg:{act}"
            for e in self.out_edges.get(neg_id, []):
                if e.rel == "EXCLUDES":
                    excluded.add(e.dst)
        return sorted(excluded)

    def stats(self) -> dict[str, Any]:
        by_node: dict[str, int] = defaultdict(int)
        by_rel: dict[str, int] = defaultdict(int)
        for n in self.nodes.values():
            by_node[n.node_type] += 1
        for e in self.edges:
            by_rel[e.rel] += 1
        return {
            "total_nodes": len(self.nodes),
            "total_edges": len(self.edges),
            "nodes_by_type": dict(by_node),
            "edges_by_rel": dict(by_rel),
            "total_aliases": len(self.alias_to_entities),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "metadata": self.metadata,
            "stats": self.stats(),
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "edges": [e.to_dict() for e in self.edges],
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "StaticOntologyGraph":
        g = cls(metadata=payload.get("metadata", {}))
        for nd in payload.get("nodes", []):
            g.add_node(OntologyNode(**nd))
        for ed in payload.get("edges", []):
            g.add_edge(OntologyEdge(**ed))
        return g

    @classmethod
    def load_json(cls, path: Path) -> "StaticOntologyGraph":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls.from_dict(data)
