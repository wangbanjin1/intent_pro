/* Tailored structured visualizers for each configs/*.yaml rule file */
window.RuleFileView = (function () {
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function describeCond(expr) {
    if (!expr) return "无额外条件";
    if (expr.all) return expr.all.map((c) => `(${describeCond(c)})`).join(" 且 ");
    if (expr.any) return expr.any.map((c) => describeCond(c)).join(" 或 ");
    if (expr.not) return `非(${describeCond(expr.not)})`;
    if (expr.category_in) return `大类 ∈ [${expr.category_in.join(", ")}]`;
    if (expr.has_goal) return `命中目标 = ${expr.has_goal}`;
    if (expr.has_slot) return `包含槽位 = ${expr.has_slot}`;
    if (expr.has_valid_domain_slot !== undefined) return expr.has_valid_domain_slot ? "包含有效域槽位" : "不含域槽位";
    if (expr.has_positive_action !== undefined) return expr.has_positive_action ? "包含正向动作" : "不含正向动作";
    if (expr.has_action) return `命中动作 = ${expr.has_action}`;
    if (expr.has_negated_action) return `否定动作 = ${expr.has_negated_action}`;
    return JSON.stringify(expr);
  }

  function renderConditionTree(expr) {
    if (!expr) return `<span class="pill">无条件</span>`;
    if (expr.all) {
      return `<div class="ast-group"><span class="ast-op ast-all">AND 全部满足</span><div class="ast-children">${expr.all
        .map((c) => renderConditionTree(c))
        .join("")}</div></div>`;
    }
    if (expr.any) {
      return `<div class="ast-group"><span class="ast-op ast-any">OR 任一满足</span><div class="ast-children">${expr.any
        .map((c) => renderConditionTree(c))
        .join("")}</div></div>`;
    }
    if (expr.not) {
      return `<div class="ast-group"><span class="ast-op ast-not">NOT 排除</span><div class="ast-children">${renderConditionTree(expr.not)}</div></div>`;
    }
    return `<span class="pill pill-cond">${esc(describeCond(expr))}</span>`;
  }

  function renderSources(data) {
    const list = (data && data.sources) || [];
    return `<div class="vf-grid">${list
      .map(
        (s) => `<div class="vf-card">
        <div class="vf-card-title">${esc(s.name)} <span class="pill pill-code">${esc(s.id)}</span></div>
        <div class="vf-card-desc">${esc(s.description || "无说明")}</div>
      </div>`
      )
      .join("")}</div>`;
  }

  function renderSlotPatterns(data) {
    if (!data) return "";
    const ops = data.comparison_operators || {};
    const opLabels = { le: "上限比较（≤）", ge: "下限比较（≥）", eq: "精确匹配（=）" };
    const opHtml = Object.entries(ops)
      .map(
        ([k, arr]) =>
          `<div class="vf-row"><div class="vf-label">${esc(opLabels[k] || k)}</div><div>${(arr || [])
            .map((w) => `<span class="pill">${esc(w)}</span>`)
            .join("")}</div></div>`
      )
      .join("");

    const opDisp = { ge: "≥（下限，越大越好）", le: "≤（上限，越小越好）", eq: "=（精确匹配）" };
    const numRows = (data.numeric_extractors || [])
      .map(
        (n) => `<tr>
        <td><span class="pill pill-code">${esc(n.slot_key)}</span></td>
        <td>${esc(n.unit || "-")}</td>
        <td>${esc(opDisp[n.default_op || "eq"] || n.default_op)}</td>
        <td>${n.unit_scale ? esc(JSON.stringify(n.unit_scale)) : n.value_map ? esc(JSON.stringify(n.value_map)) : "-"}</td>
        <td><code>${esc(n.pattern)}</code></td>
      </tr>`
      )
      .join("");

    return `
      <div class="vf-section">
        <div class="vf-section-title">1. 数值与单位提取规则（共 ${(data.numeric_extractors || []).length} 条）</div>
        <table class="clean-table"><thead><tr><th>槽位键</th><th>标准单位</th><th>默认方向</th><th>换算 / 映射</th><th>正则模式</th></tr></thead><tbody>${numRows}</tbody></table>
      </div>
      <div class="vf-section">
        <div class="vf-section-title">2. 比较方向触发词</div>
        ${opHtml}
      </div>
      <div class="vf-section">
        <div class="vf-section-title">3. 时间与时长基础正则</div>
        <div class="vf-row"><div class="vf-label">时间区间正则</div><div><code>${esc(data.time_range_regex || "-")}</code></div></div>
        <div class="vf-row"><div class="vf-label">时长正则</div><div><code>${esc(data.duration_regex || "-")}</code></div></div>
      </div>`;
  }

  function renderSyntaxBase(data) {
    if (!data) return "";
    const simpleGroups = [
      ["并列多意图切分符 (clause_splitters)", "Step 2 & Step 4：识别并列子意图边界", data.clause_splitters],
      ["否定词 (negation_words)", "Step 2：在局域窗口内绑定被否定动作，触发 L5 排除", data.negation_words],
      ["同句自纠错标记 (correction_markers)", "Step 4：同槽位后值覆盖前值", data.correction_markers],
      ["跨会话记忆线索 (memory_reference_cues)", "Step 2 & Step 4：识别依赖长期记忆的习惯/历史指代，写入第 7 类", data.memory_reference_cues],
      ["非执行咨询标记 (non_exec_markers)", "Step 2：识别纯咨询/假设问句，走非执行分流", data.non_exec_markers],
      ["残余风险条件词 (residual_risk_keywords)", "Step 4：识别资费/条件前提，写入第 7 类送小模型", data.residual_risk_keywords],
    ];
    const opCues = data.operation_cues || {};
    const opNames = { cancel: "取消 (cancel)", confirm: "确认 (confirm)", modify: "修改 (modify)", supplement: "补充 (supplement)", create: "新增 (create)" };
    const coref = data.coreference_cues || {};

    return `
      <div class="vf-grid">${simpleGroups
        .map(
          ([title, desc, arr]) => `<div class="vf-card">
          <div class="vf-card-title">${esc(title)} <span class="badge badge-neutral">${(arr || []).length}</span></div>
          <div class="vf-card-desc">${esc(desc)}</div>
          <div>${(arr || []).map((w) => `<span class="pill">${esc(w)}</span>`).join("")}</div>
        </div>`
        )
        .join("")}</div>
      <div class="vf-section">
        <div class="vf-section-title">操作类型词表 (operation_cues · 用于 Step 2 / Step 3 判断增改删确认)</div>
        ${Object.entries(opCues)
          .map(
            ([k, arr]) =>
              `<div class="vf-row"><div class="vf-label">${esc(opNames[k] || k)}</div><div>${(arr || [])
                .map((w) => `<span class="pill">${esc(w)}</span>`)
                .join("")}</div></div>`
          )
          .join("")}
      </div>
      <div class="vf-section">
        <div class="vf-section-title">指代与省略词表 (coreference_cues · 用于 Step 3 多轮焦点解析与第 7 类复杂回指)</div>
        <div class="vf-row"><div class="vf-label">代词 (pronouns)</div><div>${(coref.pronouns || []).map((w) => `<span class="pill">${esc(w)}</span>`).join("")}</div></div>
        <div class="vf-row"><div class="vf-label">复杂回指 (complex_anaphora)</div><div>${(coref.complex_anaphora || []).map((w) => `<span class="pill pill-mem">${esc(w)}</span>`).join("")}</div></div>
        <div class="vf-row"><div class="vf-label">序数词 (ordinals)</div><div>${Object.entries(coref.ordinals || {}).map(([k, v]) => `<span class="pill">${esc(k)} → 索引 ${v}</span>`).join("")}</div></div>
      </div>`;
  }

  function renderDomain(data) {
    if (!data) return "";
    const cats = data.categories || [];
    const goals = data.goals || [];
    const slots = data.slots || [];
    const subMap = data.sub_service_category_map || {};

    return `
      <div class="vf-grid">
        <div class="vf-card">
          <div class="vf-card-title">业务域基本信息</div>
          <div>域标识：<span class="pill pill-code">${esc(data.domain_id)}</span> ｜ 名称：<strong>${esc(data.name)}</strong></div>
          <div style="margin-top:6px;">半结构化 Intent type 别名：${(data.intent_type_aliases || []).map((x) => `<span class="pill">${esc(x)}</span>`).join("")}</div>
        </div>
        <div class="vf-card">
          <div class="vf-card-title">域内正向动作 / 可否定动作</div>
          <div>正向：${(data.positive_actions || []).map((x) => `<span class="pill">${esc(x)}</span>`).join("")}</div>
          <div style="margin-top:6px;">可否定：${(data.negatable_actions || []).map((x) => `<span class="pill pill-neg">${esc(x)}</span>`).join("")}</div>
        </div>
      </div>

      <div class="vf-section">
        <div class="vf-section-title">1. 业务大类 (categories · 共 ${cats.length} 类)</div>
        <div>${cats.map((c) => `<span class="pill"><strong>${esc(c.name)}</strong> (${esc(c.category_key)})</span>`).join("")}</div>
      </div>

      <div class="vf-section">
        <div class="vf-section-title">2. 业务目标与显式短语 (goals · 共 ${goals.length} 个)</div>
        <table class="clean-table"><thead><tr><th>目标</th><th>所属大类</th><th>显式触发短语</th><th>关联槽位（用于指标反推目标）</th></tr></thead><tbody>
          ${goals
            .map(
              (g) => `<tr>
              <td><strong>${esc(g.name)}</strong><br/><span class="pill pill-code">${esc(g.id)}</span></td>
              <td><span class="pill">${esc(g.category_key)}</span></td>
              <td>${(g.phrases || []).map((p) => `<span class="pill">${esc(p)}</span>`).join("") || "-"}</td>
              <td>${(g.slot_ids || []).map((s) => `<span class="pill pill-code">${esc(s)}</span>`).join("")}</td>
            </tr>`
            )
            .join("")}
        </tbody></table>
      </div>

      <div class="vf-section">
        <div class="vf-section-title">3. 通用槽位边界与口语同义表达 (slots · 共 ${slots.length} 个)</div>
        <table class="clean-table"><thead><tr><th>槽位</th><th>类型 / 单位</th><th>合法范围 / 枚举</th><th>口语同义表达（样例）</th></tr></thead><tbody>
          ${slots
            .map((sl) => {
              const bound = sl.allowed_values
                ? `枚举: ${JSON.stringify(sl.allowed_values)}`
                : sl.min_val != null || sl.max_val != null
                ? `${sl.min_val ?? "-"} ~ ${sl.max_val ?? "-"}${sl.unit || ""}`
                : "不限";
              const syns = Object.entries(sl.synonyms || {})
                .map(
                  ([k, v]) =>
                    `<div style="margin-bottom:3px;"><strong>${esc(k)}</strong>：${((v && v.good_expressions) || [])
                      .slice(0, 6)
                      .map((e) => `<span class="pill">${esc(e)}</span>`)
                      .join("")}${(v && v.good_expressions && v.good_expressions.length > 6) ? ` 等${v.good_expressions.length}条` : ""}</div>`
                )
                .join("");
              return `<tr>
                <td><strong>${esc(sl.name || sl.slot_key)}</strong><br/><span class="pill pill-code">${esc(sl.id)}</span></td>
                <td>${esc(sl.kind)} ${sl.unit ? `(${esc(sl.unit)})` : ""}</td>
                <td>${esc(bound)}</td>
                <td>${syns || "-"}</td>
              </tr>`;
            })
            .join("")}
        </tbody></table>
      </div>

      <div class="vf-section">
        <div class="vf-section-title">4. 子业务线索 → 大类映射 (sub_service_category_map · 用于缩写消歧)</div>
        <div>${Object.entries(subMap)
          .map(([k, v]) => `<span class="pill">${esc(k)} → <strong>${esc(v)}</strong></span>`)
          .join("")}</div>
      </div>`;
  }

  function renderEntities(data, search) {
    const q = (search || "").trim().toLowerCase();
    const list = ((data && data.entities) || []).filter((e) => {
      if (!q) return true;
      return `${e.id} ${e.name} ${e.category_key} ${(e.aliases || []).join(" ")}`.toLowerCase().includes(q);
    });
    const rows = list
      .slice(0, 150)
      .map(
        (e) => `<tr>
        <td><strong>${esc(e.name)}</strong><br/><span class="pill pill-code">${esc(e.id)}</span></td>
        <td><span class="pill">${esc(e.category_key)}</span></td>
        <td>${(e.aliases || []).map((a) => `<span class="pill">${esc(a)}</span>`).join("")}</td>
        <td>${(e.allowed_resolutions || []).length ? e.allowed_resolutions.join(" / ") + "P" : "无分辨率指标"}</td>
      </tr>`
      )
      .join("");
    return `
      <div class="vf-filter-bar">
        <input type="text" id="vfEntityFilter" value="${esc(search || "")}" placeholder="按应用名、大类或别名快速筛选（共 ${(data && data.entities ? data.entities.length : 0)} 个实体）..." />
      </div>
      <table class="clean-table"><thead><tr><th>业务对象</th><th>所属大类</th><th>别名与简称</th><th>允许分辨率边界</th></tr></thead><tbody>${rows || '<tr><td colspan="4" class="empty-hint">无匹配实体</td></tr>'}</tbody></table>`;
  }

  function renderSceneRules(data) {
    const scenes = (data && data.scenes) || [];
    return `<div class="vf-scene-list">${scenes
      .map(
        (sc) => `<div class="vf-card">
        <div class="vf-card-head-row">
          <div><strong>${esc(sc.name)}</strong> <span class="pill pill-code">${esc(sc.scene_id)}</span></div>
          <div>${(sc.allowed_sources || []).map((s) => `<span class="badge badge-blue">${esc(s)}</span>`).join(" ")}</div>
        </div>
        <div class="vf-row"><div class="vf-label">L3 目标大类</div><div>${(sc.target_categories || []).map((c) => `<span class="pill">${esc(c)}</span>`).join("") || "-"}</div></div>
        <div class="vf-row"><div class="vf-label">L4 支持目标</div><div>${(sc.supported_goals || []).map((g) => `<span class="pill pill-code">${esc(g)}</span>`).join("") || "-"}</div></div>
        <div class="vf-row"><div class="vf-label">L5 匹配条件树</div><div>${renderConditionTree(sc.match_condition)}</div></div>
        <div class="vf-row"><div class="vf-label">L5 否定排除</div><div>${(sc.excluded_by_negations || []).map((n) => `<span class="pill pill-neg">否定:${esc(n)}</span>`).join("") || "无"}</div></div>
        <div class="vf-row"><div class="vf-label">易混场景 / 切场景字段</div><div>易混：${(sc.confusable_scenes || []).join(", ") || "无"} ｜ 切场景：${(sc.scene_switch_fields || []).join(", ") || "无"}</div></div>
      </div>`
      )
      .join("")}</div>`;
  }

  function renderExemplars(data) {
    const items = (data && data.exemplars) || [];
    const byScene = {};
    items.forEach((x) => {
      (byScene[x.scene_id || "unknown"] = byScene[x.scene_id || "unknown"] || []).push(x);
    });
    return Object.entries(byScene)
      .map(
        ([sid, arr]) => `<div class="vf-section">
        <div class="vf-section-title">${esc(sid)}（共 ${arr.length} 条样例）</div>
        <table class="clean-table"><thead><tr><th>极性 / 类型</th><th>样例文本</th><th>标注要素</th></tr></thead><tbody>
          ${arr
            .map((x) => {
              const tags = []
                .concat((x.entities || []).map((e) => `<span class="pill">${esc(e)}</span>`))
                .concat((x.goals || []).map((g) => `<span class="pill pill-cond">${esc(g)}</span>`));
              const extra = tags.length ? tags.join("") : esc(x.note || x.object || "-");
              return `<tr>
              <td><span class="badge ${x.polarity === "negative" ? "badge-err" : "badge-ok"}">${esc(x.polarity || "positive")}</span></td>
              <td>${esc(x.text || x.query || JSON.stringify(x))}</td>
              <td>${extra}</td>
            </tr>`;
            })
            .join("")}
        </tbody></table>
      </div>`
      )
      .join("") || `<div class="empty-hint">暂无样例</div>`;
  }

  function renderGoldenCases(data) {
    const cases = (data && (data.cases || data.golden_cases)) || [];
    return `<table class="clean-table"><thead><tr><th>用例 ID</th><th>来源</th><th>输入文本</th><th>期望结果</th></tr></thead><tbody>
      ${cases
        .map((c) => {
          const exp = c.expected_sub_decisions
            ? c.expected_sub_decisions
                .map((d) => `${d.decision}${d.scene_id ? ` → ${d.scene_id}` : d.unresolved_reason ? ` (${d.unresolved_reason})` : ""}`)
                .join("；")
            : `${c.expected_route || c.expected_decision || "-"}${c.expected_scene_id ? ` → ${c.expected_scene_id}` : ""}`;
          return `<tr>
          <td><span class="pill pill-code">${esc(c.id || c.case_id || "-")}</span></td>
          <td>${esc(c.source || "src:UE")}</td>
          <td>${esc(c.text || JSON.stringify(c.semi_structured_3gpp_opt1 || ""))}</td>
          <td><span class="badge badge-blue">${esc(exp)}</span></td>
        </tr>`;
        })
        .join("") || '<tr><td colspan="4" class="empty-hint">暂无金标用例</td></tr>'}
    </tbody></table>`;
  }

  function render(container, fileResp, search) {
    const name = fileResp.name || "";
    const parsed = fileResp.parsed;
    if (!parsed) {
      container.innerHTML = `<div class="empty-hint">该文件未能解析为结构化对象，请切到“编辑 YAML 源码”查看。</div>`;
      return;
    }
    let html = "";
    if (name === "sources.yaml") html = renderSources(parsed);
    else if (name === "slot_patterns.yaml") html = renderSlotPatterns(parsed);
    else if (name === "syntax_base.yaml") html = renderSyntaxBase(parsed);
    else if (name === "domain.yaml") html = renderDomain(parsed);
    else if (name === "entities.yaml") html = renderEntities(parsed, search);
    else if (name === "scene_rules.yaml") html = renderSceneRules(parsed);
    else if (name === "exemplars.yaml") html = renderExemplars(parsed);
    else if (name === "golden_cases.yaml") html = renderGoldenCases(parsed);
    else html = `<pre class="light-pre">${esc(JSON.stringify(parsed, null, 2))}</pre>`;

    container.innerHTML = html;
    const filterEl = container.querySelector("#vfEntityFilter");
    if (filterEl) {
      filterEl.addEventListener("input", () => {
        const val = filterEl.value;
        const pos = filterEl.selectionStart;
        render(container, fileResp, val);
        const next = container.querySelector("#vfEntityFilter");
        if (next) {
          next.focus();
          next.setSelectionRange(pos, pos);
        }
      });
    }
  }

  return { render };
})();
