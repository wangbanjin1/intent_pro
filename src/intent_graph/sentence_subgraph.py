"""Online Intra-Sentence Dependency & Scope Subgraph builder backed by StaticOntologyGraph."""

from __future__ import annotations

import logging
import re
from typing import Any

from .models import PreprocessResult, SpanHit, SubgraphEdge, SubgraphNode, SubIntentGraph
from .ontology_graph import StaticOntologyGraph
from .trie_matcher import DictionaryTrieMatcher

logger = logging.getLogger(__name__)


class SentenceSubgraphBuilder:
    """Builds per-turn intra-sentence relation subgraphs and validates against ontology graph."""

    def __init__(self, graph: StaticOntologyGraph, matcher: DictionaryTrieMatcher) -> None:
        self.graph = graph
        self.matcher = matcher
        self.lex = graph.metadata.get("syntax_lexicon", {})

    def _detect_speech_act(self, text: str) -> str:
        for marker in self.lex.get("non_exec_markers", []):
            if marker in text:
                return "non_execute_consult"
        return "execute"

    def _extract_leading_shared_time(self, text: str) -> tuple[list[str], str]:
        """Extract sentence-leading time condition shared across parallel clauses."""
        times = self.matcher.extract_time_expressions(text)
        if not times:
            return [], text
        first = times[0]
        if first.start <= 2:
            after = text[first.end :].lstrip(" ，,")
            if after and len(after) >= 4:
                return [first.raw_text], after
        return [], text

    def _split_clauses(self, text: str) -> list[str]:
        """Split multi-intent sentence into clauses while keeping self-corrections intact."""
        splitters = sorted(self.lex.get("clause_splitters", []), key=len, reverse=True)
        if not splitters:
            return [text]
        pat = "|".join(re.escape(s) for s in splitters)
        raw_parts = re.split(f"(?:{pat})", text)
        clauses = [p.strip(" ，,。！？!?") for p in raw_parts if p.strip(" ，,。！？!?")]
        return clauses or [text]

    def _resolve_entity(
        self,
        entity_hits: list[SpanHit],
        sub_hits: list[SpanHit],
        session_focus_entity: str | None,
    ) -> tuple[list[str], str | None, str | None, list[str]]:
        """Disambiguate (app, sub_service) using Trie hits + ontology sub-service links."""
        candidates: list[str] = []
        for h in entity_hits:
            for eid in h.value:
                if eid not in candidates:
                    candidates.append(eid)

        if not candidates and session_focus_entity and session_focus_entity in self.graph.nodes:
            node = self.graph.nodes[session_focus_entity]
            return [session_focus_entity], session_focus_entity, node.attrs.get("business_id"), []

        if not candidates:
            return [], None, None, ["missing_entity"]

        # Narrow candidates by explicit sub-service keywords in the same clause
        if sub_hits:
            target_biz = {h.value["business_id"] for h in sub_hits}
            target_subs = {h.value["sub_service"] for h in sub_hits}
            narrowed = [
                eid
                for eid in candidates
                if self.graph.nodes[eid].attrs.get("business_id") in target_biz
                or self.graph.nodes[eid].attrs.get("sub_service") in target_subs
            ]
            if narrowed:
                candidates = narrowed

        # Collapse multiple sub-services sharing the exact same business_id
        biz_ids = list(dict.fromkeys(self.graph.nodes[eid].attrs.get("business_id") for eid in candidates))
        if len(biz_ids) == 1:
            chosen = candidates[0]
            return candidates, chosen, biz_ids[0], []

        return candidates, None, None, ["ambiguous_entity_subservice"]

    def _extract_negation_scopes(self, clause: str) -> list[dict[str, str]]:
        """Bind negation word -> negated action (NEG_SCOPE)."""
        neg_words = sorted(self.lex.get("negation_words", []), key=len, reverse=True)
        neg_acts = sorted(self.lex.get("negatable_actions", []), key=len, reverse=True)
        if not neg_words or not neg_acts:
            return []
        pat = f"({'|'.join(re.escape(w) for w in neg_words)})[^，,。；;]{{0,4}}?({'|'.join(re.escape(a) for a in neg_acts)})"
        scopes: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for m in re.finditer(pat, clause):
            key = (m.group(1), m.group(2))
            if key not in seen:
                seen.add(key)
                scopes.append({"negation": m.group(1), "action": m.group(2), "raw": m.group(0)})
        return scopes

    def _apply_self_correction(
        self,
        clause: str,
        metric_hits: list[SpanHit],
        distinct_apps: int,
    ) -> tuple[list[SpanHit], list[dict[str, Any]], list[str]]:
        """Handle same-sentence self-correction ('不对改成'); flag ambiguity if multiple apps."""
        markers = self.lex.get("correction_markers", [])
        marker_pos = -1
        used_marker = ""
        for mk in sorted(markers, key=len, reverse=True):
            idx = clause.find(mk)
            if idx >= 0:
                marker_pos, used_marker = idx, mk
                break
        if marker_pos < 0:
            return metric_hits, [], []
        if distinct_apps >= 2:
            return metric_hits, [], ["ambiguous_self_correction"]

        by_key: dict[str, list[SpanHit]] = {}
        for h in sorted(metric_hits, key=lambda x: x.start):
            by_key.setdefault(h.value["metric_key"], []).append(h)

        kept: list[SpanHit] = []
        overridden: list[dict[str, Any]] = []
        for m_key, group in by_key.items():
            before = [h for h in group if h.start < marker_pos]
            after = [h for h in group if h.start >= marker_pos]
            if before and after:
                kept.append(after[-1])
                for old in before:
                    overridden.append(
                        {
                            "metric_key": m_key,
                            "old_value": old.value["value"],
                            "new_value": after[-1].value["value"],
                            "marker": used_marker,
                        }
                    )
            else:
                kept.extend(group)
        return kept, overridden, []

    def _build_clause_subgraph(
        self,
        idx: int,
        clause: str,
        source: str,
        shared_times: list[str],
        session_focus_entity: str | None,
    ) -> SubIntentGraph:
        trie_hits = self.matcher.scan_trie(clause)
        entity_hits = [h for h in trie_hits if h.kind == "entity"]
        sub_hits = [h for h in trie_hits if h.kind == "sub_service"]
        syn_metrics = [h for h in trie_hits if h.kind == "metric_syn"]
        num_metrics = self.matcher.extract_numeric_metrics(clause)
        clause_times = [h.raw_text for h in self.matcher.extract_time_expressions(clause)]

        # Merge explicit numeric metrics (higher priority) + synonym metrics
        covered_keys = {h.value["metric_key"] for h in num_metrics}
        all_metrics = list(num_metrics) + [h for h in syn_metrics if h.value["metric_key"] not in covered_keys]

        distinct_apps = len({self.graph.nodes[h.value[0]].attrs.get("app") for h in entity_hits if h.value})
        all_metrics, overridden, corr_reasons = self._apply_self_correction(clause, all_metrics, distinct_apps)

        candidates, resolved_ent, resolved_biz, ent_reasons = self._resolve_entity(
            entity_hits, sub_hits, session_focus_entity
        )
        neg_scopes = self._extract_negation_scopes(clause)
        actions = [a for a in self.lex.get("positive_actions", []) if a in clause]

        sub = SubIntentGraph(
            sub_intent_id=f"sub_{idx}",
            raw_clause=clause,
            entity_candidates=candidates,
            resolved_entity=resolved_ent,
            resolved_business_id=resolved_biz,
            actions=actions,
            shared_conditions=list(dict.fromkeys(shared_times + clause_times)),
            negation_scopes=neg_scopes,
            overridden_slots=overridden,
            undetermined_reasons=ent_reasons + corr_reasons,
        )

        # Build explicit graph nodes & edges
        seq = 0
        def _nid(prefix: str) -> str:
            nonlocal seq
            seq += 1
            return f"{sub.sub_intent_id}_{prefix}_{seq}"

        ent_node_id = None
        if resolved_ent:
            ent_node_id = _nid("ent")
            sub.nodes.append(SubgraphNode(ent_node_id, "Entity", resolved_ent, self.graph.nodes[resolved_ent].name))

        for cond in sub.shared_conditions:
            cid = _nid("cond")
            sub.nodes.append(SubgraphNode(cid, "Condition", cond, cond))
            if ent_node_id:
                sub.edges.append(SubgraphEdge(cid, "SHARED_COND", ent_node_id))

        for ns in neg_scopes:
            nid = _nid("neg")
            aid = _nid("act")
            sub.nodes.append(SubgraphNode(nid, "Negation", ns["negation"], ns["negation"]))
            sub.nodes.append(SubgraphNode(aid, "Action", ns["action"], ns["action"]))
            sub.edges.append(SubgraphEdge(nid, "NEG_SCOPE", aid))
            if ent_node_id:
                sub.edges.append(SubgraphEdge(ent_node_id, "CONSTRAINT", nid))

        # Validate metrics against StaticOntologyGraph & strip unsupported_params
        for mh in all_metrics:
            m_key = mh.value["metric_key"]
            m_val = mh.value["value"]
            if resolved_ent:
                ok, reason = self.graph.check_metric_valid(resolved_ent, m_key, m_val)
                if not ok:
                    sub.unsupported_params.append({"metric_key": m_key, "value": m_val, "raw": mh.raw_text, "reason": reason})
                    continue
                for gname in self.graph.reverse_goals_from_metric(resolved_ent, m_key):
                    if gname not in sub.goals:
                        sub.goals.append(gname)
            sub.metrics[m_key] = m_val
            mid = _nid("met")
            sub.nodes.append(SubgraphNode(mid, "Metric", {m_key: m_val}, mh.raw_text, (mh.start, mh.end)))
            if ent_node_id:
                sub.edges.append(SubgraphEdge(ent_node_id, "TARGET", mid))

        # Resolve scenes = ALLOWS_SCENE(source) ∩ entity_scenes - EXCLUDES(negations)
        sub.excluded_scenes = self.graph.excluded_scenes_for_negations([n["action"] for n in neg_scopes])
        if resolved_ent:
            base_scenes = self.graph.scenes_for_entity(resolved_ent, source)
            sub.candidate_scenes = [s for s in base_scenes if s not in sub.excluded_scenes]
        elif candidates:
            union_scenes: set[str] = set()
            for eid in candidates:
                union_scenes.update(self.graph.scenes_for_entity(eid, source))
            sub.candidate_scenes = sorted(union_scenes - set(sub.excluded_scenes))

        sub.is_closed = len(sub.undetermined_reasons) == 0
        return sub

    def analyze(
        self,
        raw_text: str,
        source: str = "src:UE",
        session_focus_entity: str | None = None,
    ) -> PreprocessResult:
        """Run full preprocessing + intra-sentence subgraph analysis for one user turn."""
        norm = self.matcher.normalize_text(raw_text)
        speech_act = self._detect_speech_act(norm)
        if speech_act != "execute":
            return PreprocessResult(
                raw_text=raw_text,
                normalized_text=norm,
                source=source,
                speech_act=speech_act,
                route_suggestion="non_execute",
            )

        shared_times, body = self._extract_leading_shared_time(norm)
        clauses = self._split_clauses(body)
        sub_intents = [
            self._build_clause_subgraph(i + 1, cl, source, shared_times, session_focus_entity)
            for i, cl in enumerate(clauses)
        ]

        # Residual risk check for unmodeled conditions (e.g. cost/billing clauses)
        residual_hits = [kw for kw in self.lex.get("residual_risk_keywords", []) if kw in norm]
        has_undetermined = any(not s.is_closed for s in sub_intents) or bool(residual_hits)
        if residual_hits and sub_intents:
            sub_intents[-1].is_closed = False
            sub_intents[-1].undetermined_reasons.append(f"residual_unhandled_condition:{','.join(residual_hits)}")

        route = "small_model_undetermined" if has_undetermined else "rule_matching"
        return PreprocessResult(
            raw_text=raw_text,
            normalized_text=norm,
            source=source,
            speech_act=speech_act,
            sub_intents=sub_intents,
            residual_text=",".join(residual_hits),
            has_undetermined=has_undetermined,
            route_suggestion=route,
        )
