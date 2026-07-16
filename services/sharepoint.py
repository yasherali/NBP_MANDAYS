"""
sharepoint.py
-------------
Optional SharePoint/Graph integration for fetching the workbook dynamically
from a SharePoint document library using Azure AD app credentials.

Environment variables:
- SHAREPOINT_SITE_URL: e.g. https://paysyslabs.sharepoint.com/sites/PMO
- SHAREPOINT_FILE_PATH: e.g. /Shared Documents/NBP_Mandays_-_Tracker.xlsx
- SHAREPOINT_CLIENT_ID: Azure AD application client ID
- SHAREPOINT_TENANT_ID: Azure AD tenant ID
- SHAREPOINT_CLIENT_SECRET: Azure AD client secret value
"""
from __future__ import annotations

import base64
import json
import logging
import os
import time
from pathlib import Path
from typing import Any
from urllib import error, parse, request

try:
    from dotenv import load_dotenv
except Exception:  # pragma: no cover - optional dependency fallback
    load_dotenv = None

logger = logging.getLogger("sharepoint")

BASE_DIR = Path(__file__).resolve().parents[1]


def _load_dotenv_file(env_path: Path) -> None:
    if not env_path.exists():
        return
    if load_dotenv is not None:
        load_dotenv(env_path, override=False)
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        os.environ.setdefault(key, value)


_load_dotenv_file(BASE_DIR / ".env")


def get_sharepoint_config() -> dict[str, str]:
    config = {
        "site_url": os.environ.get("SHAREPOINT_SITE_URL", "").strip(),
        "file_path": os.environ.get("SHAREPOINT_FILE_PATH", "").strip(),
        "client_id": os.environ.get("SHAREPOINT_CLIENT_ID", "").strip(),
        "tenant_id": os.environ.get("SHAREPOINT_TENANT_ID", "").strip(),
        "client_secret": os.environ.get("SHAREPOINT_CLIENT_SECRET", "").strip(),
    }
    if not config.get("file_path"):
        parsed = parse_sharepoint_link(config.get("site_url", ""))
        if parsed.get("file_path"):
            config["file_path"] = parsed["file_path"]
    return config


def is_sharepoint_configured(config: dict[str, str] | None = None) -> bool:
    config = config or get_sharepoint_config()
    has_required = bool(
        config.get("site_url")
        and config.get("client_id")
        and config.get("tenant_id")
        and config.get("client_secret")
    )
    if not has_required:
        return False
    has_file_source = bool(config.get("file_path")) or _looks_like_share_link(config.get("site_url", ""))
    return has_file_source


