/**
 * Hand-crafted interactive SVG visualizations for Daily-Log Reporter.
 * Crisp at any DPI, theme-aware via CSS variables, zero external chart bloat.
 */

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

/**
 * Render an editorial circular health score ring.
 */
export function renderScoreRing(container, score, label = "Health") {
  const clamped = Math.max(0, Math.min(100, Number(score) || 0));
  const radius = 50;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference * (1 - clamped / 100);

  let toneVar = "var(--accent-teal)";
  if (clamped < 55) toneVar = "var(--accent-amber)";
  else if (clamped < 75) toneVar = "var(--accent-ochre)";

  container.innerHTML = `
    <svg class="score-ring-svg" viewBox="0 0 124 124" role="img" aria-label="${escapeHtml(label)} score ${clamped} out of 100">
      <circle class="score-ring-track" cx="62" cy="62" r="${radius}" />
      <circle
        class="score-ring-fill"
        cx="62"
        cy="62"
        r="${radius}"
        stroke="${toneVar}"
        stroke-dasharray="${circumference.toFixed(2)}"
        stroke-dashoffset="${offset.toFixed(2)}"
      />
      <text x="62" y="59" text-anchor="middle" class="score-ring-value">${clamped}</text>
      <text x="62" y="77" text-anchor="middle" class="score-ring-caption">${escapeHtml(label)}</text>
    </svg>
  `;
}

/**
 * Render clickable multi-period trend bar chart (completed vs open tasks + health score dot).
 */
export function renderTrendChart(container, periods, activePeriodId, onSelectPeriod) {
  if (!periods || periods.length === 0) {
    container.innerHTML = `<div class="chart-empty">No period history available yet.</div>`;
    return;
  }

  // Chronological oldest -> newest, cap at last 12 periods
  const ordered = [...periods].reverse().slice(-12);
  const maxTasks = Math.max(
    4,
    ...ordered.map((p) => (p.completed_tasks_count || 0) + (p.open_tasks_count || 0))
  );

  const width = 640;
  const height = 166;
  const padLeft = 28;
  const padRight = 16;
  const padTop = 22;
  const padBottom = 34;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const slotW = plotW / ordered.length;
  const barW = Math.min(34, Math.max(14, slotW * 0.56));

  const bars = ordered
    .map((p, idx) => {
      const cx = padLeft + slotW * idx + slotW / 2;
      const x = cx - barW / 2;
      const comp = p.completed_tasks_count || 0;
      const open = p.open_tasks_count || 0;
      const totalH = ((comp + open) / maxTasks) * plotH;
      const compH = (comp / maxTasks) * plotH;
      const openH = Math.max(0, totalH - compH);
      const compY = padTop + plotH - compH;
      const openY = compY - openH;
      const isActive = p.period_id === activePeriodId;
      const shortTick = p.period_type === "weekly" ? p.period_id.slice(-3) : p.period_id;

      return `
        <g class="trend-bar-group ${isActive ? "is-active" : ""}" data-period-id="${escapeHtml(p.period_id)}" tabindex="0" role="button" aria-label="Open ${escapeHtml(p.label)}: ${comp} completed, ${open} open, health ${p.health_score}">
          <title>${escapeHtml(p.label)} — ${comp} completed · ${open} open · Health ${p.health_score}/100</title>
          <rect x="${(cx - slotW / 2 + 2).toFixed(1)}" y="${padTop - 8}" width="${Math.max(8, slotW - 4).toFixed(1)}" height="${plotH + 34}" rx="6" class="trend-hit-area" />
          ${
            openH > 0
              ? `<rect x="${x.toFixed(1)}" y="${openY.toFixed(1)}" width="${barW.toFixed(1)}" height="${openH.toFixed(1)}" rx="3" class="trend-bar-open" />`
              : ""
          }
          ${
            compH > 0
              ? `<rect x="${x.toFixed(1)}" y="${compY.toFixed(1)}" width="${barW.toFixed(1)}" height="${compH.toFixed(1)}" rx="3" class="trend-bar-completed" />`
              : `<rect x="${x.toFixed(1)}" y="${(padTop + plotH - 2).toFixed(1)}" width="${barW.toFixed(1)}" height="2" rx="1" class="trend-bar-zero" />`
          }
          <text x="${cx.toFixed(1)}" y="${(openY - 6).toFixed(1)}" text-anchor="middle" class="trend-bar-num">${comp + open}</text>
          <text x="${cx.toFixed(1)}" y="${(height - 10).toFixed(1)}" text-anchor="middle" class="trend-axis-label">${escapeHtml(shortTick)}</text>
        </g>
      `;
    })
    .join("");

  const midY = padTop + plotH / 2;
  const baseY = padTop + plotH;

  container.innerHTML = `
    <svg class="trend-svg" viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid meet">
      <line x1="${padLeft}" y1="${midY.toFixed(1)}" x2="${width - padRight}" y2="${midY.toFixed(1)}" class="chart-grid-line" />
      <line x1="${padLeft}" y1="${baseY.toFixed(1)}" x2="${width - padRight}" y2="${baseY.toFixed(1)}" class="chart-axis-line" />
      <text x="${padLeft - 6}" y="${(padTop + 4).toFixed(1)}" text-anchor="end" class="trend-y-label">${maxTasks}</text>
      <text x="${padLeft - 6}" y="${(baseY + 3).toFixed(1)}" text-anchor="end" class="trend-y-label">0</text>
      ${bars}
    </svg>
  `;

  container.querySelectorAll(".trend-bar-group").forEach((el) => {
    const pick = () => {
      const pid = el.getAttribute("data-period-id");
      if (pid && onSelectPeriod) onSelectPeriod(pid);
    };
    el.addEventListener("click", pick);
    el.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        pick();
      }
    });
  });
}

