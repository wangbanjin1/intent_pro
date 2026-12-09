"""Exports CompiledRuleBundle into interactive layered SVG graph and structured rule catalogs."""

from __future__ import annotations

from typing import Any

from ..rule_compiler import CompiledRuleBundle


def _describe_condition(expr: dict[str, Any]) -> str:
    """Render a declarative AND/OR/NOT condition AST into compact readable Chinese."""
    if not expr:
        return "无额外条件"
    if "all" in expr:
        return " 且 ".join(f"({_describe_condition(c)})" for c in expr["all"])
    if "any" in expr:
        return " 或 ".join(_describe_condition(c) for c in expr["any"])
    if "not" in expr:
        return f"非({_describe_condition(expr['not'])})"
    if "category_in" in expr:
        return f"大类∈{expr['category_in']}"
    if "has_goal" in expr:
        return f"目标={expr['has_goal']}"
    if "has_slot" in expr:
        return f"含槽位:{expr['has_slot']}"
    if "has_valid_domain_slot" in expr:
        return "含有效域槽位" if expr["has_valid_domain_slot"] else "无域槽位"
    if "has_positive_action" in expr:
        return "含正向操作" if expr["has_positive_action"] else "无正向操作"
    if "has_action" in expr:
        return f"动作={expr['has_action']}"
    if "has_negated_action" in expr:
        return f"否定动作={expr['has_negated_action']}"
    return str(expr)


def export_rule_graph(bundle: CompiledRuleBundle, domain_filter: str = "all") -> dict[str, Any]:
    """Build 4-column left-to-right inference graph: Category(L3) -> Slot(Validate) -> Goal(L4) -> Scene(L5)."""
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen_nodes: set[str] = set()
    seen_edges: set[tuple[str, str, str]] = set()

    def _add_node(nid: str, label: str, ntype: str, layer: int, domain_id: str, meta: dict[str, Any]) -> None:
        if nid in seen_nodes:
            return
        seen_nodes.add(nid)
        nodes.append(
            {
                "id": nid,
                "label": label,
                "type": ntype,
                "layer": layer,
                "domain_id": domain_id,
                "meta": meta,
            }
        )

    def _add_edge(src: str, dst: str, rel: str, style: str = "normal") -> None:
        key = (src, dst, rel)
        if key in seen_edges or src not in seen_nodes or dst not in seen_nodes:
            return
        seen_edges.add(key)
        edges.append({"src": src, "dst": dst, "rel": rel, "style": style})

    active_domains = (
        [domain_filter]
        if domain_filter != "all" and domain_filter in bundle.domains
        else sorted(bundle.domains.keys())
    )

    # Aggregate slots by (domain_id, slot_key) so Layer 1 stays compact (~8-10 nodes, zero wall-of-39-nodes)
    slot_groups: dict[tuple[str, str], dict[str, Any]] = {}
    for dom_id in active_domains:
        pack = bundle.domains[dom_id]
        for sl in pack.domain_cfg.get("slots", []):
            skey = sl.get("slot_key", sl["id"])
            gk = (dom_id, skey)
            grp = slot_groups.setdefault(
                gk,
                {
                    "id": f"slotgrp:{dom_id}:{skey}",
                    "slot_key": skey,
                    "domain_id": dom_id,
                    "kind": sl.get("kind", ""),
                    "unit": sl.get("unit", ""),
                    "per_category_bounds": [],
                },
            )
            cat_name = sl.get("name", sl["id"]).split(".")[0]
            bound = (
                f"枚举 {sl['allowed_values']}"
                if sl.get("allowed_values")
                else f"[{sl.get('min_val', '-')}, {sl.get('max_val', '-')}]{sl.get('unit', '')}"
            )
            grp["per_category_bounds"].append({"slot_id": sl["id"], "category": cat_name, "bound": bound})

    for (_, skey), grp in slot_groups.items():
        _add_node(
            grp["id"],
            f"{skey} ({len(grp['per_category_bounds'])}类支持)",
            "slot",
            1,
            grp["domain_id"],
            grp,
        )

    # Order categories consistently across Layer 0 (Category), Layer 2 (Goal), Layer 3 (Scene) to minimize crossings
    for dom_id in active_domains:
        pack = bundle.domains[dom_id]
        cat_entities: dict[str, list[dict[str, Any]]] = {}
        for ent in pack.entities:
            cat_entities.setdefault(ent.get("category_key", ""), []).append(ent)

        cat_order = [c["category_key"] for c in pack.domain_cfg.get("categories", [])]
        cat_rank = {ck: idx for idx, ck in enumerate(cat_order)}

        # Layer 0: Categories (L3 object recall entry)
        for cat in pack.domain_cfg.get("categories", []):
            ckey = cat["category_key"]
            cid = f"cat:{dom_id}:{ckey}"
            ents = cat_entities.get(ckey, [])
            cat_slots = bundle.category_to_slot_keys.get(ckey, {})
            _add_node(
                cid,
                f"{cat.get('name', ckey)} ({len(ents)}实体)",
                "category",
                0,
                dom_id,
                {
                    "category_key": ckey,
                    "name": cat.get("name", ckey),
                    "entity_count": len(ents),
                    "supported_slots": sorted(cat_slots.keys()),
                    "sample_entities": [
                        {
                            "id": e["id"],
                            "name": e.get("name", e["id"]),
                            "aliases": e.get("aliases", []),
                            "allowed_resolutions": e.get("allowed_resolutions", []),
                        }
                        for e in ents[:30]
                    ],
                },
            )
            for skey in cat_slots:
                sg_id = f"slotgrp:{dom_id}:{skey}"
                _add_edge(cid, sg_id, "ALLOWS_SLOT")

        # Layer 2: Goals (L4 goal match, ordered by category_rank)
        sorted_goals = sorted(
            pack.domain_cfg.get("goals", []),
            key=lambda g: cat_rank.get(g.get("category_key", ""), 999),
        )
        for g in sorted_goals:
            ckey = g.get("category_key", "")
            _add_node(
                g["id"],
                g.get("name", g["id"]),
                "goal",
                2,
                dom_id,
                {
                    "goal_id": g["id"],
                    "name": g.get("name", g["id"]),
                    "category_key": ckey,
                    "phrases": g.get("phrases", []),
                    "slot_ids": g.get("slot_ids", []),
                },
            )
            cid = f"cat:{dom_id}:{ckey}"
            _add_edge(cid, g["id"], "SUPPORTS_GOAL", style="subtle")
            for sid in g.get("slot_ids", []):
                sp = bundle.slots.get(sid)
                if sp:
                    _add_edge(f"slotgrp:{dom_id}:{sp['slot_key']}", g["id"], "INFERS_GOAL")

        # Layer 3: Scenes (L5 final converged output, ordered by primary category)
        sorted_scenes = sorted(
            pack.scenes,
            key=lambda sc: min((cat_rank.get(c, 999) for c in sc.get("target_categories", [])), default=999),
        )
        for sc in sorted_scenes:
            sc_id = sc["scene_id"]
            _add_node(
                sc_id,
                sc.get("name", sc_id),
                "scene",
                3,
                dom_id,
                {
                    **sc,
                    "condition_readable": _describe_condition(sc.get("match_condition", {})),
                },
            )
            gids = sc.get("supported_goals", [])
            if gids:
                for gid in gids:
                    _add_edge(gid, sc_id, "ROUTES_TO_SCENE")
            else:
                for ckey in sc.get("target_categories", []):
                    _add_edge(f"cat:{dom_id}:{ckey}", sc_id, "POLICY_SCENE", style="exclude")

    return {
        "version": bundle.version,
        "domain_filter": domain_filter,
        "sources": list(bundle.sources.values()),
        "layers": [
            {"index": 0, "title": "① 业务大类 (L3 对象召回)"},
            {"index": 1, "title": "② 合法槽位 (Step 2 校验)"},
            {"index": 2, "title": "③ 业务目标 (L4 目标判别)"},
            {"index": 3, "title": "④ 最终路由场景 (L5 规则收口)"},
        ],
        "nodes": nodes,
        "edges": edges,
    }


