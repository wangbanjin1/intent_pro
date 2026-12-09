/* Main frontend controller for the 3-tab Rule Modeling, Live Testing & Maintenance Workbench */
(function () {
  const state = {
    overview: null,
    rules: null,
    graph: null,
    samples: [],
    selectedNode: null,
    activeSubtab: "scenes",
    traceMode: "natural_language",
    currentYamlPath: "",
    currentFileData: null,
    fileViewMode: "visual",
  };

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function api(url, opts) {
    const res = await fetch(url, opts);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function refreshAll() {
    const [overview, rules, samplesResp] = await Promise.all([
      api("/api/overview"),
      api("/api/rules"),
      api("/api/samples"),
    ]);
    state.overview = overview;
    state.rules = rules;
    state.samples = samplesResp.samples || [];

    renderHeader();
    populateDomainSelectors();
    await loadGraph();
    renderCatalog();
    populateSamples();
    populateYamlFileSelect();
  }

  function renderHeader() {
    const st = state.overview.stats;
    const lint = state.overview.lint;
    document.getElementById("headerStats").textContent =
      `业务域 ${st.domains.length} 个 ｜ 场景 ${st.total_scenes} ｜ 实体 ${st.total_entities} ｜ 目标 ${st.total_goals} ｜ 槽位 ${st.total_slots} ｜ 别名 ${st.total_aliases}`;
    document.getElementById("bundleVersionBadge").textContent = state.overview.version;

    const lb = document.getElementById("lintBadge");
    if (lint.error_count > 0) {
      lb.className = "badge badge-err";
      lb.textContent = `体检失败: ${lint.error_count} Error`;
    } else if (lint.warning_count > 0) {
      lb.className = "badge badge-warn";
      lb.textContent = `体检通过: 0 Error / ${lint.warning_count} Warn`;
    } else {
      lb.className = "badge badge-ok";
      lb.textContent = "静态体检: 0 Error";
    }
  }

  function populateDomainSelectors() {
    const domains = state.rules.domains || [];
    const graphSel = document.getElementById("graphDomainSelect");
    const prev = graphSel.value || "all";
    graphSel.innerHTML =
      `<option value="all">全部业务域 (${domains.length})</option>` +
      domains.map((d) => `<option value="${esc(d.domain_id)}">${esc(d.name)} (${esc(d.domain_id)})</option>`).join("");
    graphSel.value = domains.some((d) => d.domain_id === prev) ? prev : "all";
  }

  async function loadGraph() {
    const dom = document.getElementById("graphDomainSelect").value || "all";
    state.graph = await api(`/api/graph?domain=${encodeURIComponent(dom)}`);
    redrawGraph();
  }

  function redrawGraph() {
    if (!state.graph) return;
    window.RuleGraphView.render(document.getElementById("graphContainer"), state.graph, {
      selectedId: state.selectedNode ? state.selectedNode.id : null,
      sourceFilter: document.getElementById("graphSourceSelect").value || "all",
      search: document.getElementById("ruleSearchInput").value,
      onSelect: (node) => {
        state.selectedNode = node;
        redrawGraph();
        renderNodeInspector(node);
      },
    });
  }

  function renderNodeInspector(node) {
    const box = document.getElementById("nodeInspector");
    if (!node) {
      box.innerHTML = `<div class="empty-hint">点击左侧图中的任意节点查看详细规则定义。</div>`;
      return;
    }
    const m = node.meta || {};
    let html = `<div class="prop-group"><span class="badge badge-blue">${esc(node.type)}</span> <span class="badge badge-neutral">${esc(node.domain_id)}</span></div>`;
    html += `<div class="prop-group"><div class="prop-title">标识与名称</div><div><strong>${esc(node.label)}</strong><br/><span class="pill pill-code">${esc(node.id)}</span></div></div>`;

    if (node.type === "scene") {
      html += `<div class="prop-group"><div class="prop-title">允许来源 (L2)</div><div>${(m.allowed_sources || []).map((s) => `<span class="pill">${esc(s)}</span>`).join("")}</div></div>`;
      html += `<div class="prop-group"><div class="prop-title">适用条件表达式 (L5 AND/OR/NOT)</div><div class="pill pill-cond">${esc(m.condition_readable)}</div></div>`;
      html += `<div class="prop-group"><div class="prop-title">易混相邻场景 / 切场景字段</div><div>易混：${(m.confusable_scenes || []).join(", ") || "无"}<br/>切场景字段：${(m.scene_switch_fields || []).join(", ") || "无"}</div></div>`;
      if ((m.excluded_by_negations || []).length) {
        html += `<div class="prop-group"><div class="prop-title">否定排除动作</div><div>${m.excluded_by_negations.map((x) => `<span class="pill pill-neg">否定:${esc(x)}</span>`).join("")}</div></div>`;
      }
    } else if (node.type === "category") {
      html += `<div class="prop-group"><div class="prop-title">该大类下实体样例（共 ${m.entity_count} 个）</div>`;
      html += (m.sample_entities || [])
        .map(
          (e) =>
            `<div style="margin-bottom:6px;"><strong>${esc(e.name)}</strong> ${(e.allowed_resolutions || []).length ? `<span class="badge badge-neutral">分辨率:${e.allowed_resolutions.join("/")}</span>` : ""}<br/>${(e.aliases || [])
              .map((a) => `<span class="pill">${esc(a)}</span>`)
              .join("")}</div>`
        )
        .join("");
      html += `</div>`;
    } else if (node.type === "goal") {
      html += `<div class="prop-group"><div class="prop-title">显式目标短语</div><div>${(m.phrases || []).map((p) => `<span class="pill">${esc(p)}</span>`).join("") || "无"}</div></div>`;
      html += `<div class="prop-group"><div class="prop-title">关联指标槽位（可反推目标）</div><div>${(m.slot_ids || []).map((s) => `<span class="pill pill-code">${esc(s)}</span>`).join("")}</div></div>`;
    } else if (node.type === "slot") {
      html += `<div class="prop-group"><div class="prop-title">槽位说明</div><div>键名：<strong>${esc(m.slot_key)}</strong> ｜ 类型：${esc(m.kind)} ｜ 单位：${esc(m.unit || "无")}</div></div>`;
      if ((m.per_category_bounds || []).length) {
        html += `<div class="prop-group"><div class="prop-title">各业务大类合法边界（Step 2 校验依据）</div>${m.per_category_bounds
          .map((b) => `<div style="margin-bottom:4px;"><span class="pill">${esc(b.category)}</span> ${esc(b.bound)}</div>`)
          .join("")}</div>`;
      }
    } else {
      html += `<pre class="light-pre">${esc(JSON.stringify(m, null, 2))}</pre>`;
    }
    box.innerHTML = html;
  }

  function renderCatalog() {
    const body = document.getElementById("catalogBody");
    const domFilter = document.getElementById("graphDomainSelect").value || "all";
    const q = (document.getElementById("ruleSearchInput").value || "").trim().toLowerCase();
    const domains = (state.rules.domains || []).filter((d) => domFilter === "all" || d.domain_id === domFilter);

    if (state.activeSubtab === "scenes") {
      const rows = [];
      domains.forEach((d) => {
        (d.scenes || []).forEach((sc) => {
          const textBlob = JSON.stringify(sc).toLowerCase();
          if (q && !textBlob.includes(q)) return;
          rows.push(`<tr>
            <td><strong>${esc(sc.name)}</strong><br/><span class="pill pill-code">${esc(sc.scene_id)}</span></td>
            <td>${esc(d.name)}</td>
            <td>${(sc.allowed_sources || []).map((s) => `<span class="pill">${esc(s)}</span>`).join("")}</td>
            <td>${(sc.target_categories || []).map((c) => `<span class="pill">${esc(c)}</span>`).join("")}</td>
            <td><span class="pill pill-cond">${esc(sc.condition_readable)}</span></td>
            <td>${(sc.excluded_by_negations || []).map((n) => `<span class="pill pill-neg">${esc(n)}</span>`).join("") || "-"}</td>
          </tr>`);
        });
      });
      body.innerHTML = `<table class="clean-table"><thead><tr><th>场景</th><th>业务域</th><th>允许来源 (L2)</th><th>目标大类 (L3)</th><th>声明式条件 (L5 AND/OR/NOT)</th><th>否定排除</th></tr></thead><tbody>${rows.join("") || '<tr><td colspan="6" class="empty-hint">无匹配场景规则</td></tr>'}</tbody></table>`;
    } else if (state.activeSubtab === "entities") {
      const rows = [];
      domains.forEach((d) => {
        (d.entities || []).forEach((e) => {
          const blob = `${e.id} ${e.name} ${e.category_key} ${(e.aliases || []).join(" ")}`.toLowerCase();
          if (q && !blob.includes(q)) return;
          rows.push(`<tr>
            <td><strong>${esc(e.name)}</strong><br/><span class="pill pill-code">${esc(e.id)}</span></td>
            <td>${esc(d.name)} / <span class="pill">${esc(e.category_key)}</span></td>
            <td>${(e.aliases || []).map((a) => `<span class="pill">${esc(a)}</span>`).join("")}</td>
            <td>${(e.allowed_resolutions || []).length ? e.allowed_resolutions.join(", ") : "无分辨率要求"}</td>
          </tr>`);
        });
      });
      body.innerHTML = `<table class="clean-table"><thead><tr><th>业务对象</th><th>域 / 大类</th><th>别名与缩写（用于 Step 1 映射）</th><th>支持分辨率边界</th></tr></thead><tbody>${rows.slice(0, 120).join("") || '<tr><td colspan="4" class="empty-hint">无匹配实体</td></tr>'}</tbody></table>${rows.length > 120 ? `<div class="toolbar-hint" style="margin-top:8px;">当前匹配 ${rows.length} 条，仅展示前 120 条，请使用搜索框缩小范围。</div>` : ""}`;
    } else if (state.activeSubtab === "global") {
      const g = state.rules.global;
      const sb = g.syntax_base || {};
      const sections = [
        ["否定词 (negation_words)", sb.negation_words || []],
        ["跨会话记忆线索 (memory_reference_cues)", sb.memory_reference_cues || []],
        ["并列切分符 (clause_splitters)", sb.clause_splitters || []],
        ["同句自纠错标记 (correction_markers)", sb.correction_markers || []],
        ["非执行咨询标记 (non_exec_markers)", sb.non_exec_markers || []],
        ["残余风险条件词 (residual_risk_keywords)", sb.residual_risk_keywords || []],
      ];
      const numRows = (g.slot_patterns.numeric_extractors || [])
        .map((n) => `<tr><td><span class="pill pill-code">${esc(n.slot_key)}</span></td><td>${esc(n.unit || "-")}</td><td>${esc(n.default_op || "eq")}</td><td><code>${esc(n.pattern)}</code></td></tr>`)
        .join("");
      body.innerHTML =
        `<div class="prop-group"><div class="prop-title">1. 请求来源定义 (configs/global/sources.yaml)</div><div>${(g.sources || []).map((s) => `<span class="pill">${esc(s.id)} · ${esc(s.name)}</span>`).join("")}</div></div>` +
        `<div class="prop-group"><div class="prop-title">2. 通用数值与单位规则 (configs/global/slot_patterns.yaml)</div><table class="clean-table"><thead><tr><th>槽位</th><th>标准单位</th><th>默认比较符</th><th>匹配正则</th></tr></thead><tbody>${numRows}</tbody></table></div>` +
        `<div class="prop-group"><div class="prop-title">3. 全局句法/否定/记忆词表 (configs/global/syntax_base.yaml)</div>` +
        sections
          .map(([title, list]) => `<div style="margin-bottom:8px;"><strong>${esc(title)}</strong>：${list.map((w) => `<span class="pill">${esc(w)}</span>`).join("")}</div>`)
          .join("") +
        `</div>`;
    } else if (state.activeSubtab === "lint") {
      const lint = state.overview.lint;
      const rows = (lint.issues || [])
        .map(
          (i) =>
            `<tr><td><span class="badge ${i.severity === "error" ? "badge-err" : "badge-warn"}">${esc(i.severity)}</span></td><td><span class="pill pill-code">${esc(i.code)}</span></td><td>${esc(i.message)}</td><td>${(i.targets || []).join(", ")}</td></tr>`
        )
        .join("");
      body.innerHTML = `<div style="margin-bottom:10px;">规则包版本 <strong>${esc(lint.bundle_version)}</strong>：Error <strong>${lint.error_count}</strong>，Warning <strong>${lint.warning_count}</strong></div><table class="clean-table"><thead><tr><th>级别</th><th>规则码</th><th>体检说明</th><th>涉及对象</th></tr></thead><tbody>${rows || '<tr><td colspan="4" class="empty-hint">0 Error / 0 Warning，规则体检全部通过。</td></tr>'}</tbody></table>`;
    }
  }

  /* ================= TAB 2: LIVE TRACE ================= */
  function populateSamples() {
    const sel = document.getElementById("sampleSelect");
    sel.innerHTML =
      `<option value="">-- 选择三数据集 / 多轮 / 边界抽样 (${state.samples.length} 条) --</option>` +
      state.samples.map((s, idx) => `<option value="${idx}">[${esc(s.dataset)}] ${esc(s.label)}</option>`).join("");
  }

  function applySample(idx) {
    const s = state.samples[idx];
    if (!s) return;
    document.getElementById("traceSource").value = s.source || "src:UE";
    document.getElementById("traceTime").value = s.request_time || "2026-02-23 18:00:00";
    setTraceMode(s.input_modality === "natural_language" ? "natural_language" : "semi_structured_3gpp_opt1");
    if (s.input_modality === "natural_language") {
      document.getElementById("traceText").value = s.text || "";
      const hist = (s.history_turns || []).map((h) => h.text).join("\n");
      document.getElementById("historyTurnsInput").value = hist;
      const det = document.querySelector(".history-box");
      if (hist) det.open = true;
    } else if (s.semi_structured) {
      const m = s.semi_structured;
      document.getElementById("semi_Intent_ID").value = m["Intent ID"] || "";
      document.getElementById("semi_Issuer_Owner").value = m["Issuer/Owner"] || "";
      document.getElementById("semi_Intent_Priority").value = m["Intent Priority"] || "";
      document.getElementById("semi_Intent_type").value = m["Intent type"] || "";
      document.getElementById("semi_Object").value = m["Object"] || "";
      document.getElementById("semi_target").value = m["target"] || "";
      document.getElementById("semi_Constraint").value = m["Constraint"] || "";
      document.getElementById("semi_Intent_Description").value = m["Intent Description"] || "";
    }
    runTrace();
  }

  function setTraceMode(mode) {
    state.traceMode = mode;
    document.querySelectorAll(".mode-btn").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
    document.getElementById("nlInputBox").classList.toggle("hidden", mode !== "natural_language");
    document.getElementById("semiInputBox").classList.toggle("hidden", mode === "natural_language");
  }

  function renderHighlightedText(text, highlights) {
    if (!text) return `<div class="hl-text">（空输入）</div>`;
    let out = "";
    let cursor = 0;
    (highlights || []).forEach((h) => {
      if (h.start > cursor) out += esc(text.slice(cursor, h.start));
      out += `<span class="hl-mark hl-${esc(h.kind)}" title="${esc(h.label)}">${esc(text.slice(h.start, h.end))}</span>`;
      cursor = h.end;
    });
    if (cursor < text.length) out += esc(text.slice(cursor));
    return `<div class="hl-text">${out}</div>`;
  }

  async function runTrace() {
    const payload = {
      source: document.getElementById("traceSource").value,
      request_time: document.getElementById("traceTime").value,
      input_modality: state.traceMode,
    };
    if (state.traceMode === "natural_language") {
      payload.text = document.getElementById("traceText").value;
      const histRaw = document.getElementById("historyTurnsInput").value.trim();
      if (histRaw) {
        payload.history_turns = histRaw
          .split(/\r?\n/)
          .map((l) => l.trim())
          .filter(Boolean)
          .map((t) => ({ text: t, source: payload.source, request_time: payload.request_time }));
      }
    } else {
      payload.semi_structured = {
        "Intent ID": document.getElementById("semi_Intent_ID").value,
        "Issuer/Owner": document.getElementById("semi_Issuer_Owner").value,
        "Intent Priority": document.getElementById("semi_Intent_Priority").value,
        "Intent type": document.getElementById("semi_Intent_type").value,
        Object: document.getElementById("semi_Object").value,
        Constraint: document.getElementById("semi_Constraint").value,
        target: document.getElementById("semi_target").value,
        "Intent Description": document.getElementById("semi_Intent_Description").value,
      };
    }

    try {
      const data = await api("/api/trace", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      renderTraceOutput(data);
    } catch (err) {
      document.getElementById("traceResults").innerHTML = `<div class="card status-box err">运行失败：${esc(err.message)}</div>`;
    }
  }

  function renderTraceOutput(d) {
    const s1 = d.step1_normalizer;
    const s2 = d.step2_extractor;
    const s34 = d.step3_and_step4;
    const decs = (d.l1_l5_routing && d.l1_l5_routing.decisions) || [];

    const hitRows = (d.rule_hits || [])
      .map((h) => `<tr><td><strong>${esc(h.step)}</strong></td><td><span class="pill pill-code">${esc(h.rule_file)}</span></td><td>${esc(h.purpose)}</td><td>${esc(h.result)}</td></tr>`)
      .join("");

    const subCards = (s34.sub_intents || [])
      .map((sub, i) => {
        const dec = decs[i] || {};
        const decBadge =
          dec.decision === "DETERMINED_SCENE"
            ? "badge-ok"
            : dec.decision === "TO_SMALL_MODEL_UNDETERMINED" || dec.decision === "CLARIFY"
            ? "badge-warn"
            : dec.decision === "REJECT_OOD"
            ? "badge-err"
            : "badge-blue";
        const tracesHtml = (dec.traces || [])
          .map((t) => {
            const cls = t.status === "short_circuit" ? "short" : t.status === "pass" ? "hit" : "miss";
            return `<div class="layer-box ${cls}"><div class="layer-name">${esc(t.layer)} · ${esc(t.status)}</div><div style="font-size:12px;">${esc(t.detail)}</div></div>`;
          })
          .join("");
        const hl = sub.history_link || {};
        const op = sub.operation || {};
        return `<div class="card">
          <div class="card-head">
            <span>子意图 #${i + 1}：${esc(sub.raw_clause)}</span>
            <div>
              <span class="badge badge-neutral">预处理出口: ${esc(sub.route_after_preprocess)}</span>
              <span class="badge ${decBadge}">最终路由: ${esc(dec.decision || "-")}${dec.scene_id ? ` → ${esc(dec.scene_id)}` : ""}</span>
            </div>
          </div>
          <div class="step-card-body">
            <div class="kv-row"><div class="kv-k">对象与目标</div><div class="kv-v">对象：${esc(sub.resolved_entity || JSON.stringify(sub.entity_candidates))} ｜ 目标：${(sub.goal_ids || []).join(", ") || "无"}</div></div>
            <div class="kv-row"><div class="kv-k">有效槽位 / 共享</div><div class="kv-v">${Object.entries(sub.slots || {}).map(([k, v]) => `<span class="pill">${esc(k)} ${esc(v.op)} ${esc(v.value)}${esc(v.unit || "")}</span>`).join("") || "无"} ${(sub.shared_conditions || []).map((c) => `<span class="pill pill-cond">共享:${esc(c)}</span>`).join("")}</div></div>
            <div class="kv-row"><div class="kv-k">同句纠错 / 拦截</div><div class="kv-v">纠错覆盖：${(op.overridden_slots || []).map((o) => `${o.slot_key}:${o.old_value}→${o.new_value}`).join("；") || "无"} ｜ 本体拦截：${(sub.unsupported_params || []).map((u) => `<span class="pill pill-neg">${esc(u.raw)} (${esc(u.reason)})</span>`).join("") || "无"}</div></div>
            <div class="kv-row"><div class="kv-k">Step 3 历史关联</div><div class="kv-v">关系：<strong>${esc(hl.relation || "new")}</strong> ｜ 关联意图：${esc(hl.linked_intent_id || "无")} ｜ 操作：${esc(op.operation_type)} ｜ 变更字段：${(op.changed_fields || []).join(", ") || "无"}</div></div>
            <div class="kv-row"><div class="kv-k">第 7 类未确定</div><div class="kv-v">${(sub.undetermined_reasons || []).map((r) => `<span class="pill pill-mem">${esc(r)}</span>`).join("") || "无（句内结构闭合，正常进入规则匹配）"}</div></div>
            ${tracesHtml ? `<div style="margin-top:10px;"><div class="prop-title">L1–L5 规则决策树逐层匹配轨迹</div><div class="layer-chain">${tracesHtml}</div></div>` : ""}
          </div>
        </div>`;
      })
      .join("");

    document.getElementById("traceResults").innerHTML = `
      <div class="card">
        <div class="card-head">
          <span>原文语义高亮与命中总览（规则包 ${esc(d.bundle_version)}）</span>
          <span class="badge badge-blue">话语行为: ${esc(s34.speech_act)} ｜ 子意图数: ${(s34.sub_intents || []).length} ｜ 关系: ${esc(s34.inter_intent_relation)}</span>
        </div>
        <div style="padding:12px 14px 4px;">${renderHighlightedText(d.input.normalized_text, d.highlights)}</div>
        <div class="legend-row">
          <span class="hl-mark hl-entity">实体别名</span>
          <span class="hl-mark hl-abbrev">缩写消歧</span>
          <span class="hl-mark hl-slot">合法槽位</span>
          <span class="hl-mark hl-time">时间/时长</span>
          <span class="hl-mark hl-unsupported">本体拦截参数</span>
          <span class="hl-mark hl-negation">否定作用域</span>
          <span class="hl-mark hl-memory">跨会话记忆线索</span>
          <span class="hl-mark hl-syntax">句法标记</span>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><span>本次命中了哪些规则文件、用来干什么</span></div>
        <div style="padding:0 14px 10px;overflow-x:auto;">
          <table class="clean-table"><thead><tr><th>处理步骤</th><th>命中的规则文件</th><th>规则用途</th><th>命中结果</th></tr></thead><tbody>${hitRows || '<tr><td colspan="4" class="empty-hint">未命中域内规则（纯域外或无显式词法线索）</td></tr>'}</tbody></table>
        </div>
      </div>

      <div class="step-grid">
        <div class="card">
          <div class="card-head"><span>Step 1：数据标准化输出</span></div>
          <div class="step-card-body">
            <div class="kv-row"><div class="kv-k">标准化文本</div><div class="kv-v">${esc(s1.normalized_text)}</div></div>
            <div class="kv-row"><div class="kv-k">别名/缩写命中</div><div class="kv-v">${(s1.alias_matches || []).concat(s1.abbreviation_matches || []).map((m) => `<span class="pill">${esc(m.raw_text)} → ${esc(m.resolved_entity_id || m.candidate_entity_ids.join("/"))}</span>`).join("") || "无"}</div></div>
            <div class="kv-row"><div class="kv-k">数值与单位</div><div class="kv-v">${(s1.numeric_matches || []).map((n) => `<span class="pill">${esc(n.slot_key)} ${esc(n.comparison_op)} ${esc(n.standard_value)}${esc(n.standard_unit)}</span>`).join("") || "无"}</div></div>
            <div class="kv-row"><div class="kv-k">时间解析</div><div class="kv-v">${(s1.time_matches || []).map((t) => `<span class="pill">${esc(t.expr_type)}: ${esc(t.target_date || "")} ${esc(t.start_time || "")}-${esc(t.end_time || "")} (${t.duration_min != null ? t.duration_min + "m" : "无时长"})</span>`).join("") || "无"}</div></div>
          </div>
        </div>
        <div class="card">
          <div class="card-head"><span>Step 2：要素提取输出</span></div>
          <div class="step-card-body">
            <div class="kv-row"><div class="kv-k">业务对象</div><div class="kv-v">${(s2.objects || []).map((o) => `<span class="pill">${esc(o.raw_text)} (${esc(o.category_keys.join(","))})</span>`).join("") || "无"}</div></div>
            <div class="kv-row"><div class="kv-k">业务目标</div><div class="kv-v">${(s2.goals || []).map((g) => `<span class="pill">${esc(g.goal_name)} [${esc(g.source)}]</span>`).join("") || "无"}</div></div>
            <div class="kv-row"><div class="kv-k">地点 / 拦截</div><div class="kv-v">地点：${(s2.locations || []).join(", ") || "无"} ｜ 剥离：${(s2.unsupported_params || []).map((u) => `<span class="pill pill-neg">${esc(u.raw)}</span>`).join("") || "无"}</div></div>
            <div class="kv-row"><div class="kv-k">动作 / 否定</div><div class="kv-v">动作：${(s2.positive_actions || []).join(", ") || "无"} ｜ 否定：${(s2.negation_scopes || []).map((n) => `${n.negation}→${n.action}`).join("；") || "无"}</div></div>
            <div class="kv-row"><div class="kv-k">指代 / 记忆</div><div class="kv-v">指代：${(s2.coreferences || []).map((c) => c.raw).join(", ") || "无"} ｜ 记忆：${(s2.memory_cues || []).map((m) => `<span class="pill pill-mem">${esc(m)}</span>`).join("") || "无"}</div></div>
          </div>
        </div>
      </div>

      ${subCards || `<div class="card step-card-body"><strong>非执行分流</strong>：当前输入被识别为 <code>${esc(s34.speech_act)}</code>，不进入执行规则树（出口：${esc(decs[0] ? decs[0].decision : "NON_EXECUTE")}）。</div>`}
    `;
  }

  /* ================= TAB 3: RULE FILES VISUALIZER & YAML EDITOR ================= */
  function populateYamlFileSelect() {
    const nav = document.getElementById("ruleFileNavList");
    const files = state.overview.files || [];
    const grouped = {};
    const groupOrder = ["global"];
    files.forEach((f) => {
      if (!grouped[f.group]) {
        grouped[f.group] = [];
        if (f.group !== "global") groupOrder.push(f.group);
      }
      grouped[f.group].push(f);
    });

    const domainNames = {};
    (state.rules.domains || []).forEach((d) => {
      domainNames[d.domain_id] = d.name;
    });

    const groupTitle = (g) => (g === "global" ? "全局通用规则（跨场景）" : `业务域：${domainNames[g] || g} (${g})`);
    const defaultPath = state.currentYamlPath && files.some((f) => f.path === state.currentYamlPath)
      ? state.currentYamlPath
      : (files.find((f) => f.path === "global/syntax_base.yaml") || files[0] || {}).path;

    nav.innerHTML = groupOrder
      .filter((g) => grouped[g] && grouped[g].length)
      .map(
        (g) =>
          `<div class="file-nav-group">${esc(groupTitle(g))}</div>` +
          grouped[g]
            .map(
              (f) => `<button class="file-nav-item ${f.path === defaultPath ? "active" : ""}" data-path="${esc(f.path)}">
              <div class="file-nav-title">${esc(f.title || f.name)}</div>
              <div class="file-nav-sub">${esc(f.name)} · ${esc(f.stage || "")}</div>
            </button>`
            )
            .join("")
      )
      .join("");

    nav.querySelectorAll(".file-nav-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        nav.querySelectorAll(".file-nav-item").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        loadYamlFile(btn.dataset.path);
      });
    });

    if (defaultPath) loadYamlFile(defaultPath);
  }

  function setFileViewMode(mode) {
    state.fileViewMode = mode;
    const isYaml = mode === "yaml";
    document.getElementById("btnViewVisual").classList.toggle("active", !isYaml);
    document.getElementById("btnViewYaml").classList.toggle("active", isYaml);
    document.getElementById("visualFileBody").classList.toggle("hidden", isYaml);
    document.getElementById("yamlEditorWrap").classList.toggle("hidden", !isYaml);
    document.getElementById("btnValidateYaml").classList.toggle("hidden", !isYaml);
    document.getElementById("btnSaveYaml").classList.toggle("hidden", !isYaml);
  }

  async function loadYamlFile(relPath) {
    if (!relPath) return;
    state.currentYamlPath = relPath;
    const data = await api(`/api/config/file?path=${encodeURIComponent(relPath)}`);
    state.currentFileData = data;
    const meta = data.meta || {};
    document.getElementById("activeFileTitle").textContent = meta.title || data.name;
    document.getElementById("activeFilePath").textContent = data.path;
    document.getElementById("activeFilePurpose").innerHTML =
      `<span class="badge badge-blue">${esc(meta.stage || "规则配置")}</span> &nbsp;${esc(meta.purpose || "")}`;
    document.getElementById("yamlEditor").value = data.content || "";
    window.RuleFileView.render(document.getElementById("visualFileBody"), data, "");
    setStatus("yamlStatus", `已加载 ${data.path}（修改后先点“沙箱体检”，0 Error 再保存生效）`, "");
  }

  function setStatus(id, msg, cls) {
    const el = document.getElementById(id);
    el.textContent = msg;
    el.className = "status-box" + (cls ? " " + cls : "");
  }

  /* ================= EVENT WIRING ================= */
  function bindEvents() {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((x) => x.classList.remove("active"));
        document.querySelectorAll(".tab-panel").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        document.getElementById(`panel-${b.dataset.tab}`).classList.add("active");
      });
    });

    document.querySelectorAll(".subtab-btn").forEach((b) => {
      b.addEventListener("click", () => {
        document.querySelectorAll(".subtab-btn").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        state.activeSubtab = b.dataset.subtab;
        renderCatalog();
      });
    });

    document.getElementById("graphDomainSelect").addEventListener("change", () => {
      state.selectedNode = null;
      renderNodeInspector(null);
      loadGraph();
      renderCatalog();
    });
    document.getElementById("graphSourceSelect").addEventListener("change", () => {
      redrawGraph();
    });
    document.getElementById("ruleSearchInput").addEventListener("input", () => {
      redrawGraph();
      renderCatalog();
    });
    document.getElementById("clearGraphSelectBtn").addEventListener("click", () => {
      state.selectedNode = null;
      redrawGraph();
      renderNodeInspector(null);
    });
    document.getElementById("reloadBtn").addEventListener("click", async () => {
      await api("/api/config/reload", { method: "POST", body: "{}" });
      await refreshAll();
    });

    // Trace tab
    document.querySelectorAll(".mode-btn").forEach((b) => b.addEventListener("click", () => setTraceMode(b.dataset.mode)));
    document.getElementById("sampleSelect").addEventListener("change", (e) => {
      if (e.target.value !== "") applySample(Number(e.target.value));
    });
    document.getElementById("runTraceBtn").addEventListener("click", runTrace);

    // Maintain tab: visual vs YAML source toggle
    document.getElementById("btnViewVisual").addEventListener("click", () => setFileViewMode("visual"));
    document.getElementById("btnViewYaml").addEventListener("click", () => setFileViewMode("yaml"));
    document.getElementById("btnValidateYaml").addEventListener("click", async () => {
      const path = state.currentYamlPath;
      const content = document.getElementById("yamlEditor").value;
      const res = await api("/api/config/validate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path, content }),
      });
      if (res.passed) {
        setStatus("yamlStatus", `沙箱体检通过！版本将从 ${res.old_version} 更新为 ${res.new_version}（0 Error, ${res.lint.warning_count} Warning）`, "ok");
      } else {
        setStatus("yamlStatus", `沙箱体检未通过：${res.error}\n${res.lint ? JSON.stringify(res.lint.issues, null, 2) : ""}`, "err");
      }
    });
    document.getElementById("btnSaveYaml").addEventListener("click", async () => {
      const path = state.currentYamlPath;
      const content = document.getElementById("yamlEditor").value;
      const res = await api("/api/config/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path, content }),
      });
      if (res.saved) {
        setStatus("yamlStatus", `已安全保存 ${res.path} 并热重载生效！当前版本：${res.version}`, "ok");
        await refreshAll();
      } else {
        setStatus("yamlStatus", `保存已拦截（未修改磁盘文件）：${res.error}\n${res.lint ? JSON.stringify(res.lint.issues, null, 2) : ""}`, "err");
      }
    });
  }

  bindEvents();
  refreshAll().catch((err) => {
    document.getElementById("headerStats").textContent = "加载失败: " + err.message;
  });
})();
