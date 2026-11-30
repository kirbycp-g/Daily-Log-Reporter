import { decryptReportEnvelope } from "./crypto.js";
import {
  renderHourlyActivityChart,
  renderScoreRing,
  renderTrendChart,
  renderWorkstreamChart,
} from "./charts.js";

const SESSION_PASS_KEY = "dlr_vault_passphrase_v1";
const THEME_KEY = "dlr_theme_v1";
const TRIAGE_KEY = "dlr_triaged_opps_v1";

const state = {
  bundle: null,
  isEncryptedMode: false,
  rawEnvelope: null,
  periodType: "weekly",
  activePeriodId: null,
  activeTab: "overview",
  workstreamFilter: "ALL",
  searchQuery: "",
  taskView: "all",
  insightImpactFilter: "ALL",
  oppSeverityFilter: "ALL",
  hideTriaged: false,
  triagedMap: loadTriagedMap(),
};

const $ = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function loadTriagedMap() {
  try {
    return JSON.parse(localStorage.getItem(TRIAGE_KEY) || "{}");
  } catch {
    return {};
  }
}

function saveTriagedMap() {
  try {
    localStorage.setItem(TRIAGE_KEY, JSON.stringify(state.triagedMap));
  } catch {
    // Ignore storage quota errors in private browsing
  }
}

function showToast(message) {
  const el = $("toast");
  el.textContent = message;
  el.classList.add("is-visible");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.remove("is-visible"), 2400);
}

async function copyText(text, toastMsg) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(toastMsg);
  } catch {
    // Fallback for restricted contexts
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    showToast(toastMsg);
  }
}

/* ==========================================================================
   Theme Management
   ========================================================================== */

function initTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  const prefersDark = window.matchMedia?.("(prefers-color-scheme: dark)").matches;
  const theme = saved || (prefersDark ? "dark" : "light");
  document.documentElement.setAttribute("data-theme", theme);
}

function toggleTheme() {
  const current = document.documentElement.getAttribute("data-theme") || "light";
  const next = current === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch {
    // ignore
  }
}

/* ==========================================================================
   Data Bootstrapping & Vault Unlock Flow
   ========================================================================== */

async function fetchJsonOptional(url) {
  try {
    const resp = await fetch(url, { cache: "no-store" });
    if (!resp.ok) return null;
    return await resp.json();
  } catch {
    return null;
  }
}

async function bootstrap() {
  initTheme();
  bindStaticEvents();

  if (globalThis.__PRELOADED_EXAMPLE_BUNDLE__) {
    state.isEncryptedMode = false;
    enterApp(globalThis.__PRELOADED_EXAMPLE_BUNDLE__);
    $("brand-security-badge").textContent = "Interactive Example";
    return;
  }

  const encryptedEnvelope = await fetchJsonOptional("./data/reports.enc.json");
  if (encryptedEnvelope && encryptedEnvelope.encrypted === true) {
    state.isEncryptedMode = true;
    state.rawEnvelope = encryptedEnvelope;

    const cachedPass = sessionStorage.getItem(SESSION_PASS_KEY);
    if (cachedPass) {
      try {
        const bundle = await decryptReportEnvelope(encryptedEnvelope, cachedPass);
        enterApp(bundle);
        return;
      } catch {
        sessionStorage.removeItem(SESSION_PASS_KEY);
      }
    }

    $("loading-screen").classList.add("hidden");
    $("vault-screen").classList.remove("hidden");
    return;
  }

  const plainBundle = await fetchJsonOptional("./data/reports.json");
  if (plainBundle && plainBundle.reports) {
    state.isEncryptedMode = false;
    enterApp(plainBundle);
    return;
  }

  $("loading-title").textContent = "No reports generated yet";
  $("loading-subtitle").innerHTML =
    "Run the <code>Generate &amp; Publish Daily-Log Reports</code> GitHub Action (or build locally) to populate <code>data/reports.enc.json</code>.";
}

async function handleVaultSubmit(event) {
  event.preventDefault();
  const input = $("vault-passphrase");
  const submitBtn = $("vault-submit");
  const errorBox = $("vault-error");
  const vaultCard = $("vault-card");
  const passphrase = input.value;

  errorBox.classList.add("hidden");
  submitBtn.disabled = true;
  submitBtn.textContent = "Decrypting…";

  try {
    const bundle = await decryptReportEnvelope(state.rawEnvelope, passphrase);
    if ($("vault-remember").checked) {
      sessionStorage.setItem(SESSION_PASS_KEY, passphrase);
    } else {
      sessionStorage.removeItem(SESSION_PASS_KEY);
    }
    input.value = "";
    enterApp(bundle);
  } catch (err) {
    errorBox.textContent = err.message || "Unable to decrypt report archive.";
    errorBox.classList.remove("hidden");
    vaultCard.classList.remove("shake");
    void vaultCard.offsetWidth;
    vaultCard.classList.add("shake");
    input.focus();
    input.select();
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Unlock Reports";
  }
}