def export_rules_overview(bundle: CompiledRuleBundle) -> dict[str, Any]:
    """Export human-readable structured view of all global & domain rules for browsing and editing."""
    domains_out: list[dict[str, Any]] = []
    for dom_id in sorted(bundle.domains.keys()):
        pack = bundle.domains[dom_id]
        dcfg = pack.domain_cfg
        domains_out.append(
            {
                "domain_id": dom_id,
                "name": pack.name,
                "intent_type_aliases": dcfg.get("intent_type_aliases", []),
                "positive_actions": dcfg.get("positive_actions", []),
                "negatable_actions": dcfg.get("negatable_actions", []),
                "categories": dcfg.get("categories", []),
                "goals": dcfg.get("goals", []),
                "slots": [
                    {
                        "id": sl["id"],
                        "slot_key": sl.get("slot_key"),
                        "name": sl.get("name"),
                        "kind": sl.get("kind"),
                        "unit": sl.get("unit", ""),
                        "min_val": sl.get("min_val"),
                        "max_val": sl.get("max_val"),
                        "allowed_values": sl.get("allowed_values"),
                        "synonym_count": sum(
                            len(v.get("good_expressions", [])) for v in (sl.get("synonyms") or {}).values()
                        ),
                        "synonym_keys": list((sl.get("synonyms") or {}).keys()),
                    }
                    for sl in dcfg.get("slots", [])
                ],
                "entities": pack.entities,
                "scenes": [
                    {
                        **sc,
                        "condition_readable": _describe_condition(sc.get("match_condition", {})),
                    }
                    for sc in pack.scenes
                ],
                "golden_case_count": len(pack.golden_cases),
            }
        )

    return {
        "version": bundle.version,
        "stats": bundle.stats(),
        "global": {
            "sources": list(bundle.sources.values()),
            "slot_patterns": bundle.slot_patterns,
            "syntax_base": bundle.syntax_base,
        },
        "domains": domains_out,
    }
