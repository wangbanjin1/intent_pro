"""Compile multi-domain YAML rules, run static lint, golden regression, and sessions.jsonl baseline."""

from __future__ import annotations

import json
import logging
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_router import (  # noqa: E402
    DomainAgnosticPreprocessor,
    RawRequest,
    RuleDecisionTreeRouter,
    compile_rule_bundle,
    lint_rule_bundle,
    run_golden_regression,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

CONFIGS_DIR = ROOT / "configs"
SESSIONS_JSONL = ROOT / "data" / "sessions" / "sessions.jsonl"
ARTIFACTS_DIR = ROOT / "artifacts"


def eval_sessions_baseline(bundle, limit: int = 300) -> dict:
    prep = DomainAgnosticPreprocessor(bundle)
    unresolved_log = ARTIFACTS_DIR / "evolution" / "unresolved_events.jsonl"
    if unresolved_log.exists():
        unresolved_log.unlink()
    router = RuleDecisionTreeRouter(bundle, unresolved_log_path=unresolved_log)

    decision_counts: Counter[str] = Counter()
    unresolved_reasons: Counter[str] = Counter()
    scene_counts: Counter[str] = Counter()
    total_turns = 0
    total_subs = 0

    with SESSIONS_JSONL.open("r", encoding="utf-8") as fh:
        for line in fh:
            if total_turns >= limit:
                break
            rec = json.loads(line)
            turns = rec.get("event_sequence", [])
            if not turns:
                continue
            utt = turns[0].get("user", {}).get("utterance", "").strip()
            if not utt:
                continue
            total_turns += 1
            req = RawRequest(
                request_id=f"eval_{total_turns}",
                session_id=rec.get("session_id", f"s_{total_turns}"),
                turn=1,
                source="src:UE",
                text=utt,
            )
            p_out = prep.process(req)
            decs = router.route_turn(p_out)
            for d in decs:
                total_subs += 1
                decision_counts[d.decision] += 1
                if d.scene_id:
                    scene_counts[d.scene_id] += 1
                if d.semantic_handoff:
                    unresolved_reasons[d.semantic_handoff.unresolved_reason] += 1
                elif d.decision == "TO_SMALL_MODEL_UNDETERMINED" and d.reject_reason:
                    unresolved_reasons[d.reject_reason.split(":")[0]] += 1

    return {
        "bundle_version": bundle.version,
        "evaluated_turns": total_turns,
        "total_sub_intents": total_subs,
        "decision_distribution": dict(decision_counts),
        "rule_direct_rate": round(decision_counts["DETERMINED_SCENE"] / max(total_subs, 1), 4),
        "to_semantic_rate": round(decision_counts["TO_SEMANTIC_MATCHING"] / max(total_subs, 1), 4),
        "to_slm_rate": round(decision_counts["TO_SMALL_MODEL_UNDETERMINED"] / max(total_subs, 1), 4),
        "unresolved_reason_breakdown": dict(unresolved_reasons),
        "determined_scene_top": dict(scene_counts.most_common(10)),
    }


def main() -> None:
    bundle = compile_rule_bundle(CONFIGS_DIR)
    lint = lint_rule_bundle(bundle)
    reg = run_golden_regression(bundle)

    logger.info("Lint report: passed=%s errors=%d warnings=%d", lint.passed, lint.error_count, lint.warning_count)
    for issue in lint.issues:
        logger.warning("[%s] %s: %s", issue.severity.upper(), issue.code, issue.message)
    logger.info("Golden regression: %d/%d passed", reg.passed_cases, reg.total_cases)

    catalog_path = ARTIFACTS_DIR / "versioned_scene_catalog.json"
    catalog_path.write_text(
        json.dumps(bundle.export_versioned_scene_catalog(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info("Exported versioned scene catalog to %s", catalog_path)

    if SESSIONS_JSONL.exists():
        summary = eval_sessions_baseline(bundle, limit=300)
        out_path = ARTIFACTS_DIR / "rule_mvp_baseline.json"
        out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("Baseline evaluation summary:\n%s", json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
