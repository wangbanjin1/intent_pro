"""Domain-agnostic Semantic Matching Engine strictly aligned with PPT p71 (offline 4 + online 5)."""

from __future__ import annotations

import logging
import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import yaml

from .models import SemanticHandoffPackage
from .rule_compiler import CompiledRuleBundle

logger = logging.getLogger(__name__)


class TextEncoder(Protocol):
    """Pluggable encoder interface supporting offline TF-IDF, local BGE, or DashScope embeddings."""

    name: str

    def fit(self, texts: list[str]) -> None: ...

    def encode(self, texts: list[str]) -> np.ndarray: ...


class CharNgramTfidfEncoder:
    """Zero-dependency offline Chinese char 1-3gram TF-IDF encoder (L2-normalized)."""

    def __init__(self) -> None:
        self.name = "offline_char_ngram_tfidf"
        self.vocab: dict[str, int] = {}
        self.idf: np.ndarray = np.zeros(0, dtype=np.float32)

    @staticmethod
    def _ngrams(text: str) -> list[str]:
        clean = "".join(ch.lower() for ch in text if not ch.isspace() and ch not in "|,，。！？!?：:；;()（）")
        grams: list[str] = []
        n = len(clean)
        for size in (1, 2, 3):
            for i in range(max(0, n - size + 1)):
                grams.append(clean[i : i + size])
        return grams

    def fit(self, texts: list[str]) -> None:
        df: Counter[str] = Counter()
        for txt in texts:
            for g in set(self._ngrams(txt)):
                df[g] += 1
        self.vocab = {g: idx for idx, g in enumerate(sorted(df.keys()))}
        doc_n = max(len(texts), 1)
        idf = np.zeros(len(self.vocab), dtype=np.float32)
        for g, idx in self.vocab.items():
            idf[idx] = math.log((1.0 + doc_n) / (1.0 + df[g])) + 1.0
        self.idf = idf

    def encode(self, texts: list[str]) -> np.ndarray:
        dim = len(self.vocab)
        mat = np.zeros((len(texts), max(dim, 1)), dtype=np.float32)
        if dim == 0:
            return mat
        for row_i, txt in enumerate(texts):
            counts = Counter(self._ngrams(txt))
            for g, cnt in counts.items():
                col = self.vocab.get(g)
                if col is not None:
                    mat[row_i, col] = (1.0 + math.log(cnt)) * self.idf[col]
            norm = float(np.linalg.norm(mat[row_i]))
            if norm > 1e-8:
                mat[row_i] /= norm
        return mat


class OpenAICompatibleEmbeddingEncoder:
    """Drop-in dense embedding encoder for DashScope (text-embedding-v4) or local BGE endpoints."""

    def __init__(self, base_url: str, api_key: str, model: str = "text-embedding-v4") -> None:
        from openai import OpenAI

        self.name = f"openai_embedding:{model}"
        self.model = model
        self._client = OpenAI(base_url=base_url, api_key=api_key)

    def fit(self, texts: list[str]) -> None:
        return None

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 1), dtype=np.float32)
        resp = self._client.embeddings.create(model=self.model, input=texts)
        mat = np.asarray([item.embedding for item in resp.data], dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms = np.where(norms > 1e-8, norms, 1.0)
        return mat / norms


@dataclass
class SemanticThresholds:
    """Calibrated thresholds bound to the exact rule bundle version."""

    bundle_version: str
    tau_high: float = 0.34
    tau_low: float = 0.11
    delta_margin: float = 0.055
    top_k: int = 12
    agg_top_m: int = 3

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SemanticExemplar:
    scene_id: str
    domain_id: str
    source: str
    text: str
    template_text: str
    polarity: str = "positive"


@dataclass
class SceneCandidateScore:
    scene_id: str
    scene_name: str
    score: float
    max_sim: float
    top_m_mean: float
    evidence_passed: bool
    evidence_note: str
    representative_exemplar: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SemanticDecision:
    """Exact 4-way exit defined in PPT p71 Online Step 5."""

    decision: str  # DETERMINED_SCENE | OOD_REJECT | CLARIFY | TO_SMALL_MODEL_SEMANTIC
    scene_id: str | None = None
    domain_id: str | None = None
    query_template: str = ""
    search_scope: list[str] = field(default_factory=list)
    top1_score: float = 0.0
    top2_score: float = 0.0
    score_margin: float = 0.0
    scene_candidates: list[SceneCandidateScore] = field(default_factory=list)
    clarify_options: list[str] = field(default_factory=list)
    reason: str = ""
    bundle_version: str = ""
    encoder_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "scene_id": self.scene_id,
            "domain_id": self.domain_id,
            "query_template": self.query_template,
            "search_scope": self.search_scope,
            "top1_score": round(self.top1_score, 4),
            "top2_score": round(self.top2_score, 4),
            "score_margin": round(self.score_margin, 4),
            "scene_candidates": [c.to_dict() for c in self.scene_candidates],
            "clarify_options": self.clarify_options,
            "reason": self.reason,
            "bundle_version": self.bundle_version,
            "encoder_name": self.encoder_name,
        }


