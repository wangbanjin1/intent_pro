/**
 * Interactive SVG renderer for Static Business Ontology Graph.
 * Supports 5-column domain-aligned layered layout & force-directed layout.
 * Preserves SVG DOM identity across hover/selection so clicks never drop.
 */
(function (global) {
  const SVG_NS = "http://www.w3.org/2000/svg";

  const NODE_STYLES = {
    Source: { label: "来源 Source", fill: "#E6EEF8", stroke: "#2B5B84", text: "#1B3B5A", w: 120, h: 32 },
    NegAction: { label: "否定动作 NegAction", fill: "#FCE8E6", stroke: "#B42318", text: "#7A1610", w: 120, h: 32 },
    Scene: { label: "路由场景 Scene", fill: "#E3F5EC", stroke: "#067647", text: "#054F31", w: 164, h: 34 },
    Entity: { label: "业务实体 Entity", fill: "#FFF4DE", stroke: "#B54708", text: "#7A2E0E", w: 164, h: 28 },
    Category: { label: "业务大类 Category", fill: "#EEF0FF", stroke: "#3538CD", text: "#23258A", w: 152, h: 30 },
    Goal: { label: "体验目标 Goal", fill: "#E0F4F4", stroke: "#0E7490", text: "#0B4F62", w: 168, h: 30 },
    Metric: { label: "指标 Metric", fill: "#F3EAFA", stroke: "#6941C6", text: "#422782", w: 192, h: 28 },
  };

  const DOMAIN_ORDER = [
    "openlive",
    "video",
    "meeting",
    "game",
    "cloudgame",
    "voip",
    "download",
    "browsing",
    "policy",
  ];

  function createEl(tag, attrs) {
    const el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, String(v)));
    }
    return el;
  }

  function domainOf(node) {
    if (node.attrs && node.attrs.business_id) return node.attrs.business_id;
    if (node.node_type === "Metric" && node.node_id.startsWith("metric:")) {
      return node.node_id.split(":")[1] || "other";
    }
    return "global";
  }

  function domainRank(dom) {
    const idx = DOMAIN_ORDER.indexOf(dom);
    return idx >= 0 ? idx : 99;
  }

  function edgeKey(e) {
    return `${e.src}|${e.rel}|${e.dst}`;
  }

  class OntologyGraphView {
    constructor(svgEl, onSelectNode) {
      this.svg = svgEl;
      this.onSelectNode = onSelectNode;
      this.allNodes = [];
      this.allEdges = [];
      this.nodeMap = new Map();
      this.visibleNodes = [];
      this.visibleEdges = [];
      this.positions = new Map();
      this.layoutMode = "layered";
      this.selectedNodeId = null;
      this.hoveredNodeId = null;
      this.highlight = null;
      this.transform = { x: 24, y: 48, k: 0.72 };
      this._dragState = null;
      this._nodeDom = new Map();
      this._edgeDom = new Map();
      this._initSvg();
      this._bindViewportEvents();
    }

    _initSvg() {
      this.svg.innerHTML = "";
      const defs = createEl("defs");
      const addMarker = (id, color) => {
        const m = createEl("marker", {
          id,
          viewBox: "0 0 10 10",
          refX: 8,
          refY: 5,
          markerWidth: 6,
          markerHeight: 6,
          orient: "auto-start-reverse",
        });
        m.appendChild(createEl("path", { d: "M 0 1.5 L 8.5 5 L 0 8.5 z", fill: color }));
        defs.appendChild(m);
      };
      addMarker("arrow-default", "#9B9387");
      addMarker("arrow-active", "#0F7A4D");
      addMarker("arrow-select", "#1F5E8C");
      addMarker("arrow-excluded", "#B42318");
      this.svg.appendChild(defs);

      this.viewport = createEl("g", { class: "viewport" });
      this.headerLayer = createEl("g", { class: "column-headers" });
      this.edgeLayer = createEl("g", { class: "edge-layer" });
      this.labelLayer = createEl("g", { class: "edge-label-layer" });
      this.nodeLayer = createEl("g", { class: "node-layer" });
      this.viewport.append(this.headerLayer, this.edgeLayer, this.labelLayer, this.nodeLayer);
      this.svg.appendChild(this.viewport);
    }

    _bindViewportEvents() {
      this.svg.addEventListener("wheel", (ev) => {
        ev.preventDefault();
        const rect = this.svg.getBoundingClientRect();
        const mx = ev.clientX - rect.left;
        const my = ev.clientY - rect.top;
        const factor = ev.deltaY < 0 ? 1.12 : 0.89;
        const nextK = Math.max(0.22, Math.min(2.6, this.transform.k * factor));
        const ratio = nextK / this.transform.k;
        this.transform.x = mx - (mx - this.transform.x) * ratio;
        this.transform.y = my - (my - this.transform.y) * ratio;
        this.transform.k = nextK;
        this._applyTransform();
      }, { passive: false });

      this.svg.addEventListener("mousedown", (ev) => {
        if (ev.target.closest && ev.target.closest(".node-group")) return;
        this._dragState = {
          mode: "pan",
          startX: ev.clientX,
          startY: ev.clientY,
          origX: this.transform.x,
          origY: this.transform.y,
        };
      });

      window.addEventListener("mousemove", (ev) => {
        if (!this._dragState) return;
        if (this._dragState.mode === "pan") {
          this.transform.x = this._dragState.origX + (ev.clientX - this._dragState.startX);
          this.transform.y = this._dragState.origY + (ev.clientY - this._dragState.startY);
          this._applyTransform();
        } else if (this._dragState.mode === "node") {
          const rawDx = ev.clientX - this._dragState.startX;
          const rawDy = ev.clientY - this._dragState.startY;
          if (Math.hypot(rawDx, rawDy) > 4) this._dragState.moved = true;
          if (!this._dragState.moved) return;
          const nx = this._dragState.origX + rawDx / this.transform.k;
          const ny = this._dragState.origY + rawDy / this.transform.k;
          this.positions.set(this._dragState.nodeId, { x: nx, y: ny });
          this._updateGeometry();
          this._updateStylesAndLabels();
        }
      });

      window.addEventListener("mouseup", () => {
        if (this._dragState && this._dragState.mode === "node" && !this._dragState.moved) {
          this.selectNode(this._dragState.nodeId);
        }
        this._dragState = null;
      });
    }

    _applyTransform() {
      this.viewport.setAttribute(
        "transform",
        `translate(${this.transform.x.toFixed(1)}, ${this.transform.y.toFixed(1)}) scale(${this.transform.k.toFixed(3)})`
      );
    }

    setData(graphData) {
      this.allNodes = graphData.nodes || [];
      this.allEdges = graphData.edges || [];
      this.nodeMap = new Map(this.allNodes.map((n) => [n.node_id, n]));
    }

    renderSubset(visibleNodeIds, layoutMode, highlight, shouldFit) {
      this.layoutMode = layoutMode || this.layoutMode;
      this.highlight = highlight || null;
      const idSet = new Set(visibleNodeIds);
      this.visibleNodes = this.allNodes.filter((n) => idSet.has(n.node_id));
      this.visibleEdges = this.allEdges.filter((e) => idSet.has(e.src) && idSet.has(e.dst));

      if (this.layoutMode === "force") {
        this._computeForceLayout();
      } else {
        this._computeLayeredLayout();
      }
      this._buildDom();
      this._updateGeometry();
      this._updateStylesAndLabels();
      if (shouldFit) this.fitToView();
    }

    _computeLayeredLayout() {
      this.positions.clear();
      const byType = (t) =>
        this.visibleNodes
          .filter((n) => n.node_type === t)
          .sort((a, b) => domainRank(domainOf(a)) - domainRank(domainOf(b)) || a.name.localeCompare(b.name, "zh-CN"));

      const sources = byType("Source");
      const negs = byType("NegAction");
      const scenes = byType("Scene");
      const entities = byType("Entity");
      const cats = byType("Category");
      const goals = byType("Goal");
      const metrics = byType("Metric");

      // Interleave Category & Goal vertically in the SAME column so Entity->Goal never crosses Category
      const catGoalList = [];
      const catMap = new Map(cats.map((c) => [domainOf(c), c]));
      const goalMap = new Map(goals.map((g) => [domainOf(g), g]));
      const domains = Array.from(new Set([...cats.map(domainOf), ...goals.map(domainOf)])).sort(
        (a, b) => domainRank(a) - domainRank(b)
      );
      domains.forEach((d) => {
        if (catMap.has(d)) catGoalList.push(catMap.get(d));
        if (goalMap.has(d)) catGoalList.push(goalMap.get(d));
      });

      const entCols = entities.length > 36 ? 3 : entities.length > 14 ? 2 : 1;
      const entRows = Math.ceil(entities.length / entCols);
      const metricCols = metrics.length > 22 ? 2 : 1;
      const metricRows = Math.ceil(metrics.length / metricCols);

      const maxRows = Math.max(entRows, metricRows, scenes.length, catGoalList.length, 5);
      const totalH = Math.max(440, maxRows * 40 + 90);

      const spreadY = (arr, x, topPad = 76) => {
        if (!arr.length) return;
        const step = arr.length === 1 ? 0 : Math.max(44, (totalH - topPad - 36) / Math.max(1, arr.length - 1));
        const startY = arr.length === 1 ? totalH * 0.45 : topPad;
        arr.forEach((n, i) => this.positions.set(n.node_id, { x, y: startY + i * step }));
      };

      // Col 1: Source (top) + NegAction (bottom)
      sources.forEach((n, i) => this.positions.set(n.node_id, { x: 86, y: 105 + i * 62 }));
      const negBaseY = Math.max(300, totalH - Math.max(1, negs.length) * 60 - 20);
      negs.forEach((n, i) => this.positions.set(n.node_id, { x: 86, y: negBaseY + i * 58 }));

      // Col 2: Scene
      spreadY(scenes, 330, 82);

      // Col 3: Entity (1~3 compact sub-columns sorted by domain)
      const entBaseX = 635;
      const entColGap = 182;
      const entStep = entities.length ? Math.max(36, (totalH - 110) / Math.max(1, entRows - 1)) : 38;
      entities.forEach((n, i) => {
        const col = i % entCols;
        const row = Math.floor(i / entCols);
        this.positions.set(n.node_id, { x: entBaseX + col * entColGap, y: 76 + row * entStep });
      });

      // Col 4: Category & Goal stacked cleanly in the same column
      const entRightX = entBaseX + (entCols - 1) * entColGap;
      const col4X = entRightX + 285;
      spreadY(catGoalList, col4X, 74);

      // Col 5: Metric (1~2 sub-columns)
      const col5X = col4X + 295;
      const metColGap = 208;
      const metStep = metrics.length ? Math.max(36, (totalH - 110) / Math.max(1, metricRows - 1)) : 38;
      metrics.forEach((n, i) => {
        const col = i % metricCols;
        const row = Math.floor(i / metricCols);
        this.positions.set(n.node_id, { x: col5X + col * metColGap, y: 76 + row * metStep });
      });

      const entHeaderX = entBaseX + ((entCols - 1) * entColGap) / 2;
      const metHeaderX = col5X + ((metricCols - 1) * metColGap) / 2;
      this._columnHeaders = [
        { x: 86, text: "来源 / 否定动作" },
        { x: 330, text: "路由场景 (Scene)" },
        { x: entHeaderX, text: `业务实体 (Entity · ${entities.length})` },
        { x: col4X, text: "大类 & 目标 (Category / Goal)" },
        { x: metHeaderX, text: `指标约束 (Metric · ${metrics.length})` },
      ];
    }

    _computeForceLayout() {
      this._columnHeaders = [];
      const nodes = this.visibleNodes;
      const nCount = nodes.length;
      if (!nCount) return;

      const cx = 720;
      const cy = 440;
      const pos = new Map();
      const vel = new Map();
      nodes.forEach((n, idx) => {
        const angle = (domainRank(domainOf(n)) / 9) * Math.PI * 2 + (idx % 7) * 0.27;
        const radius = n.node_type === "Entity" ? 260 : n.node_type === "Metric" ? 410 : 155;
        pos.set(n.node_id, { x: cx + Math.cos(angle) * radius, y: cy + Math.sin(angle) * radius });
        vel.set(n.node_id, { vx: 0, vy: 0 });
      });

      const repulse = nCount > 80 ? 22000 : 14000;
      const springLen = nCount > 80 ? 160 : 145;
      const iters = nCount > 90 ? 95 : 130;

      for (let it = 0; it < iters; it++) {
        for (let i = 0; i < nCount; i++) {
          const a = nodes[i];
          const pa = pos.get(a.node_id);
          const va = vel.get(a.node_id);
          for (let j = i + 1; j < nCount; j++) {
            const b = nodes[j];
            const pb = pos.get(b.node_id);
            const dx = pa.x - pb.x;
            const dy = pa.y - pb.y;
            const d2 = dx * dx + dy * dy + 160;
            const f = repulse / d2;
            const d = Math.sqrt(d2);
            const fx = (dx / d) * f;
            const fy = (dy / d) * f;
            va.vx += fx;
            va.vy += fy;
            const vb = vel.get(b.node_id);
            vb.vx -= fx;
            vb.vy -= fy;
          }
          va.vx += (cx - pa.x) * 0.008;
          va.vy += (cy - pa.y) * 0.008;
        }
        for (const e of this.visibleEdges) {
          const pa = pos.get(e.src);
          const pb = pos.get(e.dst);
          if (!pa || !pb) continue;
          const dx = pb.x - pa.x;
          const dy = pb.y - pa.y;
          const d = Math.sqrt(dx * dx + dy * dy) || 1;
          const f = (d - springLen) * 0.032;
          const fx = (dx / d) * f;
          const fy = (dy / d) * f;
          vel.get(e.src).vx += fx;
          vel.get(e.src).vy += fy;
          vel.get(e.dst).vx -= fx;
          vel.get(e.dst).vy -= fy;
        }
        for (const n of nodes) {
          const p = pos.get(n.node_id);
          const v = vel.get(n.node_id);
          v.vx *= 0.78;
          v.vy *= 0.78;
          p.x += Math.max(-28, Math.min(28, v.vx));
          p.y += Math.max(-28, Math.min(28, v.vy));
        }
      }
      this.positions = pos;
    }

    _buildDom() {
      this.headerLayer.innerHTML = "";
      this.edgeLayer.innerHTML = "";
      this.nodeLayer.innerHTML = "";
      this._nodeDom.clear();
      this._edgeDom.clear();

      for (const h of this._columnHeaders || []) {
        const txt = createEl("text", {
          x: h.x,
          y: 34,
          "text-anchor": "middle",
          "font-size": 12.5,
          "font-weight": 700,
          fill: "#6E6254",
        });
        txt.textContent = h.text;
        this.headerLayer.appendChild(txt);
      }

      for (const e of this.visibleEdges) {
        const path = createEl("path", { fill: "none" });
        this.edgeLayer.appendChild(path);
        this._edgeDom.set(edgeKey(e), { edge: e, path });
      }

      for (const n of this.visibleNodes) {
        const cfg = NODE_STYLES[n.node_type] || NODE_STYLES.Entity;
        const g = createEl("g", { class: "node-group", "data-node-id": n.node_id, style: "cursor:pointer" });
        const rect = createEl("rect", {
          x: -cfg.w / 2,
          y: -cfg.h / 2,
          width: cfg.w,
          height: cfg.h,
          rx: n.node_type === "Scene" ? 10 : n.node_type === "Source" || n.node_type === "NegAction" ? 16 : 6,
          fill: cfg.fill,
          stroke: cfg.stroke,
          "stroke-width": 1.3,
        });
        const label = createEl("text", {
          x: 0,
          y: 4,
          "text-anchor": "middle",
          "font-size": 11.5,
          fill: cfg.text,
          style: "pointer-events:none",
        });
        const maxLen = n.node_type === "Metric" ? 23 : 16;
        label.textContent = n.name.length > maxLen ? n.name.slice(0, maxLen - 1) + "…" : n.name;
        const title = createEl("title");
        title.textContent = `${n.name} (${n.node_id})`;
        g.append(rect, label, title);

        g.addEventListener("mousedown", (ev) => {
          ev.stopPropagation();
          const cur = this.positions.get(n.node_id) || { x: 0, y: 0 };
          this._dragState = {
            mode: "node",
            nodeId: n.node_id,
            startX: ev.clientX,
            startY: ev.clientY,
            origX: cur.x,
            origY: cur.y,
            moved: false,
          };
        });
        g.addEventListener("mouseenter", () => {
          if (this._dragState) return;
          this.hoveredNodeId = n.node_id;
          this._updateStylesAndLabels();
        });
        g.addEventListener("mouseleave", () => {
          if (this.hoveredNodeId === n.node_id) {
            this.hoveredNodeId = null;
            this._updateStylesAndLabels();
          }
        });

        this.nodeLayer.appendChild(g);
        this._nodeDom.set(n.node_id, { node: n, g, rect, label, cfg });
      }
    }

    _edgeEndpoints(e) {
      const p1 = this.positions.get(e.src);
      const p2 = this.positions.get(e.dst);
      if (!p1 || !p2) return null;
      const n1 = this.nodeMap.get(e.src);
      const n2 = this.nodeMap.get(e.dst);
      const w1 = (NODE_STYLES[n1.node_type] || NODE_STYLES.Entity).w / 2;
      const w2 = (NODE_STYLES[n2.node_type] || NODE_STYLES.Entity).w / 2;
      const dir = p2.x >= p1.x ? 1 : -1;
      const x1 = p1.x + dir * (w1 - 1);
      const x2 = p2.x - dir * (w2 + 4);
      const midX = (x1 + x2) / 2;
      return { x1, y1: p1.y, x2, y2: p2.y, midX };
    }

    _updateGeometry() {
      for (const { node, g } of this._nodeDom.values()) {
        const p = this.positions.get(node.node_id);
        if (p) g.setAttribute("transform", `translate(${p.x.toFixed(1)}, ${p.y.toFixed(1)})`);
      }
      for (const item of this._edgeDom.values()) {
        const ep = this._edgeEndpoints(item.edge);
        if (!ep) continue;
        item.ep = ep;
        item.path.setAttribute(
          "d",
          `M ${ep.x1.toFixed(1)} ${ep.y1.toFixed(1)} C ${ep.midX.toFixed(1)} ${ep.y1.toFixed(1)}, ${ep.midX.toFixed(1)} ${ep.y2.toFixed(1)}, ${ep.x2.toFixed(1)} ${ep.y2.toFixed(1)}`
        );
      }
    }

    _getFocusSets() {
      const focusId = this.hoveredNodeId || this.selectedNodeId;
      const focusNodes = new Set();
      const focusEdges = new Set();
      if (focusId) {
        focusNodes.add(focusId);
        for (const e of this.visibleEdges) {
          if (e.src === focusId || e.dst === focusId) {
            focusNodes.add(e.src);
            focusNodes.add(e.dst);
            focusEdges.add(edgeKey(e));
          }
        }
      }

      const activeNodes = new Set((this.highlight && this.highlight.active_nodes) || []);
      const candidateNodes = new Set((this.highlight && this.highlight.candidate_nodes) || []);
      const excludedNodes = new Set((this.highlight && this.highlight.excluded_nodes) || []);
      const activeEdges = new Set(((this.highlight && this.highlight.active_edges) || []).map(edgeKey));
      const excludedEdges = new Set(((this.highlight && this.highlight.excluded_edges) || []).map(edgeKey));

      return { focusId, focusNodes, focusEdges, activeNodes, candidateNodes, excludedNodes, activeEdges, excludedEdges };
    }

    _updateStylesAndLabels() {
      const st = this._getFocusSets();
      const hasAnyHighlight = Boolean(st.focusId || st.activeNodes.size || st.candidateNodes.size || st.excludedNodes.size);
      this.labelLayer.innerHTML = "";

      for (const [k, item] of this._edgeDom.entries()) {
        const isActive = st.activeEdges.has(k);
        const isExcluded = st.excludedEdges.has(k);
        const isFocused = st.focusEdges.has(k);

        let stroke = "#BFB7AA";
        let width = 1.1;
        let opacity = hasAnyHighlight ? 0.16 : 0.52;
        let marker = "url(#arrow-default)";
        let dash = "";

        if (isExcluded) {
          stroke = "#B42318";
          width = 2.4;
          opacity = 0.96;
          marker = "url(#arrow-excluded)";
          dash = "6,4";
        } else if (isActive) {
          stroke = "#0F7A4D";
          width = 2.4;
          opacity = 0.96;
          marker = "url(#arrow-active)";
        } else if (isFocused) {
          stroke = "#1F5E8C";
          width = 2.0;
          opacity = 0.92;
          marker = "url(#arrow-select)";
        }

        item.path.setAttribute("stroke", stroke);
        item.path.setAttribute("stroke-width", String(width));
        item.path.setAttribute("stroke-opacity", String(opacity));
        item.path.setAttribute("marker-end", marker);
        if (dash) item.path.setAttribute("stroke-dasharray", dash);
        else item.path.removeAttribute("stroke-dasharray");

        if ((isActive || isExcluded || isFocused) && item.ep) {
          const lx = (item.ep.x1 + item.ep.x2) / 2;
          const ly = (item.ep.y1 + item.ep.y2) / 2;
          const textW = item.edge.rel.length * 5.8 + 10;
          this.labelLayer.appendChild(
            createEl("rect", {
              x: (lx - textW / 2).toFixed(1),
              y: (ly - 8).toFixed(1),
              width: textW.toFixed(1),
              height: 15,
              rx: 3,
              fill: "#FFFDF9",
              "fill-opacity": 0.92,
              stroke,
              "stroke-width": 0.6,
            })
          );
          const lbl = createEl("text", {
            x: lx.toFixed(1),
            y: (ly + 3).toFixed(1),
            "text-anchor": "middle",
            "font-size": 9.2,
            "font-weight": 700,
            fill: stroke,
          });
          lbl.textContent = item.edge.rel;
          this.labelLayer.appendChild(lbl);
        }
      }

      for (const [nid, item] of this._nodeDom.entries()) {
        const isSelected = nid === this.selectedNodeId;
        const isActive = st.activeNodes.has(nid);
        const isCandidate = st.candidateNodes.has(nid);
        const isExcluded = st.excludedNodes.has(nid);
        const isFocusNbr = st.focusNodes.has(nid);
        const dimmed = hasAnyHighlight && !(isSelected || isActive || isCandidate || isExcluded || isFocusNbr);

        let stroke = item.cfg.stroke;
        let strokeW = 1.3;
        let dash = "";
        if (isExcluded) {
          stroke = "#B42318";
          strokeW = 2.6;
          dash = "5,3";
        } else if (isActive) {
          stroke = "#0F7A4D";
          strokeW = 2.8;
        } else if (isCandidate) {
          stroke = "#B54708";
          strokeW = 2.6;
        } else if (isSelected) {
          stroke = "#1F5E8C";
          strokeW = 2.8;
        }

        item.g.setAttribute("opacity", dimmed ? "0.24" : "1");
        item.rect.setAttribute("stroke", stroke);
        item.rect.setAttribute("stroke-width", String(strokeW));
        if (dash) item.rect.setAttribute("stroke-dasharray", dash);
        else item.rect.removeAttribute("stroke-dasharray");
        item.label.setAttribute("font-weight", isSelected || isActive ? "700" : "500");
      }
    }

    selectNode(nodeId) {
      this.selectedNodeId = nodeId;
      this._updateStylesAndLabels();
      if (this.onSelectNode) this.onSelectNode(this.nodeMap.get(nodeId) || null);
    }

    focusAndCenter(nodeId) {
      this.selectNode(nodeId);
      const p = this.positions.get(nodeId);
      if (!p) return;
      const rect = this.svg.getBoundingClientRect();
      this.transform.k = Math.max(this.transform.k, 0.95);
      this.transform.x = rect.width / 2 - p.x * this.transform.k;
      this.transform.y = rect.height / 2 - p.y * this.transform.k;
      this._applyTransform();
    }

    clearFocus() {
      this.selectedNodeId = null;
      this.hoveredNodeId = null;
      this.highlight = null;
      this._updateStylesAndLabels();
      if (this.onSelectNode) this.onSelectNode(null);
    }

    fitToView() {
      if (!this.visibleNodes.length) return;
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (const n of this.visibleNodes) {
        const p = this.positions.get(n.node_id);
        if (!p) continue;
        minX = Math.min(minX, p.x - 110);
        maxX = Math.max(maxX, p.x + 110);
        minY = Math.min(minY, p.y - 48);
        maxY = Math.max(maxY, p.y + 42);
      }
      const rect = this.svg.getBoundingClientRect();
      const cw = Math.max(rect.width, 400);
      const ch = Math.max(rect.height, 260);
      const topReserve = 46;
      const bottomReserve = 30;
      const usableH = Math.max(140, ch - topReserve - bottomReserve);
      const bw = Math.max(maxX - minX, 200);
      const bh = Math.max(maxY - minY, 160);
      const k = Math.max(0.24, Math.min(1.12, Math.min((cw - 44) / bw, usableH / bh)));
      this.transform.k = k;
      this.transform.x = (cw - bw * k) / 2 - minX * k;
      this.transform.y = topReserve + (usableH - bh * k) / 2 - minY * k;
      this._applyTransform();
    }
  }

  global.OntologyGraphView = OntologyGraphView;
  global.ONTOLOGY_NODE_STYLES = NODE_STYLES;
  global.ONTOLOGY_DOMAIN_OF = domainOf;
})(window);