function lockVault() {
  sessionStorage.removeItem(SESSION_PASS_KEY);
  state.bundle = null;
  $("app-shell").classList.add("hidden");
  $("vault-screen").classList.remove("hidden");
  $("vault-passphrase").value = "";
  $("vault-passphrase").focus();
  showToast("Vault locked");
}

function enterApp(bundle) {
  state.bundle = bundle;
  $("loading-screen").classList.add("hidden");
  $("vault-screen").classList.add("hidden");
  $("app-shell").classList.remove("hidden");

  const badge = $("brand-security-badge");
  const lockBtn = $("lock-vault-btn");
  if (state.isEncryptedMode) {
    badge.textContent = "AES-256 Unlocked";
    lockBtn.classList.remove("hidden");
  } else {
    badge.textContent = "Local Preview";
    lockBtn.classList.add("hidden");
  }

  // Pick default cadence that actually has data
  const weekly = getPeriodsForType("weekly");
  const monthly = getPeriodsForType("monthly");
  if (weekly.length > 0) {
    state.periodType = "weekly";
    state.activePeriodId = weekly[0].period_id;
  } else if (monthly.length > 0) {
    state.periodType = "monthly";
    state.activePeriodId = monthly[0].period_id;
  } else {
    state.activePeriodId = null;
  }

  renderAll();
}

/* ==========================================================================
   Period Helpers & Filters
   ========================================================================== */

function getPeriodsForType(type) {
  if (!state.bundle || !state.bundle.index) return [];
  return state.bundle.index.filter((item) => item.period_type === type);
}

function getActiveReport() {
  if (!state.bundle || !state.activePeriodId) return null;
  return state.bundle.reports?.[state.activePeriodId] || null;
}

function matchesSearch(text) {
  const q = state.searchQuery.trim().toLowerCase();
  if (!q) return true;
  return String(text || "").toLowerCase().includes(q);
}

function matchesWorkstream(ws) {
  if (state.workstreamFilter === "ALL") return true;
  return String(ws || "").toLowerCase() === state.workstreamFilter.toLowerCase();
}

function setPeriodType(type) {
  state.periodType = type;
  const list = getPeriodsForType(type);
  state.activePeriodId = list.length > 0 ? list[0].period_id : null;
  state.workstreamFilter = "ALL";
  renderAll();
}

function selectPeriodById(periodId) {
  if (!state.bundle?.reports?.[periodId]) return;
  const target = state.bundle.reports[periodId];
  state.periodType = target.period_type;
  state.activePeriodId = periodId;
  state.workstreamFilter = "ALL";
  renderAll();
}

function setActiveTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".section-tab").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("hidden", panel.id !== `panel-${tabName}`);
  });
}

function jumpToDateInTimeline(dateIso) {
  setActiveTab("timeline");
  requestAnimationFrame(() => {
    let card = document.querySelector(`.day-card[data-date="${CSS.escape(dateIso)}"]`);
    if (!card && (state.workstreamFilter !== "ALL" || state.searchQuery.trim() !== "")) {
      state.workstreamFilter = "ALL";
      state.searchQuery = "";
      $("global-search").value = "";
      renderAll();
      card = document.querySelector(`.day-card[data-date="${CSS.escape(dateIso)}"]`);
    }
    if (!card) {
      showToast(`No entry found for ${dateIso} in this period`);
      return;
    }
    card.open = true;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.remove("is-highlighted");
    void card.offsetWidth;
    card.classList.add("is-highlighted");
    setTimeout(() => card.classList.remove("is-highlighted"), 2200);
  });
}

/* ==========================================================================
   Rendering Pipeline
   ========================================================================== */

function renderAll() {
  renderPeriodControls();
  const report = getActiveReport();
  if (!report) {
    $("report-headline").textContent = `No ${state.periodType} reports in archive yet`;
    $("report-summary").textContent =
      "Switch cadence above or trigger the scheduled GitHub Action to generate this view.";
    return;
  }

  renderHero(report);
  renderTrendStrip();
  renderWorkstreamPills(report);
  renderOverviewTab(report);
  renderInsightsTab(report);
  renderOpportunitiesTab(report);
  renderActionsTab(report);
  renderTimelineTab(report);
  renderFooter(report);
}

function renderPeriodControls() {
  const isWeekly = state.periodType === "weekly";
  $("mode-weekly").classList.toggle("is-active", isWeekly);
  $("mode-weekly").setAttribute("aria-selected", String(isWeekly));
  $("mode-monthly").classList.toggle("is-active", !isWeekly);
  $("mode-monthly").setAttribute("aria-selected", String(!isWeekly));

  const periods = getPeriodsForType(state.periodType);
  const select = $("period-select");
  select.innerHTML = periods
    .map(
      (p) =>
        `<option value="${escapeHtml(p.period_id)}" ${p.period_id === state.activePeriodId ? "selected" : ""}>${escapeHtml(p.label)}</option>`
    )
    .join("");

  const currentIdx = periods.findIndex((p) => p.period_id === state.activePeriodId);
  // Index 0 is newest; older is idx + 1, newer is idx - 1
  $("prev-period-btn").disabled = currentIdx === -1 || currentIdx >= periods.length - 1;
  $("next-period-btn").disabled = currentIdx <= 0;
}

