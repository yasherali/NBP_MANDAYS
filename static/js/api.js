/**
 * api.js
 * Handles all communication with the Flask backend:
 *  - polls /api/status every few seconds to detect a new workbook version
 *  - fetches /api/data (full payload) only when the version actually changes
 *  - exposes a tiny pub/sub so dashboard.js can react to fresh data
 */
const DashboardAPI = (() => {
  let lastVersion = null;
  const listeners = [];
  const POLL_INTERVAL_MS = 4000;

  async function fetchStatus() {
    const res = await fetch('/api/status', { cache: 'no-store' });
    if (!res.ok) throw new Error('status endpoint failed');
    return res.json();
  }

  async function fetchData() {
    const res = await fetch('/api/data', { cache: 'no-store' });
    if (!res.ok) throw new Error('data endpoint failed');
    return res.json();
  }

  async function forceReload() {
    const res = await fetch('/api/reload', { method: 'POST' });
    return res.json();
  }

  async function uploadWorkbook(file) {
    const form = new FormData();
    form.append('file', file);
    const res = await fetch('/api/upload', { method: 'POST', body: form });
    return res.json();
  }

  function onUpdate(cb) {
    listeners.push(cb);
  }

  function emit(data, status) {
    listeners.forEach((cb) => cb(data, status));
  }

  async function pollOnce({ initial = false } = {}) {
    try {
      const status = await fetchStatus();
      if (initial || status.version !== lastVersion) {
        lastVersion = status.version;
        const data = await fetchData();
        emit(data, status);
      }
      return status;
    } catch (err) {
      console.error('Dashboard polling error:', err);
      return null;
    }
  }

  function startPolling() {
    pollOnce({ initial: true });
    setInterval(() => pollOnce(), POLL_INTERVAL_MS);
  }

  return { startPolling, onUpdate, forceReload, uploadWorkbook, pollOnce };
})();