def render_semantic_query(
    source: str,
    entities: list[str],
    goals: list[str],
    slots: dict[str, Any],
    negations: list[dict[str, str]],
    raw_clause: str,
) -> str:
    """Unified field template shared by p71 offline index, online retrieval, and p72 SLM."""
    ent_str = ",".join(entities) if entities else "无"
    goal_str = ",".join(goals) if goals else "无"
    slot_str = ",".join(f"{k}={v.get('value') if isinstance(v, dict) else v}" for k, v in slots.items()) if slots else "无"
    neg_str = ",".join(n.get("raw", n.get("action", "")) for n in negations) if negations else "无"
    return f"来源:{source} | 对象:{ent_str} | 目标:{goal_str} | 条件:{slot_str} | 否定:{neg_str} | 原文:{raw_clause}"


class SemanticMatcher:
    """Offline 4-step index builder + Online 5-step semantic router aligned with PPT p71."""

    def __init__(
        self,
        bundle: CompiledRuleBundle,
        configs_dir: Path | None = None,
        encoder: TextEncoder | None = None,
        thresholds: SemanticThresholds | None = None,
    ) -> None:
        self.bundle = bundle
        self.configs_dir = configs_dir
        self.encoder: TextEncoder = encoder or CharNgramTfidfEncoder()
        self.thresholds = thresholds or SemanticThresholds(bundle_version=bundle.version)
        self.exemplars: list[SemanticExemplar] = []
        self.index_matrix: np.ndarray = np.zeros((0, 1), dtype=np.float32)
        self._build_offline_index()

    def _collect_exemplars(self) -> list[SemanticExemplar]:
        """Offline Step 1-2: assemble labeled exemplars from versioned scene catalog + domain exemplars.yaml."""
        items: list[SemanticExemplar] = []
        # 1. Auto-seed from domain YAML definitions (ensures every new domain/scene is immediately indexed)
        for sid, sc in self.bundle.scenes.items():
            dom_id = sc.get("domain_id", "")
            src_str = ",".join(sc.get("allowed_sources", []))
            cat_keys = sc.get("target_categories", [])
            ent_names = [
                e["name"]
                for e in self.bundle.entities.values()
                if e.get("category_key") in cat_keys
            ][:10]
            goal_phrases: list[str] = []
            for gid in sc.get("supported_goals", []):
                g = self.bundle.goals.get(gid)
                if g:
                    goal_phrases.extend(g.get("phrases", []))
            seed_texts = [
                f"{sc['name']} {' '.join(goal_phrases[:4])}".strip(),
                f"{sc['name']} {' '.join(ent_names[:5])}".strip(),
            ]
            for stxt in seed_texts:
                tpl = render_semantic_query(src_str, ent_names[:3], goal_phrases[:3], {}, [], stxt)
                items.append(SemanticExemplar(sid, dom_id, src_str, stxt, tpl))

        # 2. Load curated colloquial & confusable exemplars from configs/domains/*/exemplars.yaml
        if self.configs_dir and (self.configs_dir / "domains").exists():
            for dom_id in self.bundle.domains:
                ex_path = self.configs_dir / "domains" / dom_id / "exemplars.yaml"
                if not ex_path.exists():
                    continue
                doc = yaml.safe_load(ex_path.read_text(encoding="utf-8")) or {}
                for row in doc.get("exemplars", []):
                    sid = row.get("scene_id", "")
                    if sid not in self.bundle.scenes:
                        continue
                    txt = str(row.get("text", "")).strip()
                    src = str(row.get("source", "src:UE"))
                    ents = list(row.get("entities", []))
                    goals = list(row.get("goals", []))
                    pol = str(row.get("polarity", "positive"))
                    tpl = render_semantic_query(src, ents, goals, {}, [], txt)
                    items.append(SemanticExemplar(sid, dom_id, src, txt, tpl, pol))
        return items

    def _build_offline_index(self) -> None:
        """Offline Step 3: encode exemplars with unified template and build normalized cosine index."""
        self.exemplars = self._collect_exemplars()
        texts = [e.template_text for e in self.exemplars]
        self.encoder.fit(texts)
        self.index_matrix = self.encoder.encode(texts)
        logger.info(
            "Built semantic index (%s) for bundle %s: %d exemplars, dim=%d",
            self.encoder.name,
            self.bundle.version,
            len(self.exemplars),
            self.index_matrix.shape[1] if self.index_matrix.size else 0,
        )

    def match(self, handoff: SemanticHandoffPackage) -> SemanticDecision:
        """Online Steps 1-5: scope filter -> encode/retrieve -> aggregate & evidence check -> 4-way exit."""
        prep = handoff.preprocess_summary
        source = str(prep.get("source", "src:UE"))
        excluded = set(handoff.excluded_scenes)
        allowed = set(handoff.allowed_scenes) - excluded

        # Online Step 2: determine allowed search scope
        if handoff.rule_candidate_scenes:
            scope = set(handoff.rule_candidate_scenes) - excluded
            for sid in list(scope):
                for conf in self.bundle.scenes.get(sid, {}).get("confusable_scenes", []):
                    if conf in allowed:
                        scope.add(conf)
        else:
            scope = set(allowed)

        raw_clause = str(prep.get("raw_clause", ""))
        ent_names = [
            self.bundle.entities[e]["name"] if e in self.bundle.entities else e
            for e in prep.get("entity_candidates", [])
        ]
        goal_names = [
            self.bundle.goals[g]["name"] if g in self.bundle.goals else g
            for g in prep.get("goal_ids", [])
        ]
        query_tpl = render_semantic_query(
            source=source,
            entities=ent_names,
            goals=goal_names,
            slots=prep.get("slots", {}),
            negations=prep.get("negation_scopes", []),
            raw_clause=raw_clause,
        )

        if not scope or not self.exemplars:
            return SemanticDecision(
                decision="OOD_REJECT",
                query_template=query_tpl,
                search_scope=[],
                reason="empty_search_scope",
                bundle_version=self.bundle.version,
                encoder_name=self.encoder.name,
            )

        # Online Step 3: encode & cosine similarity search within scope
        q_vec = self.encoder.encode([query_tpl])[0]
        sims = self.index_matrix @ q_vec

        scoped_hits: list[tuple[float, SemanticExemplar]] = []
        for sim, ex in zip(sims.tolist(), self.exemplars):
            if ex.scene_id in scope:
                scoped_hits.append((float(sim), ex))
        scoped_hits.sort(key=lambda x: x[0], reverse=True)
        top_hits = scoped_hits[: self.thresholds.top_k]

        # Online Step 4: aggregate per scene + ontology evidence check
        by_scene: dict[str, list[tuple[float, SemanticExemplar]]] = defaultdict(list)
        for sim, ex in top_hits:
            by_scene[ex.scene_id].append((sim, ex))

        neg_acts = {n.get("action", "") for n in prep.get("negation_scopes", [])}
        ranked: list[SceneCandidateScore] = []
        for sid, pairs in by_scene.items():
            pairs.sort(key=lambda x: x[0], reverse=True)
            max_sim = pairs[0][0]
            top_m = pairs[: self.thresholds.agg_top_m]
            top_m_mean = sum(s for s, _ in top_m) / len(top_m)
            agg_score = 0.65 * max_sim + 0.35 * top_m_mean

            sc_cfg = self.bundle.scenes[sid]
            ev_ok = True
            ev_note = "ok"
            if sid in excluded or (set(sc_cfg.get("excluded_by_negations", [])) & neg_acts):
                ev_ok = False
                ev_note = "conflict_with_negation_scope"
            elif source not in sc_cfg.get("allowed_sources", []):
                ev_ok = False
                ev_note = "source_not_allowed"

            ranked.append(
                SceneCandidateScore(
                    scene_id=sid,
                    scene_name=sc_cfg.get("name", sid),
                    score=agg_score,
                    max_sim=max_sim,
                    top_m_mean=top_m_mean,
                    evidence_passed=ev_ok,
                    evidence_note=ev_note,
                    representative_exemplar=pairs[0][1].text,
                )
            )
        ranked.sort(key=lambda c: (c.evidence_passed, c.score), reverse=True)
        valid_ranked = [c for c in ranked if c.evidence_passed]

        if not valid_ranked:
            return SemanticDecision(
                decision="OOD_REJECT",
                query_template=query_tpl,
                search_scope=sorted(scope),
                scene_candidates=ranked[:5],
                reason="no_valid_scene_passed_evidence_check",
                bundle_version=self.bundle.version,
                encoder_name=self.encoder.name,
            )

        top1 = valid_ranked[0]
        top2 = valid_ranked[1] if len(valid_ranked) >= 2 else None
        s1 = top1.score
        s2 = top2.score if top2 else 0.0
        margin = s1 - s2

        # Online Step 5: 4-way threshold decision
        if s1 < self.thresholds.tau_low:
            return SemanticDecision(
                decision="OOD_REJECT",
                query_template=query_tpl,
                search_scope=sorted(scope),
                top1_score=s1,
                top2_score=s2,
                score_margin=margin,
                scene_candidates=ranked[:5],
                reason=f"score_below_tau_low ({s1:.3f} < {self.thresholds.tau_low})",
                bundle_version=self.bundle.version,
                encoder_name=self.encoder.name,
            )

        if s1 >= self.thresholds.tau_high and (top2 is None or margin >= self.thresholds.delta_margin):
            return SemanticDecision(
                decision="DETERMINED_SCENE",
                scene_id=top1.scene_id,
                domain_id=self.bundle.scenes[top1.scene_id].get("domain_id"),
                query_template=query_tpl,
                search_scope=sorted(scope),
                top1_score=s1,
                top2_score=s2,
                score_margin=margin,
                scene_candidates=ranked[:5],
                reason=f"high_confidence_and_margin (s1={s1:.3f}, margin={margin:.3f})",
                bundle_version=self.bundle.version,
                encoder_name=self.encoder.name,
            )

        if top2 is not None and margin < self.thresholds.delta_margin:
            c1_conf = set(self.bundle.scenes[top1.scene_id].get("confusable_scenes", []))
            if top2.scene_id in c1_conf:
                return SemanticDecision(
                    decision="CLARIFY",
                    query_template=query_tpl,
                    search_scope=sorted(scope),
                    top1_score=s1,
                    top2_score=s2,
                    score_margin=margin,
                    scene_candidates=ranked[:5],
                    clarify_options=[top1.scene_name, top2.scene_name],
                    reason=f"confusable_scenes_close_margin ({top1.scene_id} vs {top2.scene_id}, margin={margin:.3f})",
                    bundle_version=self.bundle.version,
                    encoder_name=self.encoder.name,
                )

        return SemanticDecision(
            decision="TO_SMALL_MODEL_SEMANTIC",
            query_template=query_tpl,
            search_scope=sorted(scope),
            top1_score=s1,
            top2_score=s2,
            score_margin=margin,
            scene_candidates=ranked[:5],
            reason=f"gray_zone_to_slm_mlp (s1={s1:.3f}, margin={margin:.3f})",
            bundle_version=self.bundle.version,
            encoder_name=self.encoder.name,
        )