function renderHero(report) {
  const m = report.metrics;
  const syn = report.executive_synthesis;

  $("hero-period-id").textContent = report.period_id;
  $("hero-date-range").textContent = `${report.start_date} → ${report.end_date}`;
  $("hero-model").textContent = report.model_used;
  $("report-headline").textContent = syn.headline;
  $("report-summary").textContent = report.work_summary.executive_summary;

  const avgTtc = m.avg_days_to_complete != null ? `${m.avg_days_to_complete}d` : "—";

  $("kpi-strip").innerHTML = `
    <div class="kpi-item">
      <span class="kpi-value teal">${m.completed_tasks_count}</span>
      <span class="kpi-label">Completed Tasks</span>
    </div>
    <div class="kpi-item">
      <span class="kpi-value">${m.completion_rate_pct}%</span>
      <span class="kpi-label">Completion Rate</span>
    </div>
    <div class="kpi-item">
      <span class="kpi-value ${m.stale_tasks_count > 0 ? "amber" : ""}">${m.open_tasks_count} <small style="font-size:0.74rem;font-weight:500">(${m.stale_tasks_count} aging)</small></span>
      <span class="kpi-label">Still Open</span>
    </div>
    <div class="kpi-item">
      <span class="kpi-value cobalt">${m.logged_days}/${m.calendar_days}</span>
      <span class="kpi-label">Logged Days</span>
    </div>
    <div class="kpi-item">
      <span class="kpi-value">${m.scratchpad_entries_count}</span>
      <span class="kpi-label">Scratchpad Notes</span>
    </div>
    <div class="kpi-item">
      <span class="kpi-value">${avgTtc}</span>
      <span class="kpi-label">Avg Time to Close</span>
    </div>
  `;

  const hs = syn.health_score;
  renderScoreRing($("health-ring-container"), hs.overall, "Health");

  const dims = [
    ["Execution", hs.execution],
    ["Focus", hs.focus],
    ["Pipeline Hygiene", hs.pipeline_hygiene],
    ["Follow-Through", hs.follow_through],
  ];
  $("health-subscores").innerHTML = dims
    .map(([name, val]) => {
      const cls = val >= 75 ? "high" : val >= 55 ? "mid" : "low";
      return `
        <div class="subscore-row">
          <span>${escapeHtml(name)}</span>
          <span class="mono-stat">${val}</span>
          <div class="subscore-bar"><div class="subscore-fill ${cls}" style="width:${val}%"></div></div>
        </div>
      `;
    })
    .join("");

  $("health-rationale").textContent = hs.rationale;
}

function renderTrendStrip() {
  const periods = getPeriodsForType(state.periodType);
  renderTrendChart($("trend-chart-container"), periods, state.activePeriodId, selectPeriodById);
}

function renderWorkstreamPills(report) {
  const wsSet = new Set();
  report.metrics.workstream_breakdown.forEach((w) => wsSet.add(w.workstream));
  report.pipeline.forEach((p) => wsSet.add(p.workstream));
  report.work_summary.workstream_highlights.forEach((h) => wsSet.add(h.workstream));
  report.missed_opportunities.opportunities.forEach((o) => {
    if (o.workstream && o.workstream !== "General") wsSet.add(o.workstream);
  });

  const sorted = ["ALL", ...Array.from(wsSet).sort()];
  const container = $("workstream-pills");
  container.innerHTML = sorted
    .map((ws) => {
      const active = state.workstreamFilter === ws;
      const label = ws === "ALL" ? "All Workstreams" : ws;
      return `<button type="button" class="ws-pill ${active ? "is-active" : ""}" data-ws="${escapeHtml(ws)}">${escapeHtml(label)}</button>`;
    })
    .join("");

  container.querySelectorAll(".ws-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.workstreamFilter = btn.dataset.ws || "ALL";
      renderAll();
    });
  });
}

