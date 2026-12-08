"""Compile-time static rule linter detecting broken refs, rule overlaps, and alias collisions."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from typing import Any

from .rule_compiler import CompiledRuleBundle

logger = logging.getLogger(__name__)


@dataclass
class LintIssue:
    """One static finding produced by the rule linter."""

    severity: str  # error | warning
    code: str
    message: str
    targets: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LintReport:
    """Aggregated compile-time health report for a CompiledRuleBundle."""

    bundle_version: str
    issues: list[LintIssue] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warning")

    @property
    def passed(self) -> bool:
        return self.error_count == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_version": self.bundle_version,
            "passed": self.passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "issues": [i.to_dict() for i in self.issues],
        }


def _check_dangling_references(bundle: CompiledRuleBundle, issues: list[LintIssue]) -> None:
    for sid, sc in bundle.scenes.items():
        for src in sc.get("allowed_sources", []):
            if src not in bundle.sources:
                issues.append(LintIssue("error", "DANGLING_SOURCE", f"Scene {sid} references unknown source {src}", [sid, src]))
        for cat in sc.get("target_categories", []):
            if cat not in bundle.categories:
                issues.append(LintIssue("error", "DANGLING_CATEGORY", f"Scene {sid} references unknown category {cat}", [sid, cat]))
        for gid in sc.get("supported_goals", []):
            if gid not in bundle.goals:
                issues.append(LintIssue("error", "DANGLING_GOAL", f"Scene {sid} references unknown goal {gid}", [sid, gid]))
        for csid in sc.get("confusable_scenes", []):
            if csid not in bundle.scenes:
                issues.append(LintIssue("error", "DANGLING_CONFUSABLE_SCENE", f"Scene {sid} confusable_scene {csid} missing", [sid, csid]))

    for gid, g in bundle.goals.items():
        for slot_id in g.get("slot_ids", []):
            if slot_id not in bundle.slots:
                issues.append(LintIssue("error", "DANGLING_SLOT", f"Goal {gid} references unknown slot {slot_id}", [gid, slot_id]))

    for eid, ent in bundle.entities.items():
        cat = ent.get("category_key", "")
        if cat and cat not in bundle.categories:
            issues.append(LintIssue("error", "DANGLING_ENTITY_CATEGORY", f"Entity {eid} has unknown category {cat}", [eid, cat]))


def _check_metric_bounds(bundle: CompiledRuleBundle, issues: list[LintIssue]) -> None:
    for sid, sl in bundle.slots.items():
        lo, hi = sl.get("min_val"), sl.get("max_val")
        if lo is not None and hi is not None and lo > hi:
            issues.append(LintIssue("error", "INVALID_SLOT_BOUNDS", f"Slot {sid} has min_val({lo}) > max_val({hi})", [sid]))

    for eid, ent in bundle.entities.items():
        allowed_res = ent.get("allowed_resolutions") or []
        if not allowed_res:
            continue
        cat_slots = bundle.category_to_slot_keys.get(ent.get("category_key", ""), {})
        res_spec = cat_slots.get("resolution")
        if res_spec and res_spec.get("allowed_values"):
            cat_set = {int(v) for v in res_spec["allowed_values"]}
            bad = [v for v in allowed_res if int(v) not in cat_set]
            if bad:
                issues.append(
                    LintIssue(
                        "warning",
                        "ENTITY_RESOLUTION_EXCEEDS_CATEGORY",
                        f"Entity {eid} resolution {bad} not in category allowed {sorted(cat_set)}",
                        [eid],
                    )
                )


def _check_scene_rule_overlaps(bundle: CompiledRuleBundle, issues: list[LintIssue]) -> None:
    """Flag two scenes sharing identical source/category/condition unless registered as confusable."""
    scene_list = list(bundle.scenes.values())
    for i in range(len(scene_list)):
        a = scene_list[i]
        for j in range(i + 1, len(scene_list)):
            b = scene_list[j]
            shared_src = set(a.get("allowed_sources", [])) & set(b.get("allowed_sources", []))
            shared_cat = set(a.get("target_categories", [])) & set(b.get("target_categories", []))
            if not shared_src:
                continue
            cond_a = json.dumps(a.get("match_condition", {}), sort_keys=True, ensure_ascii=False)
            cond_b = json.dumps(b.get("match_condition", {}), sort_keys=True, ensure_ascii=False)
            if shared_cat and cond_a == cond_b:
                declared = (b["scene_id"] in a.get("confusable_scenes", [])) or (a["scene_id"] in b.get("confusable_scenes", []))
                sev = "warning" if declared else "error"
                issues.append(
                    LintIssue(
                        sev,
                        "SCENE_RULE_OVERLAP",
                        f"Scenes {a['scene_id']} and {b['scene_id']} have overlapping condition on categories {sorted(shared_cat)}",
                        [a["scene_id"], b["scene_id"]],
                    )
                )


def _check_alias_collisions(bundle: CompiledRuleBundle, issues: list[LintIssue]) -> None:
    """Allow same-app multi-subservice aliases (e.g. 抖音 -> openlive/video); warn on cross-app or cross-domain collisions."""
    for alias, eids in bundle.alias_to_entities.items():
        if len(eids) <= 1:
            continue
        apps = {bundle.entities[e].get("canonical_app", e) for e in eids if e in bundle.entities}
        doms = {bundle.entities[e].get("domain_id", "") for e in eids if e in bundle.entities}
        if len(doms) > 1:
            issues.append(
                LintIssue(
                    "error",
                    "CROSS_DOMAIN_ALIAS_COLLISION",
                    f"Alias '{alias}' collides across domains {sorted(doms)}: {eids}",
                    list(eids),
                )
            )
        elif len(apps) > 1:
            issues.append(
                LintIssue(
                    "warning",
                    "CROSS_APP_ALIAS_COLLISION",
                    f"Alias '{alias}' maps to multiple distinct apps {sorted(apps)}: {eids}",
                    list(eids),
                )
            )


def lint_rule_bundle(bundle: CompiledRuleBundle) -> LintReport:
    """Run all 4 compile-time static checks on a CompiledRuleBundle."""
    issues: list[LintIssue] = []
    _check_dangling_references(bundle, issues)
    _check_metric_bounds(bundle, issues)
    _check_scene_rule_overlaps(bundle, issues)
    _check_alias_collisions(bundle, issues)
    report = LintReport(bundle_version=bundle.version, issues=issues)
    logger.info(
        "Rule lint finished for %s: passed=%s errors=%d warnings=%d",
        bundle.version,
        report.passed,
        report.error_count,
        report.warning_count,
    )
    return report
