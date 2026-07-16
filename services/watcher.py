"""
watcher.py
----------
Watches the Excel workbook on disk and reloads it into a shared, thread-safe
in-memory store whenever it changes (i.e. whenever the user hits Ctrl+S in
Excel). The frontend polls GET /api/status every few seconds; when `version`
increases it knows to fetch GET /api/data again. This avoids re-parsing the
workbook on every single frontend poll.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from services.excel_reader import load_workbook_data

logger = logging.getLogger("watcher")


class DataStore:
    """Thread-safe holder for the latest parsed workbook data + a version counter."""

    def __init__(self, xlsx_path: str | Path):
        self.xlsx_path = Path(xlsx_path)
        self._lock = threading.Lock()
        self._data: dict = {}
        self._version = 0
        self._last_updated = None
        self._last_error = None
        self.reload()

    def reload(self):
        try:
            data = load_workbook_data(self.xlsx_path)
            with self._lock:
                self._data = data
                self._version += 1
                self._last_updated = data["meta"]["generated_at"]
                self._last_error = None
            logger.info("Workbook reloaded (version %s)", self._version)
        except Exception as exc:  # noqa: BLE001 - surface any parse error to the API
            logger.exception("Failed to reload workbook")
            with self._lock:
                self._last_error = str(exc)

    @property
    def data(self) -> dict:
        with self._lock:
            return self._data

    @property
    def status(self) -> dict:
        with self._lock:
            return {
                "version": self._version,
                "last_updated": self._last_updated,
                "error": self._last_error,
                "file": self.xlsx_path.name,
            }


class _ExcelChangeHandler(FileSystemEventHandler):
    """Debounced handler: Excel writes a file several times per save (temp files,
    lock files, etc.) so we wait briefly and reload once."""

    def __init__(self, store: DataStore, target_filename: str, debounce_seconds: float = 1.0):
        self.store = store
        self.target_filename = target_filename
        self.debounce_seconds = debounce_seconds
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def _debounced_reload(self):
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.debounce_seconds, self.store.reload)
            self._timer.daemon = True
            self._timer.start()

    def on_modified(self, event):
        if Path(event.src_path).name == self.target_filename:
            self._debounced_reload()

    def on_created(self, event):
        if Path(event.src_path).name == self.target_filename:
            self._debounced_reload()

    def on_moved(self, event):
        # Excel / some editors save via a temp file then rename it into place
        if Path(getattr(event, "dest_path", "")).name == self.target_filename:
            self._debounced_reload()


def start_watcher(store: DataStore) -> Observer:
    handler = _ExcelChangeHandler(store, store.xlsx_path.name)
    observer = Observer()
    observer.schedule(handler, str(store.xlsx_path.parent), recursive=False)
    observer.daemon = True
    observer.start()
    logger.info("Watching %s for changes...", store.xlsx_path)
    return observer


def start_polling_fallback(store: DataStore, interval: float = 3.0) -> threading.Thread:
    """
    Some environments (certain network drives, Docker volume mounts, WSL <-> Windows
    paths) don't reliably deliver filesystem events to watchdog. As a safety net we
    also poll the file's mtime on a background thread; this is cheap (just an mtime
    stat) and guarantees updates are picked up within `interval` seconds regardless.
    """
    last_mtime = {"value": store.xlsx_path.stat().st_mtime if store.xlsx_path.exists() else 0}

    def _poll():
        while True:
            time.sleep(interval)
            try:
                if not store.xlsx_path.exists():
                    continue
                mtime = store.xlsx_path.stat().st_mtime
                if mtime != last_mtime["value"]:
                    last_mtime["value"] = mtime
                    store.reload()
            except Exception:  # noqa: BLE001
                logger.exception("Polling fallback check failed")

    t = threading.Thread(target=_poll, daemon=True)
    t.start()
    return t


def start_sharepoint_sync(store: DataStore, interval: float = 120.0) -> threading.Thread:
    """
    Periodically pulls the latest workbook from SharePoint (if configured) into
    the local watched path, on its own independent interval - deliberately NOT
    part of load_workbook_data()/store.reload(). Downloading changes the local
    file's mtime, which the existing watchdog observer / mtime-poller above
    will pick up on their own and trigger a normal (download-free) local
    reload. Keeping "fetch from SharePoint" and "reload changed local file"
    as two separate loops prevents the self-triggering download loop that
    previously caused Windows PermissionError ([WinError 5]) races.
    """
    from services.sharepoint import ensure_local_workbook, is_sharepoint_configured

    if not is_sharepoint_configured():
        logger.info("SharePoint not configured; skipping periodic SharePoint sync.")
        return None  # type: ignore[return-value]

    def _sync():
        while True:
            try:
                ensure_local_workbook(store.xlsx_path)
            except Exception:  # noqa: BLE001
                logger.exception("SharePoint sync failed")
            time.sleep(interval)

    t = threading.Thread(target=_sync, daemon=True)
    t.start()
    logger.info("SharePoint sync started (every %.0fs).", interval)
    return t