function renderOverviewTab(report) {
  // Charts
  renderWorkstreamChart(
    $("ws-chart-container"),
    report.metrics.workstream_breakdown,
    state.workstreamFilter,
    (ws) => {
      state.workstreamFilter = ws;
      renderAll();
    }
  );
  renderHourlyActivityChart($("hourly-chart-container"), report.metrics.hourly_activity);

  // Task Explorer
  const combinedTasks = [
    ...report.completed_tasks.map((t) => ({ ...t, _bucket: "completed" })),
    ...report.open_tasks.map((t) => ({ ...t, _bucket: t.rollover_days >= 3 ? "stale" : "open" })),
  ];

  const filteredTasks = combinedTasks.filter((t) => {
    if (!matchesWorkstream(t.workstream)) return false;
    if (!matchesSearch(`${t.workstream} ${t.description} ${(t.subtasks || []).join(" ")}`)) return false;
    if (state.taskView === "completed") return t.completed;
    if (state.taskView === "open") return !t.completed;
    if (state.taskView === "stale") return !t.completed && t.rollover_days >= 3;
    return true;
  });

  $("count-tasks").textContent = String(filteredTasks.length);

  const listEl = $("task-explorer-list");
  if (filteredTasks.length === 0) {
    listEl.innerHTML = `<li class="chart-empty">No tasks match the current filter.</li>`;
  } else {
    listEl.innerHTML = filteredTasks
      .map((t) => {
        const isStale = !t.completed && t.rollover_days >= 3;
        const checkClass = t.completed ? "done" : isStale ? "stale" : "open";
        const checkMark = t.completed ? "✓" : isStale ? "!" : "";
        const dateChip = t.completed
          ? `<button type="button" class="date-jump-btn" data-jump-date="${escapeHtml(t.completed_date || "")}">Done ${escapeHtml(t.completed_date || "")}</button>`
          : `<span class="tag-badge ${isStale ? "amber" : ""}">day ${t.rollover_days}</span>`;
        const subs =
          t.subtasks && t.subtasks.length > 0
            ? `<ul class="task-subtasks">${t.subtasks.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul>`
            : "";

        return `
          <li class="task-row">
            <div class="task-main">
              <span class="task-check ${checkClass}" aria-hidden="true">${checkMark}</span>
              <div>
                <div class="task-desc">${escapeHtml(t.description)}</div>
                ${subs}
              </div>
            </div>
            <div class="task-meta">
              <span class="tag-badge cobalt">${escapeHtml(t.workstream)}</span>
              ${dateChip}
            </div>
          </li>
        `;
      })
      .join("");
  }

  // Workstream Momentum Highlights
  const highlights = report.work_summary.workstream_highlights.filter(
    (h) =>
      matchesWorkstream(h.workstream) &&
      matchesSearch(
        `${h.workstream} ${h.summary} ${h.key_accomplishments.join(" ")} ${h.unlogged_wins.join(" ")} ${h.carryover_risks.join(" ")}`
      )
  );
  const hlGrid = $("workstream-highlights-grid");
  if (highlights.length === 0) {
    hlGrid.innerHTML = `<div class="chart-empty">No workstream highlights match this filter.</div>`;
  } else {
    const toneMap = { strong: "teal", steady: "cobalt", at_risk: "ochre", stalled: "amber" };
    hlGrid.innerHTML = highlights
      .map((h) => {
        const tone = toneMap[h.status_signal] || "";
        return `
          <div class="ws-card">
            <div class="ws-card-head">
              <span class="ws-card-name">${escapeHtml(h.workstream)}</span>
              <span class="tag-badge ${tone}">${escapeHtml(h.status_signal.replace("_", " "))}</span>
            </div>
            <p class="ws-card-summary">${escapeHtml(h.summary)}</p>
            ${
              h.key_accomplishments.length
                ? `<div><div class="micro-label">Key Wins</div><ul class="compact-ul">${h.key_accomplishments.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul></div>`
                : ""
            }
            ${
              h.unlogged_wins.length
                ? `<div><div class="micro-label">Unlogged Scratchpad Wins</div><ul class="compact-ul">${h.unlogged_wins.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul></div>`
                : ""
            }
            ${
              h.carryover_risks.length
                ? `<div><div class="micro-label">Carryover Risks</div><ul class="compact-ul">${h.carryover_risks.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul></div>`
                : ""
            }
          </div>
        `;
      })
      .join("");
  }

  // Pipeline Table
  const pipeRows = report.pipeline.filter(
    (p) =>
      matchesWorkstream(p.workstream) &&
      matchesSearch(`${p.workstream} ${p.current_focus} ${p.next_step} ${p.status}`)
  );
  $("pipeline-tbody").innerHTML =
    pipeRows.length > 0
      ? pipeRows
          .map((p) => {
            const stale = p.days_since_update != null && p.days_since_update >= 7;
            return `
              <tr>
                <td><strong>${escapeHtml(p.workstream)}</strong></td>
                <td>${escapeHtml(p.current_focus)}</td>
                <td>${escapeHtml(p.next_step)}</td>
                <td>${escapeHtml(p.status)}</td>
                <td>
                  <span class="tag-badge ${stale ? "amber" : ""}">${escapeHtml(p.last_updated || "—")}${
              p.days_since_update != null ? ` (${p.days_since_update}d)` : ""
            }</span>
                </td>
              </tr>
            `;
          })
          .join("")
      : `<tr><td colspan="5" class="chart-empty">No Active Projects Pipeline rows match this filter.</td></tr>`;

  // Pipeline Drift
  const drifts = report.work_summary.pipeline_drift.filter((d) => matchesWorkstream(d.workstream));
  $("pipeline-drift-container").innerHTML = drifts.length
    ? `<div class="drift-callout"><strong>Pipeline Drift Detected:</strong><ul class="compact-ul" style="margin-top:0.45rem">${drifts
        .map(
          (d) =>
            `<li><strong>${escapeHtml(d.workstream)}:</strong> ${escapeHtml(d.issue)} <em>Suggested: ${escapeHtml(d.suggested_update)}</em></li>`
        )
        .join("")}</ul></div>`
    : "";

  bindDateJumpButtons($("panel-overview"));
}

function renderInsightsTab(report) {
  const repeated = report.pattern_insights.repeated_tasks.filter((r) => {
    if (state.workstreamFilter !== "ALL" && r.workstream !== "Cross-Workstream" && !matchesWorkstream(r.workstream)) {
      return false;
    }
    if (state.insightImpactFilter !== "ALL" && r.impact !== state.insightImpactFilter) return false;
    return matchesSearch(`${r.title} ${r.workstream} ${r.root_cause} ${r.recommendation} ${r.improvement_type}`);
  });

  const obs = report.pattern_insights.workflow_observations.filter((o) =>
    matchesSearch(`${o.theme} ${o.observation} ${o.suggestion}`)
  );

  $("count-insights").textContent = String(repeated.length + obs.length);

  const repContainer = $("repeated-tasks-list");
  if (repeated.length === 0) {
    repContainer.innerHTML = `<div class="chart-empty">No repeated task patterns match the current filter.</div>`;
  } else {
    const impactTone = { high: "amber", medium: "ochre", low: "" };
    repContainer.innerHTML = repeated
      .map(
        (r) => `
          <div class="insight-card">
            <div class="insight-head">
              <h3 class="insight-title">${escapeHtml(r.title)}</h3>
              <div class="badge-group">
                <span class="tag-badge cobalt">${escapeHtml(r.workstream)}</span>
                <span class="tag-badge teal">${escapeHtml(r.improvement_type)}</span>
                <span class="tag-badge ${impactTone[r.impact] || ""}">${escapeHtml(r.impact)} impact</span>
              </div>
            </div>
            <p style="margin:0;font-size:0.86rem;color:var(--ink-secondary)">${escapeHtml(r.frequency_observation)}</p>
            <div class="insight-grid">
              <div class="insight-block">
                <div class="micro-label">Root Cause</div>
                <p>${escapeHtml(r.root_cause)}</p>
              </div>
              <div class="insight-block">
                <div class="micro-label">Recommended Improvement</div>
                <p>${escapeHtml(r.recommendation)}</p>
              </div>
            </div>
            ${
              r.evidence_dates?.length
                ? `<div class="evidence-row"><span class="micro-label" style="margin:0">Evidence:</span>${r.evidence_dates
                    .map(
                      (dt) =>
                        `<button type="button" class="date-jump-btn" data-jump-date="${escapeHtml(dt)}">${escapeHtml(dt)}</button>`
                    )
                    .join("")}</div>`
                : ""
            }
          </div>
        `
      )
      .join("");
  }

  const obsContainer = $("workflow-observations-list");
  obsContainer.innerHTML =
    obs.length > 0
      ? obs
          .map(
            (o) => `
              <div class="insight-card">
                <h3 class="insight-title">${escapeHtml(o.theme)}</h3>
                <div class="insight-grid">
                  <div class="insight-block">
                    <div class="micro-label">Observation</div>
                    <p>${escapeHtml(o.observation)}</p>
                  </div>
                  <div class="insight-block">
                    <div class="micro-label">Experiment for Next Period</div>
                    <p>${escapeHtml(o.suggestion)}</p>
                  </div>
                </div>
              </div>
            `
          )
          .join("")
      : `<div class="chart-empty">No workflow observations recorded.</div>`;

  bindDateJumpButtons($("panel-insights"));
}

function triageKeyFor(periodId, slug) {
  return `${periodId}::${slug}`;
}

function getFilteredOpportunities(report) {
  return report.missed_opportunities.opportunities.filter((o) => {
    if (state.workstreamFilter !== "ALL" && o.workstream !== "General" && !matchesWorkstream(o.workstream)) {
      return false;
    }
    if (state.oppSeverityFilter !== "ALL" && o.severity !== state.oppSeverityFilter) return false;
    const isTriaged = Boolean(state.triagedMap[triageKeyFor(report.period_id, o.id_slug)]);
    if (state.hideTriaged && isTriaged) return false;
    return matchesSearch(`${o.title} ${o.workstream} ${o.category} ${o.evidence_quote} ${o.why_it_matters} ${o.recommended_action}`);
  });
}

function renderOpportunitiesTab(report) {
  $("follow-through-note").textContent = report.missed_opportunities.follow_through_note;

  const allOpenCount = report.missed_opportunities.opportunities.filter(
    (o) => !state.triagedMap[triageKeyFor(report.period_id, o.id_slug)]
  ).length;
  $("count-opportunities").textContent = String(allOpenCount);

  const opps = getFilteredOpportunities(report);
  const container = $("opportunities-list");

  if (opps.length === 0) {
    container.innerHTML = `<div class="chart-empty">No missed opportunities match this filter.</div>`;
    return;
  }

  const sevTone = { high: "amber", medium: "ochre", low: "" };
  const catLabels = {
    untracked_idea: "Untracked Idea",
    dropped_followup: "Dropped Follow-Up",
    strategic_opening: "Strategic Opening",
    stale_commitment: "Stale Commitment",
    pipeline_drift: "Pipeline Drift",
  };

  container.innerHTML = opps
    .map((o) => {
      const key = triageKeyFor(report.period_id, o.id_slug);
      const triaged = Boolean(state.triagedMap[key]);
      return `
        <div class="opp-card ${triaged ? "is-triaged" : ""}">
          <div class="opp-head">
            <h3 class="opp-title">${escapeHtml(o.title)}</h3>
            <div class="badge-group">
              <span class="tag-badge cobalt">${escapeHtml(o.workstream)}</span>
              <span class="tag-badge">${escapeHtml(catLabels[o.category] || o.category)}</span>
              <span class="tag-badge ${sevTone[o.severity] || ""}">${escapeHtml(o.severity)}</span>
            </div>
          </div>

          <blockquote class="evidence-quote">“${escapeHtml(o.evidence_quote)}”</blockquote>

          <div class="insight-grid" style="margin-top:0.4rem;padding-top:0.55rem">
            <div class="insight-block">
              <div class="micro-label">Why It Matters</div>
              <p>${escapeHtml(o.why_it_matters)}</p>
            </div>
            <div class="insight-block">
              <div class="micro-label">Recommended Next Action</div>
              <p>${escapeHtml(o.recommended_action)}</p>
            </div>
          </div>

          <div class="opp-footer">
            <div style="display:flex;align-items:center;gap:0.5rem">
              <span class="micro-label" style="margin:0">Source:</span>
              <button type="button" class="date-jump-btn" data-jump-date="${escapeHtml(o.evidence_date)}">${escapeHtml(o.evidence_date)}</button>
            </div>
            <label class="triage-label">
              <input type="checkbox" class="triage-checkbox" data-triage-key="${escapeHtml(key)}" ${triaged ? "checked" : ""} />
              <span>${triaged ? "Triaged / Acted" : "Mark as triaged"}</span>
            </label>
          </div>
        </div>
      `;
    })
    .join("");

  container.querySelectorAll(".triage-checkbox").forEach((cb) => {
    cb.addEventListener("change", () => {
      const k = cb.dataset.triageKey;
      if (cb.checked) state.triagedMap[k] = true;
      else delete state.triagedMap[k];
      saveTriagedMap();
      renderOpportunitiesTab(report);
    });
  });

  bindDateJumpButtons(container);
}

function renderActionsTab(report) {
  const actions = report.executive_synthesis.priority_actions.filter(
    (a) => matchesWorkstream(a.workstream) && matchesSearch(`${a.workstream} ${a.action} ${a.rationale}`)
  );
  const talkingPoints = report.executive_synthesis.standup_talking_points.filter((pt) => matchesSearch(pt));

  $("count-actions").textContent = String(actions.length);

  $("standup-list").innerHTML =
    talkingPoints.length > 0
      ? talkingPoints.map((pt) => `<li>${escapeHtml(pt)}</li>`).join("")
      : `<li class="chart-empty" style="list-style:none">No standup talking points generated.</li>`;

  $("priority-actions-list").innerHTML =
    actions.length > 0
      ? actions
          .map(
            (a) => `
              <div class="action-row">
                <span class="priority-pill ${escapeHtml(a.priority)}">${escapeHtml(a.priority)}</span>
                <div>
                  <div style="display:flex;align-items:center;gap:0.45rem;margin-bottom:0.2rem">
                    <span class="tag-badge cobalt">${escapeHtml(a.workstream)}</span>
                    <strong>${escapeHtml(a.action)}</strong>
                  </div>
                  <p style="margin:0;font-size:0.84rem;color:var(--ink-secondary)">${escapeHtml(a.rationale)}</p>
                </div>
              </div>
            `
          )
          .join("")
      : `<div class="chart-empty">No prioritized actions match this filter.</div>`;
}

function renderTimelineTab(report) {
  const entries = report.daily_entries.filter((e) => {
    const taskBlob = e.tasks.map((t) => `${t.workstream} ${t.description}`).join(" ");
    const spBlob = e.scratchpad.map((s) => s.text).join(" ");
    const blBlob = e.blockers.join(" ");
    if (state.workstreamFilter !== "ALL") {
      const wsLower = state.workstreamFilter.toLowerCase();
      const hasWs =
        e.tasks.some((t) => t.workstream.toLowerCase() === wsLower) ||
        spBlob.toLowerCase().includes(wsLower);
      if (!hasWs) return false;
    }
    return matchesSearch(`${e.date} ${e.weekday} ${e.focus} ${taskBlob} ${spBlob} ${blBlob}`);
  });

  $("count-days").textContent = String(entries.length);

  const container = $("timeline-list");
  if (entries.length === 0) {
    container.innerHTML = `<div class="chart-empty">No daily log entries match the current filter.</div>`;
    return;
  }

  container.innerHTML = entries
    .map((e, idx) => {
      const doneCnt = e.tasks.filter((t) => t.completed).length;
      const openCnt = e.tasks.length - doneCnt;
      return `
        <details class="day-card" data-date="${escapeHtml(e.date)}" ${idx === 0 ? "open" : ""}>
          <summary class="day-summary">
            <div class="day-date-col">
              <span class="day-iso">${escapeHtml(e.date)}</span>
              <span class="day-weekday">${escapeHtml(e.weekday)}</span>
            </div>
            <div class="day-focus-preview">${escapeHtml(e.focus || "No daily focus logged")}</div>
            <div class="badge-group">
              <span class="tag-badge teal">${doneCnt} done</span>
              ${openCnt > 0 ? `<span class="tag-badge">${openCnt} open</span>` : ""}
              <span class="tag-badge cobalt">${e.scratchpad.length} notes</span>
            </div>
          </summary>

          <div class="day-body">
            <div>
              <div class="micro-label">Goals &amp; Project Tasks</div>
              ${
                e.tasks.length > 0
                  ? `<ul class="compact-ul">${e.tasks
                      .map(
                        (t) =>
                          `<li><strong>[${t.completed ? "x" : " "}] ${escapeHtml(t.workstream)}:</strong> ${escapeHtml(t.description)}${
                            !t.completed && t.rollover_days >= 3 ? ` <em>(day ${t.rollover_days})</em>` : ""
                          }</li>`
                      )
                      .join("")}</ul>`
                  : `<p class="card-subtitle">No tasks logged.</p>`
              }

              ${
                e.blockers.length > 0
                  ? `<div class="micro-label" style="margin-top:0.9rem">Blockers &amp; Carryover</div><ul class="compact-ul">${e.blockers
                      .map((b) => `<li>${escapeHtml(b)}</li>`)
                      .join("")}</ul>`
                  : ""
              }
            </div>

            <div>
              <div class="micro-label">Progress &amp; Scratchpad</div>
              ${
                e.scratchpad.length > 0
                  ? `<ul class="scratchpad-list">${e.scratchpad
                      .map(
                        (s) =>
                          `<li class="scratchpad-item">${
                            s.timestamp ? `<span class="scratchpad-ts">${escapeHtml(s.timestamp)}</span>` : ""
                          }${escapeHtml(s.text)}</li>`
                      )
                      .join("")}</ul>`
                  : `<p class="card-subtitle">No scratchpad entries logged.</p>`
              }
            </div>
          </div>
        </details>
      `;
    })
    .join("");
}

function renderFooter(report) {
  $("footer-framework").textContent = `${report.agent_framework} · ${report.model_used}`;
  const dt = new Date(report.generated_at);
  $("footer-generated").textContent = `Generated ${Number.isNaN(dt.getTime()) ? report.generated_at : dt.toLocaleString()}`;
}

function bindDateJumpButtons(scopeEl) {
  scopeEl.querySelectorAll("[data-jump-date]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dt = btn.getAttribute("data-jump-date");
      if (dt) jumpToDateInTimeline(dt);
    });
  });
}

