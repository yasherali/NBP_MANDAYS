"""
app.py
------
NBP Mandays Executive Dashboard - Flask backend.

Run with:
    python app.py

Then open http://127.0.0.1:5000 in your browser. Keep the Excel workbook
(dashboard.xlsx, or the file set via XLSX_PATH) open in Excel / LibreOffice
and edit it - every time you save, the dashboard updates within a few
seconds without a page refresh.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory, session, redirect, url_for
import yaml

from services.sharepoint import ensure_local_workbook, is_sharepoint_configured
from services.watcher import DataStore, start_polling_fallback, start_sharepoint_sync, start_watcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("app")

BASE_DIR = Path(__file__).resolve().parent
XLSX_PATH = Path(os.environ.get("XLSX_PATH", BASE_DIR / "dashboard.xlsx"))

app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = os.environ.get("FLASK_SECRET", "dev-secret-change-me")

if is_sharepoint_configured():
    logger.info("SharePoint configured - fetching initial workbook copy before startup.")
    ensure_local_workbook(XLSX_PATH)

store = DataStore(XLSX_PATH)


@app.route("/")
def index():
    if not session.get("logged_in"):
        return redirect(url_for('login'))
    return render_template("index.html")


@app.route("/api/data")
def api_data():
    """Full dashboard payload: KPIs, streams, billing, tasks, insights, notifications."""
    if not session.get("logged_in"):
        return jsonify({"error": "unauthorized"}), 401
    return jsonify(store.data)


@app.route("/api/status")
def api_status():
    """Lightweight endpoint the frontend polls to detect whether the workbook changed."""
    if not session.get("logged_in"):
        return jsonify({"error": "unauthorized"}), 401
    return jsonify(store.status)


@app.route("/api/reload", methods=["POST"])
def api_reload():
    """
    Manual refresh trigger (the 'Refresh now' button in the UI).

    Unlike the automatic local file watcher/poller (which only re-parses
    whatever is already on disk), a manual click here should feel like
    "get me the latest from SharePoint right now" - so if SharePoint is
    configured we force a fresh download before re-parsing, rather than
    waiting for the next periodic sync interval (default every 2 minutes).
    """
    if not session.get("logged_in"):
        return jsonify({"error": "unauthorized"}), 401
    if is_sharepoint_configured():
        try:
            ensure_local_workbook(XLSX_PATH)
        except Exception:  # noqa: BLE001
            logger.exception("Manual refresh: SharePoint download failed, falling back to local cache.")
    store.reload()
    return jsonify(store.status)


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(app.static_folder, "images/favicon.ico") if \
        (Path(app.static_folder) / "images/favicon.ico").exists() else ("", 204)


def _load_pin_from_file() -> str:
    pin_file = Path(os.environ.get('PIN_FILE', BASE_DIR / 'pin.yml'))
    try:
        if pin_file.exists():
            data = yaml.safe_load(pin_file.read_text()) or {}
            return str(data.get('pin', '') or '')
    except Exception:
        logger.exception('Failed to read PIN file')
    # fallback to environment variable
    return str(os.environ.get('PIN', ''))


@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        pin = (request.form.get('pin') or '').strip()
        expected = _load_pin_from_file()
        if pin and expected and pin == expected:
            session['logged_in'] = True
            return redirect(url_for('index'))
        error = 'Invalid PIN'
    return render_template('login.html', error=error)


@app.route('/logout')
def logout():
    session.pop('logged_in', None)
    return redirect(url_for('login'))


if __name__ == "__main__":
    if not XLSX_PATH.exists() and not is_sharepoint_configured():
        logger.warning("Workbook not found at %s - the dashboard will show empty data until it exists.", XLSX_PATH)

    start_watcher(store)
    start_polling_fallback(store, interval=3.0)

    # Automatic periodic SharePoint sync is OFF by default: refreshing now
    # happens only when the user clicks "Refresh" (see /api/reload), which
    # also avoids hitting Microsoft Graph's throttling limits from constant
    # background polling. Set SHAREPOINT_AUTO_SYNC_ENABLED=1 to re-enable a
    # periodic background pull (interval via SHAREPOINT_SYNC_INTERVAL_SECONDS,
    # default 120s) if you want that behavior back in the future.
    if os.environ.get("SHAREPOINT_AUTO_SYNC_ENABLED", "0") == "1":
        start_sharepoint_sync(store, interval=float(os.environ.get("SHAREPOINT_SYNC_INTERVAL_SECONDS", 120)))

    port = int(os.environ.get("PORT", 5000))
    logger.info("Starting NBP Executive Dashboard on http://127.0.0.1:%s", port)

    try:
        from waitress import serve
        logger.info("Serving via waitress (production-grade, multi-threaded WSGI server).")
        serve(app, host="0.0.0.0", port=port, threads=8)
    except ImportError:
        logger.warning(
            "waitress is not installed (pip install waitress) - falling back to "
            "Flask's built-in dev server. This works but is less robust under "
            "concurrent requests, especially on Windows."
        )
        debug = os.environ.get("FLASK_DEBUG", "0") == "1"
        # use_reloader=False: the reloader would spawn a second process and
        # duplicate the file watcher / background threads.
        app.run(host="0.0.0.0", port=port, debug=debug, use_reloader=False, threaded=True)