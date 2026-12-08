"""Domain-agnostic compiler turning configs/global + configs/domains/* into a versioned rule bundle."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


@dataclass
class DomainPack:
    """In-memory representation of one enabled domain folder."""

    domain_id: str
    name: str
    domain_cfg: dict[str, Any]
    entities: list[dict[str, Any]]
    scenes: list[dict[str, Any]]
    golden_cases: list[dict[str, Any]]


@dataclass
class CompiledRuleBundle:
    """Versioned runtime artifact shared by preprocessing, L1-L5 rule router, and p71 scene catalog."""

    version: str
    sources: dict[str, dict[str, Any]]
    syntax_base: dict[str, Any]
    slot_patterns: dict[str, Any]
    domains: dict[str, DomainPack]
    # Fast lookup indexes (100% domain-agnostic)
    entities: dict[str, dict[str, Any]] = field(default_factory=dict)
    categories: dict[str, dict[str, Any]] = field(default_factory=dict)
    goals: dict[str, dict[str, Any]] = field(default_factory=dict)
    slots: dict[str, dict[str, Any]] = field(default_factory=dict)
    scenes: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Adjacency / Trie-backing indexes
    source_to_scenes: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    category_to_scenes: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    neg_action_to_scenes: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    alias_to_entities: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    sub_service_to_categories: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    goal_phrase_to_goals: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    slot_key_to_specs: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))
    slot_synonym_phrases: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    category_to_goals: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    category_to_slot_keys: dict[str, dict[str, dict[str, Any]]] = field(default_factory=lambda: defaultdict(dict))
    intent_type_to_domain: dict[str, str] = field(default_factory=dict)
    all_positive_actions: set[str] = field(default_factory=set)
    all_negatable_actions: set[str] = field(default_factory=set)

    def allowed_scenes_for_source(self, source: str) -> set[str]:
        return set(self.source_to_scenes.get(source, set()))

    def scenes_excluded_by_negations(self, negated_actions: list[str]) -> set[str]:
        excl: set[str] = set()
        for act in negated_actions:
            excl.update(self.neg_action_to_scenes.get(act, set()))
        return excl

    def validate_slot_for_entity(
        self,
        entity_id: str,
        slot_key: str,
        value: Any,
    ) -> tuple[bool, str]:
        """Validate a slot/metric against the entity's category spec in a domain-agnostic way."""
        ent = self.entities.get(entity_id)
        if not ent:
            return True, "unknown_entity_skip"
        cat_key = ent.get("category_key", "")
        cat_slots = self.category_to_slot_keys.get(cat_key, {})
        if slot_key not in cat_slots:
            return False, f"category_{cat_key}_unsupported_slot:{slot_key}"
        spec = cat_slots[slot_key]
        if spec.get("kind") == "numeric_metric" and isinstance(value, (int, float)):
            ent_allowed = ent.get("allowed_resolutions") if slot_key == "resolution" else None
            allowed_vals = ent_allowed if ent_allowed else spec.get("allowed_values")
            if allowed_vals:
                if int(value) not in [int(v) for v in allowed_vals]:
                    return False, f"slot_value_not_allowed:{slot_key}={value}_not_in_{allowed_vals}"
            lo = spec.get("min_val")
            hi = spec.get("max_val")
            if lo is not None and value < lo:
                return False, f"slot_below_min:{slot_key}<{lo}"
            if hi is not None and value > hi:
                return False, f"slot_above_max:{slot_key}>{hi}"
        elif spec.get("kind") == "enum_text" and spec.get("allowed_values"):
            if str(value) not in [str(v) for v in spec["allowed_values"]]:
                return False, f"enum_value_not_allowed:{slot_key}={value}"
        return True, "ok"

    def infer_goals_from_slot(self, category_key: str, slot_key: str) -> list[str]:
        """Reverse-infer goal IDs supported by category_key that measure slot_key."""
        inferred: list[str] = []
        for gid in self.category_to_goals.get(category_key, []):
            g = self.goals.get(gid)
            if not g:
                continue
            for sid in g.get("slot_ids", []):
                sp = self.slots.get(sid)
                if sp and sp.get("slot_key") == slot_key and gid not in inferred:
                    inferred.append(gid)
        return inferred

    def export_versioned_scene_catalog(self) -> dict[str, Any]:
        """Export versioned scene directory consumed by p71 Semantic Matching."""
        return {
            "version": self.version,
            "total_domains": len(self.domains),
            "total_scenes": len(self.scenes),
            "scenes": list(self.scenes.values()),
        }

    def stats(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "domains": sorted(self.domains.keys()),
            "total_scenes": len(self.scenes),
            "total_entities": len(self.entities),
            "total_goals": len(self.goals),
            "total_slots": len(self.slots),
            "total_aliases": len(self.alias_to_entities),
        }


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _compute_version_hash(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return "rb-" + hashlib.sha256(raw).hexdigest()[:10]


def _index_domain(bundle: CompiledRuleBundle, pack: DomainPack) -> None:
    dcfg = pack.domain_cfg
    dom_id = pack.domain_id

    for alias in dcfg.get("intent_type_aliases", []):
        bundle.intent_type_to_domain[alias.strip().lower()] = dom_id
    bundle.all_positive_actions.update(dcfg.get("positive_actions", []))
    bundle.all_negatable_actions.update(dcfg.get("negatable_actions", []))

    for sub_k, cat_k in dcfg.get("sub_service_category_map", {}).items():
        bundle.sub_service_to_categories[sub_k.strip().lower()].add(cat_k)

    for cat in dcfg.get("categories", []):
        entry = dict(cat, domain_id=dom_id)
        bundle.categories[cat["category_key"]] = entry

    for sl in dcfg.get("slots", []):
        entry = dict(sl, domain_id=dom_id)
        bundle.slots[sl["id"]] = entry
        bundle.slot_key_to_specs[sl["slot_key"]].append(entry)
        for val_key, syn_cfg in (sl.get("synonyms") or {}).items():
            parsed_val: Any = val_key
            if sl.get("kind") == "numeric_metric":
                digits = re.sub(r"\D", "", str(val_key))
                if digits:
                    parsed_val = int(digits)
            for expr in syn_cfg.get("good_expressions", []):
                bundle.slot_synonym_phrases.append(
                    (
                        expr,
                        {
                            "slot_key": sl["slot_key"],
                            "value": parsed_val,
                            "unit": sl.get("unit", ""),
                            "domain_id": dom_id,
                        },
                    )
                )

    for goal in dcfg.get("goals", []):
        entry = dict(goal, domain_id=dom_id)
        bundle.goals[goal["id"]] = entry
        cat_k = goal.get("category_key", "")
        if cat_k and goal["id"] not in bundle.category_to_goals[cat_k]:
            bundle.category_to_goals[cat_k].append(goal["id"])
        for sid in goal.get("slot_ids", []):
            sp = bundle.slots.get(sid)
            if sp and cat_k:
                bundle.category_to_slot_keys[cat_k][sp["slot_key"]] = sp
        for phrase in goal.get("phrases", []):
            key = phrase.strip().lower()
            if key and goal["id"] not in bundle.goal_phrase_to_goals[key]:
                bundle.goal_phrase_to_goals[key].append(goal["id"])

    for ent in pack.entities:
        entry = dict(ent, domain_id=dom_id)
        bundle.entities[ent["id"]] = entry
        raw_aliases = list(ent.get("aliases", [])) + [ent.get("canonical_app", ""), ent.get("name", "")]
        for al in raw_aliases:
            key = str(al).strip().lower()
            if key and ent["id"] not in bundle.alias_to_entities[key]:
                bundle.alias_to_entities[key].append(ent["id"])

    for sc in pack.scenes:
        entry = dict(sc, domain_id=dom_id)
        sid = sc["scene_id"]
        bundle.scenes[sid] = entry
        for src in sc.get("allowed_sources", []):
            bundle.source_to_scenes[src].add(sid)
        for cat_k in sc.get("target_categories", []):
            bundle.category_to_scenes[cat_k].add(sid)
        for neg_act in sc.get("excluded_by_negations", []):
            bundle.neg_action_to_scenes[neg_act].add(sid)


def compile_rule_bundle(
    configs_dir: Path,
    extra_patches: list[dict[str, Any]] | None = None,
) -> CompiledRuleBundle:
    """Load configs/global + all enabled configs/domains/* and compile a versioned rule bundle."""
    global_dir = configs_dir / "global"
    domains_dir = configs_dir / "domains"

    sources_doc = _load_yaml(global_dir / "sources.yaml")
    sources = {s["id"]: s for s in sources_doc.get("sources", [])}
    syntax_base = _load_yaml(global_dir / "syntax_base.yaml")
    slot_patterns = _load_yaml(global_dir / "slot_patterns.yaml")

    domains: dict[str, DomainPack] = {}
    if domains_dir.exists():
        for dom_path in sorted(p for p in domains_dir.iterdir() if p.is_dir()):
            dcfg = _load_yaml(dom_path / "domain.yaml")
            if not dcfg or not dcfg.get("enabled", True):
                continue
            dom_id = dcfg.get("domain_id", dom_path.name)
            entities = _load_yaml(dom_path / "entities.yaml").get("entities", [])
            scenes = _load_yaml(dom_path / "scene_rules.yaml").get("scenes", [])
            golden = _load_yaml(dom_path / "golden_cases.yaml").get("cases", [])
            domains[dom_id] = DomainPack(
                domain_id=dom_id,
                name=dcfg.get("name", dom_id),
                domain_cfg=dcfg,
                entities=entities,
                scenes=scenes,
                golden_cases=golden,
            )

    if extra_patches:
        _apply_in_memory_patches(domains, extra_patches)

    version_payload = {
        "sources": sources,
        "domains": {
            k: {"cfg": v.domain_cfg, "entities": v.entities, "scenes": v.scenes}
            for k, v in domains.items()
        },
    }
    bundle = CompiledRuleBundle(
        version=_compute_version_hash(version_payload),
        sources=sources,
        syntax_base=syntax_base,
        slot_patterns=slot_patterns,
        domains=domains,
    )
    for pack in domains.values():
        _index_domain(bundle, pack)

    logger.info("Compiled rule bundle %s: %s", bundle.version, bundle.stats())
    return bundle


def _apply_in_memory_patches(
    domains: dict[str, DomainPack],
    patches: list[dict[str, Any]],
) -> None:
    """Apply candidate evolution patches in memory for sandbox validation."""
    for patch in patches:
        ptype = patch.get("patch_type")
        dom_id = patch.get("domain_id")
        if dom_id not in domains:
            continue
        pack = domains[dom_id]
        if ptype == "ADD_ALIAS":
            target_ent = patch.get("entity_id")
            alias = str(patch.get("alias", "")).strip()
            for ent in pack.entities:
                if ent["id"] == target_ent and alias and alias not in ent.get("aliases", []):
                    ent.setdefault("aliases", []).append(alias)
        elif ptype == "ADD_GOAL_PHRASE":
            target_goal = patch.get("goal_id")
            phrase = str(patch.get("phrase", "")).strip()
            for g in pack.domain_cfg.get("goals", []):
                if g["id"] == target_goal and phrase and phrase not in g.get("phrases", []):
                    g.setdefault("phrases", []).append(phrase)
        elif ptype == "ADD_ENTITY":
            ent_obj = patch.get("entity")
            if isinstance(ent_obj, dict) and ent_obj.get("id"):
                if not any(e["id"] == ent_obj["id"] for e in pack.entities):
                    pack.entities.append(dict(ent_obj))
