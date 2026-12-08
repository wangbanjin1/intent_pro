/**
 * Main controller for Static Business Ontology Graph & Intra-Sentence Subgraph Workbench.
 */
(function () {
  const DOMAIN_LABELS = {
    all: "全部域",
    openlive: "直播推流",
    video: "视频点播",
    meeting: "视频会议",
    game: "竞技手游",
    cloudgame: "云游戏",
    voip: "音视频通话",
    download: "大文件传输",
    browsing: "网页浏览",
    policy: "策略场景",
  };

  const state = {
    graph: null,
    layout: "layered",
    activeDomain: "all",
    enabledTypes: new Set(Object.keys(window.ONTOLOGY_NODE_STYLES)),
    onlyHitMode: false,
    lastHighlight: null,
    view: null,
  };

  const dom = {
    stats: document.getElementById("graph-stats"),
    domainFilters: document.getElementById("domain-filters"),
    typeFilters: document.getElementById("type-filters"),
    legend: document.getElementById("canvas-legend"),
    searchInput: document.getElementById("node-search"),
    searchDropdown: document.getElementById("search-dropdown"),
    inspectorBadge: document.getElementById("inspector-badge"),
    inspectorBody: document.getElementById("inspector-body"),
    sourceSelect: document.getElementById("source-select"),
    focusSelect: document.getElementById("focus-entity-select"),
    utteranceInput: document.getElementById("utterance-input"),
    sampleChips: document.getElementById("sample-chips"),
    subgraphWrap: document.getElementById("subgraph-canvas-wrap"),
    analysisSummary: document.getElementById("analysis-summary"),
    routeBadge: document.getElementById("route-badge"),
    subgraphMeta: document.getElementById("subgraph-meta"),
    btnLayered: document.getElementById("btn-layout-layered"),
    btnForce: document.getElementById("btn-layout-force"),
    btnOnlyHit: document.getElementById("btn-only-hit"),
    btnFit: document.getElementById("btn-fit"),
    btnClear: document.getElementById("btn-clear-focus"),
    btnTheme: document.getElementById("btn-theme"),
    btnAnalyze: document.getElementById("btn-analyze"),
    btnToggleWb: document.getElementById("btn-toggle-workbench"),
    workbench: document.getElementById("workbench"),
  };

  function esc(str) {
    return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function computeVisibleNodeIds() {
    if (!state.graph) return [];
    if (state.onlyHitMode && state.lastHighlight) {
      const hitSet = new Set([
        ...(state.lastHighlight.active_nodes || []),
        ...(state.lastHighlight.candidate_nodes || []),
        ...(state.lastHighlight.excluded_nodes || []),
      ]);
      if (hitSet.size > 0) return Array.from(hitSet);
    }
    return state.graph.nodes
      .filter((n) => {
        if (!state.enabledTypes.has(n.node_type)) return false;
        if (state.activeDomain === "all") return true;
        const d = window.ONTOLOGY_DOMAIN_OF(n);
        if (d === state.activeDomain) return true;
        return n.node_type === "Source" || n.node_type === "NegAction";
      })
      .map((n) => n.node_id);
  }

  function refreshGraph(shouldFit = true) {
    const ids = computeVisibleNodeIds();
    state.view.renderSubset(ids, state.layout, state.lastHighlight, shouldFit);
  }

  function renderInspector(node) {
    if (!node) {
      dom.inspectorBadge.textContent = "未选中";
      dom.inspectorBadge.className = "badge muted";
      dom.inspectorBody.innerHTML =
        '<p class="empty-tip">点击画布中的任意节点，或在顶部搜索框检索实体别名，即可在此查看其完整属性、同义表达词表和上下游关联边。</p>';
      return;
    }

    dom.inspectorBadge.textContent = node.node_type;
    dom.inspectorBadge.className = "badge blue";

    const attrs = node.attrs || {};
    const rows = [
      ["节点 ID", `<code>${esc(node.node_id)}</code>`],
      ["名称", `<strong>${esc(node.name)}</strong>`],
    ];
    Object.entries(attrs).forEach(([k, v]) => {
      if (k === "synonyms") return;
      const valStr = Array.isArray(v) ? v.join("、") : typeof v === "object" ? JSON.stringify(v) : String(v);
      rows.push([k, esc(valStr)]);
    });

    const outEdges = state.graph.edges.filter((e) => e.src === node.node_id);
    const inEdges = state.graph.edges.filter((e) => e.dst === node.node_id);
    const nodeMap = new Map(state.graph.nodes.map((n) => [n.node_id, n]));

    const mkNbrList = (edges, pick) =>
      edges
        .map((e) => {
          const target = nodeMap.get(e[pick]);
          if (!target) return "";
          return `<button class="neighbor-btn" data-jump="${esc(target.node_id)}">
            <span>${esc(target.name)}</span><span class="rel-tag">${esc(e.rel)}</span>
          </button>`;
        })
        .join("");

    let synHtml = "";
    if (attrs.synonyms && typeof attrs.synonyms === "object") {
      const synRows = Object.entries(attrs.synonyms)
        .map(([tierVal, info]) => {
          const exprs = (info.good_expressions || []).slice(0, 8).join("、");
          return `<tr><th>${esc(tierVal)}</th><td>${esc(exprs)}${(info.good_expressions || []).length > 8 ? " …" : ""}</td></tr>`;
        })
        .join("");
      synHtml = `<div class="neighbor-section"><h3>口语同义词表（节选）</h3><table class="kv-table">${synRows}</table></div>`;
    }

    dom.inspectorBody.innerHTML = `
      <table class="kv-table">${rows.map(([k, v]) => `<tr><th>${esc(k)}</th><td>${v}</td></tr>`).join("")}</table>
      ${synHtml}
      <div class="neighbor-section">
        <h3>出边 Outgoing (${outEdges.length})</h3>
        <div class="neighbor-list">${mkNbrList(outEdges, "dst") || '<span class="empty-tip">无</span>'}</div>
      </div>
      <div class="neighbor-section">
        <h3>入边 Incoming (${inEdges.length})</h3>
        <div class="neighbor-list">${mkNbrList(inEdges, "src") || '<span class="empty-tip">无</span>'}</div>
      </div>
    `;

    dom.inspectorBody.querySelectorAll("[data-jump]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetId = btn.getAttribute("data-jump");
        if (!state.view.positions.has(targetId)) {
          state.activeDomain = "all";
          state.onlyHitMode = false;
          dom.btnOnlyHit.classList.remove("active");
          syncDomainChips();
          refreshGraph(false);
        }
        state.view.focusAndCenter(targetId);
      });
    });
  }

  function syncDomainChips() {
    dom.domainFilters.querySelectorAll(".chip").forEach((c) => {
      c.classList.toggle("active", c.getAttribute("data-domain") === state.activeDomain);
    });
  }

  function buildFilterControls() {
    // Stats pills
    const st = state.graph.stats || {};
    dom.stats.innerHTML = `
      <span class="stat-pill">${st.total_nodes || state.graph.nodes.length} 节点</span>
      <span class="stat-pill">${st.total_edges || state.graph.edges.length} 边</span>
      <span class="stat-pill">${st.total_aliases || 0} 实体别名</span>
    `;

    // Domain chips
    dom.domainFilters.innerHTML = Object.entries(DOMAIN_LABELS)
      .map(([k, label]) => `<button class="chip ${k === "all" ? "active" : ""}" data-domain="${k}" type="button">${label}</button>`)
      .join("");
    dom.domainFilters.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.activeDomain = chip.getAttribute("data-domain");
        state.onlyHitMode = false;
        dom.btnOnlyHit.classList.remove("active");
        syncDomainChips();
        refreshGraph(true);
      });
    });

    // Node type chips & legend
    const typeEntries = Object.entries(window.ONTOLOGY_NODE_STYLES);
    dom.typeFilters.innerHTML = typeEntries
      .map(
        ([t, cfg]) => `<button class="chip active" data-type="${t}" type="button">
          <span class="chip-dot" style="background:${cfg.stroke}"></span>${t}
        </button>`
      )
      .join("");
    dom.typeFilters.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const t = chip.getAttribute("data-type");
        if (state.enabledTypes.has(t) && state.enabledTypes.size > 1) {
          state.enabledTypes.delete(t);
          chip.classList.remove("active");
          chip.classList.add("dim");
        } else {
          state.enabledTypes.add(t);
          chip.classList.add("active");
          chip.classList.remove("dim");
        }
        refreshGraph(true);
      });
    });

    dom.legend.innerHTML =
      typeEntries
        .map(([t, cfg]) => `<span class="legend-item"><span class="chip-dot" style="background:${cfg.stroke}"></span>${cfg.label}</span>`)
        .join("") +
      '<span class="legend-item"><span class="chip-dot" style="background:#0F7A4D"></span>命中路径</span>' +
      '<span class="legend-item"><span class="chip-dot" style="background:#B42318"></span>否定排除</span>';

    // Populate session focus entity dropdown
    const entities = state.graph.nodes
      .filter((n) => n.node_type === "Entity")
      .sort((a, b) => a.name.localeCompare(b.name, "zh-CN"));
    entities.forEach((ent) => {
      const opt = document.createElement("option");
      opt.value = ent.node_id;
      opt.textContent = `焦点：${ent.name}`;
      dom.focusSelect.appendChild(opt);
    });
  }

  function bindSearch() {
    dom.searchInput.addEventListener("input", () => {
      const q = dom.searchInput.value.trim().toLowerCase();
      if (!q || !state.graph) {
        dom.searchDropdown.classList.add("hidden");
        return;
      }
      const matches = state.graph.nodes
        .filter((n) => {
          if (n.name.toLowerCase().includes(q) || n.node_id.toLowerCase().includes(q)) return true;
          const aliases = (n.attrs && n.attrs.aliases) || [];
          return aliases.some((a) => String(a).toLowerCase().includes(q));
        })
        .slice(0, 12);

      if (!matches.length) {
        dom.searchDropdown.innerHTML = '<div class="search-item"><span>无匹配节点</span></div>';
      } else {
        dom.searchDropdown.innerHTML = matches
          .map(
            (n) => `<div class="search-item" data-nid="${esc(n.node_id)}">
              <span>${esc(n.name)}</span><small>${esc(n.node_type)}</small>
            </div>`
          )
          .join("");
        dom.searchDropdown.querySelectorAll("[data-nid]").forEach((item) => {
          item.addEventListener("click", () => {
            const nid = item.getAttribute("data-nid");
            dom.searchDropdown.classList.add("hidden");
            dom.searchInput.value = item.querySelector("span").textContent;
            if (!state.view.positions.has(nid)) {
              state.activeDomain = "all";
              state.onlyHitMode = false;
              dom.btnOnlyHit.classList.remove("active");
              syncDomainChips();
              refreshGraph(false);
            }
            state.view.focusAndCenter(nid);
          });
        });
      }
      dom.searchDropdown.classList.remove("hidden");
    });

    document.addEventListener("click", (ev) => {
      if (!ev.target.closest(".search-box")) dom.searchDropdown.classList.add("hidden");
    });
  }

  async function runAnalysis() {
    const text = dom.utteranceInput.value.trim();
    if (!text) return;
    dom.btnAnalyze.disabled = true;
    dom.btnAnalyze.textContent = "解析中...";
    try {
      const resp = await fetch("/api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          source: dom.sourceSelect.value,
          session_focus_entity: dom.focusSelect.value || null,
        }),
      });
      const payload = await resp.json();
      if (!resp.ok) throw new Error(payload.error || "分析失败");
      state.lastHighlight = payload.ontology_highlight;
      dom.btnOnlyHit.disabled = false;
      window.renderSubgraphAnalysis(payload, dom.subgraphWrap, dom.analysisSummary, dom.routeBadge, dom.subgraphMeta);
      refreshGraph(state.onlyHitMode);
    } catch (err) {
      dom.analysisSummary.innerHTML = `<p style="color:var(--hit-red)">请求出错：${esc(err.message)}</p>`;
    } finally {
      dom.btnAnalyze.disabled = false;
      dom.btnAnalyze.textContent = "解析并联动高亮";
    }
  }

  async function loadSamples() {
    const resp = await fetch("/api/samples");
    const data = await resp.json();
    const samples = data.samples || [];
    dom.sampleChips.innerHTML = samples
      .map((s, idx) => `<button class="chip" data-sidx="${idx}" type="button" title="${esc(s.text)}">${esc(s.label)}</button>`)
      .join("");
    dom.sampleChips.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const sample = samples[Number(chip.getAttribute("data-sidx"))];
        dom.utteranceInput.value = sample.text;
        dom.sourceSelect.value = sample.source || "src:UE";
        runAnalysis();
      });
    });
    if (samples.length) {
      dom.utteranceInput.value = samples[0].text;
    }
  }

  function bindControls() {
    dom.btnLayered.addEventListener("click", () => {
      state.layout = "layered";
      dom.btnLayered.classList.add("active");
      dom.btnForce.classList.remove("active");
      refreshGraph(true);
    });
    dom.btnForce.addEventListener("click", () => {
      state.layout = "force";
      dom.btnForce.classList.add("active");
      dom.btnLayered.classList.remove("active");
      refreshGraph(true);
    });
    dom.btnOnlyHit.addEventListener("click", () => {
      state.onlyHitMode = !state.onlyHitMode;
      dom.btnOnlyHit.classList.toggle("active", state.onlyHitMode);
      refreshGraph(true);
    });
    dom.btnFit.addEventListener("click", () => state.view.fitToView());
    dom.btnClear.addEventListener("click", () => {
      state.lastHighlight = null;
      state.onlyHitMode = false;
      dom.btnOnlyHit.classList.remove("active");
      dom.btnOnlyHit.disabled = true;
      state.view.clearFocus();
      refreshGraph(false);
    });
    dom.btnTheme.addEventListener("click", () => {
      const html = document.documentElement;
      const next = html.getAttribute("data-theme") === "parchment" ? "github" : "parchment";
      html.setAttribute("data-theme", next);
      dom.btnTheme.textContent = next === "parchment" ? "切换 GitHub 浅白" : "切换暖阳米纸";
    });
    dom.btnToggleWb.addEventListener("click", () => {
      dom.workbench.classList.toggle("collapsed");
      setTimeout(() => state.view.fitToView(), 60);
    });
    dom.btnAnalyze.addEventListener("click", runAnalysis);
    dom.utteranceInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") runAnalysis();
    });
  }

  async function init() {
    state.view = new window.OntologyGraphView(document.getElementById("ontology-svg"), renderInspector);
    bindControls();
    bindSearch();
    const resp = await fetch("/api/graph");
    state.graph = await resp.json();
    state.view.setData(state.graph);
    buildFilterControls();
    refreshGraph(true);
    await loadSamples();
    await runAnalysis();
  }

  init();
})();
