/**
 * dashboard.js
 * Orchestrates the whole page: builds KPI cards, wires filters, theme toggle,
 * sidebar navigation, the task DataTable, AI insights, and toast notifications.
 * Every render function takes the *filtered* view of the latest payload, so
 * changing a filter re-runs the same render pipeline the live-refresh loop uses.
 */

const KPI_DEFS = [
  { key: 'yearly_target', label: 'Yearly Target', icon: 'fa-flag-checkered', accent: 'blue', unit: 'days', kind: 'flat' },
  { key: 'monthly_target', label: 'Monthly Target', icon: 'fa-calendar', accent: 'blue', unit: 'days', kind: 'flat' },
  { key: 'mtd_billed', label: 'MTD Billed', icon: 'fa-file-invoice-dollar', accent: 'green', unit: 'days', kind: 'pct-of-monthly' },
  { key: 'mtd_approved', label: 'MTD Approved', icon: 'fa-thumbs-up', accent: 'green', unit: 'days', kind: 'pct-of-monthly' },
  { key: 'mtd_remaining', label: 'MTD Remaining', icon: 'fa-hourglass-half', accent: 'orange', unit: 'days', kind: 'pct-of-monthly-remaining' },
  { key: 'ytd_approved', label: 'YTD Approved', icon: 'fa-circle-check', accent: 'green', unit: 'days', kind: 'pct-of-yearly' },
  { key: 'ytd_billed', label: 'YTD Billed', icon: 'fa-sack-dollar', accent: 'blue', unit: 'days', kind: 'pct-of-yearly' },
  { key: 'ytd_remaining', label: 'YTD Remaining', icon: 'fa-triangle-exclamation', accent: 'red', unit: 'days', kind: 'pct-of-yearly-remaining' },
];

const state = {
  raw: null,        // last full payload from the server
  prevTotal: null,  // previous filtered total, for trend arrows
  months: [],
  tasksTable: null,
};

// ------------------------------------------------------------------ helpers
function accentVar(name) {
  return { blue: '#2563EB', green: '#22C55E', orange: '#F59E0B', red: '#EF4444' }[name] || '#2563EB';
}