/* ==========================================================================
   Markdown Export Helpers
   ========================================================================== */

function buildReportMarkdown(report) {
  const lines = [
    `# ${report.label} (${report.period_id})`,
    `> **${report.executive_synthesis.headline}**`,
    `> Window: ${report.start_date} to ${report.end_date} · Health Score: ${report.executive_synthesis.health_score.overall}/100`,
    "",
    report.work_summary.executive_summary,
    "",
    "## Completed Tasks",
    ...(report.completed_tasks.length
      ? report.completed_tasks.map((t) => `- [x] **${t.workstream}:** ${t.description} *(${t.completed_date})*`)
      : ["- None"]),
    "",
    "## Still Open",
    ...(report.open_tasks.length
      ? report.open_tasks.map(
          (t) =>
            `- [ ] **${t.workstream}:** ${t.description}${t.rollover_days >= 3 ? ` *(day ${t.rollover_days})*` : ""}`
        )
      : ["- None"]),
    "",
    "## Repeated Tasks & Improvements",
    ...(report.pattern_insights.repeated_tasks.length
      ? report.pattern_insights.repeated_tasks.map(
          (r) => `- **${r.title}** (${r.improvement_type}, ${r.impact} impact): ${r.recommendation}`
        )
      : ["- None"]),
    "",
    "## Missed Opportunities",
    ...(report.missed_opportunities.opportunities.length
      ? report.missed_opportunities.opportunities.map(
          (o) => `- **[${o.severity.toUpperCase()}] ${o.title}** (${o.evidence_date}): ${o.recommended_action}`
        )
      : ["- None"]),
    "",
    "## 1-on-1 & Standup Talking Points",
    ...report.executive_synthesis.standup_talking_points.map((pt) => `- ${pt}`),
  ];
  return lines.join("\n");
}

