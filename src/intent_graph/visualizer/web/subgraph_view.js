/**
 * Renders live Intra-Sentence Relation Subgraphs (SubIntentGraph) and structured routing summary.
 */
(function (global) {
  const SVG_NS = "http://www.w3.org/2000/svg";

  const SUB_NODE_STYLES = {
    Entity: { fill: "#FFF4DE", stroke: "#B54708", text: "#7A2E0E" },
    Condition: { fill: "#E6EEF8", stroke: "#2B5B84", text: "#1B3B5A" },
    Metric: { fill: "#F3EAFA", stroke: "#6941C6", text: "#422782" },
    Negation: { fill: "#FCE8E6", stroke: "#B42318", text: "#7A1610" },
    Action: { fill: "#FEF2DE", stroke: "#B42318", text: "#7A1610" },
    Overridden: { fill: "#F4EDE1", stroke: "#9B9387", text: "#6E6254", dash: "4,3" },
    Unsupported: { fill: "#FDECEB", stroke: "#B42318", text: "#B42318", dash: "4,3" },
  };

  function el(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, String(v)));
    return node;
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function renderSubIntentSvg(sub) {
    const conds = sub.nodes.filter((n) => n.node_type === "Condition");
    const ents = sub.nodes.filter((n) => n.node_type === "Entity");
    const metrics = sub.nodes.filter((n) => n.node_type === "Metric");
    const negs = sub.nodes.filter((n) => n.node_type === "Negation");
    const acts = sub.nodes.filter((n) => n.node_type === "Action");
    const overridden = sub.overridden_slots || [];
    const unsupported = sub.unsupported_params || [];

    const rightCount = Math.max(1, metrics.length + negs.length + unsupported.length + overridden.length);
    const height = Math.max(110, rightCount * 50 + 28);
    const width = 820;
    const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, width: "100%", height: Math.min(height, 220) });

    const defs = el("defs");
    const mk = (id, color) => {
      const m = el("marker", { id, viewBox: "0 0 10 10", refX: 8, refY: 5, markerWidth: 5.5, markerHeight: 5.5, orient: "auto" });
      m.appendChild(el("path", { d: "M 0 1.5 L 8.5 5 L 0 8.5 z", fill: color }));
      defs.appendChild(m);
    };
    mk("sub-arr", "#6E6254");
    mk("sub-arr-red", "#B42318");
    mk("sub-arr-green", "#0F7A4D");
    svg.appendChild(defs);

    const edgeGroup = el("g");
    const labelGroup = el("g");
    const nodeGroup = el("g");
    svg.append(edgeGroup, labelGroup, nodeGroup);

    const pos = new Map();
    const drawBox = (id, x, y, w, h, type, title, subtitle) => {
      const st = SUB_NODE_STYLES[type] || SUB_NODE_STYLES.Condition;
      pos.set(id, { x, y, w, h });
      const g = el("g", { transform: `translate(${x}, ${y})` });
      const rAttrs = { x: -w / 2, y: -h / 2, width: w, height: h, rx: 6, fill: st.fill, stroke: st.stroke, "stroke-width": 1.4 };
      if (st.dash) rAttrs["stroke-dasharray"] = st.dash;
      g.appendChild(el("rect", rAttrs));
      const t1 = el("text", { x: 0, y: subtitle ? -2 : 4, "text-anchor": "middle", "font-size": 11, "font-weight": 700, fill: st.text });
      t1.textContent = title.length > 22 ? title.slice(0, 21) + "…" : title;
      g.appendChild(t1);
      if (subtitle) {
        const t2 = el("text", { x: 0, y: 11, "text-anchor": "middle", "font-size": 9.5, fill: "#6E6254" });
        t2.textContent = subtitle.length > 26 ? subtitle.slice(0, 25) + "…" : subtitle;
        g.appendChild(t2);
      }
      nodeGroup.appendChild(g);
    };

    const drawArrow = (p1, p2, label, color, markerId, dashed) => {
      const x1 = p1.x + p1.w / 2;
      const x2 = p2.x - p2.w / 2 - 4;
      const mx = (x1 + x2) / 2;
      const pAttrs = {
        d: `M ${x1} ${p1.y} C ${mx} ${p1.y}, ${mx} ${p2.y}, ${x2} ${p2.y}`,
        fill: "none",
        stroke: color,
        "stroke-width": 1.5,
        "marker-end": `url(#${markerId})`,
      };
      if (dashed) pAttrs["stroke-dasharray"] = "5,3";
      edgeGroup.appendChild(el("path", pAttrs));

      const lx = mx;
      const ly = (p1.y + p2.y) / 2;
      const pw = label.length * 5.8 + 10;
      labelGroup.appendChild(
        el("rect", {
          x: lx - pw / 2,
          y: ly - 7.5,
          width: pw,
          height: 15,
          rx: 3,
          fill: "#FFFDF9",
          "fill-opacity": 0.94,
          stroke: color,
          "stroke-width": 0.6,
        })
      );
      const txt = el("text", { x: lx, y: ly + 3, "text-anchor": "middle", "font-size": 8.8, "font-weight": 700, fill: color });
      txt.textContent = label;
      labelGroup.appendChild(txt);
    };

    // Column 1: Shared Conditions
    const condStartY = conds.length === 1 ? height / 2 : 34;
    conds.forEach((c, i) => {
      drawBox(c.node_id, 78, condStartY + i * 48, 134, 34, "Condition", c.raw_text, "Condition");
    });

    // Column 2: Entity (generous gap from Column 1 so SHARED_COND pill fits cleanly)
    const centerY = height / 2;
    if (ents.length) {
      drawBox(ents[0].node_id, 305, centerY, 148, 36, "Entity", ents[0].raw_text, sub.resolved_business_id || "Entity");
    } else {
      const label = sub.entity_candidates.length ? `待消歧(${sub.entity_candidates.length}候选)` : "未命中实体";
      drawBox("__missing_ent__", 305, centerY, 148, 36, "Unsupported", label, "待小模型补全");
    }
    const entId = ents.length ? ents[0].node_id : "__missing_ent__";

    // Column 3 & 4: Metrics, Overridden, Unsupported, Negation -> Action
    let rowIdx = 0;
    const nextY = () => 34 + rowIdx++ * 50;

    metrics.forEach((m) => {
      const kv = Object.entries(m.value || {}).map(([k, v]) => `${k}=${v}`).join(", ");
      drawBox(m.node_id, 595, nextY(), 196, 36, "Metric", m.raw_text, kv);
    });

    overridden.forEach((ov, i) => {
      const oid = `__ov_${i}`;
      const y = nextY();
      drawBox(oid, 595, y, 196, 36, "Overridden", `旧值 ${ov.metric_key}=${ov.old_value}`, `已被「${ov.marker}」覆盖`);
      drawArrow(pos.get(entId), pos.get(oid), "OVERRIDES", "#7E7466", "sub-arr", true);
    });

    unsupported.forEach((up, i) => {
      const uid = `__un_${i}`;
      const y = nextY();
      drawBox(uid, 595, y, 196, 36, "Unsupported", `拦截 ${up.raw}`, up.metric_key);
      drawArrow(pos.get(entId), pos.get(uid), "UNSUPPORTED", "#B42318", "sub-arr-red", true);
    });

    negs.forEach((n, i) => {
      const y = nextY();
      drawBox(n.node_id, 540, y, 82, 34, "Negation", n.raw_text, "Negation");
      const act = acts[i];
      if (act) drawBox(act.node_id, 742, y, 106, 34, "Action", act.raw_text, "被否定动作");
    });

    // Draw explicit SubgraphEdges
    for (const e of sub.edges || []) {
      const p1 = pos.get(e.src);
      const p2 = pos.get(e.dst);
      if (!p1 || !p2) continue;
      const isNeg = e.rel === "NEG_SCOPE" || e.rel === "CONSTRAINT";
      drawArrow(p1, p2, e.rel, isNeg ? "#B42318" : "#0F7A4D", isNeg ? "sub-arr-red" : "sub-arr-green", false);
    }

    return svg;
  }

  function renderAnalysisView(payload, graphWrap, summaryWrap, routeBadge, metaLabel) {
    const analysis = payload.analysis;
    const routeMap = {
      rule_matching: { text: "规则匹配放行 (rule_matching)", cls: "green" },
      small_model_undetermined: { text: "转路由小模型 (small_model_undetermined)", cls: "amber" },
      non_execute: { text: "非执行类分流 (non_execute)", cls: "blue" },
    };
    const rMeta = routeMap[analysis.route_suggestion] || { text: analysis.route_suggestion, cls: "muted" };
    routeBadge.textContent = rMeta.text;
    routeBadge.className = `badge ${rMeta.cls}`;
    metaLabel.textContent = `子意图 ${analysis.sub_intents.length} 条 · 话语行为 ${analysis.speech_act}`;

    graphWrap.innerHTML = "";
    if (!analysis.sub_intents.length) {
      graphWrap.innerHTML = `<div class="subintent-card"><div class="subintent-clause">话语行为：${esc(analysis.speech_act)}</div><p class="empty-tip">本句判定为非执行咨询/假设语句，已直接拦在执行类规则树之外，未生成执行子图。</p></div>`;
    } else {
      analysis.sub_intents.forEach((sub) => {
        const card = document.createElement("div");
        card.className = "subintent-card";
        const badgeCls = sub.is_closed ? "green" : "amber";
        const badgeTxt = sub.is_closed ? "已闭合" : `未决：${sub.undetermined_reasons.join(", ")}`;
        card.innerHTML = `
          <div class="subintent-card-head">
            <span class="subintent-clause">${esc(sub.sub_intent_id)} · ${esc(sub.raw_clause)}</span>
            <span class="badge ${badgeCls}">${esc(badgeTxt)}</span>
          </div>`;
        card.appendChild(renderSubIntentSvg(sub));
        graphWrap.appendChild(card);
      });
    }

    const parts = [];
    parts.push(`<div class="summary-row">
      <span class="badge blue">来源：${esc(analysis.source)}</span>
      <span class="badge muted">话语行为：${esc(analysis.speech_act)}</span>
      ${analysis.residual_text ? `<span class="badge red">残余未建模条件：${esc(analysis.residual_text)}</span>` : ""}
    </div>`);

    analysis.sub_intents.forEach((sub) => {
      const scenes = sub.candidate_scenes.length ? sub.candidate_scenes.join("、") : "无";
      const excl = sub.excluded_scenes.length ? sub.excluded_scenes.join("、") : "无";
      const goals = sub.goals.length ? sub.goals.join("、") : "无";
      const metricsStr = Object.entries(sub.metrics || {}).map(([k, v]) => `${k}=${v}`).join("，") || "无";
      const ovStr = (sub.overridden_slots || []).map((o) => `${o.metric_key}: ${o.old_value} → ${o.new_value}`).join("；");
      const unStr = (sub.unsupported_params || []).map((u) => `${u.raw} (${u.reason})`).join("；");

      parts.push(`<div class="subintent-card">
        <div class="subintent-card-head">
          <strong>${esc(sub.sub_intent_id)} · ${esc(sub.resolved_entity || "未唯一消歧")}</strong>
          <span class="badge ${sub.is_closed ? "green" : "amber"}">${sub.is_closed ? "闭合" : "待小模型"}</span>
        </div>
        <table class="kv-table">
          <tr><th>候选场景</th><td><span class="badge green">${esc(scenes)}</span></td></tr>
          ${sub.excluded_scenes.length ? `<tr><th>否定排除</th><td><span class="badge red">${esc(excl)}</span></td></tr>` : ""}
          <tr><th>反推目标</th><td>${esc(goals)}</td></tr>
          <tr><th>有效指标</th><td>${esc(metricsStr)}</td></tr>
          ${ovStr ? `<tr><th>自纠错</th><td>${esc(ovStr)}</td></tr>` : ""}
          ${unStr ? `<tr><th>拦截参数</th><td><span style="color:var(--hit-red)">${esc(unStr)}</span></td></tr>` : ""}
          ${sub.undetermined_reasons.length ? `<tr><th>未决原因</th><td><span style="color:var(--hit-amber)">${esc(sub.undetermined_reasons.join("；"))}</span></td></tr>` : ""}
        </table>
      </div>`);
    });

    parts.push(`<details><summary>展开完整 JSON 响应（含图谱联动高亮集合）</summary><pre class="code-block">${esc(JSON.stringify(payload, null, 2))}</pre></details>`);
    summaryWrap.innerHTML = parts.join("");
  }

  global.renderSubgraphAnalysis = renderAnalysisView;
})(window);
