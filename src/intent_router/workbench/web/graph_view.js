/* Interactive 4-column left-to-right inference SVG renderer: Category(L3) -> Slot -> Goal(L4) -> Scene(L5) */
window.RuleGraphView = (function () {
  const TYPE_COLORS = {
    category: { fill: "#f0fdf4", stroke: "#16a34a", text: "#14532d" },
    slot: { fill: "#f8fafc", stroke: "#64748b", text: "#334155" },
    goal: { fill: "#fefce8", stroke: "#ca8a04", text: "#713f12" },
    scene: { fill: "#eff6ff", stroke: "#2563eb", text: "#1e3a8a" },
  };

  function esc(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function render(container, graphData, options) {
    const opts = options || {};
    const selectedId = opts.selectedId || null;
    const sourceFilter = opts.sourceFilter || "all";
    const onSelect = opts.onSelect || function () {};
    const search = (opts.search || "").trim().toLowerCase();

    const byLayer = [[], [], [], []];
    (graphData.nodes || []).forEach((n) => {
      const idx = Math.max(0, Math.min(3, n.layer || 0));
      byLayer[idx].push(n);
    });

    const colW = 232;
    const colGap = 40;
    const nodeW = 222;
    const nodeH = 44;
    const rowGap = 10;
    const padX = 14;
    const padY = 48;

    const maxRows = Math.max(1, ...byLayer.map((arr) => arr.length));
    const width = padX * 2 + 4 * colW + 3 * colGap;
    const height = Math.max(420, padY + maxRows * (nodeH + rowGap) + 24);

    const pos = {};
    byLayer.forEach((arr, colIdx) => {
      const x = padX + colIdx * (colW + colGap);
      arr.forEach((n, rowIdx) => {
        const y = padY + rowIdx * (nodeH + rowGap);
        pos[n.id] = { x, y, cx: x + nodeW / 2, cy: y + nodeH / 2, node: n };
      });
    });

    // Connected chain when a node is selected (directed forward & backward)
    const connectedNodes = new Set();
    const connectedEdges = new Set();
    if (selectedId && pos[selectedId]) {
      connectedNodes.add(selectedId);
      const fwd = {};
      const bwd = {};
      (graphData.edges || []).forEach((e, i) => {
        (fwd[e.src] = fwd[e.src] || []).push({ to: e.dst, idx: i });
        (bwd[e.dst] = bwd[e.dst] || []).push({ to: e.src, idx: i });
      });
      const walk = (adj) => {
        const q = [selectedId];
        const vis = new Set([selectedId]);
        while (q.length) {
          const cur = q.shift();
          (adj[cur] || []).forEach((item) => {
            connectedEdges.add(item.idx);
            connectedNodes.add(item.to);
            if (!vis.has(item.to)) {
              vis.add(item.to);
              q.push(item.to);
            }
          });
        }
      };
      walk(fwd);
      walk(bwd);
    }

    const parts = [];
    parts.push(`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" style="width:100%;height:auto;min-width:920px;display:block;">`);
    parts.push(`<defs>
      <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#94a3b8" />
      </marker>
      <marker id="arr-hi" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#2563eb" />
      </marker>
      <marker id="arr-ex" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#dc2626" />
      </marker>
    </defs>`);

    // Column headers with subtle directional arrows between headers
    (graphData.layers || []).forEach((l, i) => {
      const x = padX + i * (colW + colGap);
      parts.push(`<rect x="${x}" y="8" width="${nodeW}" height="28" rx="6" fill="#f3f4f6" stroke="#dfe3e8" />`);
      parts.push(`<text x="${x + nodeW / 2}" y="26" text-anchor="middle" font-size="12" font-weight="600" fill="#334155">${esc(l.title)}</text>`);
      if (i < 3) {
        const ax1 = x + nodeW + 6;
        const ax2 = x + colW + colGap - 6;
        parts.push(`<line x1="${ax1}" y1="22" x2="${ax2}" y2="22" stroke="#cbd5e1" stroke-width="1.5" marker-end="url(#arr)" />`);
      }
    });

    // Edges
    (graphData.edges || []).forEach((e, idx) => {
      const a = pos[e.src];
      const b = pos[e.dst];
      if (!a || !b) return;
      const isEx = e.style === "exclude";
      const isSubtle = e.style === "subtle";
      const isHi = selectedId ? connectedEdges.has(idx) : false;
      const baseOp = isSubtle ? 0.14 : 0.32;
      const opacity = selectedId ? (isHi ? 0.95 : 0.06) : baseOp;
      const stroke = isEx ? "#dc2626" : isHi ? "#2563eb" : "#94a3b8";
      const sw = isHi ? 2.1 : 1.1;
      const dash = isEx ? 'stroke-dasharray="5,4"' : isSubtle ? 'stroke-dasharray="3,3"' : "";
      const x1 = a.x + nodeW;
      const y1 = a.cy;
      const x2 = b.x;
      const y2 = b.cy;
      const mx = (x1 + x2) / 2;
      const marker = isEx ? "url(#arr-ex)" : isHi ? "url(#arr-hi)" : "url(#arr)";
      parts.push(
        `<path d="M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}" fill="none" stroke="${stroke}" stroke-width="${sw}" opacity="${opacity}" ${dash} marker-end="${marker}" />`
      );
    });

    // Nodes
    (graphData.nodes || []).forEach((n) => {
      const p = pos[n.id];
      const c = TYPE_COLORS[n.type] || TYPE_COLORS.slot;
      const m = n.meta || {};
      const matchSearch =
        !search ||
        n.label.toLowerCase().includes(search) ||
        n.id.toLowerCase().includes(search) ||
        JSON.stringify(m).toLowerCase().includes(search);
      const blockedBySource =
        sourceFilter !== "all" &&
        n.type === "scene" &&
        Array.isArray(m.allowed_sources) &&
        !m.allowed_sources.includes(sourceFilter);
      const isSel = selectedId === n.id;
      const isConn = !selectedId || connectedNodes.has(n.id);
      const opacity = blockedBySource ? 0.22 : !matchSearch ? 0.18 : isConn ? 1 : 0.22;

      let subText = "";
      if (n.type === "scene") {
        const srcs = (m.allowed_sources || []).map((s) => s.replace("src:", "")).join("/");
        const negs = (m.excluded_by_negations || []).length ? ` · 禁:${m.excluded_by_negations.join("/")}` : "";
        subText = `L2权限:${srcs}${negs}`;
      } else if (n.type === "category") {
        subText = `槽位:${(m.supported_slots || []).slice(0, 3).join(", ") || "无"}`;
      } else if (n.type === "goal") {
        subText = `短语:${(m.phrases || []).slice(0, 2).join(" / ") || "指标反推"}`;
      } else if (n.type === "slot") {
        subText = `类型:${m.kind || ""}${m.unit ? " (" + m.unit + ")" : ""}`;
      }

      const mainLabel = n.label.length > 22 ? n.label.slice(0, 21) + "…" : n.label;
      const subLabel = subText.length > 30 ? subText.slice(0, 29) + "…" : subText;

      parts.push(`<g class="graph-node" data-id="${esc(n.id)}" style="cursor:pointer;opacity:${opacity}">`);
      parts.push(
        `<rect x="${p.x}" y="${p.y}" width="${nodeW}" height="${nodeH}" rx="6" fill="${c.fill}" stroke="${c.stroke}" stroke-width="${isSel ? 2.5 : 1.2}" />`
      );
      parts.push(
        `<text x="${p.x + 10}" y="${p.y + 18}" font-size="12.5" font-weight="${isSel ? 700 : 600}" fill="${c.text}">${esc(mainLabel)}</text>`
      );
      parts.push(
        `<text x="${p.x + 10}" y="${p.y + 34}" font-size="10.5" fill="#64748b">${esc(subLabel)}</text>`
      );
      parts.push(`</g>`);
    });

    parts.push(`</svg>`);
    container.innerHTML = parts.join("");

    container.querySelectorAll(".graph-node").forEach((el) => {
      el.addEventListener("click", () => {
        const nid = el.getAttribute("data-id");
        const found = (graphData.nodes || []).find((x) => x.id === nid);
        onSelect(found || null);
      });
    });
  }

  return { render };
})();
