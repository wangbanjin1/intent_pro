"""Sample real records from all 3 datasets and generate Step 1 DataNormalizer review report."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_router import DataNormalizer, RawRequest, compile_rule_bundle  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

HYBRID_DEV = Path(r"D:\coding\hybrid_memory_data\runs\batch_03_20u\agent_inputs\Dev.jsonl")
CROSS_SESS = Path(r"D:\coding\cross_memory_data\data\cognitive_samples\mobile_persona_001\sessions.jsonl")
LOCAL_SESS = ROOT / "data" / "sessions" / "sessions.jsonl"
OUT_DIR = ROOT / "artifacts" / "reviews"


def collect_samples() -> list[tuple[str, RawRequest]]:
    picked: list[tuple[str, RawRequest]] = []

    # 1. Hybrid memory data: cover 4 time styles + 3GPP Option 1
    if HYBRID_DEV.exists():
        rows = [json.loads(line) for line in HYBRID_DEV.open("r", encoding="utf-8")]
        for q in rows[0].get("stage_b_queries", [])[:6]:
            cid = q["case_id"]
            ts = q.get("query_timestamp")
            mod = q.get("input_modality", "natural_language")
            raw_t1 = q.get("user_turn1", "")
            if mod == "semi_structured_3gpp_opt1":
                obj = json.loads(raw_t1) if isinstance(raw_t1, str) else raw_t1
                req = RawRequest(cid, cid, 1, "src:UE", request_time=ts, semi_structured_3gpp_opt1=obj)
            else:
                req = RawRequest(cid, cid, 1, "src:UE", text=str(raw_t1), request_time=ts)
            picked.append((f"hybrid_memory_data/{cid}", req))

    # 2. Cross memory data: cognitive multi-turn Turn 1
    if CROSS_SESS.exists():
        rows = [json.loads(line) for line in CROSS_SESS.open("r", encoding="utf-8")]
        for r in rows[:3]:
            sid = r.get("session_id", "cross")
            ref_t = r.get("reference_time")
            utt = r["event_sequence"][0]["user"]["utterance"]
            picked.append((f"cross_memory_data/{sid}", RawRequest(sid, sid, 1, "src:UE", text=utt, request_time=ref_t)))

    # 3. Local intent_pro sessions.jsonl: multi-intent / explicit numeric / OOD
    if LOCAL_SESS.exists():
        wanted = 0
        with LOCAL_SESS.open("r", encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                tpl = r.get("session_meta", {}).get("template_id", "")
                if tpl in ("T1-1", "T2-1", "X-1") and wanted < 3:
                    sid = r["session_id"]
                    utt = r["event_sequence"][0]["user"]["utterance"]
                    ref_t = r.get("reference_time")
                    picked.append((f"intent_pro/{tpl}/{sid}", RawRequest(sid, sid, 1, "src:UE", text=utt, request_time=ref_t)))
                    wanted += 1
                    if wanted >= 3:
                        break
    return picked


def main() -> None:
    bundle = compile_rule_bundle(ROOT / "configs")
    normalizer = DataNormalizer(bundle)
    samples = collect_samples()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    json_records: list[dict[str, Any]] = []
    md_lines = [
        "# 预处理步骤 1（数据标准化）三数据集抽样审核报告",
        "",
        f"- 规则包版本：`{bundle.version}`",
        f"- 抽样总数：{len(samples)} 条（覆盖 `hybrid_memory_data`、`cross_memory_data`、`intent_pro/sessions.jsonl`）",
        "",
    ]

    for idx, (tag, req) in enumerate(samples, 1):
        res = normalizer.normalize(req)
        json_records.append({"source_tag": tag, "result": res.to_dict()})

        alias_str = "；".join(
            f"{m.raw_text}→{m.canonical_name}({'唯一:' + m.resolved_entity_id if m.resolved_entity_id else f'{len(m.candidate_entity_ids)}候选'})"
            for m in res.alias_matches
        ) or "无"
        abbr_str = "；".join(
            f"{m.raw_text}→{m.canonical_name}({'消歧:' + m.resolved_entity_id if m.resolved_entity_id else f'{len(m.candidate_entity_ids)}候选'},线索={m.disambiguation_cue or '无'})"
            for m in res.abbreviation_matches
        ) or "无"
        num_str = "；".join(
            f"{m.raw_text}→{m.slot_key} {m.comparison_op} {m.standard_value}{m.standard_unit}"
            for m in res.numeric_matches
        ) or "无"
        time_str = "；".join(
            f"{m.raw_text}→[{m.expr_type}] {m.target_date or ''} {m.start_time or ''}-{m.end_time or ''} ({m.duration_min}min)"
            for m in res.time_matches
        ) or "无"

        md_lines.extend(
            [
                f"## {idx}. `{tag}` ({res.input_modality} | 基准时间：`{res.request_time}`)",
                f"- **原文**：{res.raw_text}",
                f"- **别名匹配**：{alias_str}",
                f"- **缩写消歧**：{abbr_str}",
                f"- **数值与单位**：{num_str}",
                f"- **时间表达**：{time_str}",
                f"- **解析告警**：{res.parse_errors or '无'}",
                "",
            ]
        )

    (OUT_DIR / "step1_normalizer_review.json").write_text(
        json.dumps(json_records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "step1_normalizer_review.md").write_text("\n".join(md_lines), encoding="utf-8")
    logger.info("Saved Step 1 review report (%d samples) to %s", len(samples), OUT_DIR)


if __name__ == "__main__":
    main()
