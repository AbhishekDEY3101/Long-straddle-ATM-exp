'use strict';

// ── Chart instances ───────────────────────────────────────────
let equityChart = null;
let exitChart   = null;
let monthlyChart = null;
let tradeData   = [];

// ── Bootstrap tooltips ───────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(el => {
    new bootstrap.Tooltip(el, { trigger: 'hover' });
  });
  setupDropZone('spotDropZone', 'spot_file', 'spotFileName');
  setupDropZone('optDropZone',  'options_file', 'optFileName');
  document.getElementById('backtestForm').addEventListener('submit', runBacktest);
  document.getElementById('loadSampleBtn').addEventListener('click', loadSample);
  document.getElementById('exportBtn').addEventListener('click', exportCSV);
});

// ── Drop zones ────────────────────────────────────────────────
function setupDropZone(zoneId, inputId, badgeId) {
  const zone  = document.getElementById(zoneId);
  const input = document.getElementById(inputId);
  const badge = document.getElementById(badgeId);

  zone.addEventListener('click', () => input.click());
  zone.addEventListener('dragover', e => { e.preventDefault(); zone.classList.add('drag-over'); });
  zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
  zone.addEventListener('drop', e => {
    e.preventDefault();
    zone.classList.remove('drag-over');
    if (e.dataTransfer.files.length) setFile(input, e.dataTransfer.files[0], zone, badge);
  });
  input.addEventListener('change', () => {
    if (input.files.length) setFile(input, input.files[0], zone, badge);
  });
}

function setFile(input, file, zone, badge) {
  const dt = new DataTransfer();
  dt.items.add(file);
  input.files = dt.files;
  zone.classList.add('has-file');
  badge.textContent = `✓ ${file.name} (${(file.size/1024).toFixed(1)} KB)`;
  badge.classList.remove('d-none');
}

// ── Sample data ───────────────────────────────────────────────
async function loadSample() {
  const btn = document.getElementById('loadSampleBtn');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Loading…';
  try {
    const resp = await fetch('/api/sample-data');
    const data = await resp.json();

    // Store content and create pseudo-files
    injectSampleFile('spot_file', 'spotDropZone', 'spotFileName', data.spot_csv, 'nifty_5min_sample.csv');
    injectSampleFile('options_file', 'optDropZone', 'optFileName', data.options_csv, 'nifty_options_sample.csv');
    document.getElementById('expiry_dates').value = data.expiry_dates;
  } catch(e) {
    alert('Failed to load sample data: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.innerHTML = '<i class="bi bi-lightning-charge me-1"></i> Load Sample Data';
  }
}

function injectSampleFile(inputId, zoneId, badgeId, csvContent, filename) {
  const blob = new Blob([csvContent], { type: 'text/csv' });
  const file = new File([blob], filename, { type: 'text/csv' });
  const input = document.getElementById(inputId);
  const dt = new DataTransfer();
  dt.items.add(file);
  input.files = dt.files;
  const zone  = document.getElementById(zoneId);
  const badge = document.getElementById(badgeId);
  zone.classList.add('has-file');
  badge.textContent = `✓ ${filename} (sample)`;
  badge.classList.remove('d-none');
}

// ── Run backtest ──────────────────────────────────────────────
async function runBacktest(e) {
  e.preventDefault();
  showState('loading');

  const form = document.getElementById('backtestForm');
  const formData = new FormData(form);

  try {
    const resp = await fetch('/api/run', { method: 'POST', body: formData });
    const data = await resp.json();
    if (!resp.ok || data.error) {
      showError(data.error, data.traceback);
      return;
    }
    renderResults(data);
  } catch(err) {
    showError('Network error: ' + err.message);
  }
}

// ── Render ────────────────────────────────────────────────────
function renderResults(data) {
  const m = data.metrics;
  tradeData = data.trades;

  // Metrics
  document.getElementById('mTrades').textContent   = m.total_trades;
  document.getElementById('mWinRate').textContent  = m.win_rate + '%';
  setColored('mPnl', m.total_pnl, fmt(m.total_pnl));
  setColored('mRoC', m.return_on_capital, m.return_on_capital + '%');
  document.getElementById('mPF').textContent       = m.profit_factor !== null ? m.profit_factor : '∞';
  document.getElementById('mDD').textContent       = fmt(m.max_drawdown);
  document.getElementById('mAvgWin').textContent   = fmt(m.avg_win);
  document.getElementById('mAvgLoss').textContent  = fmt(m.avg_loss);

  renderEquityChart(data.equity_curve);
  renderExitChart(m.exit_reasons);
  renderMonthlyChart(data.monthly_pnl);
  renderTradeTable(data.trades);

  showState('results');
}

function setColored(id, val, text) {
  const el = document.getElementById(id);
  el.textContent = text;
  el.className = 'metric-value ' + (val >= 0 ? 'text-success' : 'text-danger');
}

function fmt(v) {
  if (v === null || v === undefined) return '—';
  return '₹' + Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 });
}

// ── Charts ────────────────────────────────────────────────────
const CHART_DEFAULTS = {
  animation: false,
  plugins: { legend: { labels: { color: '#8b949e', font: { size: 11 } } } },
  scales: {
    x: { ticks: { color: '#8b949e', font: { size: 10 }, maxTicksLimit: 12 },
         grid: { color: 'rgba(255,255,255,.05)' } },
    y: { ticks: { color: '#8b949e', font: { size: 10 } },
         grid: { color: 'rgba(255,255,255,.05)' } },
  },
};

