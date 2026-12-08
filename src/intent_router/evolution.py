"""Safe rule self-evolution loop: candidate patch proposal + sandbox compile/lint/regression."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .models import RawRequest
from .preprocessor import DomainAgnosticPreprocessor
from .rule_compiler import CompiledRuleBundle, compile_rule_bundle
from .rule_linter import LintReport, lint_rule_bundle
from .rule_router import RuleDecisionTreeRouter

logger = logging.getLogger(__name__)


@dataclass
class RegressionFailure:
    domain_id: str
    case_id: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RegressionReport:
    bundle_version: str
    total_cases: int
    passed_cases: int
    failures: list[RegressionFailure] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return len(self.failures) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_version": self.bundle_version,
            "passed": self.passed,
            "total_cases": self.total_cases,
            "passed_cases": self.passed_cases,
            "failures": [f.to_dict() for f in self.failures],
        }


@dataclass
class SandboxValidationReport:
    approved: bool
    baseline_version: str
    candidate_version: str
    applied_patch_count: int
    lint_report: LintReport
    regression_report: RegressionReport
    feedback_resolved_before: int = 0
    feedback_resolved_after: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "baseline_version": self.baseline_version,
            "candidate_version": self.candidate_version,
            "applied_patch_count": self.applied_patch_count,
            "lint_report": self.lint_report.to_dict(),
            "regression_report": self.regression_report.to_dict(),
            "feedback_resolved_before": self.feedback_resolved_before,
            "feedback_resolved_after": self.feedback_resolved_after,
        }


def run_golden_regression(bundle: CompiledRuleBundle) -> RegressionReport:
    """Replay every domain's golden_cases.yaml against the compiled bundle."""
    prep = DomainAgnosticPreprocessor(bundle)
    router = RuleDecisionTreeRouter(bundle)
    total = 0
    passed = 0
    failures: list[RegressionFailure] = []

    for dom_id, pack in bundle.domains.items():
        for case in pack.golden_cases:
            total += 1
            cid = case.get("id", f"{dom_id}_{total}")
            req = RawRequest(
                request_id=cid,
                session_id=f"reg_{cid}",
                turn=1,
                source=case.get("source", "src:UE"),
                text=case.get("text", ""),
                semi_structured_3gpp_opt1=case.get("semi_structured_3gpp_opt1"),
            )
            p_out = prep.process(req)
            decs = router.route_turn(p_out)

            ok = True
            err_msg = ""
            if "expected_route" in case:
                actual_routes = [d.decision for d in decs]
                if case["expected_route"] not in actual_routes:
                    ok = False
                    err_msg = f"expected route {case['expected_route']}, got {actual_routes}"
            elif "expected_sub_decisions" in case:
                exp_list = case["expected_sub_decisions"]
                if len(decs) != len(exp_list):
                    ok = False
                    err_msg = f"expected {len(exp_list)} sub_decisions, got {len(decs)} ({[d.decision for d in decs]})"
                else:
                    for idx, (exp, act) in enumerate(zip(exp_list, decs)):
                        if exp.get("decision") and act.decision != exp["decision"]:
                            ok = False
                            err_msg = f"sub[{idx}] expected decision={exp['decision']}, got {act.decision}"
                            break
                        if exp.get("scene_id") and act.scene_id != exp["scene_id"]:
                            ok = False
                            err_msg = f"sub[{idx}] expected scene={exp['scene_id']}, got {act.scene_id}"
                            break
                        if exp.get("unresolved_reason"):
                            got_r = act.semantic_handoff.unresolved_reason if act.semantic_handoff else ""
                            if got_r != exp["unresolved_reason"]:
                                ok = False
                                err_msg = f"sub[{idx}] expected reason={exp['unresolved_reason']}, got {got_r}"
                                break

            if ok:
                passed += 1
            else:
                failures.append(RegressionFailure(dom_id, cid, err_msg))

    return RegressionReport(bundle_version=bundle.version, total_cases=total, passed_cases=passed, failures=failures)