function animateCount(el, from, to, suffix = '') {
  const duration = 800;
  const start = performance.now();
  function step(now) {
    const t = Math.min((now - start) / duration, 1);
    const eased = 1 - Math.pow(1 - t, 3);
    const val = from + (to - from) * eased;
    el.textContent = (Number.isInteger(to) ? Math.round(val) : val.toFixed(2)) + suffix;
    if (t < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

function drawSparkline(canvas, data, color) {
  if (!canvas || !data || !data.length) return;
  const ctx = canvas.getContext('2d');
  const w = canvas.width = canvas.clientWidth * 2;
  const h = canvas.height = canvas.clientHeight * 2;
  ctx.clearRect(0, 0, w, h);
  const max = Math.max(...data, 1);
  const min = Math.min(...data, 0);
  const range = max - min || 1;
  const stepX = w / (data.length - 1 || 1);
  ctx.beginPath();
  data.forEach((v, i) => {
    const x = i * stepX;
    const y = h - ((v - min) / range) * (h * 0.8) - h * 0.1;
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = color;
  ctx.lineWidth = 3;
  ctx.lineJoin = 'round';
  ctx.stroke();
  // fill under the line
  ctx.lineTo(w, h);
  ctx.lineTo(0, h);
  ctx.closePath();
  ctx.globalAlpha = 0.12;
  ctx.fillStyle = color;
  ctx.fill();
  ctx.globalAlpha = 1;
}

function quarterMonths(q) {
  return { Q1: ['Jan', 'Feb', 'Mar'], Q2: ['Apr', 'May', 'Jun'], Q3: ['Jul', 'Aug', 'Sep'], Q4: ['Oct', 'Nov', 'Dec'] }[q] || null;
}

// -------------------------------------------------------------- filter menus
function populateFilterOptions(filters) {
  const fill = (id, values) => {
    const sel = document.getElementById(id);
    const current = sel.value;
    sel.innerHTML = sel.options[0].outerHTML; // keep the "All ..." option
    values.forEach((v) => {
      const opt = document.createElement('option');
      opt.value = v; opt.textContent = v;
      sel.appendChild(opt);
    });
    if (values.includes(current)) sel.value = current;
  };
  fill('filterArea', filters.areas);
  fill('filterResponsible', filters.responsibles);
  fill('filterSprint', filters.sprints);
  fill('filterMonth', filters.months);
}

function currentFilters() {
  return {
    area: document.getElementById('filterArea').value,
    responsible: document.getElementById('filterResponsible').value,
    sprint: document.getElementById('filterSprint').value,
    month: document.getElementById('filterMonth').value,
    quarter: document.getElementById('filterQuarter').value,
  };
}

// -------------------------------------------------------------- filter logic
function applyFilters(raw, f) {
  let streams = raw.streams;
  if (f.area) streams = streams.filter((s) => s.area === f.area);
  if (f.responsible) streams = streams.filter((s) => String(s.responsible) === f.responsible);

  let billing = raw.billing;
  if (f.area) billing = billing.filter((b) => b.stream === f.area);
  else if (f.responsible) {
    const areasForResp = new Set(streams.map((s) => s.area));
    billing = billing.filter((b) => areasForResp.has(b.stream));
  }

  let months = raw.filters.months;
  if (f.month) months = [f.month];
  else if (f.quarter) months = quarterMonths(f.quarter) || months;

  let tasks = raw.tasks;
  if (f.area) tasks = tasks.filter((t) => t.stream === f.area);
  if (f.sprint) tasks = tasks.filter((t) => t.sprint === f.sprint);

  let responsiblePerf = raw.responsible_performance;
  if (f.responsible) responsiblePerf = responsiblePerf.filter((p) => String(p.responsible) === f.responsible);
  if (f.area) {
    const respForArea = new Set(streams.map((s) => String(s.responsible)));
    responsiblePerf = responsiblePerf.filter((p) => respForArea.has(String(p.responsible)));
  }

  // recompute "total" from the filtered stream subset so KPI cards + gauge track filters
  const total = streams.reduce((acc, s) => {
    ['yearly_target', 'monthly_target', 'mtd_billed', 'mtd_approved', 'mtd_remaining', 'ytd_approved', 'ytd_billed', 'ytd_remaining']
      .forEach((k) => { acc[k] = (acc[k] || 0) + (s[k] || 0); });
    return acc;
  }, {});

  return { streams, billing, months, tasks, responsiblePerf, total };
}

// ------------------------------------------------------------------- KPI UI
function buildKpiCards() {
  const row = document.getElementById('kpiRow');
  row.innerHTML = KPI_DEFS.map((def) => `
    <div class="col-6 col-xl-3">
      <div class="glass-card kpi-card animate__animated animate__fadeIn" style="--accent:${accentVar(def.accent)}">
        <div class="kpi-top">
          <div class="kpi-icon"><i class="fa-solid ${def.icon}"></i></div>
          <div class="kpi-spark"><canvas id="spark-${def.key}"></canvas></div>
        </div>
        <div class="kpi-label">${def.label}</div>
        <div class="kpi-value"><span id="val-${def.key}">0</span><span class="unit">${def.unit}</span></div>
        <div class="kpi-progress"><div class="kpi-progress-bar" id="bar-${def.key}"></div></div>
        <div class="kpi-foot">
          <span class="kpi-trend" id="trend-${def.key}"><i class="fa-solid fa-minus"></i> --</span>
          <span class="text-secondary-custom" style="font-size:11px;" id="pct-${def.key}">--</span>
        </div>
      </div>
    </div>
  `).join('');
}

function updateKpiCards(view) {
  const total = view.total;
  const monthlySeries = view.months.map((m) => view.billing.reduce((s, b) => s + (b.months[m] || 0), 0));

  KPI_DEFS.forEach((def) => {
    const value = total[def.key] || 0;
    const prev = (state.prevTotal && state.prevTotal[def.key]) || 0;
    const valEl = document.getElementById(`val-${def.key}`);
    animateCount(valEl, prev, value);

    drawSparkline(document.getElementById(`spark-${def.key}`), monthlySeries.length ? monthlySeries : [0, 0, 0], accentVar(def.accent));

    let pct = null;
    if (def.kind === 'pct-of-monthly') pct = total.monthly_target ? (value / total.monthly_target) * 100 : 0;
    if (def.kind === 'pct-of-monthly-remaining') pct = total.monthly_target ? (value / total.monthly_target) * 100 : 0;
    if (def.kind === 'pct-of-yearly') pct = total.yearly_target ? (value / total.yearly_target) * 100 : 0;
    if (def.kind === 'pct-of-yearly-remaining') pct = total.yearly_target ? (value / total.yearly_target) * 100 : 0;
    if (def.kind === 'flat') pct = 100;

    const bar = document.getElementById(`bar-${def.key}`);
    bar.style.width = `${Math.min(Math.max(pct || 0, 0), 100)}%`;
    document.getElementById(`pct-${def.key}`).textContent = pct !== null ? `${pct.toFixed(1)}% of target` : '';

    const trendEl = document.getElementById(`trend-${def.key}`);
    const delta = value - prev;
    if (Math.abs(delta) < 0.01) {
      trendEl.className = 'kpi-trend';
      trendEl.innerHTML = '<i class="fa-solid fa-minus"></i> steady';
    } else if (delta > 0) {
      trendEl.className = 'kpi-trend up';
      trendEl.innerHTML = `<i class="fa-solid fa-arrow-trend-up"></i> +${delta.toFixed(1)}`;
    } else {
      trendEl.className = 'kpi-trend down';
      trendEl.innerHTML = `<i class="fa-solid fa-arrow-trend-down"></i> ${delta.toFixed(1)}`;
    }
  });

  state.prevTotal = total;
}

// -------------------------------------------------------------- insights UI
function renderInsights(insights) {
  const el = document.getElementById('insightsList');
  const positive = insights.filter((i) => i.type !== 'warning');
  el.innerHTML = positive.length
    ? positive.map((i) => `<div class="insight-item"><span class="insight-dot ${i.type}"></span>${i.text}</div>`).join('')
    : '<div class="text-secondary-custom">No insights for the current filter.</div>';
}
function renderRisks(insights) {
  const el = document.getElementById('risksList');
  const risky = insights.filter((i) => i.type === 'warning');
  el.innerHTML = risky.length
    ? risky.map((i) => `<div class="insight-item"><span class="insight-dot warning"></span>${i.text}</div>`).join('')
    : '<div class="text-secondary-custom">No risk flags for the current filter — nice.</div>';
}

// --------------------------------------------------------------- toasts
function showToast(text, level = 'info') {
  const stack = document.getElementById('toastStack');
  const div = document.createElement('div');
  div.className = `toast-item ${level} animate__animated animate__fadeInRight`;
  div.textContent = text;
  stack.appendChild(div);
  setTimeout(() => {
    div.classList.remove('animate__fadeInRight');
    div.classList.add('animate__fadeOutRight');
    setTimeout(() => div.remove(), 500);
  }, 4500);
}

// --------------------------------------------------------------- task table
function initTasksTable() {
  state.tasksTable = $('#tasksTable').DataTable({
    data: [],
    columns: [
      { data: 'id' },
      { data: 'project', render: (d) => d || '<span class="text-secondary-custom">—</span>' },
      { data: 'stream' },
      { data: 'sprint', render: (d) => d || '—' },
      { data: 'status', render: (d) => {
        const cls = (d || '').toLowerCase() === 'approved' ? 'approved' : 'not-approved';
        return `<span class="status-chip ${cls}">${d || 'Unknown'}</span>`;
      } },
      { data: 'days_approved' },
      { data: 'remaining' },
      { data: 'approval_type', render: (d) => d || '—' },
      { data: 'jira', render: (d) => d ? `<a href="${d}" target="_blank" rel="noopener"><i class="fa-solid fa-arrow-up-right-from-square"></i></a>` : '—' },
    ],
    pageLength: 8,
    dom: 'Bfrtip',
    buttons: ['copy', 'csv', 'excel', 'pdf', 'print'],
    order: [[5, 'desc']],
  });
}
function updateTasksTable(tasks) {
  state.tasksTable.clear();
  state.tasksTable.rows.add(tasks);
  state.tasksTable.draw();
}

// --------------------------------------------------------------- render all
function renderView() {
  if (!state.raw) return;
  const f = currentFilters();
  const view = applyFilters(state.raw, f);
  state.months = view.months;

  updateKpiCards(view);
  DashboardCharts.updateExecPerformance(view.streams);
  const yearlyTotal = view.total.yearly_target || 1;
  DashboardCharts.updateGauge(Math.min((view.total.ytd_approved / yearlyTotal) * 100, 100));
  DashboardCharts.updateMonthlyLine(view.billing, view.months);
  DashboardCharts.updateContributionPie(view.streams);
  DashboardCharts.updateApprovedBilled(view.streams);
  DashboardCharts.updateRemainingDonut(view.total);
  DashboardCharts.updateResponsible(view.responsiblePerf);
  DashboardCharts.updateTrendArea(view.billing, view.months);
  DashboardCharts.updateStacked(view.billing, view.months);
  DashboardCharts.renderHeatmap(view.billing, view.months);

  updateTasksTable(view.tasks);

  const activeCount = [f.area, f.responsible, f.sprint, f.month, f.quarter].filter(Boolean).length;
  document.getElementById('filterSummary').textContent = activeCount
    ? `${activeCount} filter${activeCount > 1 ? 's' : ''} active · ${view.streams.length} area(s), ${view.tasks.length} task(s)`
    : `Showing all data · ${view.streams.length} area(s), ${view.tasks.length} task(s)`;
}

// --------------------------------------------------------------- data intake
function onDataUpdate(data, status) {
  const isFirstLoad = state.raw === null;
  state.raw = data;

  populateFilterOptions(data.filters);
  renderInsights(data.insights);
  renderRisks(data.insights);

  document.getElementById('sourceFileName').textContent = data.meta.source_file;
  document.getElementById('footerFileName').textContent = data.meta.source_file;
  const dt = new Date(data.meta.generated_at);
  document.getElementById('sidebarLastUpdated').textContent = `Updated ${dt.toLocaleTimeString()}`;

  renderView();

  if (!isFirstLoad) {
    showToast('Workbook updated — dashboard refreshed.', 'success');
  }
}

// ---------------------------------------------------------------- chrome UI
function setupTheme() {
  const saved = localStorage.getItem('nbp-theme') || 'dark';
  document.documentElement.setAttribute('data-theme', saved);
  document.getElementById('themeToggle').addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme');
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    localStorage.setItem('nbp-theme', next);
    setTimeout(renderView, 50); // repaint chart colors against new theme
  });
}

function setupSidebarNav() {
  document.querySelectorAll('.sidebar .nav-link[data-target]').forEach((link) => {
    link.addEventListener('click', () => {
      document.querySelectorAll('.sidebar .nav-link').forEach((l) => l.classList.remove('active'));
      link.classList.add('active');
      const target = document.getElementById(link.dataset.target);
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      document.getElementById('sidebar').classList.remove('open');
      document.getElementById('sidebarBackdrop').classList.remove('show');
    });
  });
  document.getElementById('navExport').addEventListener('click', () => {
    document.getElementById('section-reports').scrollIntoView({ behavior: 'smooth' });
    showToast('Use the CSV / Excel / PDF / Print buttons above the table to export.', 'info');
  });
  document.getElementById('navSettings').addEventListener('click', () => {
    showToast('Theme, filters, and refresh settings are available from the top bar.', 'info');
  });

  const toggle = document.getElementById('sidebarToggle');
  const sidebar = document.getElementById('sidebar');
  const backdrop = document.getElementById('sidebarBackdrop');
  toggle.addEventListener('click', () => { sidebar.classList.toggle('open'); backdrop.classList.toggle('show'); });
  backdrop.addEventListener('click', () => { sidebar.classList.remove('open'); backdrop.classList.remove('show'); });
}

function setupFilters() {
  ['filterArea', 'filterResponsible', 'filterSprint', 'filterMonth', 'filterQuarter'].forEach((id) => {
    document.getElementById(id).addEventListener('change', renderView);
  });
  document.getElementById('filterReset').addEventListener('click', () => {
    ['filterArea', 'filterResponsible', 'filterSprint', 'filterMonth', 'filterQuarter'].forEach((id) => {
      document.getElementById(id).value = '';
    });
    renderView();
  });
}

function setupTopbarClock() {
  function tick() {
    const now = new Date();
    document.getElementById('topbarDate').textContent =
      now.toLocaleDateString(undefined, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' }) +
      ' · ' + now.toLocaleTimeString();
  }
  tick();
  setInterval(tick, 1000);
}

function setupRefreshButton() {
  document.getElementById('refreshBtn').addEventListener('click', async (e) => {
    const icon = e.currentTarget.querySelector('i');
    icon.classList.add('fa-spin');
    await DashboardAPI.forceReload();
    await DashboardAPI.pollOnce({ initial: true });
    icon.classList.remove('fa-spin');
  });
}

function setupUploadButton() {
  const uploadBtn = document.getElementById('uploadBtn');
  const uploadInput = document.getElementById('uploadInput');

  uploadBtn.addEventListener('click', () => uploadInput.click());
  uploadInput.addEventListener('change', async (event) => {
    const file = event.target.files[0];
    if (!file) return;
    if (!file.name.match(/\.(xlsx|xlsm|xls)$/i)) {
      showToast('Please select a valid Excel workbook (.xlsx, .xlsm, .xls).', 'danger');
      uploadInput.value = '';
      return;
    }

    showToast('Uploading workbook...', 'info');
    try {
      const result = await DashboardAPI.uploadWorkbook(file);
      if (!result.success) {
        throw new Error(result.error || 'Upload failed');
      }
      await DashboardAPI.pollOnce({ initial: true });
      showToast(`Workbook uploaded: ${result.file}`, 'success');
    } catch (err) {
      showToast(`Upload failed: ${err.message}`, 'danger');
    } finally {
      uploadInput.value = '';
    }
  });
}

// ------------------------------------------------------------------- boot
document.addEventListener('DOMContentLoaded', () => {
  setupTheme();
  setupSidebarNav();
  setupFilters();
  setupTopbarClock();
  setupRefreshButton();
  setupUploadButton();

  buildKpiCards();
  DashboardCharts.initAll();
  initTasksTable();

  DashboardAPI.onUpdate(onDataUpdate);
  DashboardAPI.startPolling();
});