function renderEquityChart({ labels, values }) {
  const ctx = document.getElementById('equityChart').getContext('2d');
  if (equityChart) equityChart.destroy();
  const colors = values.map(v => v >= 0 ? 'rgba(63,185,80,.9)' : 'rgba(248,81,73,.9)');
  equityChart = new Chart(ctx, {
    type: 'line',
    data: {
      labels,
      datasets: [{
        label: 'Cumulative P&L (₹)',
        data: values,
        borderColor: '#3fb950',
        backgroundColor: 'rgba(63,185,80,.08)',
        borderWidth: 2,
        pointRadius: values.length > 50 ? 0 : 3,
        fill: true,
        tension: 0.3,
      }],
    },
    options: {
      ...CHART_DEFAULTS,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        ...CHART_DEFAULTS.plugins,
        tooltip: {
          callbacks: {
            label: ctx => ' ₹' + Number(ctx.parsed.y).toLocaleString('en-IN', { maximumFractionDigits: 0 }),
          }
        }
      }
    },
  });
}

function renderExitChart(reasons) {
  const ctx = document.getElementById('exitChart').getContext('2d');
  if (exitChart) exitChart.destroy();
  const labels = Object.keys(reasons);
  const values = Object.values(reasons);
  const palette = ['#3fb950','#f85149','#58a6ff','#d29922','#8b949e'];
  exitChart = new Chart(ctx, {
    type: 'doughnut',
    data: {
      labels,
      datasets: [{ data: values, backgroundColor: palette, borderWidth: 2, borderColor: '#161b22' }],
    },
    options: {
      animation: false,
      plugins: {
        legend: { position: 'bottom', labels: { color: '#8b949e', font: { size: 10 }, padding: 8 } },
      },
    },
  });
}

function renderMonthlyChart({ labels, values }) {
  const ctx = document.getElementById('monthlyChart').getContext('2d');
  if (monthlyChart) monthlyChart.destroy();
  const colors = values.map(v => v >= 0 ? 'rgba(63,185,80,.7)' : 'rgba(248,81,73,.7)');
  monthlyChart = new Chart(ctx, {
    type: 'bar',
    data: {
      labels,
      datasets: [{ label: 'Monthly P&L (₹)', data: values, backgroundColor: colors, borderRadius: 3 }],
    },
    options: {
      ...CHART_DEFAULTS,
      plugins: {
        ...CHART_DEFAULTS.plugins,
        tooltip: {
          callbacks: {
            label: ctx => ' ₹' + Number(ctx.parsed.y).toLocaleString('en-IN', { maximumFractionDigits: 0 }),
          }
        }
      }
    },
  });
}

// ── Trade table ───────────────────────────────────────────────
function renderTradeTable(trades) {
  const tbody = document.getElementById('tradeTableBody');
  tbody.innerHTML = '';
  trades.forEach((t, i) => {
    const pnl = t.pnl;
    const pnlClass = pnl >= 0 ? 'text-success' : 'text-danger';
    const reason = t.exit_reason || '';
    tbody.insertAdjacentHTML('beforeend', `
      <tr>
        <td class="text-muted">${i + 1}</td>
        <td>${t.entry_time || '—'}</td>
        <td>${t.exit_time || '—'}</td>
        <td>${t.strike}</td>
        <td>${t.entry_prem}</td>
        <td>${t.exit_prem !== null ? t.exit_prem : '—'}</td>
        <td>${t.duration_min}</td>
        <td><span class="badge-reason reason-${reason}">${reason.replace('_', ' ')}</span></td>
        <td class="${pnlClass} fw-bold">${fmt(pnl)}</td>
      </tr>`);
  });
}

// ── Export CSV ────────────────────────────────────────────────
function exportCSV() {
  if (!tradeData.length) return;
  const headers = Object.keys(tradeData[0]);
  const rows = tradeData.map(t => headers.map(h => JSON.stringify(t[h] ?? '')).join(','));
  const csv = [headers.join(','), ...rows].join('\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
  a.download = 'straddle_trades.csv';
  a.click();
}

// ── UI state ──────────────────────────────────────────────────
function showState(state) {
  document.getElementById('idleState').classList.add('d-none');
  document.getElementById('loadingState').classList.add('d-none');
  document.getElementById('resultsSection').classList.add('d-none');
  document.getElementById('errorAlert').classList.add('d-none');

  const btn = document.getElementById('runBtn');
  if (state === 'loading') {
    document.getElementById('loadingState').classList.remove('d-none');
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Running…';
  } else if (state === 'results') {
    document.getElementById('resultsSection').classList.remove('d-none');
    btn.disabled = false;
    btn.innerHTML = '<i class="bi bi-play-fill me-1"></i> Run Backtest';
  } else {
    document.getElementById('idleState').classList.remove('d-none');
    btn.disabled = false;
    btn.innerHTML = '<i class="bi bi-play-fill me-1"></i> Run Backtest';
  }
}

function showError(msg, tb) {
  document.getElementById('idleState').classList.add('d-none');
  document.getElementById('loadingState').classList.add('d-none');
  document.getElementById('resultsSection').classList.add('d-none');
  const alert = document.getElementById('errorAlert');
  alert.classList.remove('d-none');
  document.getElementById('errorMsg').textContent = msg;
  const details = document.getElementById('errorDetails');
  const tbEl    = document.getElementById('errorTraceback');
  if (tb) {
    details.style.display = '';
    tbEl.textContent = tb;
  } else {
    details.style.display = 'none';
  }
  const btn = document.getElementById('runBtn');
  btn.disabled = false;
  btn.innerHTML = '<i class="bi bi-play-fill me-1"></i> Run Backtest';
}