def propose_patches_from_feedback(
    feedback_records: list[dict[str, Any]],
    bundle: CompiledRuleBundle,
    min_freq: int = 2,
) -> list[dict[str, Any]]:
    """Cluster frequent unresolved/corrected events into declarative YAML candidate patches."""
    alias_counts: Counter[tuple[str, str]] = Counter()
    goal_phrase_counts: Counter[tuple[str, str]] = Counter()
    new_scene_clusters: Counter[str] = Counter()

    for rec in feedback_records:
        ent_id = rec.get("resolved_entity_id")
        alias = str(rec.get("surface_alias", "")).strip()
        if ent_id and alias and ent_id in bundle.entities:
            if alias.lower() not in bundle.alias_to_entities:
                alias_counts[(ent_id, alias)] += 1

        gid = rec.get("goal_id")
        gphrase = str(rec.get("goal_phrase", "")).strip()
        if gid and gphrase and gid in bundle.goals:
            if gphrase.lower() not in bundle.goal_phrase_to_goals:
                goal_phrase_counts[(gid, gphrase)] += 1

        cluster = str(rec.get("new_scene_cluster", "")).strip()
        if cluster:
            new_scene_clusters[cluster] += 1

    patches: list[dict[str, Any]] = []
    for (ent_id, alias), cnt in alias_counts.most_common():
        if cnt >= min_freq:
            patches.append(
                {
                    "patch_type": "ADD_ALIAS",
                    "domain_id": bundle.entities[ent_id]["domain_id"],
                    "entity_id": ent_id,
                    "alias": alias,
                    "support_count": cnt,
                }
            )
    for (gid, gphrase), cnt in goal_phrase_counts.most_common():
        if cnt >= min_freq:
            patches.append(
                {
                    "patch_type": "ADD_GOAL_PHRASE",
                    "domain_id": bundle.goals[gid]["domain_id"],
                    "goal_id": gid,
                    "phrase": gphrase,
                    "support_count": cnt,
                }
            )
    for cluster, cnt in new_scene_clusters.most_common():
        if cnt >= min_freq:
            patches.append(
                {
                    "patch_type": "NEW_SCENE_DRAFT",
                    "cluster_label": cluster,
                    "support_count": cnt,
                    "requires_human_review": True,
                }
            )
    return patches


def verify_patches_in_sandbox(
    configs_dir: Path,
    candidate_patches: list[dict[str, Any]],
    eval_utterances: list[dict[str, Any]] | None = None,
) -> SandboxValidationReport:
    """Apply patches strictly in memory, run static lint + full golden regression, and measure gain."""
    base_bundle = compile_rule_bundle(configs_dir)
    patched_bundle = compile_rule_bundle(configs_dir, extra_patches=candidate_patches)
    lint_rep = lint_rule_bundle(patched_bundle)
    reg_rep = run_golden_regression(patched_bundle)

    before_hits = 0
    after_hits = 0
    if eval_utterances:
        base_prep, base_router = DomainAgnosticPreprocessor(base_bundle), RuleDecisionTreeRouter(base_bundle)
        pat_prep, pat_router = DomainAgnosticPreprocessor(patched_bundle), RuleDecisionTreeRouter(patched_bundle)
        for idx, item in enumerate(eval_utterances):
            req = RawRequest(f"evo_{idx}", f"evo_s_{idx}", 1, item.get("source", "src:UE"), item.get("text", ""))
            exp_scene = item.get("expected_scene_id")
            b_decs = base_router.route_turn(base_prep.process(req))
            p_decs = pat_router.route_turn(pat_prep.process(req))
            if any(d.decision == "DETERMINED_SCENE" and (not exp_scene or d.scene_id == exp_scene) for d in b_decs):
                before_hits += 1
            if any(d.decision == "DETERMINED_SCENE" and (not exp_scene or d.scene_id == exp_scene) for d in p_decs):
                after_hits += 1

    approved = lint_rep.passed and reg_rep.passed
    return SandboxValidationReport(
        approved=approved,
        baseline_version=base_bundle.version,
        candidate_version=patched_bundle.version,
        applied_patch_count=len(candidate_patches),
        lint_report=lint_rep,
        regression_report=reg_rep,
        feedback_resolved_before=before_hits,
        feedback_resolved_after=after_hits,
    )


def save_candidate_patch_yaml(patches: list[dict[str, Any]], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(yaml.safe_dump({"candidate_patches": patches}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    logger.info("Saved %d candidate patches to %s", len(patches), out_path)
