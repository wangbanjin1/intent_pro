"""PPT p69 Step 1: Domain-agnostic Data Normalization (5 ops + 3GPP Option 1 entry adapter)."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .models import REQUIRED_3GPP_OPT1_KEYS, RawRequest
from .rule_compiler import CompiledRuleBundle

logger = logging.getLogger(__name__)

_CN_DIGITS: dict[str, int] = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def parse_cn_or_arabic_number(token: str) -> float | None:
    """Parse Arabic numerals or common Chinese numerals (0..99, e.g. '七', '十一', '三十五', '一个半')."""
    s = token.strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    if s in ("半", "半个"):
        return 0.5
    if s.endswith("个半") or s.endswith("点半"):
        base = parse_cn_or_arabic_number(s[:-2])
        return (base + 0.5) if base is not None else None
    if s.endswith("半") and len(s) >= 2:
        base = parse_cn_or_arabic_number(s[:-1])
        return (base + 0.5) if base is not None else None
    s = s.rstrip("个")
    if s == "十":
        return 10.0
    if "十" in s:
        parts = s.split("十", 1)
        tens = 1 if parts[0] == "" else _CN_DIGITS.get(parts[0])
        ones = 0 if parts[1] == "" else _CN_DIGITS.get(parts[1])
        if tens is not None and ones is not None:
            return float(tens * 10 + ones)
        return None
    if len(s) == 1 and s in _CN_DIGITS:
        return float(_CN_DIGITS[s])
    return None


@dataclass
class LexiconSpanMatch:
    """One alias or abbreviation hit with exact character span and disambiguation state."""

    match_type: str  # alias | abbreviation
    raw_text: str
    span: tuple[int, int]
    canonical_name: str
    candidate_entity_ids: list[str]
    resolved_entity_id: str | None = None
    disambiguation_cue: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "match_type": self.match_type,
            "raw_text": self.raw_text,
            "span": list(self.span),
            "canonical_name": self.canonical_name,
            "candidate_entity_ids": self.candidate_entity_ids,
            "resolved_entity_id": self.resolved_entity_id,
            "disambiguation_cue": self.disambiguation_cue,
        }


@dataclass
class NumericUnitMatch:
    """One normalized numeric value + standard unit with raw span."""

    slot_key: str
    raw_text: str
    span: tuple[int, int]
    standard_value: int | float
    standard_unit: str
    comparison_op: str = "eq"  # le | ge | eq

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_key": self.slot_key,
            "raw_text": self.raw_text,
            "span": list(self.span),
            "standard_value": self.standard_value,
            "standard_unit": self.standard_unit,
            "comparison_op": self.comparison_op,
        }


@dataclass
class NormalizedTimeExpression:
    """Normalized temporal expression anchored to request_time when available."""

    expr_type: str  # explicit_range | start_plus_duration | relative_offset_plus_duration | start_only | duration_only
    raw_text: str
    span: tuple[int, int]
    target_date: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    duration_min: int | None = None
    relative_offset_min: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "expr_type": self.expr_type,
            "raw_text": self.raw_text,
            "span": list(self.span),
            "target_date": self.target_date,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_min": self.duration_min,
            "relative_offset_min": self.relative_offset_min,
        }


@dataclass
class NormalizationResult:
    """Complete auditable output of p69 Step 1 Data Normalization."""

    request_id: str
    input_modality: str
    request_time: str | None
    raw_text: str
    normalized_text: str
    domain_hint: str | None = None
    structured_fields: dict[str, str] = field(default_factory=dict)
    alias_matches: list[LexiconSpanMatch] = field(default_factory=list)
    abbreviation_matches: list[LexiconSpanMatch] = field(default_factory=list)
    numeric_matches: list[NumericUnitMatch] = field(default_factory=list)
    time_matches: list[NormalizedTimeExpression] = field(default_factory=list)
    parse_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "input_modality": self.input_modality,
            "request_time": self.request_time,
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "domain_hint": self.domain_hint,
            "structured_fields": self.structured_fields,
            "alias_matches": [m.to_dict() for m in self.alias_matches],
            "abbreviation_matches": [m.to_dict() for m in self.abbreviation_matches],
            "numeric_matches": [m.to_dict() for m in self.numeric_matches],
            "time_matches": [m.to_dict() for m in self.time_matches],
            "parse_errors": self.parse_errors,
        }


class _TrieNode:
    __slots__ = ("children", "payloads")

    def __init__(self) -> None:
        self.children: dict[str, _TrieNode] = {}
        self.payloads: list[tuple[str, Any]] = []


class DataNormalizer:
    """Executes all 5 p69 Step 1 operations cleanly using CompiledRuleBundle."""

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

    # --- Op 1.1: Text format unification ---
    @staticmethod
    def unify_text_format(text: str) -> str:
        norm = unicodedata.normalize("NFKC", text)
        norm = norm.replace("～", "~").replace("—", "-").replace("–", "-")
        norm = re.sub(r"\s+", " ", norm).strip()
        return norm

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

    @staticmethod
    def _is_abbreviation(raw: str, canonical_app: str) -> bool:
        if raw.isascii() and len(raw) <= 6 and raw.lower() != canonical_app.lower():
            return True
        if len(raw) <= 2 and raw != canonical_app:
            return True
        return False

    # --- Op 1.2 & 1.3: Alias Trie longest-match + Abbreviation boundary & context disambiguation ---
    def _match_entities_and_abbrevs(
        self,
        text: str,
    ) -> tuple[list[LexiconSpanMatch], list[LexiconSpanMatch]]:
        lower = text.lower()
        n = len(lower)
        raw_hits: list[tuple[str, Any, str, int, int]] = []
        i = 0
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
                    raw_hits.append((kind, payload, raw, i, best_end))
                i = best_end
            else:
                i += 1

        sub_hits = [(pl, r, s, e) for k, pl, r, s, e in raw_hits if k == "sub_service"]
        # Also detect colloquial quantifier-inserted sub-services (e.g. '开个直播', '看会儿直播', '开个会')
        quant_pat = re.compile(r"([开看打刷])(?:一?[个场把局次下]|一会儿|会|一下)([直视会游][播频议戏]?)")
        for qm in quant_pat.finditer(text):
            compact = (qm.group(1) + qm.group(2)).lower()
            if compact in self.bundle.sub_service_to_categories:
                cats = sorted(self.bundle.sub_service_to_categories[compact])
                sub_hits.append((cats, compact, qm.start(), qm.end()))
            elif compact == "开会" and "会议" in self.bundle.sub_service_to_categories:
                cats = sorted(self.bundle.sub_service_to_categories["会议"])
                sub_hits.append((cats, "会议", qm.start(), qm.end()))

        alias_out: list[LexiconSpanMatch] = []
        abbrev_out: list[LexiconSpanMatch] = []

        for kind, payload, raw, start, end in raw_hits:
            if kind != "entity":
                continue
            cands = list(payload)
            # Context disambiguation via nearby sub-service or traffic-direction cues (within +/- 14 chars)
            nearby_cats: set[str] = set()
            cue_texts: list[str] = []
            for cats, sraw, ss, se in sub_hits:
                if abs(ss - end) <= 14 or abs(start - se) <= 14:
                    nearby_cats.update(cats)
                    cue_texts.append(sraw)

            resolved = None
            narrowed = cands
            if cue_texts:
                # Prefer exact/substring match on entity.sub_service before falling back to category_key
                exact_sub = [
                    e
                    for e in cands
                    if any(
                        cue == self.bundle.entities[e].get("sub_service", "").lower()
                        or cue in self.bundle.entities[e].get("sub_service", "").lower()
                        for cue in (c.lower() for c in cue_texts)
                    )
                ]
                if exact_sub:
                    narrowed = exact_sub
                elif nearby_cats:
                    filtered = [e for e in cands if self.bundle.entities[e].get("category_key") in nearby_cats]
                    if filtered:
                        narrowed = filtered
            distinct_cats = list(dict.fromkeys(self.bundle.entities[e]["category_key"] for e in narrowed if e in self.bundle.entities))
            if len(distinct_cats) == 1 and narrowed:
                resolved = narrowed[0]

            first_ent = self.bundle.entities[narrowed[0]]
            canonical = first_ent["name"] if resolved else first_ent.get("canonical_app", raw)
            is_abbr = self._is_abbreviation(raw, first_ent.get("canonical_app", ""))
            item = LexiconSpanMatch(
                match_type="abbreviation" if is_abbr else "alias",
                raw_text=raw,
                span=(start, end),
                canonical_name=canonical,
                candidate_entity_ids=narrowed,
                resolved_entity_id=resolved,
                disambiguation_cue=",".join(dict.fromkeys(cue_texts)),
            )
            (abbrev_out if is_abbr else alias_out).append(item)

        return alias_out, abbrev_out

    # --- Op 1.4: Numeric & unit unification ---
    def _detect_comparison_op(self, text: str, start: int, end: int, default_op: str) -> str:
        window = text[max(0, start - 6) : min(len(text), end + 5)]
        ops = self.bundle.slot_patterns.get("comparison_operators", {})
        for op_name in ("le", "ge", "eq"):
            for kw in ops.get(op_name, []):
                if kw in window:
                    return op_name
        return default_op

    def _extract_numeric_units(self, text: str) -> list[NumericUnitMatch]:
        results: list[NumericUnitMatch] = []
        for ext in self.bundle.slot_patterns.get("numeric_extractors", []):
            pat = ext.get("pattern", "")
            if not pat:
                continue
            for m in re.finditer(pat, text, flags=re.IGNORECASE):
                raw = m.group(0).strip()
                skey = ext["slot_key"]
                val_map = ext.get("value_map") or {}
                tok = m.group(1).lower()
                if tok in val_map:
                    val: int | float = val_map[tok]
                elif ext.get("unit_scale"):
                    num = float(m.group(1))
                    unit_tok = m.group(2).lower()
                    val = round(num * ext["unit_scale"].get(unit_tok, 1), 4)
                    if float(val).is_integer():
                        val = int(val)
                else:
                    digits = re.sub(r"\D", "", tok)
                    val = int(digits) if digits else 0
                op = self._detect_comparison_op(text, m.start(), m.end(), ext.get("default_op", "eq"))
                results.append(
                    NumericUnitMatch(
                        slot_key=skey,
                        raw_text=raw,
                        span=(m.start(), m.end()),
                        standard_value=val,
                        standard_unit=ext.get("unit", ""),
                        comparison_op=op,
                    )
                )
        return results

    # --- Op 1.5: Temporal expression unification (4 styles + relative date anchoring) ---
    @staticmethod
    def _parse_base_dt(request_time: str | None) -> datetime | None:
        if not request_time:
            return None
        s = request_time.strip().replace("T", " ")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y年%m月%d日%H时%M分", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                continue
        return None

    @staticmethod
    def _resolve_date_str(day_word: str, base_dt: datetime | None) -> str | None:
        if not base_dt:
            m_md = re.search(r"(\d{1,2})月(\d{1,2})[日号]", day_word)
            return f"????-{int(m_md.group(1)):02d}-{int(m_md.group(2)):02d}" if m_md else None
        m_md = re.search(r"(\d{1,2})月(\d{1,2})[日号]", day_word)
        if m_md:
            return f"{base_dt.year}-{int(m_md.group(1)):02d}-{int(m_md.group(2)):02d}"
        if any(w in day_word for w in ("明天", "明晚", "明早")):
            return (base_dt + timedelta(days=1)).strftime("%Y-%m-%d")
        if "后天" in day_word:
            return (base_dt + timedelta(days=2)).strftime("%Y-%m-%d")
        return base_dt.strftime("%Y-%m-%d")

    @staticmethod
    def _clock_to_hhmm(period: str, hour_raw: str, min_raw: str, half: bool) -> tuple[int, int] | None:
        h_val = parse_cn_or_arabic_number(hour_raw)
        if h_val is None:
            return None
        hour = int(h_val)
        minute = 30 if half else (int(parse_cn_or_arabic_number(min_raw) or 0) if min_raw else 0)
        if period in ("下午", "晚上", "今晚", "明晚", "晚间") and 1 <= hour <= 11:
            hour += 12
        elif period == "中午" and 1 <= hour <= 5:
            hour += 12
        elif period == "凌晨" and hour == 12:
            hour = 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return hour, minute

    def _extract_duration_minutes(self, text: str) -> tuple[int | None, str, tuple[int, int]]:
        pat = (
            r"(?:大概|大约|约|一共|持续|用|玩|开|需要)?\s*"
            r"(\d+(?:\.\d+)?|[一二两三四五六七八九十]+个?半?|半个?)\s*"
            r"(小时|个小时|分钟|min|h)"
        )
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            # Guard against matching relative offset '83分钟后'
            after = text[m.end() : m.end() + 2]
            if after.startswith("后") or after.startswith("之后") or after.startswith("以后"):
                continue
            num = parse_cn_or_arabic_number(m.group(1))
            if num is None:
                continue
            unit = m.group(2).lower()
            mins = int(round(num * 60)) if unit in ("小时", "个小时", "h") else int(round(num))
            if mins > 0:
                return mins, m.group(0).strip(), (m.start(), m.end())
        return None, "", (0, 0)

    def _extract_time_expressions(self, text: str, request_time: str | None) -> list[NormalizedTimeExpression]:
        base_dt = self._parse_base_dt(request_time)
        day_m = re.search(r"(今天|今晚|今早|明天|明晚|明早|后天|\d{1,2}月\d{1,2}[日号])", text)
        day_word = day_m.group(1) if day_m else ""
        default_period = "晚上" if day_word in ("今晚", "明晚") else ("上午" if day_word in ("今早", "明早") else "")
        target_date = self._resolve_date_str(day_word, base_dt)
        dur_min, dur_raw, dur_span = self._extract_duration_minutes(text)

        # Style A: Relative offset + duration (e.g. '大约83分钟后开始，需要一个半小时')
        rel_pat = r"(?:大约|大概|约)?(\d+(?:\.\d+)?|[一二两三四五六七八九十]+个?半?|半个?)\s*(分钟|小时|个小时)(?:之?后|以后)"
        rel_m = re.search(rel_pat, text)
        if rel_m:
            val = parse_cn_or_arabic_number(rel_m.group(1))
            if val is not None:
                off_min = int(round(val * 60)) if "小时" in rel_m.group(2) else int(round(val))
                st_str, et_str, tdate = None, None, target_date
                if base_dt:
                    st_dt = base_dt + timedelta(minutes=off_min)
                    tdate = st_dt.strftime("%Y-%m-%d")
                    st_str = st_dt.strftime("%H:%M")
                    if dur_min:
                        et_str = (st_dt + timedelta(minutes=dur_min)).strftime("%H:%M")
                raw_comb = f"{rel_m.group(0)} + {dur_raw}" if dur_raw else rel_m.group(0)
                return [
                    NormalizedTimeExpression(
                        expr_type="relative_offset_plus_duration" if dur_min else "relative_offset",
                        raw_text=raw_comb,
                        span=(rel_m.start(), max(rel_m.end(), dur_span[1])),
                        target_date=tdate,
                        start_time=st_str,
                        end_time=et_str,
                        duration_min=dur_min,
                        relative_offset_min=off_min,
                    )
                ]

        # Style B: Explicit start-to-end range (Arabic 24h OR Chinese spoken clock)
        h_tok = r"(\d{1,2}|[一二两三四五六七八九十]{1,3})"
        p_tok = r"(上午|下午|晚上|晚间|今晚|明晚|早间|凌晨|中午)?"
        clock_unit = r"(?:[:：](\d{1,2})|[点时](?:(半)|(\d{1,2})分?)?)"
        range_pat = (
            f"{p_tok}{h_tok}{clock_unit}"
            r"\s*(?:到|至|-|~)\s*"
            f"{p_tok}{h_tok}{clock_unit}"
        )
        rm = re.search(range_pat, text)
        if rm:
            p1 = rm.group(1) or default_period
            t1 = self._clock_to_hhmm(p1, rm.group(2), rm.group(3) or rm.group(5) or "", bool(rm.group(4)))
            p2 = rm.group(6) or p1
            t2 = self._clock_to_hhmm(p2, rm.group(7), rm.group(8) or rm.group(10) or "", bool(rm.group(9)))
            if t1 and t2:
                m1 = t1[0] * 60 + t1[1]
                m2 = t2[0] * 60 + t2[1]
                calc_dur = (m2 - m1) if m2 > m1 else (m2 + 1440 - m1)
                return [
                    NormalizedTimeExpression(
                        expr_type="explicit_range",
                        raw_text=rm.group(0).strip(),
                        span=(rm.start(), rm.end()),
                        target_date=target_date,
                        start_time=f"{t1[0]:02d}:{t1[1]:02d}",
                        end_time=f"{t2[0]:02d}:{t2[1]:02d}",
                        duration_min=calc_dur,
                    )
                ]

        # Style C: Single start clock (+ optional duration -> infer end_time)
        single_pat = rf"{p_tok}{h_tok}(?:[:：](\d{{1,2}})|[点时](?:(半)|(\d{{1,2}})分?)?)"
        sm = re.search(single_pat, text)
        if sm:
            p1 = sm.group(1) or default_period
            t1 = self._clock_to_hhmm(p1, sm.group(2), sm.group(3) or sm.group(5) or "", bool(sm.group(4)))
            if t1:
                st_str = f"{t1[0]:02d}:{t1[1]:02d}"
                et_str = None
                if dur_min:
                    end_total = (t1[0] * 60 + t1[1] + dur_min) % 1440
                    et_str = f"{end_total // 60:02d}:{end_total % 60:02d}"
                raw_comb = f"{sm.group(0)} + {dur_raw}" if dur_raw else sm.group(0)
                return [
                    NormalizedTimeExpression(
                        expr_type="start_plus_duration" if dur_min else "start_only",
                        raw_text=raw_comb.strip(),
                        span=(sm.start(), max(sm.end(), dur_span[1])),
                        target_date=target_date,
                        start_time=st_str,
                        end_time=et_str,
                        duration_min=dur_min,
                    )
                ]

        # Style D: Duration only
        if dur_min:
            return [
                NormalizedTimeExpression(
                    expr_type="duration_only",
                    raw_text=dur_raw,
                    span=dur_span,
                    target_date=target_date,
                    duration_min=dur_min,
                )
            ]
        return []

    def normalize(self, req: RawRequest) -> NormalizationResult:
        """Run all 5 p69 Step 1 operations on a natural language or 3GPP Option 1 request."""
        parse_errors: list[str] = []
        structured_fields: dict[str, str] = {}
        domain_hint: str | None = None

        if req.semi_structured_3gpp_opt1 is not None:
            obj = req.semi_structured_3gpp_opt1
            missing = [k for k in REQUIRED_3GPP_OPT1_KEYS if k not in obj]
            extra = [k for k in obj if k not in REQUIRED_3GPP_OPT1_KEYS]
            if missing:
                parse_errors.append(f"missing_3gpp_opt1_keys:{missing}")
            if extra:
                parse_errors.append(f"extra_3gpp_opt1_keys:{extra}")
            for k in REQUIRED_3GPP_OPT1_KEYS:
                if k in obj:
                    structured_fields[k] = self.unify_text_format(str(obj[k]))
            itype = structured_fields.get("Intent type", "").lower()
            domain_hint = self.bundle.intent_type_to_domain.get(itype)
            raw_text = "；".join(
                structured_fields.get(k, "")
                for k in ("Object", "Constraint", "target", "Intent Description")
                if structured_fields.get(k)
            )
        else:
            raw_text = req.text

        norm_text = self.unify_text_format(raw_text)
        aliases, abbrevs = self._match_entities_and_abbrevs(norm_text)
        numerics = self._extract_numeric_units(norm_text)
        times = self._extract_time_expressions(norm_text, req.request_time)

        return NormalizationResult(
            request_id=req.request_id,
            input_modality=req.input_modality,
            request_time=req.request_time,
            raw_text=raw_text,
            normalized_text=norm_text,
            domain_hint=domain_hint,
            structured_fields=structured_fields,
            alias_matches=aliases,
            abbreviation_matches=abbrevs,
            numeric_matches=numerics,
            time_matches=times,
            parse_errors=parse_errors,
        )
