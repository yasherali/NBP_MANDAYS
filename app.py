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

from services.watcher import DataStore, start_polling_fallback, start_watcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("app")

BASE_DIR = Path(__file__).resolve().parent
XLSX_PATH = Path(os.environ.get("XLSX_PATH", BASE_DIR / "dashboard.xlsx"))

app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = os.environ.get("FLASK_SECRET", "dev-secret-change-me")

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


def _allowed_file(filename: str) -> bool:
    allowed = {".xlsx", ".xlsm", ".xls"}
    return Path(filename).suffix.lower() in allowed


@app.route("/api/reload", methods=["POST"])
def api_reload():
    """Manual refresh trigger (e.g. a 'Refresh now' button in the UI)."""
    if not session.get("logged_in"):
        return jsonify({"error": "unauthorized"}), 401
    store.reload()
    return jsonify(store.status)


@app.route("/api/upload", methods=["POST"])
def api_upload():
    """Upload a replacement workbook and reload the dashboard immediately."""
    if not session.get("logged_in"):
        return jsonify({"success": False, "error": "unauthorized"}), 401

    if "file" not in request.files:
        return jsonify({"success": False, "error": "No file uploaded."}), 400

    upload = request.files["file"]
    if upload.filename == "" or not _allowed_file(upload.filename):
        return jsonify({"success": False, "error": "Please upload a valid Excel file (.xlsx, .xlsm, .xls)."}), 400

    target_path = XLSX_PATH
    temp_path = target_path.parent / f"{target_path.name}.upload.tmp"
    try:
        upload.save(str(temp_path))
        os.replace(str(temp_path), str(target_path))
        store.reload()
        return jsonify({"success": True, "file": target_path.name, "version": store.status["version"]})
    except Exception as exc:
        logger.exception("Failed to save uploaded workbook")
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        return jsonify({"success": False, "error": str(exc)}), 500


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
    if not XLSX_PATH.exists():
        logger.warning("Workbook not found at %s - the dashboard will show empty data until it exists.", XLSX_PATH)

    start_watcher(store)
    start_polling_fallback(store, interval=3.0)

    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "1") == "1"
    logger.info("Starting NBP Executive Dashboard on http://127.0.0.1:%s", port)
    # use_reloader=False: the reloader would spawn a second process and duplicate
    # the file watcher / background threads.
    app.run(host="0.0.0.0", port=port, debug=debug, use_reloader=False)
