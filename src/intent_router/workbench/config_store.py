"""Safe YAML rule store with sandbox compile+lint validation and structured quick-edits."""

from __future__ import annotations

import logging
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

import yaml

from ..rule_compiler import CompiledRuleBundle, compile_rule_bundle
from ..rule_linter import LintReport, lint_rule_bundle

logger = logging.getLogger(__name__)


FILE_ROLE_META: dict[str, dict[str, str]] = {
    "sources.yaml": {
        "title": "请求来源定义",
        "stage": "规则 L2（来源隔离）",
        "purpose": "定义所有合法请求来源（UE / AF / 网内），用于在规则匹配 L2 阶段按来源隔离可访问场景。",
    },
    "slot_patterns.yaml": {
        "title": "通用数值与单位规则",
        "stage": "预处理 Step 1（数据标准化）",
        "purpose": "定义数值指标提取正则、单位换算比例（如秒→ms、4K→2160p）、比较方向词表与时间时长正则。",
    },
    "syntax_base.yaml": {
        "title": "全局句法、操作、否定与记忆词表",
        "stage": "预处理 Step 2 / Step 3 / Step 4",
        "purpose": "维护跨领域通用的并列切分符、否定词、同句自纠错标记、操作词、指代词、跨会话记忆线索与非执行咨询标记。",
    },
    "domain.yaml": {
        "title": "业务域本体定义",
        "stage": "预处理 Step 1–2 & 规则 L3–L5",
        "purpose": "定义该业务域的大类、业务目标（显式短语与反推关系）、通用槽位上下界、口语同义表达及正/否定动作清单。",
    },
    "entities.yaml": {
        "title": "业务对象与别名词典",
        "stage": "预处理 Step 1（别名/缩写映射）",
        "purpose": "维护该业务域下所有应用与子业务实体、别名、简称及单实体允许的分辨率边界，供前缀树最长匹配与上下文消歧。",
    },
    "scene_rules.yaml": {
        "title": "声明式场景路由规则",
        "stage": "规则匹配 L1–L5",
        "purpose": "定义每个路由场景的允许来源、目标大类、支持目标、AND/OR/NOT 匹配条件、否定排除动作、易混场景与切场景字段。",
    },
    "exemplars.yaml": {
        "title": "语义匹配标注样例库",
        "stage": "语义匹配（p71 离线/在线）",
        "purpose": "按场景存放正向表达样例与易混对比难例，用于语义匹配阶段构建向量索引与阈值标定。",
    },
    "golden_cases.yaml": {
        "title": "回归金标测试用例集",
        "stage": "规则变更沙箱回归验收",
        "purpose": "存放该业务域的核心验证用例，每次修改或扩充规则前自动回放，确保 0 老用例回归。",
    },
}


def _dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)


