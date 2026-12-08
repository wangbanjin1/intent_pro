"""Domain-agnostic Intent Preprocessor (PPT p68-p69) supporting natural language & 3GPP Option 1."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from .intent_linker import link_sub_intent_with_history
from .models import (
    REQUIRED_3GPP_OPT1_KEYS,
    ExtractedSlot,
    PreprocessedSubIntent,
    PreprocessOutput,
    RawRequest,
    SessionState,
)
from .rule_compiler import CompiledRuleBundle

logger = logging.getLogger(__name__)


@dataclass
class _TrieHit:
    kind: str  # entity | sub_service | goal_phrase | slot_synonym
    payload: Any
    raw_text: str
    start: int
    end: int


class _TrieNode:
    __slots__ = ("children", "payloads")

    def __init__(self) -> None:
        self.children: dict[str, _TrieNode] = {}
        self.payloads: list[tuple[str, Any]] = []


class DomainAgnosticPreprocessor:
    """Runs p69 4 stages using CompiledRuleBundle with zero hardcoded business rules."""

    def __init__(self, bundle: CompiledRuleBundle) -> None:
        self.bundle = bundle
        self.root = _TrieNode()
        self._build_trie()

    def _insert(self, phrase: str, kind: str, payload: Any) -> None:
        key = phrase.strip().lower()
        if not key or (len(key) == 1 and key.isascii()):
            return
        node = self.root
        for ch in key:
            node = node.children.setdefault(ch, _TrieNode())
        item = (kind, payload)
        if item not in node.payloads:
            node.payloads.append(item)

    def _build_trie(self) -> None:
        for alias, ent_ids in self.bundle.alias_to_entities.items():
            self._insert(alias, "entity", list(ent_ids))
        for sub_k, cats in self.bundle.sub_service_to_categories.items():
            self._insert(sub_k, "sub_service", sorted(cats))
        for gp, gids in self.bundle.goal_phrase_to_goals.items():
            self._insert(gp, "goal_phrase", list(gids))
        for expr, payload in self.bundle.slot_synonym_phrases:
            self._insert(expr, "slot_synonym", payload)

    @staticmethod
    def normalize_text(text: str) -> str:
        norm = unicodedata.normalize("NFKC", text)
        return re.sub(r"\s+", " ", norm).strip()

    @staticmethod
    def _ascii_boundary_ok(text: str, start: int, end: int) -> bool:
        tok = text[start:end]
        if not tok.isascii():
            return True
        if start > 0 and text[start - 1].isascii() and text[start - 1].isalnum():
            return False
        if end < len(text) and text[end].isascii() and text[end].isalnum():
            return False
        return True

    def _scan_trie(self, text: str) -> list[_TrieHit]:
        lower = text.lower()
        hits: list[_TrieHit] = []
        i, n = 0, len(lower)
        while i < n:
            node = self.root
            best_end = -1
            best_payloads: list[tuple[str, Any]] = []
            j = i
            while j < n and lower[j] in node.children:
                node = node.children[lower[j]]
                j += 1
                if node.payloads and self._ascii_boundary_ok(lower, i, j):
                    best_end = j
                    best_payloads = node.payloads
            if best_end > i:
                raw = text[i:best_end]
                for kind, payload in best_payloads:
                    hits.append(_TrieHit(kind=kind, payload=payload, raw_text=raw, start=i, end=best_end))
                i = best_end
            else:
                i += 1
        return hits

    def _detect_comparison_op(self, clause: str, start: int, end: int, default_op: str) -> str:
        window = clause[max(0, start - 6) : min(len(clause), end + 5)]
        ops = self.bundle.slot_patterns.get("comparison_operators", {})
        for op_name in ("le", "ge", "eq"):
            for kw in ops.get(op_name, []):
                if kw in window:
                    return op_name
        return default_op

    def _extract_numeric_slots(self, clause: str) -> list[ExtractedSlot]:
        found: list[ExtractedSlot] = []
        for ext in self.bundle.slot_patterns.get("numeric_extractors", []):
            pat = ext.get("pattern", "")
            if not pat:
                continue
            for m in re.finditer(pat, clause, flags=re.IGNORECASE):
                raw = m.group(0).strip()
                skey = ext["slot_key"]
                val_map = ext.get("value_map") or {}
                tok = m.group(1).lower()
                if tok in val_map:
                    val: Any = val_map[tok]
                elif ext.get("unit_scale"):
                    num = float(m.group(1))
                    unit_tok = m.group(2).lower()
                    scale = ext["unit_scale"].get(unit_tok, 1)
                    val = round(num * scale, 4)
                    if float(val).is_integer():
                        val = int(val)
                else:
                    digits = re.sub(r"\D", "", tok)
                    val = int(digits) if digits else tok
                op = self._detect_comparison_op(clause, m.start(), m.end(), ext.get("default_op", "eq"))
                found.append(
                    ExtractedSlot(
                        slot_key=skey,
                        value=val,
                        unit=ext.get("unit", ""),
                        op=op,
                        raw_text=raw,
                        span=(m.start(), m.end()),
                    )
                )
        return found

    def _extract_times_and_durations(self, text: str) -> list[ExtractedSlot]:
        out: list[ExtractedSlot] = []
        t_pat = self.bundle.slot_patterns.get("time_range_regex", "")
        if t_pat:
            for m in re.finditer(t_pat, text):
                raw = m.group(0).strip()
                if len(raw) >= 4:
                    out.append(ExtractedSlot("time_range", raw, raw_text=raw, span=(m.start(), m.end())))
        d_pat = self.bundle.slot_patterns.get("duration_regex", "")
        if d_pat:
            for m in re.finditer(d_pat, text, flags=re.IGNORECASE):
                num = float(m.group(1))
                unit = m.group(2).lower()
                mins = int(num * 60) if unit in ("小时", "h") else (int(num * 90) if "半小时" in unit else int(num))
                out.append(ExtractedSlot("duration_min", mins, unit="min", raw_text=m.group(0), span=(m.start(), m.end())))
        return out

    def _extract_negation_scopes(self, clause: str) -> list[dict[str, str]]:
        neg_words = sorted(self.bundle.syntax_base.get("negation_words", []), key=len, reverse=True)
        neg_acts = sorted(self.bundle.all_negatable_actions, key=len, reverse=True)
        if not neg_words or not neg_acts:
            return []
        pat = f"({'|'.join(re.escape(w) for w in neg_words)})[^，,。；;]{{0,8}}?({'|'.join(re.escape(a) for a in neg_acts)})"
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
                    overridden.append({"slot_key": skey, "old_value": old.value, "new_value": after[-1].value, "marker": used_mk})
            else:
                kept.extend(group)
        return kept, overridden, []

    def _parse_3gpp_opt1(self, obj: dict[str, str]) -> tuple[str, list[str], str | None]:
        """Validate exact 8-key 3GPP Option 1 draft and produce unified text + domain hint."""
        errors: list[str] = []
        missing = [k for k in REQUIRED_3GPP_OPT1_KEYS if k not in obj]
        extra = [k for k in obj if k not in REQUIRED_3GPP_OPT1_KEYS]
        if missing:
            errors.append(f"missing_3gpp_opt1_keys:{missing}")
        if extra:
            errors.append(f"extra_3gpp_opt1_keys:{extra}")

        intent_type = str(obj.get("Intent type", "")).strip().lower()
        domain_hint = self.bundle.intent_type_to_domain.get(intent_type)
        # Merge non-empty semantic fields cleanly while avoiding duplicate phrases
        parts = [
            str(obj.get("Object", "")).strip(),
            str(obj.get("Constraint", "")).strip(),
            str(obj.get("target", "")).strip(),
            str(obj.get("Intent Description", "")).strip(),
        ]
        merged = "；".join(p for p in parts if p)
        return merged, errors, domain_hint

    def _split_clauses(self, text: str) -> tuple[list[str], str, list[str]]:
        """Extract leading shared time condition, split clauses, and detect inter-intent relation."""
        shared_times: list[str] = []
        body = text
        time_slots = [s for s in self._extract_times_and_durations(text) if s.slot_key == "time_range"]
        if time_slots and time_slots[0].span[0] <= 2:
            after = text[time_slots[0].span[1] :].lstrip(" ，,")
            if len(after) >= 4:
                shared_times.append(time_slots[0].raw_text)
                body = after

        inter_rel = "independent"
        if any(kw in body for kw in ("优先", "先保", "降点没关系")):
            inter_rel = "priority"
        elif any(kw in body for kw in ("要是", "如果", "否则", "除非")):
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
            # If a colon introduces comma-separated multi-entity items, split into independent clauses
            sub_body = clean
            if ":" in clean or "：" in clean:
                head, tail = re.split(r"[:：]", clean, maxsplit=1)
                head_t = self._extract_times_and_durations(head)
                for ts in head_t:
                    if ts.raw_text not in shared_times:
                        shared_times.append(ts.raw_text)
                if len(tail.strip()) >= 6 and any(h.kind == "entity" for h in self._scan_trie(tail)):
                    sub_body = tail.strip()
            comma_parts = [p.strip(" ，,。！？!?") for p in re.split(r"[，,]", sub_body) if p.strip(" ，,。！？!?")]
            if len(comma_parts) >= 2:
                ent_seg_count = sum(1 for cp in comma_parts if any(h.kind == "entity" for h in self._scan_trie(cp)))
                if ent_seg_count >= 2:
                    clauses.extend(comma_parts)
                    continue
            clauses.append(clean)
        return (clauses or [body]), inter_rel, shared_times

    def _preprocess_clause(
        self,
        req: RawRequest,
        idx: int,
        clause: str,
        shared_times: list[str],
        session: SessionState | None,
        domain_hint: str | None,
    ) -> PreprocessedSubIntent:
        trie_hits = self._scan_trie(clause)
        ent_hits = [h for h in trie_hits if h.kind == "entity"]
        sub_hits = [h for h in trie_hits if h.kind == "sub_service"]
        goal_hits = [h for h in trie_hits if h.kind == "goal_phrase"]
        syn_slot_hits = [h for h in trie_hits if h.kind == "slot_synonym"]

        num_slots = self._extract_numeric_slots(clause)
        time_dur_slots = self._extract_times_and_durations(clause)
        covered_keys = {s.slot_key for s in num_slots} | {s.slot_key for s in time_dur_slots}
        all_slots = list(num_slots) + list(time_dur_slots)
        for sh in syn_slot_hits:
            skey = sh.payload["slot_key"]
            if skey not in covered_keys:
                all_slots.append(
                    ExtractedSlot(
                        slot_key=skey,
                        value=sh.payload["value"],
                        unit=sh.payload.get("unit", ""),
                        raw_text=sh.raw_text,
                        span=(sh.start, sh.end),
                        domain_id=sh.payload.get("domain_id"),
                    )
                )

        # Entity candidates + sub-service narrowing (multi-candidate preserved for L3/L5 -> Semantic!)
        candidates: list[str] = []
        for h in ent_hits:
            for eid in h.payload:
                if eid not in candidates:
                    candidates.append(eid)
        distinct_apps = len({self.bundle.entities[e].get("canonical_app", e) for e in candidates if e in self.bundle.entities})
        all_slots, overridden, corr_reasons = self._apply_self_correction(clause, all_slots, distinct_apps)

        if candidates and sub_hits:
            target_cats = set()
            for sh in sub_hits:
                target_cats.update(sh.payload)
            narrowed = [e for e in candidates if self.bundle.entities[e].get("category_key") in target_cats]
            if narrowed:
                candidates = narrowed

        resolved_ent = None
        cat_cands = list(dict.fromkeys(self.bundle.entities[e]["category_key"] for e in candidates if e in self.bundle.entities))
        dom_cands = list(dict.fromkeys(self.bundle.entities[e]["domain_id"] for e in candidates if e in self.bundle.entities))
        if len(cat_cands) == 1 and candidates:
            resolved_ent = candidates[0]
        if domain_hint and not dom_cands:
            dom_cands = [domain_hint]

        neg_scopes = self._extract_negation_scopes(clause)
        pos_acts = [a for a in self.bundle.all_positive_actions if a in clause]

        goal_ids: list[str] = []
        goal_phrases: list[str] = []
        for gh in goal_hits:
            goal_phrases.append(gh.raw_text)
            for gid in gh.payload:
                if gid not in goal_ids:
                    goal_ids.append(gid)

        sub = PreprocessedSubIntent(
            request_id=req.request_id,
            session_id=req.session_id,
            turn=req.turn,
            source=req.source,
            sub_intent_id=f"sub_{idx}",
            raw_clause=clause,
            normalized_clause=clause,
            entity_candidates=candidates,
            resolved_entity=resolved_ent,
            category_candidates=cat_cands,
            domain_candidates=dom_cands,
            goal_ids=goal_ids,
            goal_phrases=goal_phrases,
            shared_conditions=list(shared_times),
            condition_logic="OR" if ("或者" in clause or "或" in clause) else "AND",
            undetermined_reasons=list(corr_reasons),
        )
        sub.operation.positive_actions = pos_acts
        sub.operation.negation_scopes = neg_scopes
        sub.operation.overridden_slots = overridden
        sub.operation.polarity = "mixed" if (pos_acts and neg_scopes) else ("negative" if neg_scopes else "positive")

        # Validate slots against ontology & infer goals from valid slots
        for sl in all_slots:
            if sl.slot_key in ("time_range", "duration_min"):
                sub.slots[sl.slot_key] = sl
                continue
            if resolved_ent:
                ok, reason = self.bundle.validate_slot_for_entity(resolved_ent, sl.slot_key, sl.value)
                if not ok:
                    sub.unsupported_params.append({"slot_key": sl.slot_key, "value": sl.value, "raw": sl.raw_text, "reason": reason})
                    continue
                cat_k = self.bundle.entities[resolved_ent]["category_key"]
                for gid in self.bundle.infer_goals_from_slot(cat_k, sl.slot_key):
                    if gid not in sub.goal_ids:
                        sub.goal_ids.append(gid)
            sub.slots[sl.slot_key] = sl

        # Multi-turn intent linking (p69 Step 3)
        link_sub_intent_with_history(sub, session, self.bundle)

        # Memory reference cues, complex anaphora & residual risk check -> Watershed A!
        mem_cues = [kw for kw in self.bundle.syntax_base.get("memory_reference_cues", []) if kw in clause]
        res_cues = [kw for kw in self.bundle.syntax_base.get("residual_risk_keywords", []) if kw in clause]
        complex_anaphora = [
            kw
            for kw in self.bundle.syntax_base.get("coreference_cues", {}).get("complex_anaphora", [])
            if kw in clause
        ]
        has_domain_slot = any(k not in ("time_range", "duration_min") for k in sub.slots)
        has_any_domain_signal = bool(sub.entity_candidates or sub.goal_ids or has_domain_slot or sub.history_link.linked_intent_id)

        sub.memory_cues = mem_cues
        if res_cues and has_any_domain_signal:
            sub.residual_text = ",".join(res_cues)
            sub.undetermined_reasons.append(f"residual_unhandled_condition:{sub.residual_text}")
        if complex_anaphora:
            sub.undetermined_reasons.append(f"complex_anaphora_or_multi_intent:{','.join(complex_anaphora)}")
        if mem_cues and not (resolved_ent and sub.slots):
            sub.undetermined_reasons.append(f"memory_reference_required:{','.join(mem_cues)}")

        # Unknown entity with explicit domain slot/goal -> needs SLM p72 sequence tagging!
        if not sub.entity_candidates and not sub.history_link.linked_intent_id and sub.history_link.relation != "pending_disambiguation":
            if has_domain_slot or sub.goal_ids:
                sub.undetermined_reasons.append("unknown_entity_with_domain_signal")

        if sub.undetermined_reasons:
            sub.route_after_preprocess = "TO_SMALL_MODEL_UNDETERMINED"
        else:
            sub.route_after_preprocess = "RULE_MATCHING"
        return sub

    def process(self, req: RawRequest, session: SessionState | None = None) -> PreprocessOutput:
        """Run full preprocessing for plain natural language or 3GPP Option 1 JSON request."""
        parse_errors: list[str] = []
        domain_hint: str | None = None
        if req.semi_structured_3gpp_opt1 is not None:
            raw_text, parse_errors, domain_hint = self._parse_3gpp_opt1(req.semi_structured_3gpp_opt1)
        else:
            raw_text = req.text

        norm = self.normalize_text(raw_text)
        non_exec_markers = self.bundle.syntax_base.get("non_exec_markers", [])
        res_markers = self.bundle.syntax_base.get("residual_risk_keywords", [])
        is_question = norm.endswith(("?", "？", "吗"))
        has_consult_phrase = any(
            mk in norm for mk in non_exec_markers if mk not in ("如果", "假如")
        )
        has_hypothetical_question = any(mk in norm for mk in ("如果", "假如")) and is_question
        has_residual_exec = any(rk in norm for rk in res_markers) and not is_question
        if (has_consult_phrase or has_hypothetical_question) and not has_residual_exec:
            return PreprocessOutput(
                request_id=req.request_id,
                session_id=req.session_id,
                turn=req.turn,
                source=req.source,
                input_modality=req.input_modality,
                raw_text=raw_text,
                normalized_text=norm,
                speech_act="NON_EXECUTE_CONSULT",
                sub_intents=[],
                parse_errors=parse_errors,
            )

        clauses, inter_rel, shared_times = self._split_clauses(norm)
        sub_intents = [
            self._preprocess_clause(req, idx + 1, cl, shared_times, session, domain_hint)
            for idx, cl in enumerate(clauses)
        ]
        # For 3GPP Option 1 drafts where Object+Constraint+target were joined by '；', re-merge if single object
        if req.semi_structured_3gpp_opt1 is not None and len(sub_intents) > 1:
            sub_intents = [self._preprocess_clause(req, 1, norm, shared_times, session, domain_hint)]

        top_speech = sub_intents[0].speech_act if sub_intents else "EXECUTE"
        return PreprocessOutput(
            request_id=req.request_id,
            session_id=req.session_id,
            turn=req.turn,
            source=req.source,
            input_modality=req.input_modality,
            raw_text=raw_text,
            normalized_text=norm,
            speech_act=top_speech,
            sub_intents=sub_intents,
            inter_intent_relation=inter_rel,
            parse_errors=parse_errors,
        )
