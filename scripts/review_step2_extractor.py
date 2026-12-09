"""Run Step 2 ElementExtractor on real samples from all 3 datasets and save audit report."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_router import DataNormalizer, ElementExtractor, RawRequest, compile_rule_bundle  # noqa: E402
from review_step1_normalizer import collect_samples  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

OUT_DIR = ROOT / "artifacts" / "reviews"


def main() -> None:
    bundle = compile_rule_bundle(ROOT / "configs")
    normalizer = DataNormalizer(bundle)
    extractor = ElementExtractor(bundle)

    samples = collect_samples()
    # Add 2 edge-case probes: invalid 4K + negation + self-correction, and hypothetical consult
    samples.extend(
        [
            (
                "edge/multi_neg_4k_energy",
                RawRequest(
                    "edge_1",
                    "s_edge_1",
                    1,
                    "src:UE",
                    text="我在高铁上，别改时长，顺便把DY上行保到720P，不对改成1080P；再保下王者抖动≤20ms、画质4K，别开省电",
                    request_time="2026-02-23 18:00:00",
                ),
            ),
            (
                "edge/consult_hypothetical",
                RawRequest("edge_2", "s_edge_2", 1, "src:UE", text="如果给王者荣耀开加速，会多扣流量吗？"),
            ),
        ]
    )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    json_records: list[dict[str, Any]] = []
    md_lines = [
        "# 预处理步骤 2（要素提取）三数据集抽样审核报告",
        "",
        f"- 规则包版本：`{bundle.version}`",
        f"- 抽样总数：{len(samples)} 条",
        "",
    ]

    for idx, (tag, req) in enumerate(samples, 1):
        norm = normalizer.normalize(req)
        ext = extractor.extract(norm)
        json_records.append({"source_tag": tag, "extraction": ext.to_dict()})

        obj_str = "；".join(
            f"{o.raw_text}→{o.resolved_entity_id or f'{len(o.candidate_entity_ids)}候选'}({','.join(o.category_keys)})"
            for o in ext.objects
        ) or "无"
        goal_str = "；".join(f"{g.goal_name}[{g.source}:{g.raw_trigger}]" for g in ext.goals) or "无"
        slot_str = "；".join(f"{s.slot_key} {s.op} {s.value}{s.unit}({s.raw_text})" for s in ext.slots) or "无"
        un_str = "；".join(f"{u['raw']}({u['reason']})" for u in ext.unsupported_params) or "无"
        neg_str = "；".join(f"{n['negation']}→{n['action']}" for n in ext.negation_scopes) or "无"
        coref_str = "；".join(f"{c['kind']}:{c['raw']}" for c in ext.coreferences) or "无"
        syn_str = "；".join(f"{c.pattern_type}:{c.marker}" for c in ext.syntax_cues) or "无"

        md_lines.extend(
            [
                f"## {idx}. `{tag}` (话语行为：`{ext.speech_act}` | 操作：`{ext.operation_type}` | 极性：`{ext.polarity}`)",
                f"- **原文**：{ext.normalized_text}",
                f"- **① 业务对象**：{obj_str}",
                f"- **② 业务目标**：{goal_str}",
                f"- **③ 合法约束槽位**：{slot_str}",
                f"- **③ 地点 / 拦截非法参数**：地点={ext.locations or '无'} ｜ 剥离={un_str}",
                f"- **④ 正向动作 / 否定范围**：动作={ext.positive_actions or '无'} ｜ 否定={neg_str}",
                f"- **⑤ 指代省略 / 记忆线索**：指代={coref_str} ｜ 记忆={ext.memory_cues or '无'}",
                f"- **⑥ 句法模式**：{syn_str}",
                "",
            ]
        )

    (OUT_DIR / "step2_extractor_review.json").write_text(json.dumps(json_records, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT_DIR / "step2_extractor_review.md").write_text("\n".join(md_lines), encoding="utf-8")
    logger.info("Saved Step 2 review report (%d samples) to %s", len(samples), OUT_DIR)


if __name__ == "__main__":
    main()