def _get_access_token(config: dict[str, str]) -> str:
    token_url = f"https://login.microsoftonline.com/{config['tenant_id']}/oauth2/v2.0/token"
    payload = parse.urlencode({
        "client_id": config["client_id"],
        "client_secret": config["client_secret"],
        "scope": "https://graph.microsoft.com/.default",
        "grant_type": "client_credentials",
    }).encode("utf-8")

    req = request.Request(token_url, data=payload, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    token = body.get("access_token")
    if not token:
        raise RuntimeError("SharePoint authentication returned no access token")
    return token


def _looks_like_share_link(value: str) -> bool:
    if not value:
        return False
    lowered = value.lower()
    return "doc.aspx" in lowered or "file=" in lowered or "sourcedoc=" in lowered


def parse_sharepoint_link(value: str) -> dict[str, str]:
    parsed = parse.urlparse(value)
    if not parsed.scheme:
        return {}

    query = parse.parse_qs(parsed.query)
    file_name = query.get("file", [""])[0]
    if file_name:
        return {"file_path": parse.unquote(file_name)}
    return {}


def _list_drive_root(token: str, user_email: str) -> list | None:
    """List items in the user's OneDrive root to diagnose folder structure."""
    logger.info("Listing OneDrive root contents...")
    list_url = f"https://graph.microsoft.com/v1.0/users/{user_email}/drive/root/children?$top=50"
    
    headers = {"Authorization": f"Bearer {token}"}
    req = request.Request(list_url, headers=headers)
    
    try:
        with request.urlopen(req, timeout=60) as resp:
            data = json.load(resp)
            items = []
            for item in data.get("value", []):
                item_name = item.get("name", "")
                is_folder = "folder" in item
                items.append(f"{'[DIR] ' if is_folder else ''}{item_name}")
                logger.info("  - %s", items[-1])
            return items
    except Exception as e:
        logger.warning("Failed to list OneDrive root: %s", e)
    
    return None


def _recursively_search_file(token: str, user_email: str, filename: str, folder_id: str = "root", depth: int = 0) -> str | None:
    """Recursively search for a file in OneDrive folders."""
    if depth > 5:  # Limit recursion depth
        return None
    
    indent = "  " * depth
    logger.info("%sSearching in folder (depth %d)...", indent, depth)
    
    list_url = f"https://graph.microsoft.com/v1.0/users/{user_email}/drive/items/{folder_id}/children?$top=50"
    headers = {"Authorization": f"Bearer {token}"}
    req = request.Request(list_url, headers=headers)
    
    try:
        with request.urlopen(req, timeout=60) as resp:
            data = json.load(resp)
            for item in data.get("value", []):
                item_name = item.get("name", "")
                item_id = item.get("id")
                
                if item_name.lower() == filename.lower():
                    logger.info("%sFound file! Item ID: %s", indent, item_id)
                    return item_id
                
                # Recursively search in folders
                if "folder" in item:
                    logger.info("%sEntering folder: %s", indent, item_name)
                    result = _recursively_search_file(token, user_email, filename, item_id, depth + 1)
                    if result:
                        return result
    except Exception as e:
        logger.warning("%sFailed to search folder: %s", indent, e)
    
    return None


def _get_download_url_from_id(token: str, user_email: str, item_id: str) -> str:
    """Build download URL using item ID."""
    return f"https://graph.microsoft.com/v1.0/users/{user_email}/drive/items/{item_id}/content"


def build_graph_download_url(config: dict[str, str]) -> str:
    site_url = config["site_url"].rstrip("/")
    file_path = config["file_path"].strip()
    if not file_path.startswith("/"):
        file_path = f"/{file_path}"

    parsed = parse.urlparse(site_url)
    site_path = parsed.path.rstrip("/")
    
    # Check if this is a personal OneDrive URL
    if "/personal/" in site_path.lower():
        # Extract user identifier from path and convert to email
        # "/personal/karim_jindani_paysyslabs_com" -> "karim.jindani@paysyslabs.com"
        user_part = site_path.split("/")[-1]  # e.g., "karim_jindani_paysyslabs_com"
        parts = user_part.split("_")  # ["karim", "jindani", "paysyslabs", "com"]
        if len(parts) >= 3:
            firstname = parts[0]
            lastname = parts[1]
            domain = ".".join(parts[2:])  # ["paysyslabs", "com"] -> "paysyslabs.com"
            user_email = f"{firstname}.{lastname}@{domain}"
        else:
            user_email = user_part
        
        encoded_file_path = parse.quote(file_path, safe="/")
        logger.info("Building Graph URL for personal OneDrive, user=%s, file=%s", user_email, file_path)
        return f"https://graph.microsoft.com/v1.0/users/{user_email}/drive/root:{encoded_file_path}:/content"
    else:
        # Fallback for team SharePoint sites
        host = parsed.netloc or parsed.path
        site_ref = f"{host}:{site_path}:"
        encoded_site_ref = parse.quote(site_ref, safe=":/")
        encoded_file_path = parse.quote(file_path, safe="/")
        logger.info("Building Graph URL for team site=%s, file=%s", site_path, file_path)
        return f"https://graph.microsoft.com/v1.0/sites/{encoded_site_ref}/drive/root:{encoded_file_path}:/content"


def _replace_with_retry(temp_path: Path, target_path: Path, attempts: int = 5, base_delay: float = 0.4) -> None:
    """
    Rename temp_path onto target_path, retrying on Windows file-lock errors.

    A transient lock (antivirus scanning the new file, OneDrive/Explorer
    briefly indexing it, or a not-yet-released handle from a just-finished
    read elsewhere in the app) can make os.replace() raise PermissionError
    even though nothing is persistently wrong. Retrying with a short backoff
    resolves these without surfacing an error to the user.
    """
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            temp_path.replace(target_path)
            return
        except PermissionError as exc:
            last_exc = exc
            if attempt < attempts:
                delay = base_delay * (2 ** (attempt - 1))
                logger.warning(
                    "File replace locked (attempt %d/%d), retrying in %.1fs: %s",
                    attempt, attempts, delay, exc,
                )
                time.sleep(delay)
    # All attempts exhausted - clean up the temp file and surface the error.
    if temp_path.exists():
        try:
            temp_path.unlink()
        except OSError:
            pass
    raise last_exc


def ensure_local_workbook(path: str | Path) -> Path:
    """Download the workbook from SharePoint to a local cached file when configured."""
    target_path = Path(path)
    config = get_sharepoint_config()
    configured = is_sharepoint_configured(config)
    
    logger.info("SharePoint configured: %s", configured)
    logger.info("Config site_url: %s", config.get("site_url")[:80] if config.get("site_url") else None)
    logger.info("Config file_path: %s", config.get("file_path"))
    logger.info("Config client_id: %s...", config.get("client_id")[:10] if config.get("client_id") else None)
    
    if not configured:
        logger.info("SharePoint not configured; using local path: %s", target_path)
        return target_path

    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target_path.with_suffix(target_path.suffix + ".download.tmp") if target_path.suffix else target_path.with_name(target_path.name + ".download.tmp")

    try:
        logger.info("Attempting to authenticate with SharePoint...")
        token = _get_access_token(config)
        logger.info("Authentication successful; token acquired")
        
        url = build_graph_download_url(config)
        logger.info("Graph URL: %s", url[:120])
        
        logger.info("Downloading file from SharePoint via Graph API...")
        req = request.Request(url, headers={"Authorization": f"Bearer {token}"}, method="GET")
        
        # Try direct path first
        try:
            with request.urlopen(req, timeout=60) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"SharePoint download failed with status {resp.status}")
                payload = resp.read()
                logger.info("File downloaded: %d bytes", len(payload))
        except error.HTTPError as http_err:
            # If 404, try search-based fallback
            if http_err.code == 404:
                logger.warning("File not found at direct path; attempting search-based lookup...")
                
                # Extract user email for search
                site_url = config["site_url"]
                parsed = parse.urlparse(site_url)
                site_path = parsed.path
                
                if "/personal/" in site_path.lower():
                    user_part = site_path.split("/")[-1]
                    parts = user_part.split("_")
                    if len(parts) >= 3:
                        user_email = f"{parts[0]}.{parts[1]}@{'.'.join(parts[2:])}"
                    else:
                        user_email = user_part
                    
                    # Extract filename
                    file_path = config["file_path"]
                    filename = file_path.split("/")[-1]
                    
                    # Search for file recursively through all folders
                    logger.info("Attempting recursive search through OneDrive folders...")
                    item_id = _recursively_search_file(token, user_email, filename)
                    if item_id:
                        search_url = _get_download_url_from_id(token, user_email, item_id)
                        logger.info("Retrying download with found item ID...")
                        req = request.Request(search_url, headers={"Authorization": f"Bearer {token}"}, method="GET")
                        with request.urlopen(req, timeout=60) as resp:
                            if resp.status != 200:
                                raise RuntimeError(f"SharePoint download failed with status {resp.status}")
                            payload = resp.read()
                            logger.info("File downloaded via recursive search: %d bytes", len(payload))
                    else:
                        # File not found - list root to diagnose
                        logger.error("File not found after recursive search. Listing OneDrive root contents for diagnostics:")
                        _list_drive_root(token, user_email)
                        raise
                else:
                    raise
            else:
                try:
                    err_body = http_err.read().decode("utf-8")
                    logger.error("Graph API error response: %s", err_body)
                except Exception:  # pragma: no cover
                    logger.error("Could not read error body")
                raise


        temp_path.write_bytes(payload)
        if not temp_path.exists() or temp_path.stat().st_size == 0:
            raise RuntimeError("SharePoint workbook download produced an empty file")

        logger.info("Downloaded workbook from SharePoint (%d bytes)", temp_path.stat().st_size)
        _replace_with_retry(temp_path, target_path)
        logger.info("Downloaded workbook saved to %s", target_path)
        return target_path
    except Exception as exc:  # noqa: BLE001
        logger.error("SharePoint workbook refresh failed: %s", exc, exc_info=True)
        if target_path.exists():
            logger.info("Falling back to local cache: %s", target_path)
            return target_path
        raise