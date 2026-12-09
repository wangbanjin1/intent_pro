"""Domain-agnostic Tiered Intent Routing MVP (PPT p68-p70 preprocessing, L1-L5 rules, evolution)."""

from .evolution import (
    RegressionReport,
    SandboxValidationReport,
    propose_patches_from_feedback,
    run_golden_regression,
    save_candidate_patch_yaml,
    verify_patches_in_sandbox,
)
from .models import (
    REQUIRED_3GPP_OPT1_KEYS,
    ExtractedSlot,
    HistoryIntentRecord,
    HistoryLinkInfo,
    LayerTrace,
    OperationChangeInfo,
    PendingClarification,
    PreprocessedSubIntent,
    PreprocessOutput,
    RawRequest,
    RuleDecision,
    SemanticHandoffPackage,
    SessionFocus,
    SessionState,
)
from .extractor import ElementExtractor, ExtractedGoal, ExtractedObject, ExtractionResult, SyntaxCue
from .normalizer import (
    DataNormalizer,
    LexiconSpanMatch,
    NormalizationResult,
    NormalizedTimeExpression,
    NumericUnitMatch,
    parse_cn_or_arabic_number,
)
from .preprocessor import DomainAgnosticPreprocessor
from .rule_compiler import CompiledRuleBundle, DomainPack, compile_rule_bundle
from .rule_linter import LintIssue, LintReport, lint_rule_bundle
from .rule_router import RuleDecisionTreeRouter, evaluate_condition
from .state_updater import update_session_state

__all__ = [
    "CompiledRuleBundle",
    "DomainAgnosticPreprocessor",
    "DomainPack",
    "ExtractedSlot",
    "HistoryIntentRecord",
    "HistoryLinkInfo",
    "LayerTrace",
    "LintIssue",
    "LintReport",
    "OperationChangeInfo",
    "PendingClarification",
    "PreprocessOutput",
    "PreprocessedSubIntent",
    "REQUIRED_3GPP_OPT1_KEYS",
    "RawRequest",
    "RegressionReport",
    "RuleDecision",
    "RuleDecisionTreeRouter",
    "SandboxValidationReport",
    "SemanticHandoffPackage",
    "SessionFocus",
    "SessionState",
    "compile_rule_bundle",
    "evaluate_condition",
    "lint_rule_bundle",
    "propose_patches_from_feedback",
    "run_golden_regression",
    "save_candidate_patch_yaml",
    "update_session_state",
    "verify_patches_in_sandbox",
]
