/**
 * charts.js
 * Creates and updates every Chart.js instance + the custom heatmap and gauge.
 * All functions are idempotent: call update*() as many times as you like with
 * fresh view-model data and the charts animate to the new values in place
 * (no destroy/recreate), which is what makes the "live without refresh" feel work.
 */
const DashboardCharts = (() => {
  const PALETTE = {
    blue: '#2563EB', green: '#22C55E', orange: '#F59E0B', red: '#EF4444',
    slate: '#64748B', purple: '#8B5CF6', teal: '#14B8A6', pink: '#EC4899',
  };
  const STREAM_COLORS = [PALETTE.blue, PALETTE.green, PALETTE.orange, PALETTE.purple, PALETTE.teal, PALETTE.pink, PALETTE.red];

  let charts = {};

  function textColor() {
    return getComputedStyle(document.documentElement).getPropertyValue('--text-secondary').trim() || '#94A3B8';
  }
  function gridColor() {
    return document.documentElement.getAttribute('data-theme') === 'light'
      ? 'rgba(15,23,42,0.06)' : 'rgba(148,163,184,0.10)';
  }

  function baseOptions(extra = {}) {
    return Object.assign({
      responsive: true,
      maintainAspectRatio: false,
      animation: { duration: 700, easing: 'easeOutQuart' },
      plugins: {
        legend: { labels: { color: textColor(), boxWidth: 10, font: { size: 11 } } },
        tooltip: { backgroundColor: '#0F172A', titleColor: '#fff', bodyColor: '#E2E8F0', padding: 10, cornerRadius: 8 },
      },
      scales: {},
    }, extra);
  }

  function axisDefaults() {
    return {
      x: { ticks: { color: textColor(), font: { size: 10.5 } }, grid: { color: gridColor() } },
      y: { ticks: { color: textColor(), font: { size: 10.5 } }, grid: { color: gridColor() }, beginAtZero: true },
    };
  }

  // -------------------------------------------------------------------- init
  function initAll() {
    const $ = (id) => document.getElementById(id);

    charts.execPerf = new Chart($('chartExecPerformance'), {
      type: 'bar',
      data: { labels: [], datasets: [{ label: 'YTD Approved (days)', data: [], backgroundColor: PALETTE.blue, borderRadius: 6, maxBarThickness: 26 }] },
      options: baseOptions({ indexAxis: 'y', scales: axisDefaults(), plugins: { legend: { display: false } } }),
    });

    charts.gauge = new Chart($('chartGauge'), {
      type: 'doughnut',
      data: { labels: ['Achieved', 'Remaining'], datasets: [{ data: [0, 100], backgroundColor: [PALETTE.green, 'rgba(148,163,184,0.15)'], borderWidth: 0 }] },
      options: { responsive: true, maintainAspectRatio: false, circumference: 180, rotation: 270, cutout: '75%', plugins: { legend: { display: false }, tooltip: { enabled: false } } },
    });

    charts.monthlyLine = new Chart($('chartMonthlyLine'), {
      type: 'line',
      data: { labels: [], datasets: [] },
      options: baseOptions({ scales: axisDefaults() }),
    });

    charts.contributionPie = new Chart($('chartContributionPie'), {
      type: 'pie',
      data: { labels: [], datasets: [{ data: [], backgroundColor: STREAM_COLORS, borderWidth: 0 }] },
      options: baseOptions({ scales: {} , plugins: { legend: { position: 'bottom', labels: { color: textColor(), boxWidth: 10, font: { size: 10.5 } } } } }),
    });

    charts.approvedBilled = new Chart($('chartApprovedBilled'), {
      type: 'bar',
      data: { labels: [], datasets: [
        { label: 'Approved', data: [], backgroundColor: PALETTE.blue, borderRadius: 6 },
        { label: 'Billed', data: [], backgroundColor: PALETTE.green, borderRadius: 6 },
      ] },
      options: baseOptions({ scales: axisDefaults() }),
    });

    charts.remainingDonut = new Chart($('chartRemainingDonut'), {
      type: 'doughnut',
      data: { labels: ['Completed', 'Remaining'], datasets: [{ data: [0, 100], backgroundColor: [PALETTE.blue, 'rgba(148,163,184,0.15)'], borderWidth: 0 }] },
      options: baseOptions({ scales: {}, cutout: '68%', plugins: { legend: { position: 'bottom', labels: { color: textColor(), boxWidth: 10, font: { size: 10.5 } } } } }),
    });

    charts.responsible = new Chart($('chartResponsible'), {
      type: 'bar',
      data: { labels: [], datasets: [{ label: 'YTD Approved', data: [], backgroundColor: PALETTE.purple, borderRadius: 6 }] },
      options: baseOptions({ scales: axisDefaults(), plugins: { legend: { display: false } } }),
    });

    charts.trendArea = new Chart($('chartTrendArea'), {
      type: 'line',
      data: { labels: [], datasets: [{ label: 'Cumulative billed (days)', data: [], borderColor: PALETTE.teal, backgroundColor: 'rgba(20,184,166,0.18)', fill: true, tension: 0.35, pointRadius: 0 }] },
      options: baseOptions({ scales: axisDefaults() }),
    });

    charts.stacked = new Chart($('chartStacked'), {
      type: 'bar',
      data: { labels: [], datasets: [] },
      options: baseOptions({ scales: {
        x: { stacked: true, ticks: { color: textColor(), font: { size: 10.5 } }, grid: { display: false } },
        y: { stacked: true, ticks: { color: textColor(), font: { size: 10.5 } }, grid: { color: gridColor() }, beginAtZero: true },
      } }),
    });
  }

  // ------------------------------------------------------------------ update
  function updateExecPerformance(streams) {
    charts.execPerf.data.labels = streams.map((s) => s.area);
    charts.execPerf.data.datasets[0].data = streams.map((s) => s.ytd_approved);
    charts.execPerf.update();
  }

  function updateGauge(pct) {
    charts.gauge.data.datasets[0].data = [pct, Math.max(0, 100 - pct)];
    charts.gauge.update();
    document.getElementById('gaugeValueText').textContent = `${pct.toFixed(1)}%`;
  }

  function updateMonthlyLine(billing, months) {
    charts.monthlyLine.data.labels = months;
    charts.monthlyLine.data.datasets = billing.map((b, i) => ({
      label: b.stream,
      data: months.map((m) => b.months[m] || 0),
      borderColor: STREAM_COLORS[i % STREAM_COLORS.length],
      backgroundColor: STREAM_COLORS[i % STREAM_COLORS.length],
      tension: 0.35,
      pointRadius: 2,
      borderWidth: 2,
    }));
    charts.monthlyLine.update();
  }

  function updateContributionPie(streams) {
    charts.contributionPie.data.labels = streams.map((s) => s.area);
    charts.contributionPie.data.datasets[0].data = streams.map((s) => s.ytd_approved);
    charts.contributionPie.update();
  }

  function updateApprovedBilled(streams) {
    charts.approvedBilled.data.labels = streams.map((s) => s.area);
    charts.approvedBilled.data.datasets[0].data = streams.map((s) => s.ytd_approved);
    charts.approvedBilled.data.datasets[1].data = streams.map((s) => s.ytd_billed);
    charts.approvedBilled.update();
  }

  function updateRemainingDonut(total) {
    const target = total.yearly_target || 1;
    const achieved = Math.min(total.ytd_approved || 0, target);
    const remaining = Math.max(target - achieved, 0);
    charts.remainingDonut.data.datasets[0].data = [achieved, remaining];
    charts.remainingDonut.update();
  }

  function updateResponsible(perf) {
    charts.responsible.data.labels = perf.map((p) => p.responsible);
    charts.responsible.data.datasets[0].data = perf.map((p) => p.ytd_approved);
    charts.responsible.update();
  }

  function updateTrendArea(billing, months) {
    let running = 0;
    const totals = months.map((m) => billing.reduce((sum, b) => sum + (b.months[m] || 0), 0));
    const cumulative = totals.map((v) => (running += v));
    charts.trendArea.data.labels = months;
    charts.trendArea.data.datasets[0].data = cumulative;
    charts.trendArea.update();
  }

  function updateStacked(billing, months) {
    charts.stacked.data.labels = months;
    charts.stacked.data.datasets = billing.map((b, i) => ({
      label: b.stream,
      data: months.map((m) => b.months[m] || 0),
      backgroundColor: STREAM_COLORS[i % STREAM_COLORS.length],
      borderRadius: 4,
    }));
    charts.stacked.update();
  }

  function heatColor(value, max) {
    if (!max || value <= 0) return 'rgba(148,163,184,0.10)';
    const ratio = Math.min(value / max, 1);
    // interpolate slate -> blue -> green for intensity
    const r = Math.round(37 + (34 - 37) * ratio);
    const g = Math.round(99 + (197 - 99) * ratio);
    const b = Math.round(235 + (94 - 235) * ratio);
    return `rgba(${r},${g},${b},${0.25 + ratio * 0.65})`;
  }

  function renderHeatmap(billing, months) {
    const container = document.getElementById('heatmapContainer');
    if (!billing.length) { container.innerHTML = '<div class="text-secondary-custom p-3">No data for current filters.</div>'; return; }
    let max = 0;
    billing.forEach((b) => months.forEach((m) => { max = Math.max(max, b.months[m] || 0); }));

    let html = '<table class="heatmap-table"><thead><tr><th></th>';
    months.forEach((m) => { html += `<th>${m}</th>`; });
    html += '</tr></thead><tbody>';
    billing.forEach((b) => {
      html += `<tr><td class="heatmap-row-label">${b.stream}</td>`;
      months.forEach((m) => {
        const v = b.months[m] || 0;
        html += `<td><div class="heatmap-cell" style="background:${heatColor(v, max)}" title="${b.stream} · ${m}: ${v}d">${v ? v : ''}</div></td>`;
      });
      html += '</tr>';
    });
    html += '</tbody></table>';
    container.innerHTML = html;
  }

  return {
    initAll,
    updateExecPerformance, updateGauge, updateMonthlyLine, updateContributionPie,
    updateApprovedBilled, updateRemainingDonut, updateResponsible, updateTrendArea,
    updateStacked, renderHeatmap,
  };
})();