/* ==========================================================================
   Static Event Bindings
   ========================================================================== */

function bindStaticEvents() {
  $("vault-form").addEventListener("submit", handleVaultSubmit);
  $("vault-toggle-vis").addEventListener("click", () => {
    const inp = $("vault-passphrase");
    const isPass = inp.type === "password";
    inp.type = isPass ? "text" : "password";
    $("vault-toggle-vis").textContent = isPass ? "Hide" : "Show";
  });

  $("mode-weekly").addEventListener("click", () => setPeriodType("weekly"));
  $("mode-monthly").addEventListener("click", () => setPeriodType("monthly"));

  $("period-select").addEventListener("change", (ev) => selectPeriodById(ev.target.value));
  $("prev-period-btn").addEventListener("click", () => {
    const periods = getPeriodsForType(state.periodType);
    const idx = periods.findIndex((p) => p.period_id === state.activePeriodId);
    if (idx !== -1 && idx + 1 < periods.length) selectPeriodById(periods[idx + 1].period_id);
  });
  $("next-period-btn").addEventListener("click", () => {
    const periods = getPeriodsForType(state.periodType);
    const idx = periods.findIndex((p) => p.period_id === state.activePeriodId);
    if (idx > 0) selectPeriodById(periods[idx - 1].period_id);
  });

  $("theme-toggle-btn").addEventListener("click", toggleTheme);
  $("lock-vault-btn").addEventListener("click", lockVault);
  $("print-btn").addEventListener("click", () => window.print());

  $("copy-md-btn").addEventListener("click", () => {
    const report = getActiveReport();
    if (report) copyText(buildReportMarkdown(report), "Copied full Markdown report");
  });

  $("copy-standup-btn").addEventListener("click", () => {
    const report = getActiveReport();
    if (!report) return;
    const md = report.executive_synthesis.standup_talking_points.map((p) => `- ${p}`).join("\n");
    copyText(md, "Copied 1-on-1 talking points");
  });

  $("copy-actions-btn").addEventListener("click", () => {
    const report = getActiveReport();
    if (!report) return;
    const md = report.executive_synthesis.priority_actions
      .map((a) => `- [ ] **${a.workstream}:** ${a.action}`)
      .join("\n");
    copyText(md, "Copied priority actions in Daily-Log format");
  });

  $("copy-opps-tasks-btn").addEventListener("click", () => {
    const report = getActiveReport();
    if (!report) return;
    const openOpps = getFilteredOpportunities(report).filter(
      (o) => !state.triagedMap[triageKeyFor(report.period_id, o.id_slug)]
    );
    if (openOpps.length === 0) {
      showToast("No untriaged opportunities to copy");
      return;
    }
    const md = openOpps.map((o) => `- [ ] **${o.workstream}:** ${o.recommended_action}`).join("\n");
    copyText(md, `Copied ${openOpps.length} task(s) in Daily-Log format`);
  });

  $("global-search").addEventListener("input", (ev) => {
    state.searchQuery = ev.target.value;
    renderAll();
  });

  document.addEventListener("keydown", (ev) => {
    const tag = document.activeElement?.tagName;
    if (ev.key === "/" && tag !== "INPUT" && tag !== "TEXTAREA" && state.bundle) {
      ev.preventDefault();
      $("global-search").focus();
    }
  });

  document.querySelectorAll(".section-tab").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });

  $("task-filter-bar").querySelectorAll(".mini-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.taskView = chip.dataset.taskView;
      $("task-filter-bar")
        .querySelectorAll(".mini-chip")
        .forEach((c) => c.classList.toggle("is-active", c === chip));
      const report = getActiveReport();
      if (report) renderOverviewTab(report);
    });
  });

  $("insight-impact-filter").querySelectorAll(".mini-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.insightImpactFilter = chip.dataset.impact;
      $("insight-impact-filter")
        .querySelectorAll(".mini-chip")
        .forEach((c) => c.classList.toggle("is-active", c === chip));
      const report = getActiveReport();
      if (report) renderInsightsTab(report);
    });
  });

  $("opp-filter-bar").querySelectorAll(".mini-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.oppSeverityFilter = chip.dataset.sev;
      $("opp-filter-bar")
        .querySelectorAll(".mini-chip")
        .forEach((c) => c.classList.toggle("is-active", c === chip));
      const report = getActiveReport();
      if (report) renderOpportunitiesTab(report);
    });
  });

  $("hide-triaged-toggle").addEventListener("change", (ev) => {
    state.hideTriaged = ev.target.checked;
    const report = getActiveReport();
    if (report) renderOpportunitiesTab(report);
  });

  $("expand-all-days-btn").addEventListener("click", () => {
    document.querySelectorAll("#timeline-list .day-card").forEach((d) => {
      d.open = true;
    });
  });

  $("collapse-all-days-btn").addEventListener("click", () => {
    document.querySelectorAll("#timeline-list .day-card").forEach((d) => {
      d.open = false;
    });
  });
}

bootstrap();
