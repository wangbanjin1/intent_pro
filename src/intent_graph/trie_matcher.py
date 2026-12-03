"""NFKC normalization, Trie longest-match dictionary matcher, and metric/time extractor."""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

from .models import SpanHit
from .ontology_graph import StaticOntologyGraph

logger = logging.getLogger(__name__)


class _TrieNode:
    __slots__ = ("children", "payloads")

    def __init__(self) -> None:
        self.children: dict[str, _TrieNode] = {}
        self.payloads: list[tuple[str, Any]] = []


class DictionaryTrieMatcher:
    """Compiled Trie built directly from StaticOntologyGraph aliases and synonyms."""

    def __init__(self, graph: StaticOntologyGraph) -> None:
        self.graph = graph
        self.root = _TrieNode()
        self._build_trie()

    def _insert(self, phrase: str, kind: str, payload: Any) -> None:
        key = phrase.strip().lower()
        if not key:
            return
        node = self.root
        for ch in key:
            node = node.children.setdefault(ch, _TrieNode())
        item = (kind, payload)
        if item not in node.payloads:
            node.payloads.append(item)

    def _build_trie(self) -> None:
        for alias, ent_ids in self.graph.alias_to_entities.items():
            self._insert(alias, "entity", list(ent_ids))
        for sub_name, biz_id in self.graph.metadata.get("sub_service_business_map", {}).items():
            self._insert(sub_name, "sub_service", {"sub_service": sub_name, "business_id": biz_id})
        slot_syn = self.graph.metadata.get("slot_synonyms", {})
        for res_key, cfg in slot_syn.get("resolution", {}).items():
            val = int(re.sub(r"\D", "", res_key))
            for expr in cfg.get("good_expressions", []):
                self._insert(expr, "metric_syn", {"metric_key": "resolution", "value": val, "unit": "p"})
        for rtt_key, cfg in slot_syn.get("rtt", {}).items():
            val = int(re.sub(r"\D", "", rtt_key))
            for expr in cfg.get("good_expressions", []):
                self._insert(expr, "metric_syn", {"metric_key": "rtt_ms", "value": val, "unit": "ms"})

    @staticmethod
    def normalize_text(text: str) -> str:
        norm = unicodedata.normalize("NFKC", text)
        norm = re.sub(r"\s+", " ", norm).strip()
        return norm

    @staticmethod
    def _is_ascii_boundary_ok(text: str, start: int, end: int) -> bool:
        token = text[start:end]
        if not token.isascii():
            return True
        # Guard short ASCII abbreviations (e.g. 'v', 'dy', 'wx') against matching inside words
        if start > 0 and text[start - 1].isascii() and text[start - 1].isalnum():
            return False
        if end < len(text) and text[end].isascii() and text[end].isalnum():
            return False
        return True

    def scan_trie(self, text: str) -> list[SpanHit]:
        """Greedy longest-match scan over normalized text."""
        lower = text.lower()
        hits: list[SpanHit] = []
        i = 0
        n = len(lower)
        while i < n:
            node = self.root
            best_end = -1
            best_payloads: list[tuple[str, Any]] = []
            j = i
            while j < n and lower[j] in node.children:
                node = node.children[lower[j]]
                j += 1
                if node.payloads and self._is_ascii_boundary_ok(lower, i, j):
                    best_end = j
                    best_payloads = node.payloads
            if best_end > i:
                raw = text[i:best_end]
                # Skip single-char ASCII 'v' unless explicitly standalone
                if len(raw) == 1 and raw.isascii():
                    i += 1
                    continue
                for kind, payload in best_payloads:
                    hits.append(SpanHit(kind=kind, value=payload, raw_text=raw, start=i, end=best_end))
                i = best_end
            else:
                i += 1
        return hits

    @staticmethod
    def extract_numeric_metrics(text: str) -> list[SpanHit]:
        """Extract explicit resolution, RTT, jitter, and bitrate values with spans."""
        hits: list[SpanHit] = []
        patterns = [
            ("resolution", r"(?:画质|分辨率|清晰度)?\s*(4k|2k|2160p?|1080p?|720p?|540p?|480p?|360p?|270p?)"),
            ("jitter_ms", r"抖动[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(ms|毫秒)"),
            ("rtt_ms", r"(?:时延|延迟|rtt)[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(ms|毫秒)"),
            ("bitrate_kbps", r"(?:码率|带宽)[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(mbps|kbps|m|k)"),
        ]
        for m_key, pat in patterns:
            for m in re.finditer(pat, text, flags=re.IGNORECASE):
                raw = m.group(0).strip()
                if m_key == "resolution":
                    tok = m.group(1).lower()
                    val = 2160 if tok == "4k" else (1440 if tok == "2k" else int(re.sub(r"\D", "", tok)))
                elif m_key == "bitrate_kbps":
                    num = float(m.group(1))
                    unit = m.group(2).lower()
                    val = int(num * 1000) if unit in ("mbps", "m") else int(num)
                else:
                    val = float(m.group(1))
                hits.append(
                    SpanHit(
                        kind="metric",
                        value={"metric_key": m_key, "value": val},
                        raw_text=raw,
                        start=m.start(),
                        end=m.end(),
                    )
                )
        return hits

    @staticmethod
    def extract_time_expressions(text: str) -> list[SpanHit]:
        """Extract time ranges such as '今晚8点到10点' or '今天上午10点到11点半'."""
        pat = (
            r"(?:今天|明天|今晚|明晚|每日|每天|每周[一二三四五六日天]|"
            r"\d{1,2}月\d{1,2}[日号])?"
            r"(?:上午|下午|晚上|早间|凌晨|中午)?"
            r"\d{1,2}(?:[:时点]\d{0,2}|点半?)?\s*(?:到|至|-|~)\s*"
            r"(?:上午|下午|晚上|早间|凌晨|中午)?"
            r"\d{1,2}(?:[:时点]\d{0,2}|点半?)?"
        )
        hits: list[SpanHit] = []
        for m in re.finditer(pat, text):
            raw = m.group(0).strip()
            if len(raw) >= 4:
                hits.append(SpanHit(kind="time", value=raw, raw_text=raw, start=m.start(), end=m.end()))
        return hits
