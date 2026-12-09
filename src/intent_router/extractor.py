"""PPT p69 Step 2: Domain-agnostic Element Extraction (6 operations consuming Step 1 NormalizationResult)."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .models import ExtractedSlot
from .normalizer import NormalizationResult
from .rule_compiler import CompiledRuleBundle

logger = logging.getLogger(__name__)


@dataclass
class ExtractedObject:
    """Extracted business entity candidate or resolved entity with domain/category."""

    raw_text: str
    span: tuple[int, int]
    canonical_name: str
    candidate_entity_ids: list[str]
    resolved_entity_id: str | None = None
    category_keys: list[str] = field(default_factory=list)
    domain_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "span": list(self.span),
            "canonical_name": self.canonical_name,
            "candidate_entity_ids": self.candidate_entity_ids,
            "resolved_entity_id": self.resolved_entity_id,
            "category_keys": self.category_keys,
            "domain_ids": self.domain_ids,
        }


@dataclass
class ExtractedGoal:
    """Extracted business goal from explicit goal phrases or ontology slot reverse-inference."""

    goal_id: str
    goal_name: str
    source: str  # explicit_phrase | slot_inferred
    raw_trigger: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SyntaxCue:
    """Detected syntactic pattern cue (parallel split, self-correction, condition, priority)."""

    pattern_type: str  # parallel | self_correction | conditional | priority
    marker: str
    span: tuple[int, int]

    def to_dict(self) -> dict[str, Any]:
        return {"pattern_type": self.pattern_type, "marker": self.marker, "span": list(self.span)}


@dataclass
class ExtractionResult:
    """Complete auditable output of p69 Step 2 Element Extraction."""

    request_id: str
    input_modality: str
    normalized_text: str
    # 1. Business objects
    objects: list[ExtractedObject] = field(default_factory=list)
    # 2. Business goals
    goals: list[ExtractedGoal] = field(default_factory=list)
    # 3. Constraints & slots (metrics/enums/time/location/logic/unsupported)
    slots: list[ExtractedSlot] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    preconditions: list[str] = field(default_factory=list)
    condition_logic: str = "AND"
    unsupported_params: list[dict[str, Any]] = field(default_factory=list)
    # 4. Operation cues & negation scopes
    operation_type: str = "create"
    positive_actions: list[str] = field(default_factory=list)
    negation_scopes: list[dict[str, str]] = field(default_factory=list)
    polarity: str = "positive"
    # 5. Coreference, ellipsis & cross-session memory cues
    coreferences: list[dict[str, Any]] = field(default_factory=list)
    memory_cues: list[str] = field(default_factory=list)
    # 6. Syntax patterns & speech act
    syntax_cues: list[SyntaxCue] = field(default_factory=list)
    speech_act: str = "EXECUTE"  # EXECUTE | CONFIRM_OR_ANSWER | NON_EXECUTE_CONSULT

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "input_modality": self.input_modality,
            "normalized_text": self.normalized_text,
            "objects": [o.to_dict() for o in self.objects],
            "goals": [g.to_dict() for g in self.goals],
            "slots": [s.to_dict() for s in self.slots],
            "locations": self.locations,
            "preconditions": self.preconditions,
            "condition_logic": self.condition_logic,
            "unsupported_params": self.unsupported_params,
            "operation_type": self.operation_type,
            "positive_actions": self.positive_actions,
            "negation_scopes": self.negation_scopes,
            "polarity": self.polarity,
            "coreferences": self.coreferences,
            "memory_cues": self.memory_cues,
            "syntax_cues": [c.to_dict() for c in self.syntax_cues],
            "speech_act": self.speech_act,
        }


class _PhraseTrieNode:
    __slots__ = ("children", "payloads")

    def __init__(self) -> None:
        self.children: dict[str, _PhraseTrieNode] = {}
        self.payloads: list[tuple[str, Any]] = []


class ElementExtractor:
    """Executes all 6 p69 Step 2 extraction operations without domain hardcoding."""

    _LOCATION_FIELD_RE = re.compile(r"地点\s*[:：]\s*([^，,。；;\n]{2,20})")
    _LOCATION_PHRASE_RE = re.compile(
        r"(?:现在在|我在|我到|在)([^，,。；;]{0,16}?(?:房间|基地|路上|高铁上?|机场|场馆|体育馆|工位|外场|教室|办公室|宿舍|地铁上?|车上|家里|客厅|会议室))"
    )
    _PRECOND_RE = re.compile(r"(?:如果|要是|除非|当)([^，,。；;?!？！]{2,24})")

    def __init__(self, bundle: CompiledRuleBundle) -> None:
        self.bundle = bundle
        self.root = _PhraseTrieNode()
        self._build_phrase_trie()

    def _insert(self, phrase: str, kind: str, payload: Any) -> None:
        key = phrase.strip().lower()
        if not key or len(key) < 2:
            return
        node = self.root
        for ch in key:
            node = node.children.setdefault(ch, _PhraseTrieNode())
        item = (kind, payload)
        if item not in node.payloads:
            node.payloads.append(item)

    def _build_phrase_trie(self) -> None:
        for gp, gids in self.bundle.goal_phrase_to_goals.items():
            self._insert(gp, "goal_phrase", list(gids))
        for expr, payload in self.bundle.slot_synonym_phrases:
            self._insert(expr, "slot_synonym", payload)

    def _scan_phrases(self, text: str) -> list[tuple[str, Any, str, int, int]]:
        lower = text.lower()
        n = len(lower)
        hits: list[tuple[str, Any, str, int, int]] = []
        i = 0
        while i < n:
            node = self.root
            best_end = -1
            best_payloads: list[tuple[str, Any]] = []
            j = i
            while j < n and lower[j] in node.children:
                node = node.children[lower[j]]
                j += 1
                if node.payloads:
                    best_end = j
                    best_payloads = node.payloads
            if best_end > i:
                raw = text[i:best_end]
                for kind, payload in best_payloads:
                    hits.append((kind, payload, raw, i, best_end))
                i = best_end
            else:
                i += 1
        return hits

    # --- Op 2.1: Business objects (reusing Step 1 alias & abbreviation matches) ---
    def _extract_objects(self, norm: NormalizationResult) -> list[ExtractedObject]:
        combined = sorted(norm.alias_matches + norm.abbreviation_matches, key=lambda m: m.span[0])
        objs: list[ExtractedObject] = []
        for m in combined:
            cats = list(dict.fromkeys(self.bundle.entities[e]["category_key"] for e in m.candidate_entity_ids if e in self.bundle.entities))
            doms = list(dict.fromkeys(self.bundle.entities[e]["domain_id"] for e in m.candidate_entity_ids if e in self.bundle.entities))
            objs.append(
                ExtractedObject(
                    raw_text=m.raw_text,
                    span=m.span,
                    canonical_name=m.canonical_name,
                    candidate_entity_ids=list(m.candidate_entity_ids),
                    resolved_entity_id=m.resolved_entity_id,
                    category_keys=cats,
                    domain_ids=doms,
                )
            )
        return objs

    # --- Op 2.3: Constraints (explicit numeric/time + synonym slots + locations + ontology validation) ---
    def _extract_constraints(
        self,
        norm: NormalizationResult,
        phrase_hits: list[tuple[str, Any, str, int, int]],
        objects: list[ExtractedObject],
    ) -> tuple[list[ExtractedSlot], list[str], list[str], str, list[dict[str, Any]]]:
        slots: list[ExtractedSlot] = []
        explicit_spans: list[tuple[int, int]] = []

        # Explicit numeric slots from Step 1
        for nm in norm.numeric_matches:
            slots.append(
                ExtractedSlot(
                    slot_key=nm.slot_key,
                    value=nm.standard_value,
                    unit=nm.standard_unit,
                    op=nm.comparison_op,
                    raw_text=nm.raw_text,
                    span=nm.span,
                )
            )
            explicit_spans.append(nm.span)

        # Explicit time/duration slots from Step 1
        for tm in norm.time_matches:
            t_val = f"{tm.target_date or ''} {tm.start_time or ''}-{tm.end_time or ''}".strip()
            slots.append(ExtractedSlot("time_range", t_val or tm.raw_text, raw_text=tm.raw_text, span=tm.span))
            if tm.duration_min is not None:
                slots.append(ExtractedSlot("duration_min", tm.duration_min, unit="min", raw_text=tm.raw_text, span=tm.span))

        # Domain synonym slots (skip if an explicit numeric slot of same slot_key already exists in same segment)
        text = norm.normalized_text
        explicit_by_key: dict[str, list[tuple[int, int]]] = {}
        for s in slots:
            explicit_by_key.setdefault(s.slot_key, []).append(s.span)

        def _same_clause(pos_a: int, pos_b: int) -> bool:
            lo, hi = (pos_a, pos_b) if pos_a <= pos_b else (pos_b, pos_a)
            return not any(sep in text[lo:hi] for sep in (";", "；"))

        for kind, payload, raw, s, e in phrase_hits:
            if kind != "slot_synonym":
                continue
            skey = payload["slot_key"]
            if any(_same_clause(s, sp[0]) for sp in explicit_by_key.get(skey, [])):
                continue
            slots.append(
                ExtractedSlot(
                    slot_key=skey,
                    value=payload["value"],
                    unit=payload.get("unit", ""),
                    raw_text=raw,
                    span=(s, e),
                    domain_id=payload.get("domain_id"),
                )
            )

        # Validate non-time slots against nearest preceding resolved entity in the same ';' segment
        valid_slots: list[ExtractedSlot] = []
        unsupported: list[dict[str, Any]] = []
        resolved_objs = [o for o in objects if o.resolved_entity_id]
        for sl in slots:
            if sl.slot_key in ("time_range", "duration_min") or not resolved_objs:
                valid_slots.append(sl)
                continue
            same_seg = [o for o in resolved_objs if _same_clause(o.span[0], sl.span[0])]
            pool = same_seg or resolved_objs
            preceding = [o for o in pool if o.span[0] <= sl.span[0]]
            owner = preceding[-1] if preceding else min(pool, key=lambda o: abs(o.span[0] - sl.span[0]))
            ok, reason = self.bundle.validate_slot_for_entity(owner.resolved_entity_id or "", sl.slot_key, sl.value)
            if ok:
                valid_slots.append(sl)
            else:
                unsupported.append(
                    {
                        "entity_id": owner.resolved_entity_id,
                        "slot_key": sl.slot_key,
                        "value": sl.value,
                        "raw": sl.raw_text,
                        "reason": reason,
                    }
                )

        # Locations & preconditions
        locs: list[str] = []
        for pat in (self._LOCATION_FIELD_RE, self._LOCATION_PHRASE_RE):
            for m in pat.finditer(text):
                loc = m.group(1).strip()
                if loc and loc not in locs:
                    locs.append(loc)

        preconds = [m.group(0).strip() for m in self._PRECOND_RE.finditer(text)]
        logic = "OR" if ("或者" in text or "或" in text) else "AND"
        return valid_slots, locs, preconds, logic, unsupported

    # --- Op 2.2: Business goals (explicit goal phrases + ontology reverse-inference from valid slots) ---
    def _extract_goals(
        self,
        phrase_hits: list[tuple[str, Any, str, int, int]],
        objects: list[ExtractedObject],
        valid_slots: list[ExtractedSlot],
    ) -> list[ExtractedGoal]:
        goals: list[ExtractedGoal] = []
        seen: set[str] = set()
        for kind, gids, raw, _, _ in phrase_hits:
            if kind != "goal_phrase":
                continue
            for gid in gids:
                if gid not in seen and gid in self.bundle.goals:
                    seen.add(gid)
                    goals.append(ExtractedGoal(gid, self.bundle.goals[gid]["name"], "explicit_phrase", raw))

        # Reverse-infer goals from valid domain slots using entity category
        active_cats = list(dict.fromkeys(c for o in objects for c in o.category_keys))
        for sl in valid_slots:
            if sl.slot_key in ("time_range", "duration_min"):
                continue
            for cat_k in active_cats:
                for gid in self.bundle.infer_goals_from_slot(cat_k, sl.slot_key):
                    if gid not in seen and gid in self.bundle.goals:
                        seen.add(gid)
                        goals.append(ExtractedGoal(gid, self.bundle.goals[gid]["name"], "slot_inferred", sl.raw_text))
        return goals

    # --- Op 2.4: Operation cues & negation scopes ---
    def _extract_operations_and_negations(self, text: str) -> tuple[str, list[str], list[dict[str, str]], str]:
        cues = self.bundle.syntax_base.get("operation_cues", {})
        op_type = "create"
        for op_name in ("cancel", "modify", "confirm", "supplement", "create"):
            for kw in cues.get(op_name, []):
                if kw in text:
                    if op_name == "confirm" and len(text) > 12:
                        continue
                    op_type = op_name
                    break
            if op_type != "create":
                break

        pos_acts = sorted({a for a in self.bundle.all_positive_actions if a in text})
        neg_words = sorted(self.bundle.syntax_base.get("negation_words", []), key=len, reverse=True)
        neg_acts = sorted(self.bundle.all_negatable_actions, key=len, reverse=True)
        scopes: list[dict[str, str]] = []
        if neg_words and neg_acts:
            pat = f"({'|'.join(re.escape(w) for w in neg_words)})[^，,。；;]{{0,8}}?({'|'.join(re.escape(a) for a in neg_acts)})"
            seen_s: set[tuple[str, str]] = set()
            for m in re.finditer(pat, text):
                k = (m.group(1), m.group(2))
                if k not in seen_s:
                    seen_s.add(k)
                    scopes.append({"negation": m.group(1), "action": m.group(2), "raw": m.group(0)})

        negated_acts = {sc["action"] for sc in scopes}
        pos_acts = sorted({a for a in self.bundle.all_positive_actions if a in text and a not in negated_acts})
        polarity = "mixed" if (pos_acts and scopes) else ("negative" if scopes else "positive")
        return op_type, pos_acts, scopes, polarity

    # --- Op 2.5: Coreference, ellipsis & cross-session memory cues ---
    def _extract_coref_and_memory(self, text: str) -> tuple[list[dict[str, Any]], list[str]]:
        coref_cfg = self.bundle.syntax_base.get("coreference_cues", {})
        found: list[dict[str, Any]] = []
        seen_raw: set[str] = set()
        for word, idx in (coref_cfg.get("ordinals") or {}).items():
            if word in text and word not in seen_raw:
                seen_raw.add(word)
                found.append({"kind": "ordinal", "raw": word, "index": idx})
        for pron in coref_cfg.get("pronouns", []):
            if pron in text and pron not in seen_raw:
                seen_raw.add(pron)
                found.append({"kind": "pronoun", "raw": pron})
        for anaph in coref_cfg.get("complex_anaphora", []):
            if anaph in text and anaph not in seen_raw:
                seen_raw.add(anaph)
                found.append({"kind": "complex_anaphora", "raw": anaph})

        mem_list = self.bundle.syntax_base.get("memory_reference_cues", [])
        mem_hits = [kw for kw in mem_list if kw in text]
        return found, mem_hits

    # --- Op 2.6: Syntax patterns & speech act ---
    def _extract_syntax_and_speech_act(
        self, text: str, op_type: str, input_modality: str = "natural_language"
    ) -> tuple[list[SyntaxCue], str]:
        cues: list[SyntaxCue] = []
        is_semi = input_modality != "natural_language"
        for mk in self.bundle.syntax_base.get("clause_splitters", []):
            if is_semi and mk in (";", "；"):
                continue
            for m in re.finditer(re.escape(mk), text):
                cues.append(SyntaxCue("parallel", mk, (m.start(), m.end())))
        for mk in self.bundle.syntax_base.get("correction_markers", []):
            for m in re.finditer(re.escape(mk), text):
                cues.append(SyntaxCue("self_correction", mk, (m.start(), m.end())))
        for mk in ("如果", "假如", "要是", "除非", "否则"):
            for m in re.finditer(re.escape(mk), text):
                cues.append(SyntaxCue("conditional", mk, (m.start(), m.end())))
        for mk in ("优先", "先保", "降点没关系"):
            for m in re.finditer(re.escape(mk), text):
                cues.append(SyntaxCue("priority", mk, (m.start(), m.end())))

        non_exec_markers = self.bundle.syntax_base.get("non_exec_markers", [])
        res_markers = self.bundle.syntax_base.get("residual_risk_keywords", [])
        is_question = text.endswith(("?", "？", "吗"))
        has_consult = any(mk in text for mk in non_exec_markers if mk not in ("如果", "假如"))
        has_hypo_q = any(mk in text for mk in ("如果", "假如")) and is_question
        has_res_exec = any(rk in text for rk in res_markers) and not is_question

        if (has_consult or has_hypo_q) and not has_res_exec:
            speech_act = "NON_EXECUTE_CONSULT"
        elif op_type == "confirm":
            speech_act = "CONFIRM_OR_ANSWER"
        else:
            speech_act = "EXECUTE"
        return cues, speech_act

    def extract(self, norm: NormalizationResult) -> ExtractionResult:
        """Run all 6 p69 Step 2 operations cleanly on top of Step 1 NormalizationResult."""
        text = norm.normalized_text
        phrase_hits = self._scan_phrases(text)
        objects = self._extract_objects(norm)
        valid_slots, locs, preconds, logic, unsupported = self._extract_constraints(norm, phrase_hits, objects)
        goals = self._extract_goals(phrase_hits, objects, valid_slots)
        op_type, pos_acts, neg_scopes, polarity = self._extract_operations_and_negations(text)
        corefs, mem_cues = self._extract_coref_and_memory(text)
        syntax_cues, speech_act = self._extract_syntax_and_speech_act(text, op_type, norm.input_modality)

        return ExtractionResult(
            request_id=norm.request_id,
            input_modality=norm.input_modality,
            normalized_text=text,
            objects=objects,
            goals=goals,
            slots=valid_slots,
            locations=locs,
            preconditions=preconds,
            condition_logic=logic,
            unsupported_params=unsupported,
            operation_type=op_type,
            positive_actions=pos_acts,
            negation_scopes=neg_scopes,
            polarity=polarity,
            coreferences=corefs,
            memory_cues=mem_cues,
            syntax_cues=syntax_cues,
            speech_act=speech_act,
        )