class WorkbenchConfigStore:
    """Manages configs/ YAML files with sandbox compile+lint protection and hot reload."""

    def __init__(self, configs_dir: Path) -> None:
        self.configs_dir = configs_dir.resolve()
        self._lock = threading.RLock()
        self.bundle: CompiledRuleBundle = compile_rule_bundle(self.configs_dir)
        self.lint_report: LintReport = lint_rule_bundle(self.bundle)

    def reload(self) -> tuple[CompiledRuleBundle, LintReport]:
        with self._lock:
            self.bundle = compile_rule_bundle(self.configs_dir)
            self.lint_report = lint_rule_bundle(self.bundle)
            return self.bundle, self.lint_report

    def list_yaml_files(self) -> list[dict[str, str]]:
        files: list[dict[str, str]] = []
        for p in sorted(self.configs_dir.rglob("*.yaml")):
            rel = p.relative_to(self.configs_dir).as_posix()
            group = "global" if rel.startswith("global/") else rel.split("/")[1] if rel.startswith("domains/") else "other"
            meta = FILE_ROLE_META.get(
                p.name,
                {"title": p.name, "stage": "规则配置", "purpose": "YAML 规则配置文件"},
            )
            files.append(
                {
                    "path": rel,
                    "group": group,
                    "name": p.name,
                    "title": meta["title"],
                    "stage": meta["stage"],
                    "purpose": meta["purpose"],
                }
            )
        return files

    def _resolve_safe(self, rel_path: str) -> Path:
        clean = rel_path.replace("\\", "/").lstrip("/")
        if not clean.endswith(".yaml"):
            raise ValueError("仅允许读取或编辑 .yaml 规则配置文件")
        target = (self.configs_dir / clean).resolve()
        if not str(target).startswith(str(self.configs_dir)):
            raise ValueError("非法路径：越出 configs 目录范围")
        return target

    def read_file(self, rel_path: str) -> dict[str, Any]:
        target = self._resolve_safe(rel_path)
        if not target.exists():
            raise FileNotFoundError(f"配置文件不存在: {rel_path}")
        content = target.read_text(encoding="utf-8")
        try:
            parsed = yaml.safe_load(content)
        except yaml.YAMLError:
            parsed = None
        meta = FILE_ROLE_META.get(
            target.name,
            {"title": target.name, "stage": "规则配置", "purpose": "YAML 规则配置文件"},
        )
        return {
            "path": target.relative_to(self.configs_dir).as_posix(),
            "name": target.name,
            "meta": meta,
            "parsed": parsed,
            "content": content,
        }

    def _sandbox_validate(self, rel_path: str, yaml_text: str) -> dict[str, Any]:
        try:
            parsed = yaml.safe_load(yaml_text)
        except yaml.YAMLError as exc:
            return {
                "valid_yaml": False,
                "passed": False,
                "error": f"YAML 语法错误: {exc}",
                "lint": None,
                "new_version": None,
            }
        if not isinstance(parsed, dict):
            return {
                "valid_yaml": False,
                "passed": False,
                "error": "YAML 顶层必须为字典映射结构",
                "lint": None,
                "new_version": None,
            }
        with tempfile.TemporaryDirectory(prefix="intent_rule_sandbox_") as tmp:
            tmp_cfg = Path(tmp) / "configs"
            shutil.copytree(self.configs_dir, tmp_cfg)
            dst = tmp_cfg / rel_path.replace("\\", "/").lstrip("/")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(yaml_text, encoding="utf-8")
            try:
                cand_bundle = compile_rule_bundle(tmp_cfg)
                cand_lint = lint_rule_bundle(cand_bundle)
            except Exception as exc:
                return {
                    "valid_yaml": True,
                    "passed": False,
                    "error": f"规则编译失败: {exc}",
                    "lint": None,
                    "new_version": None,
                }
            return {
                "valid_yaml": True,
                "passed": cand_lint.passed,
                "error": "" if cand_lint.passed else f"静态体检发现 {cand_lint.error_count} 项 Error，已阻止保存",
                "lint": cand_lint.to_dict(),
                "old_version": self.bundle.version,
                "new_version": cand_bundle.version,
                "stats": cand_bundle.stats(),
            }

    def validate_yaml(self, rel_path: str, yaml_text: str) -> dict[str, Any]:
        self._resolve_safe(rel_path)
        return self._sandbox_validate(rel_path, yaml_text)

    def save_yaml(self, rel_path: str, yaml_text: str) -> dict[str, Any]:
        target = self._resolve_safe(rel_path)
        with self._lock:
            check = self._sandbox_validate(rel_path, yaml_text)
            if not check["passed"]:
                return {"saved": False, **check}
            target.write_text(yaml_text, encoding="utf-8")
            bundle, lint = self.reload()
            logger.info("Saved %s and reloaded bundle %s", rel_path, bundle.version)
            return {
                "saved": True,
                "path": rel_path,
                "version": bundle.version,
                "lint": lint.to_dict(),
                "stats": bundle.stats(),
            }

    def quick_mutate(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Apply a structured form mutation safely through sandbox lint before writing YAML."""
        with self._lock:
            if action == "add_entity_alias":
                return self._mutate_entity_alias(payload, remove=False)
            if action == "remove_entity_alias":
                return self._mutate_entity_alias(payload, remove=True)
            if action == "add_goal_phrase":
                return self._mutate_goal_phrase(payload, remove=False)
            if action == "remove_goal_phrase":
                return self._mutate_goal_phrase(payload, remove=True)
            if action == "add_syntax_cue":
                return self._mutate_syntax_cue(payload, remove=False)
            if action == "remove_syntax_cue":
                return self._mutate_syntax_cue(payload, remove=True)
            if action == "add_slot_synonym":
                return self._mutate_slot_synonym(payload)
            raise ValueError(f"不支持的快捷维护操作: {action}")

    def _mutate_entity_alias(self, payload: dict[str, Any], remove: bool) -> dict[str, Any]:
        domain_id = str(payload.get("domain_id", "")).strip()
        entity_id = str(payload.get("entity_id", "")).strip()
        alias = str(payload.get("alias", "")).strip()
        if not (domain_id and entity_id and alias):
            raise ValueError("domain_id、entity_id 与 alias 不能为空")
        rel = f"domains/{domain_id}/entities.yaml"
        data = yaml.safe_load(self.read_file(rel)["content"]) or {}
        found = False
        for ent in data.get("entities", []):
            if ent.get("id") == entity_id:
                aliases = list(ent.get("aliases", []))
                if remove:
                    aliases = [a for a in aliases if a != alias]
                elif alias not in aliases:
                    aliases.append(alias)
                ent["aliases"] = aliases
                found = True
                break
        if not found:
            raise ValueError(f"未找到实体 {entity_id}")
        return self.save_yaml(rel, _dump_yaml(data))

    def _mutate_goal_phrase(self, payload: dict[str, Any], remove: bool) -> dict[str, Any]:
        domain_id = str(payload.get("domain_id", "")).strip()
        goal_id = str(payload.get("goal_id", "")).strip()
        phrase = str(payload.get("phrase", "")).strip()
        if not (domain_id and goal_id and phrase):
            raise ValueError("domain_id、goal_id 与 phrase 不能为空")
        rel = f"domains/{domain_id}/domain.yaml"
        data = yaml.safe_load(self.read_file(rel)["content"]) or {}
        found = False
        for g in data.get("goals", []):
            if g.get("id") == goal_id:
                phrases = list(g.get("phrases", []))
                if remove:
                    phrases = [p for p in phrases if p != phrase]
                elif phrase not in phrases:
                    phrases.append(phrase)
                g["phrases"] = phrases
                found = True
                break
        if not found:
            raise ValueError(f"未找到目标 {goal_id}")
        return self.save_yaml(rel, _dump_yaml(data))

    def _mutate_syntax_cue(self, payload: dict[str, Any], remove: bool) -> dict[str, Any]:
        section = str(payload.get("section", "")).strip()
        term = str(payload.get("term", "")).strip()
        allowed_sections = {
            "clause_splitters",
            "negation_words",
            "correction_markers",
            "non_exec_markers",
            "residual_risk_keywords",
            "memory_reference_cues",
        }
        if section not in allowed_sections or not term:
            raise ValueError("section 非法或词条不能为空")
        rel = "global/syntax_base.yaml"
        data = yaml.safe_load(self.read_file(rel)["content"]) or {}
        items = list(data.get(section, []))
        if remove:
            items = [x for x in items if x != term]
        elif term not in items:
            items.append(term)
        data[section] = items
        return self.save_yaml(rel, _dump_yaml(data))

    def _mutate_slot_synonym(self, payload: dict[str, Any]) -> dict[str, Any]:
        domain_id = str(payload.get("domain_id", "")).strip()
        slot_id = str(payload.get("slot_id", "")).strip()
        val_key = str(payload.get("value_key", "")).strip()
        expr = str(payload.get("expression", "")).strip()
        if not (domain_id and slot_id and val_key and expr):
            raise ValueError("domain_id、slot_id、value_key 与 expression 不能为空")
        rel = f"domains/{domain_id}/domain.yaml"
        data = yaml.safe_load(self.read_file(rel)["content"]) or {}
        found = False
        for sl in data.get("slots", []):
            if sl.get("id") == slot_id:
                syns = sl.setdefault("synonyms", {})
                bucket = syns.setdefault(val_key, {"good_expressions": []})
                exprs = list(bucket.get("good_expressions", []))
                if expr not in exprs:
                    exprs.append(expr)
                bucket["good_expressions"] = exprs
                found = True
                break
        if not found:
            raise ValueError(f"未找到槽位 {slot_id}")
        return self.save_yaml(rel, _dump_yaml(data))
