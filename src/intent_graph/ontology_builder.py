"""Compile Static Business Ontology Graph from cross_data_gen whitelist,
hybrid_memory_data business rules, and declarative ontology overrides.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from .models import OntologyEdge, OntologyNode
from .ontology_graph import StaticOntologyGraph

logger = logging.getLogger(__name__)


def _parse_res_int(raw: str | int) -> int | None:
    if isinstance(raw, int):
        return raw
    m = re.search(r"(\d+)", str(raw))
    return int(m.group(1)) if m else None


def _add_sources_scenes_exclusions(graph: StaticOntologyGraph, overrides: dict[str, Any]) -> dict[str, str]:
    """Register Source, Scene, ALLOWS_SCENE, and EXCLUDES nodes/edges."""
    biz_to_scene: dict[str, str] = {}
    for src in overrides.get("sources", []):
        graph.add_node(OntologyNode(src["id"], "Source", src["name"], {"cn": src.get("cn", "")}))

    for sc in overrides.get("scenes", []):
        graph.add_node(
            OntologyNode(
                sc["id"],
                "Scene",
                sc["name"],
                {
                    "business_id": sc["business_id"],
                    "required_slots": sc.get("required_slots", []),
                    "optional_slots": sc.get("optional_slots", []),
                    "confusable_scenes": sc.get("confusable_scenes", []),
                },
            )
        )
        biz_to_scene[sc["business_id"]] = sc["id"]
        for src_id in sc.get("allowed_sources", []):
            graph.add_edge(OntologyEdge(src_id, "ALLOWS_SCENE", sc["id"]))

    for ex in overrides.get("negation_exclusions", []):
        neg_id = f"neg:{ex['negated_action']}"
        graph.add_node(OntologyNode(neg_id, "NegAction", ex["negated_action"]))
        graph.add_edge(OntologyEdge(neg_id, "EXCLUDES", ex["excludes_scene"]))
    return biz_to_scene


def _add_business_goals_and_metrics(
    graph: StaticOntologyGraph,
    hybrid_cfg: dict[str, Any],
    expr_vault: dict[str, Any],
) -> None:
    """Register Category, Goal, and Metric nodes + MEASURED_BY edges per business type."""
    businesses = hybrid_cfg.get("business_rules", {}).get("businesses", {})
    slot_syn = expr_vault.get("slot_synonyms", {})

    for biz_id, binfo in businesses.items():
        cat_id = f"cat:{biz_id}"
        goal_id = f"goal:{biz_id}"
        graph.add_node(
            OntologyNode(
                cat_id,
                "Category",
                binfo.get("cn", biz_id),
                {
                    "business_id": biz_id,
                    "traffic_dir": binfo.get("traffic_dir", "balanced"),
                    "is_key_business": binfo.get("is_key_business", True),
                },
            )
        )
        graph.add_node(
            OntologyNode(
                goal_id,
                "Goal",
                f"{binfo.get('cn', biz_id)}体验保障",
                {"business_id": biz_id, "traffic_dir": binfo.get("traffic_dir", "balanced")},
            )
        )

        all_kqi = list(dict.fromkeys(binfo.get("required_kqi", []) + binfo.get("optional_kqi", [])))
        for kqi in all_kqi:
            m_id = f"metric:{biz_id}:{kqi}"
            m_attrs: dict[str, Any] = {
                "metric_key": kqi,
                "required": kqi in binfo.get("required_kqi", []),
            }
            if kqi == "resolution":
                m_attrs["allowed_values"] = binfo.get("resolutions", [])
                m_attrs["unit"] = "p"
                m_attrs["synonyms"] = slot_syn.get("resolution", {})
            elif kqi == "rtt_ms":
                bounds = binfo.get("latency_ms_bounds", [15, 300])
                m_attrs["min_val"], m_attrs["max_val"] = bounds[0], bounds[-1]
                m_attrs["unit"] = "ms"
                m_attrs["synonyms"] = slot_syn.get("rtt", {})
            elif kqi == "jitter_ms":
                bounds = binfo.get("jitter_ms_bounds", [0, 50])
                m_attrs["min_val"], m_attrs["max_val"] = bounds[0], bounds[-1]
                m_attrs["unit"] = "ms"
            elif kqi == "bitrate_kbps":
                m_attrs["min_val"], m_attrs["max_val"] = 0, binfo.get("bitrate_max_kbps", 20000)
                m_attrs["unit"] = "kbps"
            elif kqi == "loss_ratio":
                bounds = binfo.get("loss_ratio_bounds", [0.0, 0.05])
                m_attrs["min_val"], m_attrs["max_val"] = bounds[0], bounds[-1]
            elif kqi == "stall_ratio":
                bounds = binfo.get("stall_ratio_bounds", [0.0, 1.0])
                m_attrs["min_val"], m_attrs["max_val"] = bounds[0], bounds[-1]
            elif kqi == "buffer_ms":
                bounds = binfo.get("buffer_ms_bounds", [100, 10000])
                m_attrs["min_val"], m_attrs["max_val"] = bounds[0], bounds[-1]
                m_attrs["unit"] = "ms"

            # Only attach resolution metric when business actually supports resolutions
            if kqi == "resolution" and not m_attrs.get("allowed_values"):
                continue
            graph.add_node(OntologyNode(m_id, "Metric", f"{biz_id}.{kqi}", m_attrs))
            graph.add_edge(OntologyEdge(goal_id, "MEASURED_BY", m_id))


def _build_alias_lookup(app_map: dict[str, list[str]], extra_abbr: dict[str, list[str]]) -> dict[str, list[str]]:
    """Build canonical Chinese/English app name -> full alias list."""
    by_token: dict[str, set[str]] = {}
    for canonical, aliases in app_map.items():
        group = set([canonical] + aliases)
        for tok in list(group):
            by_token.setdefault(tok.lower(), set()).update(group)
    for cn_name, abbrs in extra_abbr.items():
        group = set([cn_name] + abbrs)
        existing = by_token.get(cn_name.lower(), set())
        merged = existing | group
        for tok in list(merged):
            by_token.setdefault(tok.lower(), set()).update(merged)
    return {k: sorted(a for a in v if len(a.strip()) >= 2) for k, v in by_token.items()}


def _register_entity(
    graph: StaticOntologyGraph,
    app_cn: str,
    sub_service: str,
    biz_id: str,
    aliases: list[str],
    resolutions: list[int],
    biz_to_scene: dict[str, str],
) -> None:
    ent_id = f"ent:{app_cn}:{sub_service}"
    graph.add_node(
        OntologyNode(
            ent_id,
            "Entity",
            f"{app_cn}·{sub_service}",
            {
                "app": app_cn,
                "sub_service": sub_service,
                "business_id": biz_id,
                "aliases": aliases,
                "resolutions": resolutions,
            },
        )
    )
    if f"cat:{biz_id}" in graph.nodes:
        graph.add_edge(OntologyEdge(ent_id, "BELONGS_TO", f"cat:{biz_id}"))
    if f"goal:{biz_id}" in graph.nodes:
        graph.add_edge(OntologyEdge(ent_id, "SUPPORTS_GOAL", f"goal:{biz_id}"))
    scene_id = biz_to_scene.get(biz_id)
    if scene_id:
        graph.add_edge(OntologyEdge(ent_id, "ROUTES_TO", scene_id))


def build_static_ontology_graph(
    whitelist_dir: Path,
    hybrid_default_json: Path,
    overrides_json: Path,
) -> StaticOntologyGraph:
    """Compile all three data sources into a unified StaticOntologyGraph."""
    app_map = json.loads((whitelist_dir / "app_map.json").read_text(encoding="utf-8"))
    support_matrix = json.loads((whitelist_dir / "support_matrix.json").read_text(encoding="utf-8"))
    expr_vault = json.loads((whitelist_dir / "expression_vault.json").read_text(encoding="utf-8"))
    hybrid_cfg = json.loads(hybrid_default_json.read_text(encoding="utf-8"))
    overrides = json.loads(overrides_json.read_text(encoding="utf-8"))

    graph = StaticOntologyGraph(
        metadata={
            "sources": [str(whitelist_dir), str(hybrid_default_json), str(overrides_json)],
            "syntax_lexicon": overrides.get("syntax_lexicon", {}),
            "sub_service_business_map": overrides.get("sub_service_business_map", {}),
            "slot_synonyms": expr_vault.get("slot_synonyms", {}),
        }
    )

    biz_to_scene = _add_sources_scenes_exclusions(graph, overrides)
    _add_business_goals_and_metrics(graph, hybrid_cfg, expr_vault)

    alias_lookup = _build_alias_lookup(app_map, overrides.get("extra_abbreviations", {}))
    sub_to_biz = overrides.get("sub_service_business_map", {})
    businesses = hybrid_cfg.get("business_rules", {}).get("businesses", {})

    # 1. Load from cross_data_gen support_matrix.json
    for app_cn, sub_map in support_matrix.items():
        aliases = alias_lookup.get(app_cn.lower(), [app_cn])
        for sub_name, sub_cfg in sub_map.items():
            biz_id = sub_to_biz.get(sub_name, "video")
            raw_res = sub_cfg.get("resolutions")
            if raw_res is not None:
                res_list = sorted({r for r in (_parse_res_int(x) for x in raw_res) if r is not None})
            else:
                res_list = list(businesses.get(biz_id, {}).get("resolutions", []))
            _register_entity(graph, app_cn, sub_name, biz_id, aliases, res_list, biz_to_scene)

    # 2. Enrich from hybrid_memory_data app_catalog
    for _app_key, ainfo in hybrid_cfg.get("business_rules", {}).get("app_catalog", {}).items():
        app_cn = ainfo["cn"]
        aliases = alias_lookup.get(app_cn.lower(), [app_cn])
        overrides_map = ainfo.get("sub_service_business_override", {})
        for sub_name in ainfo.get("sub_services", []):
            biz_id = overrides_map.get(sub_name, ainfo["business_id"])
            res_list = list(businesses.get(biz_id, {}).get("resolutions", []))
            _register_entity(graph, app_cn, sub_name, biz_id, aliases, res_list, biz_to_scene)

    logger.info("Compiled StaticOntologyGraph: %s", graph.stats())
    return graph


def save_ontology_graph(graph: StaticOntologyGraph, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(graph.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("Saved StaticOntologyGraph to %s", out_path)
