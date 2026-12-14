(() => {
  const bootstrap = window.__NAVIGATOR_BOOTSTRAP__ || null;
  const isStatic = Boolean(bootstrap);
  const state = {
    snapshot: null,
    activeTab: "overview",
    activeFlow: "topology",
    selectedNode: "agent-memory",
    selectedPillar: "agent-memory",
    selectedDocPath: "HANDOFF.md",
    docCache: {},
    docFilter: "",
    backlogFilter: "all",
    globalQuery: "",
    verifying: false,
  };

  function esc(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function loadSnapshot() {
    if (isStatic) {
      state.snapshot = bootstrap.snapshot;
      state.docCache = bootstrap.docs || {};
    } else {
      const resp = await fetch("/api/snapshot");
      state.snapshot = await resp.json();
    }
    if (!state.snapshot.docs.some((d) => d.path === state.selectedDocPath) && state.snapshot.docs.length) {
      state.selectedDocPath = state.snapshot.docs[0].path;
    }
    renderChrome();
    renderMain();
  }

  async function loadDoc(docPath) {
    state.selectedDocPath = docPath;
    if (!state.docCache[docPath]) {
      if (isStatic) {
        state.docCache[docPath] = { path: docPath, title: docPath, content: "Document not embedded." };
      } else {
        const resp = await fetch("/api/doc?path=" + encodeURIComponent(docPath));
        state.docCache[docPath] = await resp.json();
      }
    }
    state.activeTab = "docs";
    syncTabButtons();
    renderMain();
  }

  async function runVerify() {
    if (isStatic || state.verifying) return;
    state.verifying = true;
    renderChrome();
    try {
      const resp = await fetch("/api/verify", { method: "POST" });
      state.snapshot.verification = await resp.json();
    } finally {
      state.verifying = false;
      renderChrome();
      renderMain();
    }
  }

  function renderChrome() {
    const snap = state.snapshot;
    if (!snap) return;
    document.getElementById("brand-title").textContent = snap.project.name || "Harness Mesh";
    document.getElementById("stage-pill").textContent = snap.project.current_stage || "";
    const gatePill = document.getElementById("gate-pill");
    const ver = snap.verification;
    if (state.verifying) {
      gatePill.textContent = "Gate: running...";
      gatePill.className = "pill pill-gate";
    } else if (!ver) {
      gatePill.textContent = "Gate: not run yet";
      gatePill.className = "pill pill-gate";
    } else {
      const totalPassed = (ver.suites || []).reduce((acc, s) => acc + (s.passed || 0), 0);
      const totalSkipped = (ver.suites || []).reduce((acc, s) => acc + (s.skipped || 0), 0);
      gatePill.textContent = ver.ok
        ? `Gate: OK (${totalPassed} passed, ${totalSkipped} skipped)`
        : `Gate: FAILED (${(ver.errors || []).length} errors)`;
      gatePill.className = "pill pill-gate " + (ver.ok ? "ok" : "bad");
    }
    const vBtn = document.getElementById("verify-btn");
    vBtn.disabled = isStatic || state.verifying;
    vBtn.title = isStatic ? "Live verification disabled in static HTML export" : "Run check_invariants.py --strict-sync";
  }

  function syncTabButtons() {
    document.querySelectorAll("#nav-tabs .tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === state.activeTab);
    });
  }

  function inlineMd(text) {
    let out = esc(text);
    out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, href) => {
      return `<a href="${esc(href)}" data-md-href="${esc(href)}">${label}</a>`;
    });
    return out;
  }

  function renderMarkdown(md) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const html = [];
    const toc = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (line.trim().startsWith("```")) {
        const lang = line.trim().slice(3).trim();
        const codeLines = [];
        i += 1;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i += 1;
        }
        i += 1;
        html.push(`<pre><code class="lang-${esc(lang)}">${esc(codeLines.join("\n"))}</code></pre>`);
        continue;
      }
      const h = line.match(/^(#{1,3})\s+(.+)$/);
      if (h) {
        const level = h[1].length;
        const txt = h[2].trim();
        const slug = txt.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
        if (level >= 2) toc.push({ level, txt, slug });
        html.push(`<h${level} id="${esc(slug)}">${inlineMd(txt)}</h${level}>`);
        i += 1;
        continue;
      }
      if (/^---+$/.test(line.trim())) {
        html.push("<hr>");
        i += 1;
        continue;
      }
      if (line.trim().startsWith(">")) {
        const bq = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) {
          bq.push(lines[i].trim().replace(/^>\s?/, ""));
          i += 1;
        }
        html.push(`<blockquote>${bq.map((l) => inlineMd(l)).join("<br>")}</blockquote>`);
        continue;
      }
      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
        const parseRow = (r) => r.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
        const headers = parseRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          rows.push(parseRow(lines[i]));
          i += 1;
        }
        html.push("<table><thead><tr>" + headers.map((c) => `<th>${inlineMd(c)}</th>`).join("") + "</tr></thead><tbody>");
        rows.forEach((r) => {
          html.push("<tr>" + headers.map((_, idx) => `<td>${inlineMd(r[idx] || "")}</td>`).join("") + "</tr>");
        });
        html.push("</tbody></table>");
        continue;
      }
      if (/^\s*[-*]\s+/.test(line) || /^\s*\d+\.\s+/.test(line)) {
        const ordered = /^\s*\d+\.\s+/.test(line);
        const tag = ordered ? "ol" : "ul";
        const items = [];
        while (i < lines.length && (ordered ? /^\s*\d+\.\s+/ : /^\s*[-*]\s+/).test(lines[i])) {
          items.push(lines[i].replace(/^\s*(?:[-*]|\d+\.)\s+/, ""));
          i += 1;
        }
        html.push(`<${tag}>` + items.map((it) => `<li>${inlineMd(it)}</li>`).join("") + `</${tag}>`);
        continue;
      }
      if (!line.trim()) {
        i += 1;
        continue;
      }
      const para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !lines[i].trim().startsWith("```") &&
        !/^(#{1,3})\s+/.test(lines[i]) &&
        !lines[i].trim().startsWith(">") &&
        !/^\s*[-*]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i])
      ) {
        para.push(lines[i].trim());
        i += 1;
      }
      html.push(`<p>${inlineMd(para.join(" "))}</p>`);
    }
    return { html: html.join("\n"), toc };
  }

  function renderSearchPanel() {
    const q = state.globalQuery.trim().toLowerCase();
    if (!q) return "";
    const snap = state.snapshot;
    const docHits = snap.docs.filter((d) =>
      d.path.toLowerCase().includes(q) || d.title.toLowerCase().includes(q) || d.headings.some((h) => h.toLowerCase().includes(q))
    );
    const modHits = snap.pillars.flatMap((p) =>
      p.modules.filter((m) => m.path.toLowerCase().includes(q)).map((m) => ({ pillar: p.id, ...m }))
    );
    const backlogHits = snap.backlog.filter((b) =>
      b.id.toLowerCase().includes(q) || b.title.toLowerCase().includes(q) || b.detail.toLowerCase().includes(q)
    );
    return `
      <div class="card search-results">
        <strong>Search results for "${esc(state.globalQuery)}"</strong>
        <div class="list-tight">
          ${docHits.slice(0, 6).map((d) => `<div>Doc: <a href="#" data-open-doc="${esc(d.path)}">${esc(d.path)}</a> — ${esc(d.title)}</div>`).join("")}
          ${modHits.slice(0, 6).map((m) => `<div>Module: <a href="#" data-open-pillar="${esc(m.pillar)}">${esc(m.pillar)}/${esc(m.path)}</a> (${m.lines} lines)</div>`).join("")}
          ${backlogHits.slice(0, 4).map((b) => `<div>Backlog ${esc(b.id)}: ${esc(b.title)}</div>`).join("")}
          ${(!docHits.length && !modHits.length && !backlogHits.length) ? '<div class="kpi-sub">No matching items.</div>' : ""}
        </div>
      </div>
    `;
  }

  function renderOverview() {
    const snap = state.snapshot;
    const s = snap.summary;
    const flow = snap.flows.find((f) => f.id === state.activeFlow) || snap.flows[0];
    const activeNodes = new Set(flow ? flow.active_nodes : []);
    const activeEdges = new Set(flow ? flow.active_edges : []);
    const selected = snap.pillars.find((p) => p.id === state.selectedNode) || snap.pillars[2] || snap.pillars[0];

    const nodeClass = (nid) => `svg-node ${activeNodes.size && !activeNodes.has(nid) ? "dim" : ""} ${state.selectedNode === nid ? "selected" : ""}`;
    const edgeClass = (eid) => `svg-edge ${activeEdges.has(eid) ? "active" : ""}`;

    const verSuites = snap.verification && snap.verification.suites ? snap.verification.suites : [];
    const gateNote = verSuites.length
      ? verSuites.map((x) => `${x.name}: ${x.passed}/${x.failed}/${x.skipped}`).join(" · ")
      : `${s.total_pillar_tests} pillar test cases discovered`;

    return `
      <div class="kpi-grid">
        <div class="card">
          <div class="kpi-label">Shipped Pillars</div>
          <div class="kpi-val">${s.shipped_pillars} / ${s.total_pillars}</div>
          <div class="kpi-sub">bus v0.2 · harness v0.3 · memory v0.1 · sandbox planned</div>
        </div>
        <div class="card">
          <div class="kpi-label">Source Modules</div>
          <div class="kpi-val">${s.total_modules}</div>
          <div class="kpi-sub">100% Python 3.12+ stdlib only</div>
        </div>
        <div class="card">
          <div class="kpi-label">Automated Tests</div>
          <div class="kpi-val">${s.total_pillar_tests}</div>
          <div class="kpi-sub">${esc(gateNote)}</div>
        </div>
        <div class="card">
          <div class="kpi-label">Specs, Docs &amp; Cells</div>
          <div class="kpi-val">${s.docs_count} docs · ${s.dev_cells} cells</div>
          <div class="kpi-sub">Stage 1.5 self-hosted mesh active</div>
        </div>
      </div>

      <div class="card next-banner">
        <div>
          <h2>What's Next: ${esc(snap.project.next_milestone)}</h2>
          <p><code>agent-memory</code> v0.1 is shipped &amp; passing (33/33, 0 skips). Next: write <code>agent-harness</code> v0.4 spec, wire <code>agent-memory</code> CLI/MCP adapter, migrate alerts to <code>agent-bus</code> + <code>human</code> driver, clear all 3 allowlisted skips, and add crash-recovery idempotency keys (2.C).</p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn btn-primary" data-open-doc="docs/03-agent-memory-v0.1-spec.md" type="button">Open memory spec</button>
          <button class="btn" data-open-doc="HANDOFF.md" type="button">Open HANDOFF</button>
          <button class="btn" data-open-doc="docs/backlog.md" type="button">Open Backlog</button>
        </div>
      </div>

      <div class="overview-split">
        <div class="card">
          <div class="flow-bar">
            ${snap.flows.map((f) => `<button class="btn flow-btn ${f.id === state.activeFlow ? "active" : ""}" data-flow="${esc(f.id)}" type="button">${esc(f.label)}</button>`).join("")}
          </div>
          <div class="flow-summary">${esc(flow ? flow.summary : "")}</div>

          <svg class="arch-svg" viewBox="0 0 760 400" role="img" aria-label="Harness Mesh 4-Plane Topology">
            <defs>
              <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8"></path>
              </marker>
            </defs>

            <path class="${edgeClass("cells-harness")}" d="M 215 100 L 215 155" marker-end="url(#arr)"/>
            <path class="${edgeClass("cells-bus")}" d="M 380 65 L 485 155" marker-end="url(#arr)"/>
            <path class="${edgeClass("cells-memory")}" d="M 410 78 C 560 95, 595 190, 560 250" marker-end="url(#arr)"/>
            <path class="${edgeClass("harness-sandbox")}" d="M 185 245 L 185 285" marker-end="url(#arr)"/>
            <path class="${edgeClass("bus-memory")}" d="M 555 245 L 555 285" marker-end="url(#arr)"/>

            <g class="${nodeClass("cells")}" data-node="agent-harness">
              <rect x="170" y="24" width="420" height="72" rx="12" fill="#172033" stroke="#93a4bf"/>
              <text x="380" y="50" text-anchor="middle" fill="#e6edf7" font-size="14" font-weight="700">Active Cells (Stage 1.5 + RoleSpecs)</text>
              <text x="380" y="72" text-anchor="middle" fill="#93a4bf" font-size="11">dev-watchdog · dev-planner · dev-critic · dev-executor · dev-verifier · human:operator</text>
            </g>

            <g class="${nodeClass("harness")}" data-node="agent-harness">
              <rect x="40" y="155" width="295" height="90" rx="12" fill="#1f1c14" stroke="#fbbf24"/>
              <text x="187" y="182" text-anchor="middle" fill="#fbbf24" font-size="14" font-weight="700">agent-harness (v0.3 shipped)</text>
              <text x="187" y="203" text-anchor="middle" fill="#e6edf7" font-size="11">RoleSpec · Guardrails · KillSwitch · Budget</text>
              <text x="187" y="222" text-anchor="middle" fill="#93a4bf" font-size="11">57 tests (+3 skips until v0.4)</text>
            </g>

            <g class="${nodeClass("bus")}" data-node="agent-bus">
              <rect x="425" y="155" width="295" height="90" rx="12" fill="#112230" stroke="#38bdf8"/>
              <text x="572" y="182" text-anchor="middle" fill="#38bdf8" font-size="14" font-weight="700">agent-bus (v0.2 shipped)</text>
              <text x="572" y="203" text-anchor="middle" fill="#e6edf7" font-size="11">Envelopes · Discovery · R/W/SLOT Leases · DAG</text>
              <text x="572" y="222" text-anchor="middle" fill="#93a4bf" font-size="11">21 tests · 0 skips · stdio MCP</text>
            </g>

            <g class="${nodeClass("sandbox")}" data-node="agent-sandbox">
              <rect x="40" y="285" width="295" height="90" rx="12" fill="#1b1629" stroke="#a78bfa" stroke-dasharray="5 4"/>
              <text x="187" y="312" text-anchor="middle" fill="#a78bfa" font-size="14" font-weight="700">agent-sandbox (Stage 2B planned)</text>
              <text x="187" y="333" text-anchor="middle" fill="#e6edf7" font-size="11">Single-project mount · Egress allowlist · verify</text>
              <text x="187" y="352" text-anchor="middle" fill="#93a4bf" font-size="11">Greenfield isolation plane</text>
            </g>

            <g class="${nodeClass("memory")}" data-node="agent-memory">
              <rect x="425" y="285" width="295" height="90" rx="12" fill="#102520" stroke="#34d399"/>
              <text x="572" y="312" text-anchor="middle" fill="#34d399" font-size="14" font-weight="700">agent-memory (v0.1 shipped)</text>
              <text x="572" y="333" text-anchor="middle" fill="#e6edf7" font-size="11">Markdown Vault · Scrub Gate · FTS5/RRF · ACLs</text>
              <text x="572" y="352" text-anchor="middle" fill="#93a4bf" font-size="11">33 tests · 0 skips · 0 line ratchets</text>
            </g>
          </svg>
        </div>

        <div class="card accent-${esc(selected.accent)}">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <div>
              <div class="kpi-label">${esc(selected.plane)}</div>
              <h3 style="margin:4px 0 0;font-size:18px;">${esc(selected.id)} <span class="badge badge-${esc(selected.status)}">${esc(selected.version_label)}</span></h3>
            </div>
            <button class="btn" data-open-pillar="${esc(selected.id)}" type="button">Inspect Layers</button>
          </div>
          <p style="font-size:13px;color:var(--muted);margin:10px 0;">${esc(selected.bounded_context)}</p>
          ${selected.git ? `<div class="kpi-sub">Git: <code>${esc(selected.git.branch)}@${esc(selected.git.head)}</code> — ${esc(selected.git.subject)}</div>` : ""}
          <div style="margin-top:12px;"><strong>Key Primitives</strong></div>
          <ul class="list-tight">${selected.key_primitives.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
          <div><strong>Locked Invariants</strong></div>
          <ul class="list-tight">${selected.invariants.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">
            ${selected.spec_doc && snap.docs.some((d) => d.path === selected.spec_doc) ? `<button class="btn btn-primary" data-open-doc="${esc(selected.spec_doc)}" type="button">Read Spec</button>` : ""}
            ${selected.readme_doc && snap.docs.some((d) => d.path === selected.readme_doc) ? `<button class="btn" data-open-doc="${esc(selected.readme_doc)}" type="button">Read README</button>` : ""}
          </div>
        </div>
      </div>

      ${verSuites.length ? `
        <div class="card" style="margin-top:16px;">
          <strong>Latest Strict Invariant Gate Suites</strong>
          <div style="margin-top:8px;">
            ${verSuites.map((su) => `<div class="suite-row"><span>${esc(su.name)}</span><span>${su.passed} passed / ${su.failed} failed / ${su.skipped} skipped</span></div>`).join("")}
          </div>
        </div>` : ""}
    `;
  }

  function renderPillars() {
    const snap = state.snapshot;
    const p = snap.pillars.find((x) => x.id === state.selectedPillar) || snap.pillars[0];
    const ratchets = Object.keys(p.line_ratchet || {}).length;
    const skips = Object.keys(p.allowed_skips || {}).length;

    return `
      <div class="pillar-tabs">
        ${snap.pillars.map((pl) => `
          <button class="btn pillar-btn ${pl.id === p.id ? "active" : ""}" data-pillar="${esc(pl.id)}" type="button">
            ${esc(pl.id)} <span class="badge badge-${esc(pl.status)}">${esc(pl.version_label)}</span>
          </button>
        `).join("")}
      </div>

      <div class="card accent-${esc(p.accent)}">
        <div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px;">
          <div>
            <div class="kpi-label">${esc(p.plane)}</div>
            <h2 style="margin:4px 0;">${esc(p.id)} (${esc(p.package_version)})</h2>
            <p style="margin:4px 0;font-size:13px;color:var(--muted);">${esc(p.description)}</p>
          </div>
          <div style="text-align:right;font-size:12px;">
            ${p.git ? `<div><code>${esc(p.git.branch)}@${esc(p.git.head)}</code></div>` : ""}
            <div>Modules: <strong>${p.modules.length}</strong> · Tests: <strong>${p.test_cases}</strong></div>
            <div>Line ratchets: <strong>${ratchets}</strong> · Allowlisted skips: <strong>${skips}</strong></div>
            <div>Driving adapters: <code>${esc((p.driving_adapters || []).join(", ") || "none")}</code></div>
          </div>
        </div>

        <div class="hex-flow">
          <div class="hex-box">domain</div><span class="hex-arrow">&larr;</span>
          <div class="hex-box">ports</div><span class="hex-arrow">&larr;</span>
          <div class="hex-box">services</div><span class="hex-arrow">&larr;</span>
          <div class="hex-box">adapters</div><span class="hex-arrow">&larr;</span>
          <div class="hex-box">cli / __main__</div>
          <span style="margin-left:auto;font-size:12px;color:var(--muted);">Cap: ${p.max_module_lines} lines/module</span>
        </div>

        ${p.modules.length ? `
          <div style="margin-top:12px;">
            ${p.modules.map((m) => {
              const pct = Math.min(100, Math.round((m.lines / m.cap) * 100));
              return `
                <div class="module-row">
                  <code>${esc(m.path)}</code>
                  <span class="badge badge-seeded">${esc(m.layer)}</span>
                  <div class="bar-track"><div class="bar-fill ${m.ratcheted ? "ratchet" : ""}" style="width:${pct}%"></div></div>
                  <span style="text-align:right;font-family:var(--mono);">${m.lines}/${m.cap}</span>
                </div>
              `;
            }).join("")}
          </div>
        ` : `<div class="kpi-sub">Greenfield pillar — repository not created yet.</div>`}

        <div style="margin-top:16px;"><strong>CLI Examples</strong></div>
        ${p.cli_examples.map((cmd) => `<pre class="code-snippet">${esc(cmd)}</pre>`).join("")}
      </div>
    `;
  }

  function renderCells() {
    const snap = state.snapshot;
    return `
      <div class="card" style="margin-bottom:16px;">
        <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;">
          <div>
            <h2 style="margin:0 0 4px;font-size:17px;">Stage 1.5 Self-Hosted Dev Cells</h2>
            <p style="margin:0;font-size:13px;color:var(--muted);">Outer runner (<code>scripts/mesh_runner.py</code>) owns bus claim/heartbeats/commit; 0-token verifier enforces Art. II.3 separation of powers.</p>
          </div>
          <div style="display:flex;gap:8px;">
            <button class="btn" data-open-doc="docs/stage-1.5-dev-cells.md" type="button">Stage 1.5 Spec</button>
            <button class="btn" data-open-doc="docs/stage-1.5-notes.md" type="button">Sharp-Edge Log (17)</button>
          </div>
        </div>
      </div>

      <div class="cells-grid">
        ${snap.dev_cells.map((c) => `
          <div class="card">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <strong>${esc(c.id)}</strong>
              <span class="badge badge-seeded">${esc(c.model_tier || "0-token")}</span>
            </div>
            <div class="kpi-sub" style="margin:6px 0;">${esc(c.role)}</div>
            <div style="font-size:12px;">
              <div>Workspace: <code>${esc(c.workspace_strategy)}</code> · Sandbox: <code>${esc(c.sandbox_policy)}</code></div>
              <div>Subscribes: <code>${esc(c.subscribes.join(", ") || "tick")}</code></div>
              <div>Emits: <code>${esc(c.emits_allowed.join(", ") || "none")}</code></div>
              <div>Max runs/day: <strong>${esc(c.max_runs_per_day ?? "n/a")}</strong></div>
            </div>
          </div>
        `).join("")}
      </div>
    `;
  }

  function renderRoadmap() {
    const snap = state.snapshot;
    const filteredBacklog = snap.backlog.filter((b) => state.backlogFilter === "all" || b.status === state.backlogFilter);
    return `
      <h2 style="margin:0 0 12px;font-size:17px;">Evolution Ladder (Stage 0 &rarr; Stage 3)</h2>
      <div class="timeline">
        ${snap.roadmap.map((r) => `
          <div class="card timeline-item">
            <div>
              <div style="font-weight:800;">${esc(r.stage)}</div>
              <span class="badge badge-${esc(r.status)}">${esc(r.status)}</span>
            </div>
            <div>
              <strong>${esc(r.title)}</strong> <span class="kpi-sub">(${esc(r.target)})</span>
              <p style="margin:6px 0 0;font-size:13px;color:var(--muted);">${esc(r.summary)}</p>
            </div>
          </div>
        `).join("")}
      </div>

      <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;margin-bottom:12px;">
        <h2 style="margin:0;font-size:17px;">Architectural Backlog (2.A – 2.G)</h2>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          ${["all", "done", "seeded", "queued", "deferred"].map((st) => `
            <button class="btn ${state.backlogFilter === st ? "flow-btn active" : ""}" data-backlog-filter="${st}" type="button">${st}</button>
          `).join("")}
        </div>
      </div>
      <div class="backlog-grid">
        ${filteredBacklog.map((b) => `
          <div class="card">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <strong>${esc(b.id)} — ${esc(b.title)}</strong>
              <span class="badge badge-${esc(b.status)}">${esc(b.status)}</span>
            </div>
            <div class="kpi-sub" style="margin:4px 0;">Target: <code>${esc(b.target)}</code></div>
            <p style="margin:6px 0 0;font-size:13px;">${esc(b.detail)}</p>
          </div>
        `).join("")}
      </div>
    `;
  }

  function renderDocs() {
    const snap = state.snapshot;
    const filter = state.docFilter.trim().toLowerCase();
    const groups = [
      ["core", "Core Governance & Entry"],
      ["spec", "Pillar Specifications"],
      ["blueprint", "Blueprints, Notes & Backlog"],
      ["pillar", "Pillar READMEs"],
    ];
    const docObj = state.docCache[state.selectedDocPath];
    const rendered = docObj ? renderMarkdown(docObj.content) : { html: "<p>Loading document...</p>", toc: [] };

    return `
      <div class="docs-layout">
        <aside class="card" style="padding:12px;">
          <input id="doc-filter" type="search" value="${esc(state.docFilter)}" placeholder="Filter docs..." style="width:100%;padding:6px 8px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:12px;">
          ${groups.map(([cat, label]) => {
            const items = snap.docs.filter((d) => d.category === cat && (!filter || d.path.toLowerCase().includes(filter) || d.title.toLowerCase().includes(filter)));
            if (!items.length) return "";
            return `
              <div class="doc-group-title">${esc(label)}</div>
              ${items.map((d) => `
                <button class="doc-item ${d.path === state.selectedDocPath ? "active" : ""}" data-open-doc="${esc(d.path)}" type="button">
                  <div>${esc(d.path)}</div>
                  <div class="doc-meta-line">${d.lines} lines · ${d.words} words</div>
                </button>
              `).join("")}
            `;
          }).join("")}
        </aside>

        <article class="card md-body">
          <div class="kpi-sub" style="margin-bottom:10px;">File: <code>${esc(state.selectedDocPath)}</code></div>
          ${rendered.html}
        </article>

        <aside class="card docs-toc" style="padding:12px;">
          <div class="doc-group-title" style="margin-top:0;">On This Page</div>
          ${rendered.toc.map((t) => `<a class="toc-link" style="padding-left:${(t.level - 2) * 10}px;" href="#${esc(t.slug)}">${esc(t.txt)}</a>`).join("") || '<div class="kpi-sub">No headings</div>'}
        </aside>
      </div>
    `;
  }

  function renderMain() {
    if (!state.snapshot) return;
    if (state.activeTab === "docs" && !state.docCache[state.selectedDocPath]) {
      loadDoc(state.selectedDocPath);
      return;
    }
    let body = "";
    if (state.activeTab === "overview") body = renderOverview();
    else if (state.activeTab === "pillars") body = renderPillars();
    else if (state.activeTab === "cells") body = renderCells();
    else if (state.activeTab === "roadmap") body = renderRoadmap();
    else if (state.activeTab === "docs") body = renderDocs();

    const rootEl = document.getElementById("app-root");
    rootEl.innerHTML = renderSearchPanel() + body;

    const df = document.getElementById("doc-filter");
    if (df) {
      df.addEventListener("input", (e) => {
        state.docFilter = e.target.value;
        renderMain();
      });
    }
  }

  document.addEventListener("click", (e) => {
    const tabBtn = e.target.closest("[data-tab]");
    if (tabBtn) {
      state.activeTab = tabBtn.dataset.tab;
      syncTabButtons();
      renderMain();
      return;
    }
    const flowBtn = e.target.closest("[data-flow]");
    if (flowBtn) {
      state.activeFlow = flowBtn.dataset.flow;
      renderMain();
      return;
    }
    const nodeEl = e.target.closest("[data-node]");
    if (nodeEl) {
      state.selectedNode = nodeEl.dataset.node;
      renderMain();
      return;
    }
    const pillarBtn = e.target.closest("[data-pillar]");
    if (pillarBtn) {
      state.selectedPillar = pillarBtn.dataset.pillar;
      renderMain();
      return;
    }
    const openPillar = e.target.closest("[data-open-pillar]");
    if (openPillar) {
      e.preventDefault();
      state.selectedPillar = openPillar.dataset.openPillar;
      state.activeTab = "pillars";
      syncTabButtons();
      renderMain();
      return;
    }
    const openDoc = e.target.closest("[data-open-doc]");
    if (openDoc) {
      e.preventDefault();
      loadDoc(openDoc.dataset.openDoc);
      return;
    }
    const bFilter = e.target.closest("[data-backlog-filter]");
    if (bFilter) {
      state.backlogFilter = bFilter.dataset.backlogFilter;
      renderMain();
      return;
    }
    const mdLink = e.target.closest("[data-md-href]");
    if (mdLink) {
      const href = mdLink.dataset.mdHref.split("#")[0];
      const match = state.snapshot.docs.find((d) => d.path === href || d.path.endsWith("/" + href.replace(/^\.\.\//, "")));
      if (match) {
        e.preventDefault();
        loadDoc(match.path);
      }
    }
  });

  document.getElementById("verify-btn").addEventListener("click", runVerify);
  document.getElementById("global-search").addEventListener("input", (e) => {
    state.globalQuery = e.target.value;
    renderMain();
  });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      document.getElementById("global-search").focus();
    }
  });

  loadSnapshot();
})();