/**
 * Render interactive horizontal stacked bars for Workstream Distribution.
 */
export function renderWorkstreamChart(container, breakdown, activeWorkstream, onSelectWorkstream) {
  if (!breakdown || breakdown.length === 0) {
    container.innerHTML = `<div class="chart-empty">No workstream tasks recorded in this window.</div>`;
    return;
  }

  const maxTotal = Math.max(
    1,
    ...breakdown.map((w) => (w.completed_count || 0) + (w.open_count || 0))
  );

  container.innerHTML = breakdown
    .map((w) => {
      const comp = w.completed_count || 0;
      const open = w.open_count || 0;
      const stale = w.stale_count || 0;
      const freshOpen = Math.max(0, open - stale);
      const compPct = (comp / maxTotal) * 100;
      const openPct = (freshOpen / maxTotal) * 100;
      const stalePct = (stale / maxTotal) * 100;
      const isActive = activeWorkstream === w.workstream;

      return `
        <button type="button" class="ws-bar-row ${isActive ? "is-active" : ""}" data-workstream="${escapeHtml(w.workstream)}">
          <span class="ws-bar-label">${escapeHtml(w.workstream)}</span>
          <span class="ws-bar-track" aria-hidden="true">
            ${comp > 0 ? `<span class="ws-seg-completed" style="width:${compPct.toFixed(1)}%"></span>` : ""}
            ${freshOpen > 0 ? `<span class="ws-seg-open" style="width:${openPct.toFixed(1)}%"></span>` : ""}
            ${stale > 0 ? `<span class="ws-seg-stale" style="width:${stalePct.toFixed(1)}%"></span>` : ""}
          </span>
          <span class="ws-bar-counts">
            <span class="mono-stat">${comp}✓</span>
            ${open > 0 ? `<span class="mono-stat muted">${open}○</span>` : ""}
            ${stale > 0 ? `<span class="mono-stat warn">${stale}!</span>` : ""}
          </span>
        </button>
      `;
    })
    .join("");

  container.querySelectorAll(".ws-bar-row").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ws = btn.getAttribute("data-workstream");
      if (onSelectWorkstream) {
        onSelectWorkstream(activeWorkstream === ws ? "ALL" : ws);
      }
    });
  });
}

/**
 * Render time-of-day activity rhythm chart from timestamped scratchpad entries.
 */
export function renderHourlyActivityChart(container, hourlyActivity) {
  const entries = Object.entries(hourlyActivity || {});
  if (entries.length === 0) {
    container.innerHTML = `<div class="chart-empty">No timestamped scratchpad entries in this period.</div>`;
    return;
  }

  // Span hours 07..19 (or widen if activity exists earlier/later)
  const hoursPresent = entries.map(([h]) => parseInt(h.slice(0, 2), 10)).filter((n) => !Number.isNaN(n));
  const minH = Math.min(8, ...hoursPresent);
  const maxH = Math.max(17, ...hoursPresent);

  const buckets = [];
  for (let h = minH; h <= maxH; h += 1) {
    const key = `${String(h).padStart(2, "0")}:00`;
    buckets.push({ hour: h, label: `${String(h).padStart(2, "0")}`, count: hourlyActivity[key] || 0 });
  }

  const maxCount = Math.max(1, ...buckets.map((b) => b.count));
  const width = 420;
  const height = 112;
  const padX = 12;
  const padTop = 18;
  const padBottom = 24;
  const plotW = width - padX * 2;
  const plotH = height - padTop - padBottom;
  const slotW = plotW / buckets.length;
  const barW = Math.max(8, slotW * 0.62);

  const bars = buckets
    .map((b, i) => {
      const cx = padX + slotW * i + slotW / 2;
      const h = b.count > 0 ? Math.max(4, (b.count / maxCount) * plotH) : 2;
      const y = padTop + plotH - h;
      const showLabel = i % 2 === 0 || i === buckets.length - 1;
      return `
        <g>
          <title>${b.label}:00 — ${b.count} logged note(s)</title>
          <rect
            x="${(cx - barW / 2).toFixed(1)}"
            y="${y.toFixed(1)}"
            width="${barW.toFixed(1)}"
            height="${h.toFixed(1)}"
            rx="3"
            class="${b.count > 0 ? "hour-bar-active" : "hour-bar-empty"}"
          />
          ${
            b.count > 0
              ? `<text x="${cx.toFixed(1)}" y="${(y - 4).toFixed(1)}" text-anchor="middle" class="hour-bar-num">${b.count}</text>`
              : ""
          }
          ${
            showLabel
              ? `<text x="${cx.toFixed(1)}" y="${(height - 6).toFixed(1)}" text-anchor="middle" class="trend-axis-label">${b.label}h</text>`
              : ""
          }
        </g>
      `;
    })
    .join("");

  container.innerHTML = `
    <svg class="hourly-svg" viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid meet">
      <line x1="${padX}" y1="${padTop + plotH}" x2="${width - padX}" y2="${padTop + plotH}" class="chart-axis-line" />
      ${bars}
    </svg>
  `;
}
