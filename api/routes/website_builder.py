"""
Website builder API routes — create, list, build, deploy, customise websites.
"""
import uuid
import json
import os
import ipaddress
import logging
import time
import threading
import asyncio
import re
import shutil
import datetime
import html
import hashlib
import io
import zipfile
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from bs4 import BeautifulSoup
from fastapi import APIRouter, HTTPException, Depends, Request, BackgroundTasks, Query, File, Form, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)

from api.routes.auth import get_current_user, has_global_website_access, require_app_user_or_above, require_client_or_above
from database.snowflake_client import db
from agents.crew import build_website
from agents.requirements_analyst import build_prompt, BuildRequest as AnalystRequest
from tools.theme_builder import THEMES, apply_theme_to_css, render_page
from tools.web_search import search_for_website_content
from tools.social_media_search import social_context_for_topic
from tools.website_scraper import scrape_website, prompt_context_from_scraped_data
from services.hosting_service import deploy_to_s3, save_locally, custom_domain_instructions
from services.analytics_service import log_event
from services.payment_service import PLANS
from services.secret_store import encrypt_json, can_encrypt
from services.secret_store import decrypt_json
from services.hosting_service import deploy_directory_to_gdrive
from services.staging_artifacts import STAGING_CONTRACT
from config.settings import settings

router = APIRouter(prefix="/websites", tags=["websites"])
logger = logging.getLogger("website_builder.api")
logger.setLevel(logging.DEBUG)

FREE_PAGE_LIMIT = 10
MAX_IMPORT_BYTES = 120 * 1024 * 1024
MAX_IMPORT_FILES = 5000
MAX_ZIP_MEMBER_BYTES = 30 * 1024 * 1024
ALLOWED_IMPORT_FILE_EXTENSIONS = {
    ".html", ".htm", ".css", ".js", ".mjs", ".json", ".map", ".txt", ".md",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".avif", ".bmp",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp4", ".webm", ".ogg", ".mp3", ".wav", ".m4a",
}

_INLINE_SCRIPT_TYPES = {
    "",
    "text/javascript",
    "application/javascript",
    "text/ecmascript",
    "application/ecmascript",
    "module",
}

_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".avif", ".bmp"}
_CSS_EXTENSIONS = {".css"}
_JS_EXTENSIONS = {".js", ".mjs", ".cjs", ".map"}
_AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg"}
_VIDEO_EXTENSIONS = {".mp4", ".webm", ".ogg"}
_MISC_ASSET_DIR = "assets/files"


def _slugify_site_folder(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(value or "").strip().lower())
    slug = re.sub(r"-+", "-", slug).strip("-._")
    return slug[:90] if slug else "website"


def _output_staging_root() -> Path:
    return (Path(settings.OUTPUT_DIR) / "staging").resolve()


def _is_path_within(parent: Path, child: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _resolve_import_staging_dir(site: dict) -> Path:
    local_path = str((site or {}).get("local_path") or "").strip()
    staging_root = _output_staging_root()
    staging_root.mkdir(parents=True, exist_ok=True)

    if local_path:
        candidate = Path(local_path).resolve()
        if _is_path_within(staging_root, candidate):
            return candidate

    name_slug = _slugify_site_folder(site.get("name") or "website")
    website_id = str(site.get("website_id") or "")
    fallback = staging_root / f"{name_slug}-{website_id[:8]}"
    return fallback.resolve()


def _normalize_import_entry_path(raw_path: Optional[str], fallback_name: str = "index.html") -> str:
    value = str(raw_path or "").strip().replace("\\", "/").lstrip("/")
    parts = [p for p in value.split("/") if p and p not in (".", "..")]
    value = "/".join(parts)
    if not value:
        value = fallback_name
    if not value.lower().endswith((".html", ".htm")):
        value += ".html"
    return value


def _ensure_staging_layout_dirs(site_root: Path) -> None:
    for sub in (STAGING_CONTRACT.pages_dir, *STAGING_CONTRACT.asset_dirs().values()):
        (site_root / sub).mkdir(parents=True, exist_ok=True)


def _clear_directory_contents(root: Path) -> None:
    if not root.exists():
        return
    for child in root.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def _apply_basic_html_standards(raw_html: str) -> str:
    html_text = str(raw_html or "")
    charset_tag = '<meta charset="utf-8">'
    viewport_tag = '<meta name="viewport" content="width=device-width, initial-scale=1">'

    if re.search(r"<head\b", html_text, flags=re.IGNORECASE):
        if not re.search(r"<meta\s+charset=", html_text, flags=re.IGNORECASE):
            html_text = re.sub(r"<head\b[^>]*>", lambda m: m.group(0) + charset_tag, html_text, count=1, flags=re.IGNORECASE)
        if not re.search(r"<meta\s+name=[\"']viewport[\"']", html_text, flags=re.IGNORECASE):
            html_text = re.sub(r"<head\b[^>]*>", lambda m: m.group(0) + viewport_tag, html_text, count=1, flags=re.IGNORECASE)
    else:
        head_block = f"<head>{charset_tag}{viewport_tag}</head>"
        if re.search(r"<html\b[^>]*>", html_text, flags=re.IGNORECASE):
            html_text = re.sub(r"<html\b[^>]*>", lambda m: m.group(0) + head_block, html_text, count=1, flags=re.IGNORECASE)
        else:
            html_text = f"<!doctype html><html>{head_block}<body>{html_text}</body></html>"

    if not re.search(r"<!doctype\s+html>", html_text, flags=re.IGNORECASE):
        html_text = "<!doctype html>\n" + html_text
    return html_text


def _asset_folder_for_path(rel_path: str) -> str:
    ext = Path(rel_path).suffix.lower()
    if ext in _CSS_EXTENSIONS:
        return STAGING_CONTRACT.css_dir
    if ext in {".js", ".mjs", ".cjs"}:
        return STAGING_CONTRACT.js_dir
    if ext in _IMAGE_EXTENSIONS:
        return STAGING_CONTRACT.images_dir
    if ext in _AUDIO_EXTENSIONS:
        return STAGING_CONTRACT.audio_dir
    if ext in _VIDEO_EXTENSIONS:
        return STAGING_CONTRACT.video_dir
    return _MISC_ASSET_DIR


def _is_local_asset_ref(ref: str) -> bool:
    value = str(ref or "").strip()
    if not value:
        return False
    lowered = value.lower()
    return not (
        lowered.startswith(("http://", "https://", "//", "data:", "mailto:", "tel:", "javascript:"))
        or lowered.startswith("#")
    )


def _normalize_import_ref(ref: str) -> Optional[str]:
    value = str(ref or "").strip()
    if not _is_local_asset_ref(value):
        return None
    parsed = urlparse(value)
    path = str(parsed.path or "").replace("\\", "/").lstrip("/")
    parts = [part for part in path.split("/") if part and part not in (".", "..")]
    if not parts:
        return None
    return "/".join(parts)


def _asset_rel_target(source_rel: str) -> str:
    if source_rel.startswith("assets/"):
        return source_rel
    parts = [part for part in source_rel.split("/") if part]
    if len(parts) > 1 and parts[0].lower() in {"css", "js", "images", "img", "media", "audio", "video", "fonts", "scripts", "styles", "files", "static"}:
        parts = parts[1:]
    relative_path = "/".join(parts) if parts else Path(source_rel).name
    return f"{_asset_folder_for_path(source_rel)}/{relative_path}"


def _copy_import_asset(site_root: Path, source_rel: str) -> Optional[str]:
    normalized = _normalize_import_ref(source_rel)
    if not normalized:
        return None
    source_path = (site_root / normalized).resolve()
    if not _is_path_within(site_root, source_path) or not source_path.exists() or not source_path.is_file():
        return None
    target_rel = _asset_rel_target(normalized)
    target_path = (site_root / target_rel).resolve()
    if not _is_path_within(site_root, target_path):
        return None
    if target_path != source_path:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, target_path)
    return target_path.relative_to(site_root).as_posix()


def _relative_asset_ref(from_file: Path, target_rel: str, site_root: Path) -> str:
    target = (site_root / target_rel).resolve()
    return os.path.relpath(target, from_file.parent).replace("\\", "/")


def _write_inline_asset(site_root: Path, html_rel_path: str, kind: str, suffix: str, content: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(html_rel_path).stem or "inline").strip("-._") or "inline"
    asset_dir = STAGING_CONTRACT.css_dir if kind == "css" else STAGING_CONTRACT.js_dir
    base_name = f"{stem}-inline-{kind}"
    candidate = Path(asset_dir) / f"{base_name}{suffix}"
    counter = 2
    while (site_root / candidate).exists():
        candidate = Path(asset_dir) / f"{base_name}-{counter}{suffix}"
        counter += 1
    target = site_root / candidate
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return candidate.as_posix()


def _rewrite_css_imports(site_root: Path, css_rel_path: str) -> bool:
    css_file = site_root / css_rel_path
    if not css_file.exists():
        return False
    try:
        css_text = css_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False

    changed = False

    def _replace_url(match: re.Match) -> str:
        nonlocal changed
        raw_ref = match.group(1).strip().strip('"\'')
        if not _is_local_asset_ref(raw_ref):
            return match.group(0)
        copied_rel = _copy_import_asset(site_root, raw_ref)
        if not copied_rel:
            return match.group(0)
        changed = True
        return f"url('{_relative_asset_ref(css_file, copied_rel, site_root)}')"

    def _replace_import(match: re.Match) -> str:
        nonlocal changed
        raw_ref = match.group(1).strip().strip('"\'')
        if not _is_local_asset_ref(raw_ref):
            return match.group(0)
        copied_rel = _copy_import_asset(site_root, raw_ref)
        if not copied_rel:
            return match.group(0)
        changed = True
        return f"@import url('{_relative_asset_ref(css_file, copied_rel, site_root)}')"

    updated = re.sub(r"url\(([^)]+)\)", _replace_url, css_text, flags=re.IGNORECASE)
    updated = re.sub(r"@import\s+(?:url\()?(?:['\"])?([^'\")\s;]+)(?:['\"])?\)?", _replace_import, updated, flags=re.IGNORECASE)

    if changed and updated != css_text:
        css_file.write_text(updated, encoding="utf-8")
    return changed


def _rewrite_html_imports(site_root: Path, html_rel_path: str) -> List[str]:
    html_file = site_root / html_rel_path
    if not html_file.exists():
        return []
    try:
        html_text = html_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []

    soup = BeautifulSoup(html_text, "html.parser")
    created_assets: List[str] = []
    inline_style_idx = 0
    inline_script_idx = 0

    for tag in list(soup.find_all(True)):
        if tag.name == "style":
            style_text = tag.get_text("", strip=False)
            if not style_text.strip():
                continue
            inline_style_idx += 1
            css_rel = _write_inline_asset(site_root, html_rel_path, "css", ".css", style_text)
            created_assets.append(css_rel)
            _rewrite_css_imports(site_root, css_rel)
            replacement = soup.new_tag("link", rel="stylesheet", href=_relative_asset_ref(html_file, css_rel, site_root))
            for attr, value in list(tag.attrs.items()):
                if attr not in {"type"}:
                    replacement.attrs.setdefault(attr, value)
            tag.replace_with(replacement)
            continue

        if tag.name == "script" and not tag.get("src"):
            script_type = str(tag.get("type") or "").strip().lower()
            if script_type not in _INLINE_SCRIPT_TYPES:
                continue
            script_text = tag.get_text("", strip=False)
            if not script_text.strip():
                continue
            inline_script_idx += 1
            js_rel = _write_inline_asset(site_root, html_rel_path, "js", ".js", script_text)
            created_assets.append(js_rel)
            replacement = soup.new_tag("script", src=_relative_asset_ref(html_file, js_rel, site_root))
            for attr, value in list(tag.attrs.items()):
                if attr not in {"src"}:
                    replacement.attrs.setdefault(attr, value)
            if script_type:
                replacement["type"] = script_type
            tag.replace_with(replacement)
            continue

        if tag.name == "link":
            href = tag.get("href")
            if not href or not _is_local_asset_ref(href):
                continue
            rel_tokens = {str(value).lower() for value in (tag.get("rel") or [])}
            href_path = _normalize_import_ref(href)
            if not href_path:
                continue
            if Path(href_path).suffix.lower() not in _CSS_EXTENSIONS | _IMAGE_EXTENSIONS | {".ico", ".svg", ".woff", ".woff2", ".ttf", ".otf", ".eot"} and "stylesheet" not in rel_tokens and "icon" not in rel_tokens and "preload" not in rel_tokens:
                continue
            copied_rel = _copy_import_asset(site_root, href_path)
            if not copied_rel:
                continue
            created_assets.append(copied_rel)
            tag["href"] = _relative_asset_ref(html_file, copied_rel, site_root)
            continue

        for attr in ("src", "poster", "data"):
            ref = tag.get(attr)
            if not ref or not _is_local_asset_ref(ref):
                continue
            ref_path = _normalize_import_ref(ref)
            if not ref_path:
                continue
            if Path(ref_path).suffix.lower() not in _IMAGE_EXTENSIONS | _AUDIO_EXTENSIONS | _VIDEO_EXTENSIONS | _JS_EXTENSIONS | _CSS_EXTENSIONS | {".woff", ".woff2", ".ttf", ".otf", ".eot", ".json", ".txt", ".md"}:
                continue
            copied_rel = _copy_import_asset(site_root, ref_path)
            if not copied_rel:
                continue
            created_assets.append(copied_rel)
            tag[attr] = _relative_asset_ref(html_file, copied_rel, site_root)

    updated_html = str(soup)
    if updated_html and updated_html != html_text:
        html_file.write_text(_apply_basic_html_standards(updated_html), encoding="utf-8")

    if html_file.suffix.lower() in {".html", ".htm"}:
        try:
            html_file.write_text(_apply_basic_html_standards(html_file.read_text(encoding="utf-8", errors="ignore")), encoding="utf-8")
        except OSError:
            pass

    return created_assets


def _normalize_imported_assets(site_root: Path, imported_artifacts: List[str]) -> List[str]:
    artifacts = list(dict.fromkeys(imported_artifacts))
    artifact_set = set(artifacts)

    html_files = [rel for rel in artifacts if rel.lower().endswith((".html", ".htm"))]
    for html_rel in html_files:
        created = _rewrite_html_imports(site_root, html_rel)
        for rel in created:
            if rel not in artifact_set:
                artifact_set.add(rel)
                artifacts.append(rel)

    css_files = [rel for rel in artifacts if rel.lower().endswith(".css")]
    for css_rel in css_files:
        if _rewrite_css_imports(site_root, css_rel):
            if css_rel not in artifact_set:
                artifact_set.add(css_rel)
                artifacts.append(css_rel)

    return artifacts


def _decode_uploaded_text(raw: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _safe_zip_candidate(name: str) -> bool:
    norm = str(name or "").replace("\\", "/").lstrip("/")
    if not norm or norm.startswith("__MACOSX/") or norm.endswith(".DS_Store"):
        return False
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return False
    return True


def _zip_common_root(file_names: List[str]) -> str:
    if not file_names:
        return ""
    first_parts = [p for p in file_names[0].split("/") if p]
    if not first_parts:
        return ""
    candidate = first_parts[0]
    if not candidate:
        return ""
    for name in file_names:
        parts = [p for p in name.split("/") if p]
        if len(parts) < 2 or parts[0] != candidate:
            return ""
    return candidate


def _extract_zip_into_staging(raw_zip: bytes, site_root: Path) -> List[str]:
    extracted: List[str] = []
    total_files = 0

    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        infos = []
        for zi in zf.infolist():
            if zi.is_dir():
                continue
            if not _safe_zip_candidate(zi.filename):
                raise HTTPException(status_code=400, detail=f"Unsafe ZIP path: {zi.filename}")
            infos.append(zi)
        if not infos:
            raise HTTPException(status_code=400, detail="ZIP has no importable files")

        top_root = _zip_common_root([zi.filename.replace("\\", "/").lstrip("/") for zi in infos])
        top_prefix = f"{top_root}/" if top_root else ""

        for zi in infos:
            total_files += 1
            if total_files > MAX_IMPORT_FILES:
                raise HTTPException(status_code=413, detail="ZIP contains too many files")

            rel_name = zi.filename.replace("\\", "/").lstrip("/")
            if top_prefix and rel_name.startswith(top_prefix):
                rel_name = rel_name[len(top_prefix):]
            rel_name = rel_name.lstrip("/")
            if not rel_name:
                continue

            ext = Path(rel_name).suffix.lower()
            if ext and ext not in ALLOWED_IMPORT_FILE_EXTENSIONS:
                continue
            if zi.file_size > MAX_ZIP_MEMBER_BYTES:
                raise HTTPException(status_code=413, detail=f"ZIP entry too large: {rel_name}")

            rel_parts = [p for p in rel_name.split("/") if p]
            if any(p in (".", "..") for p in rel_parts):
                raise HTTPException(status_code=400, detail=f"Unsafe ZIP path: {rel_name}")

            target = (site_root / "/".join(rel_parts)).resolve()
            if not _is_path_within(site_root, target):
                raise HTTPException(status_code=400, detail=f"ZIP path escapes staging root: {rel_name}")

            target.parent.mkdir(parents=True, exist_ok=True)
            data = zf.read(zi)
            target.write_bytes(data)
            extracted.append(target.relative_to(site_root).as_posix())

    return extracted


def _choose_import_entry(artifacts: List[str], requested_entry: Optional[str] = None) -> str:
    if requested_entry:
        wanted = _normalize_import_entry_path(requested_entry)
        if wanted in artifacts:
            return wanted
        raise HTTPException(status_code=422, detail=f"Requested entry file not found: {wanted}")

    html_files = [a for a in artifacts if a.lower().endswith((".html", ".htm"))]
    if not html_files:
        raise HTTPException(status_code=422, detail="No HTML file found in import package")

    for candidate in ("index.html", "index.htm"):
        if candidate in html_files:
            return candidate

    root_html = [h for h in html_files if "/" not in h]
    if len(root_html) == 1:
        return root_html[0]
    if len(html_files) == 1:
        return html_files[0]

    raise HTTPException(
        status_code=422,
        detail="Multiple HTML files found and no index.html present. Provide entry_path.",
    )


def _reference_quality_metrics(scraped: dict) -> dict:
    headings = scraped.get("headings") or []
    paragraphs = scraped.get("paragraphs") or []
    nav_links = scraped.get("nav_links") or []
    images = scraped.get("images") or []
    description = (scraped.get("description") or "").strip()
    title = (scraped.get("title") or "").strip()

    return {
        "title": title,
        "description_len": len(description),
        "headings": len(headings),
        "paragraphs": len(paragraphs),
        "nav_links": len([n for n in nav_links if isinstance(n, dict) and n.get("text")]),
        "images": len(images),
    }


def _is_reference_usable(metrics: dict) -> bool:
    # Strict baseline: must carry actual textual structure plus either
    # navigational or visual signals, otherwise it is too sparse to anchor AI.
    has_text_structure = metrics["headings"] >= 2 or metrics["paragraphs"] >= 2 or metrics["description_len"] >= 80
    has_structure_or_media = metrics["images"] >= 1 or metrics["nav_links"] >= 1
    return has_text_structure and has_structure_or_media


def _safe_json_loads(raw: Optional[str], default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        logger.debug("Failed to decode JSON payload in website_builder helper: %s", exc)
        return default


def _normalize_context_text(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list, tuple, set)):
        try:
            return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def _staged_entry_file(local_path: str, entry_path: Optional[str] = None) -> str:
    entry_name = (entry_path or STAGING_CONTRACT.entry_html or "index.html").strip().lstrip("/\\")
    return os.path.join(local_path, entry_name or STAGING_CONTRACT.entry_html)


def _staged_manifest_file(local_path: str) -> str:
    return os.path.join(local_path, STAGING_CONTRACT.manifest_file)


def _read_staged_manifest(local_path: str) -> dict:
    manifest_file = _staged_manifest_file(local_path)
    if not os.path.isfile(manifest_file):
        return {}
    try:
        with open(manifest_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}


def _staged_artifacts_snapshot(local_path: str, entry_path: str) -> dict:
    root = Path(local_path)
    artifacts = []
    if root.exists():
        for path in root.rglob("*"):
            if path.is_file():
                try:
                    rel = path.relative_to(root).as_posix()
                except ValueError:
                    continue
                if rel == STAGING_CONTRACT.manifest_file:
                    continue
                artifacts.append(rel)
    artifacts.sort()
    return {
        "entry_html": entry_path,
        "entry_file": os.path.join(local_path, entry_path),
        "manifest_file": _staged_manifest_file(local_path),
        "artifact_count": len(artifacts),
        "artifacts": artifacts,
        "layout": {
            "pages_dir": STAGING_CONTRACT.pages_dir,
            "assets": STAGING_CONTRACT.asset_dirs(),
        },
    }


def _manifest_etag(data: dict) -> str:
    payload = dict(data or {})
    payload.pop("manifest_etag", None)
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _write_staged_manifest(local_path: str, entry_path: str) -> dict:
    snapshot = _staged_artifacts_snapshot(local_path, entry_path)
    snapshot.update({
        "saved_at": datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z"),
        "staging_root": local_path,
    })
    snapshot["manifest_etag"] = _manifest_etag(snapshot)
    manifest_file = _staged_manifest_file(local_path)
    os.makedirs(os.path.dirname(manifest_file), exist_ok=True)
    with open(manifest_file, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, indent=2, sort_keys=True)
    return snapshot


def _current_manifest_etag(local_path: str) -> str:
    manifest = _read_staged_manifest(local_path)
    if manifest:
        return _manifest_etag(manifest)
    entry = STAGING_CONTRACT.entry_html
    snapshot = _staged_artifacts_snapshot(local_path, entry)
    return _manifest_etag(snapshot)


_APP_ROOT = Path(__file__).resolve().parents[2]
_PAGE_TEMPLATE_ROOT = _APP_ROOT / "templates" / "page-templates"
_TEMPLATE_BASE_TYPES = ["catalogue", "product_list", "gallery", "testimony", "booking_form"]
_CLASSIFICATION_KEYS = [
    "b2b", "b2c", "ecommerce_store",
    "medical_practice", "diagnostics_lab", "medical_equipment", "pharmacy_wellness",
    "tutor", "school", "training_institute", "research_lab",
    "law_firm", "engineering_services", "real_estate_agency",
    "startup_saas", "manufacturer_distributor",
    "restaurant", "salon_spa", "fitness_wellness",
    "artist_portfolio", "photographer", "musician_band", "freelancer", "writer_blogger", "student_portfolio",
    "ngo", "religious_org", "cultural_org", "charity_foundation", "community_club",
    "generic",
]


def _normalize_entry_path(raw_path: str, default_dir: str = "pages") -> str:
    path = str(raw_path or "").strip().replace("\\", "/")
    path = path.lstrip("/")
    path = re.sub(r"\s+", "-", path)
    path = re.sub(r"[^a-zA-Z0-9._/-]", "-", path)
    path = re.sub(r"-+", "-", path)
    parts = [p for p in path.split("/") if p and p not in (".", "..")]
    path = "/".join(parts)
    if not path:
        path = f"{default_dir}/new-page.html"
    if not path.lower().endswith((".html", ".htm")):
        path += ".html"
    if "/" not in path:
        path = f"{default_dir}/{path}"
    return path


def _extract_tag_block(source: str, tag: str) -> str:
    m = re.search(rf"<{tag}\\b[\\s\\S]*?</{tag}>", source or "", flags=re.IGNORECASE)
    return m.group(0).strip() if m else ""


def _extract_head_html(source: str) -> str:
    m = re.search(r"<head\b[\s\S]*?</head>", source or "", flags=re.IGNORECASE)
    if m:
        return m.group(0)
    return "<head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>Page</title></head>"


def _extract_body_html(source: str) -> str:
    m = re.search(r"<body\b[^>]*>([\s\S]*?)</body>", source or "", flags=re.IGNORECASE)
    return (m.group(1) if m else source or "").strip()


def _strip_first_tag_block(source: str, tag: str) -> str:
    return re.sub(rf"<{tag}\\b[\\s\\S]*?</{tag}>", "", source or "", count=1, flags=re.IGNORECASE).strip()


def _template_description(base_type: str, variant: str) -> str:
    base_descriptions = {
        "catalogue": "Structured catalogue layout for offerings and highlights.",
        "product_list": "Clean product list section for scannable comparisons.",
        "gallery": "Photo and video gallery blocks for visual storytelling.",
        "testimony": "Trust-first customer testimony and proof section.",
        "booking_form": "Action-oriented booking and enquiry capture form.",
    }
    variant_note = "Template A" if variant == "a" else "Template B"
    return f"{variant_note}: {base_descriptions.get(base_type, 'Flexible page layout.')}"


def _build_template_fragment(base_type: str, classification_key: str, variant: str) -> dict:
    title = classification_key.replace("_", " ").title()
    block = {
        "catalogue": f"<section style=\"padding:56px 6%\"><h1>{title} Catalogue</h1><p>Highlight your core offerings with grouped cards.</p><div style=\"display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:18px\"><article><h3>Item One</h3><p>Short summary and key value.</p></article><article><h3>Item Two</h3><p>Short summary and key value.</p></article><article><h3>Item Three</h3><p>Short summary and key value.</p></article></div></section>",
        "product_list": f"<section style=\"padding:56px 6%\"><h1>{title} Product List</h1><p>List products/services with fast scan details.</p><ul style=\"display:grid;gap:12px;list-style:none;padding:0\"><li><strong>Product A</strong> - Key feature and benefit.</li><li><strong>Product B</strong> - Key feature and benefit.</li><li><strong>Product C</strong> - Key feature and benefit.</li></ul></section>",
        "gallery": f"<section style=\"padding:56px 6%\"><h1>{title} Photo / Video Gallery</h1><p>Use image cards and video embeds to show your work.</p><div style=\"display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px\"><figure><img src=\"assets/images/gallery-1.jpg\" alt=\"Gallery image 1\" style=\"width:100%;height:180px;object-fit:cover\"><figcaption>Photo highlight</figcaption></figure><figure><img src=\"assets/images/gallery-2.jpg\" alt=\"Gallery image 2\" style=\"width:100%;height:180px;object-fit:cover\"><figcaption>Photo highlight</figcaption></figure><div style=\"background:#111827;color:#fff;border-radius:10px;padding:14px\"><p style=\"font-weight:700\">Video Placeholder</p><p>Replace with iframe embed URL (YouTube/Vimeo).</p></div></div></section>",
        "testimony": f"<section style=\"padding:56px 6%\"><h1>{title} Testimonials</h1><p>Build trust with customer outcomes and feedback.</p><div style=\"display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px\"><blockquote>\"Excellent experience and clear outcomes.\"<cite> - Client One</cite></blockquote><blockquote>\"Fast response and professional delivery.\"<cite> - Client Two</cite></blockquote><blockquote>\"Would definitely recommend this team.\"<cite> - Client Three</cite></blockquote></div></section>",
        "booking_form": f"<section style=\"padding:56px 6%\"><h1>{title} Booking</h1><p>Capture leads with a focused booking form.</p><form style=\"display:grid;grid-template-columns:1fr 1fr;gap:12px\"><input type=\"text\" placeholder=\"Full Name\"><input type=\"email\" placeholder=\"Email\"><input type=\"tel\" placeholder=\"Phone\"><input type=\"date\"><textarea placeholder=\"Your request\" style=\"grid-column:1 / -1;min-height:110px\"></textarea><button type=\"button\" style=\"grid-column:1 / -1;padding:10px 14px\">Submit Booking Request</button></form></section>",
    }.get(base_type, "<section style=\"padding:56px 6%\"><h1>New Page</h1><p>Template content goes here.</p></section>")
    if variant == "b":
        block += "<section style=\"padding:0 6% 56px\"><h2>Why Choose Us</h2><p>Add concise value bullets, trust markers, and CTA.</p></section>"
    return {
        "html": block,
        "json": {
            "classification": classification_key,
            "base_type": base_type,
            "variant": variant,
            "sections": [
                {"kind": "hero", "title": f"{title} {base_type.replace('_', ' ').title()}"},
                {"kind": base_type, "title": f"{base_type.replace('_', ' ').title()} Block"},
                {"kind": "cta", "title": "Primary Action"},
            ],
        },
    }


def _ensure_page_template_tables() -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS page_templates (
            template_id TEXT PRIMARY KEY,
            template_key TEXT UNIQUE NOT NULL,
            template_name TEXT NOT NULL,
            classification_key TEXT NOT NULL,
            base_type TEXT NOT NULL,
            description TEXT DEFAULT '',
            template_dir TEXT NOT NULL,
            thumbnail_path TEXT,
            preview_html_path TEXT,
            template_json_path TEXT,
            is_blank INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1,
            sort_order INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS classification_template_map (
            id TEXT PRIMARY KEY,
            classification_key TEXT NOT NULL,
            template_id TEXT NOT NULL,
            is_recommended INTEGER DEFAULT 1,
            priority INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def _ensure_template_catalog_seeded() -> None:
    _ensure_page_template_tables()
    _PAGE_TEMPLATE_ROOT.mkdir(parents=True, exist_ok=True)

    for idx, class_key in enumerate(_CLASSIFICATION_KEYS):
        for variant, base_offset in (("a", 0), ("b", 2)):
            base_type = _TEMPLATE_BASE_TYPES[(idx + base_offset) % len(_TEMPLATE_BASE_TYPES)]
            template_key = f"{class_key}_{variant}_{base_type}"
            folder = _PAGE_TEMPLATE_ROOT / class_key / template_key
            folder.mkdir(parents=True, exist_ok=True)
            meta_path = folder / "meta.json"
            html_path = folder / "template.html"
            json_path = folder / "template.json"

            frag = _build_template_fragment(base_type, class_key, variant)
            template_name = f"{class_key.replace('_', ' ').title()} Template {variant.upper()}"
            description = _template_description(base_type, variant)
            meta = {
                "template_key": template_key,
                "template_name": template_name,
                "classification_key": class_key,
                "base_type": base_type,
                "description": description,
                "variant": variant,
            }
            if not meta_path.exists():
                meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
            if not html_path.exists():
                html_path.write_text(frag["html"], encoding="utf-8")
            if not json_path.exists():
                json_path.write_text(json.dumps(frag["json"], indent=2), encoding="utf-8")

            existing = db.fetchone("SELECT template_id FROM page_templates WHERE template_key = %s", (template_key,))
            if existing and existing.get("template_id"):
                template_id = existing["template_id"]
                db.execute(
                    "UPDATE page_templates SET template_name = %s, classification_key = %s, base_type = %s, description = %s, template_dir = %s, preview_html_path = %s, template_json_path = %s, is_blank = 0, is_active = 1, sort_order = %s, updated_at = CURRENT_TIMESTAMP() WHERE template_id = %s",
                    (
                        template_name,
                        class_key,
                        base_type,
                        description,
                        str(folder.relative_to(_APP_ROOT)).replace("\\", "/"),
                        str(html_path.relative_to(_APP_ROOT)).replace("\\", "/"),
                        str(json_path.relative_to(_APP_ROOT)).replace("\\", "/"),
                        idx,
                        template_id,
                    ),
                )
            else:
                template_id = str(uuid.uuid4())
                db.execute(
                    "INSERT INTO page_templates (template_id, template_key, template_name, classification_key, base_type, description, template_dir, preview_html_path, template_json_path, is_blank, is_active, sort_order) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,1,%s)",
                    (
                        template_id,
                        template_key,
                        template_name,
                        class_key,
                        base_type,
                        description,
                        str(folder.relative_to(_APP_ROOT)).replace("\\", "/"),
                        str(html_path.relative_to(_APP_ROOT)).replace("\\", "/"),
                        str(json_path.relative_to(_APP_ROOT)).replace("\\", "/"),
                        idx,
                    ),
                )

            mapped = db.fetchone(
                "SELECT id FROM classification_template_map WHERE classification_key = %s AND template_id = %s",
                (class_key, template_id),
            )
            if mapped:
                db.execute(
                    "UPDATE classification_template_map SET is_recommended = 1, priority = %s WHERE id = %s",
                    (1 if variant == "a" else 2, mapped["id"]),
                )
            else:
                db.execute(
                    "INSERT INTO classification_template_map (id, classification_key, template_id, is_recommended, priority) VALUES (%s,%s,%s,1,%s)",
                    (str(uuid.uuid4()), class_key, template_id, 1 if variant == "a" else 2),
                )


def _default_blank_template_html() -> str:
    return (
        "<main style=\"padding:56px 6%\">"
        "<section><h1>New Page</h1><p>Edit this starter content in staging.</p></section>"
        "</main>"
    )


def _read_text_file(path: Path, fallback: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return fallback


def _ensure_site_partials(local_path: str, home_entry: str, fallback_title: str = "Website") -> None:
    site_root = Path(local_path)
    entry_file = site_root / home_entry
    source_html = _read_text_file(entry_file, "")
    body_html = _extract_body_html(source_html)
    title_match = re.search(r"<title>(.*?)</title>", source_html, flags=re.IGNORECASE | re.DOTALL)
    page_title = (title_match.group(1).strip() if title_match else fallback_title) or fallback_title

    nav_html = _extract_tag_block(body_html, "nav")
    header_html = _extract_tag_block(body_html, "header")
    footer_html = _extract_tag_block(body_html, "footer")
    if header_html:
        header_html = _strip_first_tag_block(header_html, "nav")

    if not header_html:
        header_html = f"<header style=\"padding:16px 6%;border-bottom:1px solid #d1d5db\"><div style=\"font-weight:700\">{html.escape(page_title)}</div></header>"
    if not nav_html:
        nav_html = "<nav style=\"padding:10px 6%;border-bottom:1px solid #e5e7eb\"><a href=\"index.html\">Home</a></nav>"
    if not footer_html:
        footer_html = f"<footer style=\"padding:28px 6%;border-top:1px solid #e5e7eb\"><small>© {html.escape(page_title)}</small></footer>"

    partials_dir = site_root / "partials"
    partials_dir.mkdir(parents=True, exist_ok=True)
    (partials_dir / "header.html").write_text(header_html, encoding="utf-8")
    (partials_dir / "menu.html").write_text(nav_html, encoding="utf-8")
    (partials_dir / "footer.html").write_text(footer_html, encoding="utf-8")
    (partials_dir / "include-partials.js").write_text(
        """
document.addEventListener('DOMContentLoaded', async function(){
  const nodes = Array.from(document.querySelectorAll('[data-wb-include]'));
  for (const node of nodes) {
    const rel = node.getAttribute('data-wb-include');
    if (!rel) continue;
    try {
      const r = await fetch(rel, { cache: 'no-store' });
      if (!r.ok) continue;
      node.innerHTML = await r.text();
    } catch (_) {}
  }
});
        """.strip(),
        encoding="utf-8",
    )


def _next_duplicate_path(root: Path, rel_entry_path: str) -> str:
    rel = Path(rel_entry_path)
    stem = rel.stem
    suffix = rel.suffix or ".html"
    parent = rel.parent
    n = 1
    while True:
        tail = f"{stem}-copy" if n == 1 else f"{stem}-copy-{n}"
        candidate = (parent / f"{tail}{suffix}").as_posix()
        if not (root / candidate).exists():
            return candidate
        n += 1


def _read_index_html(local_path: str) -> str:
    try:
        if not local_path:
            return ""
        p = os.path.join(local_path, "index.html")
        if not os.path.exists(p):
            return ""
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError as exc:
        logger.debug("Failed to read index.html from %s: %s", local_path, exc)
        return ""


def _html_sha256(content: str) -> str:
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


WEBSITE_LIST_COLUMNS = (
    "website_id, name, title, theme, classification, classification_label, classification_group, "
    "build_mode, output_target, status, domain, s3_url, cart_features, image_storage_backend, "
    "image_storage_config, enable_chatbot, enable_blog, enable_livestream, local_path, build_status, "
    "created_at, updated_at"
)


def _fetch_visible_website(website_id: str, current_user: dict, columns: str = "*") -> Optional[dict]:
    if has_global_website_access(current_user):
        return db.fetchone(f"SELECT {columns} FROM websites WHERE website_id = ?", (website_id,))

    user_id = current_user["sub"]
    role = current_user.get("role", "app_user")
    if role == "client":
        u = db.fetchone("SELECT client_website_id FROM users WHERE user_id = ?", (user_id,))
        if not u or u.get("client_website_id") != website_id:
            return None
        return db.fetchone(f"SELECT {columns} FROM websites WHERE website_id = ?", (website_id,))

    owner_row = db.fetchone("SELECT owner_id FROM users WHERE user_id = ?", (user_id,))
    effective_id = owner_row.get("owner_id") if owner_row and owner_row.get("owner_id") else user_id
    return db.fetchone(
        f"SELECT {columns} FROM websites WHERE website_id = %s AND user_id = %s",
        (website_id, effective_id),
    )


def _generate_build_narrative(
    website_id: str,
    input_snapshot: dict,
    source_context: dict,
    local_path: str,
) -> dict:
    req = (input_snapshot.get("requirements") or "").strip()
    reference_urls = source_context.get("reference_urls") or []
    nav_links = source_context.get("nav_links") or []
    reference_sites = source_context.get("reference_sites") or []
    extra_context = source_context.get("extra_context") or ""

    scraped_image_count = 0
    for rs in reference_sites:
        scraped_image_count += len(rs.get("images") or [])

    html = _read_index_html(local_path)
    html_low = html.lower()
    soup = BeautifulSoup(html, "html.parser")
    section_count = len(soup.find_all("section"))
    local_img_count = len(re.findall(r"<img[^>]+src=[\"']assets/images/", html, re.I))
    remote_img_count = len(re.findall(r"<img[^>]+src=[\"']https?://", html, re.I))

    for element in soup(["script", "style", "noscript", "head"]):
        element.decompose()
    visible_text = soup.get_text(" ", strip=True).lower()
    niche = input_snapshot.get("niche") or ""
    niche_terms = [
        term for term in re.findall(r"[a-z0-9]+", niche.lower())
        if len(term) >= 4 and term not in {"and", "with", "business", "services", "products", "company"}
    ]
    matched_terms = [term for term in niche_terms if term in visible_text or term.rstrip("es") in visible_text]
    niche_mismatch = bool(niche_terms and not matched_terms)

    site_name = (input_snapshot.get("site_name") or "").strip()
    placeholder_markers = {
        "grace community church": html_low.count("grace community church"),
        "grace community": html_low.count("grace community"),
    }
    placeholder_hits = sum(placeholder_markers.values())

    expect_blog = bool(input_snapshot.get("enable_blog"))
    expect_livestream = bool(input_snapshot.get("enable_livestream"))
    expect_chatbot = bool(input_snapshot.get("enable_chatbot"))
    has_blog = bool(re.search(r'id=["\']blog["\']|href=["\']#blog["\']|/blog\b|>\s*blog\s*<', html, re.I))
    has_livestream = bool(re.search(r'id=["\']livestream["\']|live\s*stream|href=["\']#livestream["\']', html, re.I))
    has_chatbot = bool(re.search(r'chatbot|chat bubble|id=["\']chat[^"\']*["\']|aria-label=["\'][^"\']*chat', html, re.I))

    web_search_requested = bool(input_snapshot.get("use_web_search"))
    web_search_empty = "=== Web Research ===" in extra_context and "No external content found" in extra_context

    checks = []
    checks.append({
        "name": "Reference Data Richness",
        "status": "pass" if (len(nav_links) > 0 or scraped_image_count > 0) else "warning",
        "details": (
            f"reference_urls={len(reference_urls)}, nav_links={len(nav_links)}, scraped_images={scraped_image_count}. "
            "Low extracted structure/images reduces domain anchoring for the model."
        ),
    })
    failed_reference_urls = source_context.get("failed_reference_urls") or []
    checks.append({
        "name": "Reference Fetch Coverage",
        "status": "warning" if failed_reference_urls else "pass",
        "details": f"Failed to fetch {len(failed_reference_urls)} of {len(reference_urls)} reference URLs.",
    })
    checks.append({
        "name": "Web Research Coverage",
        "status": "warning" if (web_search_requested and web_search_empty) else "pass",
        "details": (
            "Web search returned no external content; model had less factual grounding beyond prompt/reference extraction."
            if (web_search_requested and web_search_empty)
            else "Web research either not requested or returned content."
        ),
    })
    checks.append({
        "name": "Domain Relevance in Output",
        "status": "warning" if (niche_mismatch or not niche_terms) else "pass",
        "blocking": niche_mismatch,
        "details": (
            f"niche_terms={niche_terms}, matched_terms={matched_terms}. "
            "Keyword coverage is a limited check, not a guarantee of relevance."
            if niche_terms else "No usable niche was supplied; domain relevance could not be checked."
        ),
    })
    checks.append({
        "name": "Image Localization",
        "status": "pass" if remote_img_count == 0 else "warning",
        "details": (
            f"local_images={local_img_count}, remote_images={remote_img_count}. "
            "Remote images can still appear when source extraction is sparse or generated HTML contains non-placeholder URLs."
        ),
    })
    checks.append({
        "name": "Output Structure",
        "status": "pass" if section_count >= 4 else "warning",
        "details": f"Detected {section_count} <section> blocks in generated HTML.",
    })
    checks.append({
        "name": "Brand Placeholder Leakage",
        "status": "warning" if placeholder_hits > 0 else "pass",
        "details": (
            f"site_name={site_name!r}, placeholder_hits={placeholder_hits}, markers={placeholder_markers}."
        ),
    })
    checks.append({
        "name": "Feature Flag Fulfillment",
        "status": "warning" if ((expect_blog and not has_blog) or (expect_livestream and not has_livestream) or (expect_chatbot and not has_chatbot)) else "pass",
        "details": (
            f"expected(blog={expect_blog},live={expect_livestream},chatbot={expect_chatbot}) "
            f"observed(blog={has_blog},live={has_livestream},chatbot={has_chatbot})."
        ),
    })

    can_do = [
        "Apply business name, contact fields, and structural guardrails deterministically after generation.",
        "Use extracted reference images when available, otherwise fall back to generated placeholder seeds.",
        "Produce responsive multi-section layouts from minimal textual requirements.",
    ]
    cannot_do = [
        "Guarantee domain-accurate long-form copy when reference extraction is sparse and web research returns no content.",
        "Infer missing product catalog details that are not present in user requirements or extracted source context.",
        "Reliably preserve competitor/reference site semantics without explicit, structured product data."
    ]
    user_expected_inputs = [
        "Provide 6-12 explicit product/service names in requirements or categories.",
        "Provide at least one rich reference URL with accessible headings/nav/images.",
        "If web search is enabled, include domain keywords (brand, product line, city) in requirements for better retrieval.",
        "Review and refine generated output in Staging when requirements are broad or sparse."
    ]

    summary = (
        "Build narrative generated from persisted input snapshot, source context, and final HTML. "
        "Drift risk increases when extracted reference context is sparse or contradictory to requested domain."
    )

    return {
        "website_id": website_id,
        "generated_at": datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z"),
        "summary": summary,
        "inputs_used": {
            "requirements": req,
            "build_mode": input_snapshot.get("build_mode"),
            "classification": input_snapshot.get("classification"),
            "classification_label": input_snapshot.get("classification_label"),
            "classification_group": input_snapshot.get("classification_group"),
            "reference_urls": reference_urls,
            "reference_usage_by_url": input_snapshot.get("reference_usage_by_url") or [],
            "use_web_search": web_search_requested,
            "use_social_search": bool(input_snapshot.get("use_social_search")),
            "location": input_snapshot.get("location"),
            "email": input_snapshot.get("email"),
            "phone": input_snapshot.get("phone"),
        },
        "checks": checks,
        "can_do": can_do,
        "cannot_do": cannot_do,
        "user_expected_inputs": user_expected_inputs,
    }


def _log_build_narrative(website_id: str, narrative: dict) -> None:
    try:
        os.makedirs("logs", exist_ok=True)
        payload = {
            "ts": datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z"),
            "website_id": website_id,
            "narrative": narrative,
        }
        with open("logs/build_narratives.log", "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        logger.info("[%s] 📝 build narrative logged", website_id)
    except Exception as exc:
        logger.warning("[%s] Failed to write build narrative log: %s", website_id, exc)


# ── Schemas ────────────────────────────────────────────────────────────────────

class CreateWebsiteRequest(BaseModel):
    name: str
    title: str
    description: Optional[str] = None
    theme: str = "modern"
    classification: str = "generic"
    classification_label: Optional[str] = None
    classification_group: Optional[str] = None
    build_mode: str = "agentic_only"            # combined | agentic_only
    output_target: str = "legacy"               # legacy | react | vue | php | ...
    logo_url: Optional[str] = None
    domain: Optional[str] = None
    hosting_env: str = "s3"
    image_storage_backend: str = "auto"   # auto | local | s3 | gdrive
    image_storage_config: Optional[dict] = None
    include_shopping_cart: bool = False
    cart_features: Optional[List[str]] = None  # e.g. ["categories","coupons","flash_offers","ads","email_notify"]
    enable_chatbot: bool = False
    enable_blog: bool = False
    enable_livestream: bool = False
    content_depth: str = 'standard'  # minimal | standard | detailed | enterprise
    custom_css: Optional[str] = None


class BuildWebsiteRequest(BaseModel):
    requirements: str                  # natural language
    use_web_search: bool = True
    use_social_search: bool = False
    existing_website_url: Optional[str] = None      # scrape this URL to pre-seed the build
    existing_website_urls: Optional[List[str]] = None  # optional multi-reference URLs
    reference_usage_by_url: Optional[List[dict]] = None  # e.g. [{"url":"https://...","usage":"picture references"}]
    content_depth: str = 'standard'                 # minimal | standard | detailed | enterprise
    niche: Optional[str] = None                     # UI niche/category hint
    include_shopping_cart: bool = False             # enable e-commerce / cart features
    build_mode: Optional[str] = None                # combined | agentic_only
    output_target: Optional[str] = None             # legacy | react | vue | php | ...
    classification_label: Optional[str] = None
    classification_group: Optional[str] = None
    # Optional structured fields — enriches AI prompt when provided
    categories: Optional[List[str]] = None          # e.g. ["Cakes","Pastries","Breads"]
    catalog_items: Optional[List[str]] = None        # exact product/model names — prevents AI hallucination
    location: Optional[str] = None                  # e.g. "123 Main St, New York, NY 10001"
    email: Optional[str] = None                     # e.g. "info@mybakery.com"
    phone: Optional[str] = None                     # e.g. "+1-212-555-0199"
    booking_prefix: Optional[str] = None            # e.g. "BK" — order ref prefix
    social_links: Optional[dict] = None             # e.g. {"instagram": "https://...", "facebook": [...], "linkedin": "https://..."}
    product_layout_mode: Optional[str] = "grid"    # grid | carousel
    product_image_min_height: Optional[int] = 170   # px
    product_image_max_height: Optional[int] = 260   # px


class UpdateWebsiteRequest(BaseModel):
    name: Optional[str] = None
    title: Optional[str] = None
    logo_url: Optional[str] = None
    domain: Optional[str] = None
    theme: Optional[str] = None
    custom_css: Optional[str] = None
    status: Optional[str] = None
    image_storage_backend: Optional[str] = None
    image_storage_config: Optional[dict] = None
    image_storage_secrets: Optional[dict] = None


class ScrapeUrlRequest(BaseModel):
    url: str


class StagedHtmlRequest(BaseModel):
    html: str
    entry_path: Optional[str] = None
    expected_hash: Optional[str] = None


class StagedHomeRequest(BaseModel):
    entry_path: str
    expected_manifest_etag: Optional[str] = None


class CreatePageFromTemplateRequest(BaseModel):
    entry_path: str
    template_key: str
    conflict_mode: str = "overwrite"  # overwrite | duplicate
    retain_header: bool = True
    retain_menu: bool = True
    retain_footer: bool = True
    expected_manifest_etag: Optional[str] = None


class ImportPackageResult(BaseModel):
    saved: bool
    website_id: str
    local_path: str
    entry_path: str
    imported_files: int
    staging: dict


ALLOWED_BUILD_MODES = {"combined", "agentic_only"}
ALLOWED_OUTPUT_TARGETS = {"legacy", "react", "vue", "php"}

# Short-lived in-process cache for plan limit checks.
# Keeps DB load down for bursty create requests from the same user.
_PLAN_LIMIT_CACHE_TTL_SEC = 15
_plan_limit_cache_lock = threading.Lock()
_plan_limit_cache: dict[str, dict] = {}


def _plan_limit_cache_get(user_id: str):
    now = time.time()
    with _plan_limit_cache_lock:
        entry = _plan_limit_cache.get(user_id)
        if not entry:
            return None
        if entry.get("expires_at", 0) <= now:
            _plan_limit_cache.pop(user_id, None)
            return None
        return entry


def _plan_limit_cache_set(user_id: str, plan: str, count: int):
    with _plan_limit_cache_lock:
        _plan_limit_cache[user_id] = {
            "plan": plan,
            "count": int(count),
            "expires_at": time.time() + _PLAN_LIMIT_CACHE_TTL_SEC,
        }


def _plan_limit_cache_bump(user_id: str, delta: int = 1):
    with _plan_limit_cache_lock:
        entry = _plan_limit_cache.get(user_id)
        if not entry:
            return
        if entry.get("expires_at", 0) <= time.time():
            _plan_limit_cache.pop(user_id, None)
            return
        entry["count"] = max(0, int(entry.get("count", 0)) + int(delta))


# ── Helpers ────────────────────────────────────────────────────────────────────

def _check_plan_limits(user_id: str, needs_cart: bool):
    cached = _plan_limit_cache_get(user_id)
    if cached:
        plan = cached.get("plan") or "free"
        cached_count = int(cached.get("count", 0))
    else:
        user = db.fetchone("SELECT plan FROM users WHERE user_id = %s", (user_id,))
        plan = user["plan"] if user else "free"
        cached_count = -1
    plan_info = PLANS.get(plan, PLANS["free"])

    if needs_cart and not plan_info["shopping_cart"]:
        raise HTTPException(
            status_code=402,
            detail="Shopping cart requires the Pro or Enterprise plan.",
        )

    max_websites = plan_info.get("max_websites", 1)
    if max_websites < 9999:
        if cached_count >= 0:
            count = cached_count
        else:
            existing = db.fetchone(
                "SELECT COUNT(*) AS cnt FROM websites WHERE user_id = %s AND status != 'deleted'",
                (user_id,),
            )
            count = existing["cnt"] if existing else 0
            _plan_limit_cache_set(user_id, plan, count)
        if count >= max_websites:
            raise HTTPException(
                status_code=402,
                detail=f"Your '{plan}' plan allows up to {max_websites} website(s). "
                       f"Upgrade to create more.",
            )


def _bundle_local_upload_assets(published_dir: str) -> dict:
    """
    Copy locally hosted uploaded images into the published folder and rewrite
    HTML references from /static/uploads/... to relative ./assets/uploads/... paths.
    """
    root = Path(published_dir)
    uploads_src = Path("data") / "uploads"
    uploads_dst = root / "assets" / "uploads"
    uploads_dst.mkdir(parents=True, exist_ok=True)

    if not uploads_src.exists():
        return {"rewritten_refs": 0, "copied_files": 0}

    copied = set()
    rewritten_refs = 0

    abs_pat = re.compile(r"https?://[^\"'\s]+/static/uploads/([A-Za-z0-9._-]+)")
    rel_pat = re.compile(r"/static/uploads/([A-Za-z0-9._-]+)")

    def _rewrite_html(html_path: Path, text: str) -> str:
        nonlocal rewritten_refs
        rel_upload_dir = os.path.relpath(uploads_dst, html_path.parent).replace("\\", "/")

        def _replace_match(match: re.Match) -> str:
            nonlocal rewritten_refs
            fname = unquote(match.group(1)).strip()
            src = uploads_src / fname
            if src.exists():
                dst = uploads_dst / fname
                if fname not in copied:
                    shutil.copy2(src, dst)
                    copied.add(fname)
                rewritten_refs += 1
                return f"{rel_upload_dir}/{fname}"
            return match.group(0)

        text = abs_pat.sub(_replace_match, text)
        text = rel_pat.sub(_replace_match, text)
        return text

    for html_path in root.rglob("*.html"):
        try:
            content = html_path.read_text(encoding="utf-8", errors="ignore")
            updated = _rewrite_html(html_path, content)
            if updated != content:
                html_path.write_text(updated, encoding="utf-8")
        except OSError as exc:
            logger.debug("Skipping unreadable HTML file %s: %s", html_path, exc)
            continue

    return {"rewritten_refs": rewritten_refs, "copied_files": len(copied)}


def _bundle_all_local_assets(published_dir: str, staging_dir: str) -> dict:
    """
    Copy all referenced local assets (img, css, js, fonts) into published_dir, preserving folder structure.
    Rewrite HTML links to point to the new locations.
    """
    root = Path(published_dir)
    staging = Path(staging_dir)
    exts = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg', '.ico', '.css', '.js', '.woff', '.woff2', '.ttf', '.eot', '.otf'}
    rels_copied = set()
    rewritten_refs = 0

    # Patterns for src/href in HTML
    pat = re.compile(r'(?:src|href)=["\']([^"\']+)["\']', re.I)

    def _copy_asset(rel_path: str):
        rel_path = rel_path.lstrip('/')
        src = (staging / rel_path) if not rel_path.startswith('assets/uploads/') else root / rel_path
        dst = root / rel_path
        if not dst.parent.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
            rels_copied.add(rel_path)

    for html_path in root.rglob('*.html'):
        try:
            content = html_path.read_text(encoding='utf-8', errors='ignore')
            changed = False
            for m in pat.finditer(content):
                ref = m.group(1)
                if not ref or ref.startswith('http') or ref.startswith('mailto:') or ref.startswith('tel:'):
                    continue
                # Only process local/relative refs
                rel_ref = ref.lstrip('/')
                ext = Path(rel_ref).suffix.lower()
                if ext in exts:
                    # Try to copy from staging to published
                    _copy_asset(rel_ref)
                    # Rewrite to relative path (preserve subfolders)
                    rel_url = rel_ref
                    if ref != rel_url:
                        content = content.replace(ref, rel_url)
                        changed = True
                        rewritten_refs += 1
            if changed:
                html_path.write_text(content, encoding='utf-8')
        except OSError as exc:
            logger.debug("Skipping unreadable HTML file %s: %s", html_path, exc)
            continue
    return {"rewritten_refs": rewritten_refs, "copied_files": len(rels_copied)}
# ── SSRF protection ───────────────────────────────────────────────────────────

_PRIVATE_NETWORKS = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # link-local / AWS metadata
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
]


def _validate_scrape_url(url: str) -> None:
    """Raise HTTPException if the URL is disallowed (bad scheme or private IP)."""
    try:
        parsed = urlparse(url)
    except Exception:
        raise HTTPException(status_code=422, detail="Invalid URL.")

    if parsed.scheme not in ("http", "https"):
        raise HTTPException(
            status_code=422,
            detail="Only http and https URLs are supported.",
        )

    hostname = parsed.hostname or ""
    if not hostname:
        raise HTTPException(status_code=422, detail="URL must include a hostname.")

    # Block raw IP addresses that resolve to private/loopback ranges
    try:
        addr = ipaddress.ip_address(hostname)
        for net in _PRIVATE_NETWORKS:
            if addr in net:
                raise HTTPException(
                    status_code=422,
                    detail="Requests to private or loopback addresses are not allowed.",
                )
    except ValueError:
        pass  # hostname is a domain name, not a raw IP — allow through


# ── Endpoints ──────────────────────────────────────────────────────────────────

@router.post("/scrape-url")
@limiter.limit("10/minute")
async def scrape_existing_website(
    request: Request,
    body: ScrapeUrlRequest,
    current_user: dict = Depends(require_client_or_above),
):
    """
    Fetch an existing website URL and return extracted business information
    (title, description, contact details, colours, headings, etc.)  that can
    be used to pre-fill the build form or seed the AI prompt.
    """
    _validate_scrape_url(body.url)
    try:
        data = scrape_website(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.error("Unexpected scrape error for %s: %s", body.url, exc)
        raise HTTPException(status_code=500, detail="Failed to scrape the provided URL.")
    return data


@router.post("")
async def create_website(body: CreateWebsiteRequest, request: Request,
                         current_user: dict = Depends(require_app_user_or_above)):
    user_id = current_user["sub"]
    _check_plan_limits(user_id, body.include_shopping_cart)

    if body.theme not in THEMES:
        raise HTTPException(status_code=400, detail=f"Unknown theme. Available: {list(THEMES)}")

    build_mode = (body.build_mode or "agentic_only").strip().lower()
    if build_mode not in ALLOWED_BUILD_MODES:
        raise HTTPException(status_code=400, detail=f"Unknown build_mode. Available: {sorted(ALLOWED_BUILD_MODES)}")

    output_target = (body.output_target or "legacy").strip().lower()
    if output_target not in ALLOWED_OUTPUT_TARGETS:
        raise HTTPException(status_code=400, detail=f"Unknown output_target. Available: {sorted(ALLOWED_OUTPUT_TARGETS)}")

    classification_label = (body.classification_label or body.classification or "generic").strip()
    classification_group = (body.classification_group or "general").strip()

    website_id = str(uuid.uuid4())
    db.execute(
        """INSERT INTO websites
           (website_id, user_id, name, title, description, logo_url, domain,
                hosting_env, image_storage_backend, image_storage_config,
                                theme, classification, classification_label, classification_group, build_mode, output_target,
                                custom_css, cart_features, enable_chatbot, enable_blog, enable_livestream, content_depth, status)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'draft')""",
        (website_id, user_id, body.name, body.title, body.description or "",
         body.logo_url or "", body.domain or "", body.hosting_env,
            body.image_storage_backend or "auto", json.dumps(body.image_storage_config or {}),
                        body.theme, body.classification, classification_label, classification_group, build_mode, output_target,
                        body.custom_css or "",
         json.dumps(body.cart_features or []),
         1 if body.enable_chatbot else 0,
         1 if body.enable_blog else 0,
         1 if body.enable_livestream else 0,
         body.content_depth),
    )
    log_event("website_created", user_id=user_id, website_id=website_id,
              ip_address=request.client.host)
    _plan_limit_cache_bump(user_id, 1)
    return {"website_id": website_id, "message": "Website record created. Use /build to generate pages."}


@router.post("/{website_id}/build")
async def build_website_pages(
    website_id: str,
    body: BuildWebsiteRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    current_user: dict = Depends(require_app_user_or_above),
):
    trace_id = str(uuid.uuid4())[:8]
    t0 = time.time()
    user_id = current_user["sub"]
    logger.info("[%s] ▶ BUILD REQUEST  website_id=%s  user=%s  cart=%s  web_search=%s  social_search=%s",
                trace_id, website_id, user_id,
                body.categories, body.use_web_search, body.use_social_search)

    site = _fetch_visible_website(website_id, current_user)
    if not site:
        logger.warning("[%s] 404 website_id=%s not found for user=%s", trace_id, website_id, user_id)
        raise HTTPException(status_code=404, detail="Website not found")

    logger.info("[%s] 🔍 website found: name=%r  theme=%s  cart_features=%s  chatbot=%s",
                trace_id, site.get("name"), site.get("theme"),
                site.get("cart_features"), site.get("enable_chatbot"))

    requested_build_mode = (body.build_mode or site.get("build_mode") or "agentic_only").strip().lower()
    if requested_build_mode not in ALLOWED_BUILD_MODES:
        raise HTTPException(status_code=400, detail=f"Unknown build_mode. Available: {sorted(ALLOWED_BUILD_MODES)}")

    requested_output_target = (body.output_target or site.get("output_target") or "legacy").strip().lower()
    if requested_output_target not in ALLOWED_OUTPUT_TARGETS:
        raise HTTPException(status_code=400, detail=f"Unknown output_target. Available: {sorted(ALLOWED_OUTPUT_TARGETS)}")

    requested_class_label = (
        body.classification_label
        or site.get("classification_label")
        or site.get("classification")
        or "generic"
    ).strip()
    requested_class_group = (
        body.classification_group
        or site.get("classification_group")
        or "general"
    ).strip()

    # Collect and dedupe reference URLs while preserving order.
    reference_urls: List[str] = []
    primary_reference = (body.existing_website_url or "").strip()
    if primary_reference:
        reference_urls.append(primary_reference)
    for raw_url in (body.existing_website_urls or []):
        url = (raw_url or "").strip()
        if url and url not in reference_urls:
            reference_urls.append(url)

    if requested_build_mode == "combined" and not reference_urls:
        raise HTTPException(status_code=400, detail="Combined mode requires at least one reference URL")

    reference_usage_map: Dict[str, str] = {}
    for item in (body.reference_usage_by_url or []):
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        usage = str(item.get("usage") or "").strip()
        if not url or not usage:
            continue
        reference_usage_map[url] = usage[:300]

    db.execute(
        "UPDATE websites SET build_mode = %s, output_target = %s, classification_label = %s, classification_group = %s, updated_at = CURRENT_TIMESTAMP() "
        "WHERE website_id = %s",
        (requested_build_mode, requested_output_target, requested_class_label, requested_class_group, website_id),
    )

    # Gather web/social content
    extra_context = ""

    # ── Scrape reference websites if URL(s) provided ───────────────────────────
    scraped_title = None
    nav_links: List[str] = []
    scraped_reference_summaries: List[dict] = []
    reference_images: List[str] = []
    reference_quality: List[dict] = []
    failed_reference_urls: List[str] = []
    if reference_urls:
        for idx, ref_url in enumerate(reference_urls, start=1):
            logger.info("[%s] 🔗 Scraping reference website %d/%d: %s", trace_id, idx, len(reference_urls), ref_url)
            t1 = time.time()
            try:
                per_url_usage = reference_usage_map.get(ref_url, "")
                scraped = scrape_website(ref_url)
                scraped_context = prompt_context_from_scraped_data(scraped)
                # Label this clearly as a reference/competitor site so the AI uses it for
                # domain/industry inspiration but does NOT copy the brand name or identity.
                extra_context += (
                    f"\n\n=== REFERENCE SITE {idx}/{len(reference_urls)} (for domain & content inspiration only) ===\n"
                    f"Reference URL: {ref_url}\n"
                    + (f"How to use this reference: {per_url_usage}\n" if per_url_usage else "") +
                    "The following content was scraped from a reference/competitor website. "
                    "Use it to understand the INDUSTRY, PRODUCTS, SERVICES, and TERMINOLOGY relevant to the build. "
                    "Do NOT use the brand name, logo, email, phone, or identity from this reference site. "
                    "The actual brand being built is specified in the WEBSITE BUILD SPECIFICATION above.\n\n"
                ) + scraped_context

                this_title = scraped.get("title")
                this_nav_links = [l["text"] for l in scraped.get("nav_links", []) if l.get("text")]
                this_images = scraped.get("images", [])
                this_quality = _reference_quality_metrics(scraped)
                if not scraped_title and this_title:
                    scraped_title = this_title
                nav_links.extend(this_nav_links)
                reference_images.extend(img for img in this_images if img not in reference_images)
                reference_quality.append({"url": ref_url, **this_quality})
                scraped_reference_summaries.append({
                    "url": ref_url,
                    "title": this_title,
                    "nav_links": this_nav_links,
                    "images": this_images[:10],
                })
                logger.info("[%s] 🔗 Scraping done for %s in %.1fs", trace_id, ref_url, time.time() - t1)
            except Exception as exc:
                logger.warning("[%s] Could not scrape reference URL %s: %s", trace_id, ref_url, exc)
                failed_reference_urls.append(ref_url)

        # Deduplicate nav links preserving order.
        nav_links = list(dict.fromkeys(nav_links))

        # Combined-mode reference quality check: proceed even if sparse,
        # but record a warning so user-provided context is treated as primary.
        if requested_build_mode == "combined":
            usable = [q for q in reference_quality if _is_reference_usable(q)]
            agg_headings = sum(q.get("headings", 0) for q in reference_quality)
            agg_paragraphs = sum(q.get("paragraphs", 0) for q in reference_quality)
            agg_images = sum(q.get("images", 0) for q in reference_quality)
            agg_nav = sum(q.get("nav_links", 0) for q in reference_quality)

            sparse = (
                len(usable) == 0
                or agg_headings < 2
                or agg_paragraphs < 1
                or (agg_images < 1 and agg_nav < 1)
            )

            if sparse:
                per_ref = "; ".join(
                    f"{q['url']} => title={'yes' if q.get('title') else 'no'}, "
                    f"desc_len={q.get('description_len', 0)}, headings={q.get('headings', 0)}, "
                    f"paras={q.get('paragraphs', 0)}, nav={q.get('nav_links', 0)}, images={q.get('images', 0)}"
                    for q in reference_quality
                ) or "no successful reference extraction"

                failed_hint = (
                    f" Failed URLs: {', '.join(failed_reference_urls)}."
                    if failed_reference_urls else ""
                )

                logger.warning(
                    "[%s] Combined build proceeding with sparse reference extraction. "
                    "Metrics: usable_refs=%s/%s, agg_headings=%s, agg_paragraphs=%s, agg_nav=%s, agg_images=%s. "
                    "Per-reference: %s.%s",
                    trace_id,
                    len(usable),
                    len(reference_urls),
                    agg_headings,
                    agg_paragraphs,
                    agg_nav,
                    agg_images,
                    per_ref,
                    failed_hint,
                )
                extra_context += (
                    "\n\n=== REFERENCE QUALITY WARNING ===\n"
                    "Reference extraction is sparse (limited paragraphs/nav). Use imported fields and user requirements as the primary truth."
                )

    if body.use_web_search:
        logger.info("[%s] 🌐 Running web search...", trace_id)
        t1 = time.time()
        web_context = _normalize_context_text(
            search_for_website_content(body.requirements),
            "No external content found for the provided topic.",
        )
        extra_context += "\n\n=== Web Research ===\n" + web_context
        logger.info("[%s] 🌐 Web search done in %.1fs", trace_id, time.time()-t1)
    if body.use_social_search:
        logger.info("[%s] 📱 Running social media search...", trace_id)
        t1 = time.time()
        social_context = _normalize_context_text(
            social_context_for_topic(body.requirements),
            "No social context found for the provided topic.",
        )
        extra_context += "\n\n=== Social Media Trends ===\n" + social_context
        logger.info("[%s] 📱 Social search done in %.1fs", trace_id, time.time()-t1)

    full_prompt = body.requirements + extra_context

    # ── Assemble full LLM prompt via RequirementsAnalystAgent ─────────────────

    # Keep compatibility with older prompt logic that expects Optional[list].
    # Nav precedence: explicit menu in requirements > user-edited nav chips > scraped nav links.
    user_nav_links: List[str] = []
    req_nav_match = re.search(
        r"NAVIGATION\s*\([^\)]*\)\s*:\s*(.+)",
        body.requirements or "",
        re.I,
    )
    if req_nav_match:
        user_nav_links = [n.strip() for n in req_nav_match.group(1).split("|") if n.strip()]

    nav_links_for_prompt = (user_nav_links or body.categories or nav_links) or None

    analyst_req = AnalystRequest(
        requirements=body.requirements,
        use_web_search=body.use_web_search,
        use_social_search=body.use_social_search,
        existing_website_url=reference_urls[0] if reference_urls else None,
        existing_website_urls=reference_urls or None,
        build_mode=requested_build_mode,
        output_target=requested_output_target,
        categories=body.categories,
        catalog_items=body.catalog_items,
        location=body.location,
        email=body.email,
        phone=body.phone,
        booking_prefix=body.booking_prefix,
        niche=body.niche,
        social_links=body.social_links,
        product_layout_mode=body.product_layout_mode,
        product_image_min_height=body.product_image_min_height,
        product_image_max_height=body.product_image_max_height,
        website_id=website_id,
        include_shopping_cart=body.include_shopping_cart,
        # NOTE: scraped_title is intentionally NOT passed here — it comes from an external
        # reference/competitor URL and must not replace the user's DB site title as the business name.
        # The scraped content is already in extra_context for AI enrichment.
        scraped_title=None,
        nav_links=nav_links_for_prompt,
        classification=site.get("classification", "generic") or "generic",
        classification_label=requested_class_label,
        classification_group=requested_class_group,
        content_depth=body.content_depth,
    )
    full_prompt, cart_features = build_prompt(analyst_req, site, extra_context)

    input_snapshot = {
        "site_name": site.get("title") or site.get("name") or "",
        "requirements": body.requirements,
        "use_web_search": body.use_web_search,
        "use_social_search": body.use_social_search,
        "existing_website_url": reference_urls[0] if reference_urls else None,
        "existing_website_urls": reference_urls,
        "reference_usage_by_url": [
            {"url": u, "usage": reference_usage_map[u]} for u in reference_urls if u in reference_usage_map
        ],
        "build_mode": requested_build_mode,
        "output_target": requested_output_target,
        "classification": site.get("classification", "generic") or "generic",
        "classification_label": requested_class_label,
        "classification_group": requested_class_group,
        "categories": body.categories or [],
        "catalog_items": body.catalog_items or [],
        "location": body.location,
        "email": body.email,
        "phone": body.phone,
        "booking_prefix": body.booking_prefix,
        "niche": body.niche,
        "social_links": body.social_links or {},
        "product_layout_mode": body.product_layout_mode,
        "product_image_min_height": body.product_image_min_height,
        "product_image_max_height": body.product_image_max_height,
        "content_depth": body.content_depth,
        "include_shopping_cart": body.include_shopping_cart,
        "enable_chatbot": bool(site.get("enable_chatbot")),
        "enable_blog": bool(site.get("enable_blog")),
        "enable_livestream": bool(site.get("enable_livestream")),
        "cart_features": cart_features,
        "theme": site.get("theme", "modern") or "modern",
    }
    source_context = {
        "scraped_title": scraped_title,
        "nav_links": nav_links_for_prompt or [],
        "reference_urls": reference_urls,
        "reference_usage_by_url": [
            {"url": u, "usage": reference_usage_map[u]} for u in reference_urls if u in reference_usage_map
        ],
        "reference_sites": scraped_reference_summaries,
        "reference_quality": reference_quality,
        "failed_reference_urls": failed_reference_urls,
        "extra_context": extra_context,
    }

    logger.info("[%s] 🏗  Prompt ready (%d chars, %d cart features, chatbot=%s) — queuing build",
                trace_id, len(full_prompt), len(cart_features), bool(site.get("enable_chatbot")))

    # Mark as queued immediately so the client can start polling
    db.execute(
        "UPDATE websites SET build_status = 'queued', build_job_id = %s, "
        "build_started_at = CURRENT_TIMESTAMP(), build_error = NULL, "
        "input_snapshot_json = %s, source_context_json = %s, updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
        (trace_id, json.dumps(input_snapshot), json.dumps(source_context), website_id),
    )

    # ── Background task — does NOT block the HTTP response ────────────────────
    # Use the DB site title/name as the project folder name — never the scraped reference URL title
    _site_name = site.get("title") or site.get("name") or ""

    def _run_build(
        wid: str,
        prompt: str,
        site_name: str,
        uid: str,
        ip: str,
        tid: str,
        t_start: float,
        theme: str = "modern",
        classification: str = "generic",
        classification_label: str = "Generic",
        classification_group: str = "general",
        build_mode: str = "agentic_only",
        output_target: str = "legacy",
        ref_imgs: list = None,
        wsite_id: str = "",
    ):
        try:
            # ── Log classification context being sent to CrewAI ──
            logger.info(
                "[%s] 🏷️  Classification context for CrewAI: key=%s label='%s' group='%s'",
                tid, classification, classification_label, classification_group
            )
            
            db.execute(
                "UPDATE websites SET build_status = 'running', updated_at = CURRENT_TIMESTAMP() "
                "WHERE website_id = %s",
                (wid,),
            )
            output_path = build_website(
                prompt,
                project_name=site_name,
                theme_key=theme,
                classification=classification,
                classification_label=classification_label,
                classification_group=classification_group,
                build_mode=build_mode,
                output_target=output_target,
                reference_images=ref_imgs,
                website_id=wsite_id,
            )
            local_path = output_path.get("output_dir", "") if isinstance(output_path, dict) else ""
            fallback_used = bool(output_path.get("fallback")) if isinstance(output_path, dict) else False
            fallback_error = output_path.get("error") if isinstance(output_path, dict) else None
            next_status = "fallback" if fallback_used else "built"

            row = db.fetchone(
                "SELECT input_snapshot_json, source_context_json FROM websites WHERE website_id = %s",
                (wid,),
            ) or {}
            snapshot_obj = _safe_json_loads(row.get("input_snapshot_json"), {})
            source_obj = _safe_json_loads(row.get("source_context_json"), {})
            narrative = _generate_build_narrative(wid, snapshot_obj, source_obj, local_path)
            source_obj["build_narrative"] = narrative
            _log_build_narrative(wid, narrative)
            if any(check.get("blocking") for check in narrative["checks"]):
                next_status = "error"
                fallback_error = "Generated content does not match the supplied business niche; review the staging output and rebuild."

            db.execute(
                "UPDATE websites SET build_status = %s, "
                "build_error = %s, local_path = %s, source_context_json = %s, updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
                (next_status, fallback_error, local_path, json.dumps(source_obj), wid),
            )
            log_event("website_built", user_id=uid, website_id=wid, ip_address=ip)
            logger.info("[%s] 🎉 BUILD COMPLETE  website_id=%s  total=%.1fs",
                        tid, wid, time.time() - t_start)
        except Exception as exc:
            logger.exception("[%s] ❌ build_website FAILED after %.1fs: %s",
                             tid, time.time() - t_start, exc)
            db.execute(
                "UPDATE websites SET build_status = 'error', status = 'error', "
                "build_error = %s, updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
                (str(exc)[:1000], wid),
            )

    background_tasks.add_task(
        _run_build,
        website_id, full_prompt, _site_name, user_id,
        request.client.host, trace_id, t0,
        site.get("theme", "modern") or "modern",
        site.get("classification", "generic") or "generic",
        requested_class_label,
        requested_class_group,
        requested_build_mode,
        requested_output_target,
        reference_images or [],
        website_id,
    )

    # Optionally include the JWT token from the Authorization header if present
    token = None
    auth_header = request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1]

    response = {
        "message": "Build queued. Use GET /websites/{id}/build-status to track progress.",
        "job_id":    trace_id,
        "status":    "queued",
        "website_id": website_id,
        "build_mode": requested_build_mode,
        "output_target": requested_output_target,
    }
    if token:
        response["token"] = token
    return response


@router.get("/{website_id}/build-status")
async def get_build_status(
    website_id: str,
    current_user: dict = Depends(require_app_user_or_above),
):
    """
    Poll this endpoint after calling POST /{website_id}/build.

    Possible build_status values:
      • queued   — job accepted, worker not yet started
      • running  — agent pipeline actively executing
      • built    — completed successfully
            • fallback — completed with static fallback output
      • error    — build failed; see build_error for detail
    """
    user_id = current_user["sub"]
    site = _fetch_visible_website(
        website_id,
        current_user,
        "website_id, name, status, build_status, build_job_id, build_started_at, build_error",
    )
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")

    build_status = site.get("build_status") or "idle"
    response = {
        "website_id":      website_id,
        "name":            site.get("name"),
        "build_status":    build_status,
        "job_id":          site.get("build_job_id"),
        "started_at":      str(site.get("build_started_at") or ""),
        "complete":        build_status in ("built", "fallback", "error"),
        "success":         build_status in ("built", "fallback"),
    }
    if build_status == "error":
        response["error"] = site.get("build_error")

    return response


@router.get("/{website_id}/build-narrative")
async def get_build_narrative(
    website_id: str,
    current_user: dict = Depends(require_app_user_or_above),
):
    """Return a concrete post-build narrative explaining what happened and why."""
    user_id = current_user["sub"]
    site = _fetch_visible_website(
        website_id,
        current_user,
        "website_id, name, build_status, local_path, input_snapshot_json, source_context_json",
    )
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")

    source_obj = _safe_json_loads(site.get("source_context_json"), {})
    narrative = source_obj.get("build_narrative")

    if not narrative:
        snapshot_obj = _safe_json_loads(site.get("input_snapshot_json"), {})
        narrative = _generate_build_narrative(
            website_id,
            snapshot_obj,
            source_obj,
            site.get("local_path") or "",
        )
        source_obj["build_narrative"] = narrative
        db.execute(
            "UPDATE websites SET source_context_json = %s, updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
            (json.dumps(source_obj), website_id),
        )
        _log_build_narrative(website_id, narrative)

    return {
        "website_id": website_id,
        "name": site.get("name"),
        "build_status": site.get("build_status"),
        "narrative": narrative,
    }


@router.get("/{website_id}/build-stream")
async def build_status_stream(
    website_id: str,
    request: Request,
    token: str = Query(default=""),
):
    """
    Server-Sent Events stream for real-time build progress.

    Auth: pass JWT as ?token=<bearer> (EventSource can't set headers).
        Emits JSON events every 2 seconds until build_status is terminal.
        Connection guardrails:
            - Max stream duration: 5 minutes
            - Cleanup on client disconnect via generator finalizer
    """
    from services.auth_service import decode_access_token
    payload = decode_access_token(token)
    if not payload:
        # Return an error event and close
        async def _auth_error():
            yield f"data: {json.dumps({'error': 'unauthorized'})}\n\n"
        return StreamingResponse(_auth_error(), media_type="text/event-stream")

    user_id = payload.get("sub")
    can_view_all = has_global_website_access(payload)

    async def _event_generator():
        poll_interval_sec = 2
        max_duration_sec = 300
        max_ticks = max_duration_sec // poll_interval_sec
        ticks = 0
        try:
            while ticks < max_ticks:
                if await request.is_disconnected():
                    logger.info("SSE build-stream client disconnected: website_id=%s user_id=%s", website_id, user_id)
                    return

                if can_view_all:
                    site = db.fetchone(
                        """SELECT build_status, build_error FROM websites
                           WHERE website_id = %s""",
                        (website_id,),
                    )
                else:
                    site = db.fetchone(
                        """SELECT build_status, build_error FROM websites
                           WHERE website_id = %s AND user_id = %s""",
                        (website_id, user_id),
                    )
                if not site:
                    yield f"data: {json.dumps({'build_status': 'not_found'})}\n\n"
                    return

                status = site.get("build_status") or "idle"
                payload_data = json.dumps({"build_status": status, "error": site.get("build_error")})
                yield f"data: {payload_data}\n\n"

                if status in ("built", "fallback", "error"):
                    return

                await asyncio.sleep(poll_interval_sec)
                ticks += 1

            yield f"data: {json.dumps({'build_status': 'timeout'})}\n\n"
        finally:
            logger.debug("SSE build-stream cleanup complete for website_id=%s user_id=%s", website_id, user_id)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{website_id}/staged-html")
async def get_staged_html(
    website_id: str,
    entry_path: Optional[str] = None,
    current_user: dict = Depends(require_app_user_or_above),
):
    """Return the selected staged HTML page plus artifact metadata."""
    user_id = current_user["sub"]
    site = _fetch_visible_website(website_id, current_user, "local_path")
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")
    local_path = site.get("local_path") or ""
    if not local_path:
        raise HTTPException(status_code=404, detail="Website has not been built yet")
    manifest = _read_staged_manifest(local_path)
    selected_entry = (entry_path or manifest.get("entry_html") or STAGING_CONTRACT.entry_html).strip().lstrip("/\\")
    index_file = _staged_entry_file(local_path, selected_entry)
    if not os.path.isfile(index_file):
        raise HTTPException(status_code=404, detail=f"{selected_entry} not found in staging area")
    with open(index_file, "r", encoding="utf-8") as f:
        html = f.read()
    html_hash = _html_sha256(html)
    rel_entry = Path(index_file).relative_to(Path(local_path)).as_posix()
    snapshot = _staged_artifacts_snapshot(local_path, rel_entry)
    if manifest:
        snapshot.update({"manifest": manifest})
    snapshot["manifest_etag"] = _current_manifest_etag(local_path)
    return {"html": html, "html_hash": html_hash, "path": index_file, "staging": snapshot}


@router.put("/{website_id}/staged-html")
async def put_staged_html(
    website_id: str,
    body: StagedHtmlRequest,
    current_user: dict = Depends(require_app_user_or_above),
):
    """Overwrite the staged entry page and refresh the artifact manifest."""
    user_id = current_user["sub"]
    site = _fetch_visible_website(website_id, current_user, "local_path")
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")
    local_path = site.get("local_path") or ""
    if not local_path:
        raise HTTPException(status_code=404, detail="Website has not been built yet")
    os.makedirs(local_path, exist_ok=True)
    entry_path = (body.entry_path or STAGING_CONTRACT.entry_html).strip().lstrip("/\\") or STAGING_CONTRACT.entry_html
    index_file = _staged_entry_file(local_path, entry_path)
    expected_hash = (body.expected_hash or "").strip().lower()
    if expected_hash:
        current_html = ""
        if os.path.isfile(index_file):
            with open(index_file, "r", encoding="utf-8") as f:
                current_html = f.read()
        current_hash = _html_sha256(current_html)
        if expected_hash != current_hash:
            raise HTTPException(
                status_code=409,
                detail=f"Staging page changed since last load. Refresh and retry. current_hash={current_hash}",
            )

    os.makedirs(os.path.dirname(index_file), exist_ok=True)
    with open(index_file, "w", encoding="utf-8") as f:
        f.write(body.html)
    html_hash = _html_sha256(body.html)
    manifest = _write_staged_manifest(local_path, entry_path)
    db.execute(
        "UPDATE websites SET build_status = 'staged', updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
        (website_id,),
    )
    return {"saved": True, "path": index_file, "html_hash": html_hash, "staging": manifest}


@router.post("/{website_id}/staged-home")
async def set_staged_home_entry(
    website_id: str,
    body: StagedHomeRequest,
    current_user: dict = Depends(require_app_user_or_above),
):
    """Set the staging home/entry HTML page without changing file contents."""
    site = _fetch_visible_website(website_id, current_user, "local_path")
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")
    local_path = site.get("local_path") or ""
    if not local_path:
        raise HTTPException(status_code=404, detail="Website has not been built yet")

    expected_manifest_etag = (body.expected_manifest_etag or "").strip().lower()
    if expected_manifest_etag:
        current_manifest_etag = _current_manifest_etag(local_path)
        if expected_manifest_etag != current_manifest_etag:
            raise HTTPException(
                status_code=409,
                detail=f"Staging manifest changed since last load. Refresh and retry. current_manifest_etag={current_manifest_etag}",
            )

    entry_path = (body.entry_path or "").strip().lstrip("/\\")
    if not entry_path:
        raise HTTPException(status_code=400, detail="entry_path is required")
    if not entry_path.lower().endswith((".html", ".htm")):
        raise HTTPException(status_code=400, detail="entry_path must be an HTML file")
    if any(part in ("..", "") for part in Path(entry_path).parts):
        raise HTTPException(status_code=400, detail="Invalid entry_path")

    root = Path(local_path).resolve()
    target = Path(_staged_entry_file(local_path, entry_path)).resolve()
    if root not in [target, *target.parents]:
        raise HTTPException(status_code=400, detail="Invalid entry_path")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Selected page file does not exist")

    rel_entry = target.relative_to(root).as_posix()
    manifest = _write_staged_manifest(local_path, rel_entry)
    db.execute(
        "UPDATE websites SET build_status = 'staged', updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
        (website_id,),
    )
    return {"saved": True, "staging": manifest}


@router.post("/{website_id}/import-staging-package")
async def import_staging_package(
    website_id: str,
    file: UploadFile = File(...),
    entry_path: Optional[str] = Form(default=None),
    current_user: dict = Depends(require_app_user_or_above),
):
    """Import a standalone HTML/HTM file or ZIP website package into staging."""
    site = _fetch_visible_website(website_id, current_user, "website_id, name, local_path")
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")

    filename = str(file.filename or "").strip()
    suffix = Path(filename).suffix.lower()
    if suffix not in {".zip", ".html", ".htm"}:
        raise HTTPException(status_code=400, detail="Only .zip, .html, or .htm files are supported")

    payload = await file.read()
    if not payload:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if len(payload) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds size limit")

    site_root = _resolve_import_staging_dir(site)
    staging_root = _output_staging_root()
    if not _is_path_within(staging_root, site_root):
        raise HTTPException(status_code=400, detail="Invalid staging directory")

    site_root.mkdir(parents=True, exist_ok=True)
    _ensure_staging_layout_dirs(site_root)

    imported_artifacts: List[str] = []

    if suffix in {".html", ".htm"}:
        current_manifest = _read_staged_manifest(str(site_root))
        fallback_entry = str(current_manifest.get("entry_html") or STAGING_CONTRACT.entry_html or "index.html")
        target_entry = _normalize_import_entry_path(entry_path, fallback_name=fallback_entry)
        html_text = _apply_basic_html_standards(_decode_uploaded_text(payload))
        target_file = (site_root / target_entry).resolve()
        if not _is_path_within(site_root, target_file):
            raise HTTPException(status_code=400, detail="Invalid entry path")
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(html_text, encoding="utf-8")
        imported_artifacts.append(target_file.relative_to(site_root).as_posix())
    else:
        _clear_directory_contents(site_root)
        _ensure_staging_layout_dirs(site_root)
        try:
            imported_artifacts = _extract_zip_into_staging(payload, site_root)
        except zipfile.BadZipFile:
            raise HTTPException(status_code=400, detail="Invalid ZIP file")

    if not imported_artifacts:
        raise HTTPException(status_code=422, detail="No importable files found in package")

    imported_artifacts = _normalize_imported_assets(site_root, imported_artifacts)

    resolved_entry = _choose_import_entry(imported_artifacts, requested_entry=entry_path)
    entry_file = site_root / resolved_entry
    if not entry_file.exists():
        raise HTTPException(status_code=422, detail="Resolved entry file is missing after import")

    manifest = _write_staged_manifest(str(site_root), resolved_entry)
    db.execute(
        "UPDATE websites SET local_path = %s, build_status = 'staged', updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
        (str(site_root), website_id),
    )
    return ImportPackageResult(
        saved=True,
        website_id=website_id,
        local_path=str(site_root),
        entry_path=resolved_entry,
        imported_files=len(imported_artifacts),
        staging=manifest,
    ).dict()


@router.get("/{website_id}/page-templates")
async def get_page_templates(
    website_id: str,
    current_user: dict = Depends(require_app_user_or_above),
):
    """Return classification-scoped recommended templates and global template library."""
    site = _fetch_visible_website(website_id, current_user, "website_id, classification")
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")

    _ensure_template_catalog_seeded()
    class_key = (site.get("classification") or "generic").strip()

    recommended = db.fetchall(
        """
        SELECT pt.template_key, pt.template_name, pt.classification_key, pt.base_type,
               pt.description, pt.template_dir, pt.preview_html_path, pt.thumbnail_path,
               ctm.priority
        FROM page_templates pt
        JOIN classification_template_map ctm ON ctm.template_id = pt.template_id
        WHERE ctm.classification_key = %s AND pt.is_active = 1
        ORDER BY ctm.priority ASC, pt.template_name ASC
        """,
        (class_key,),
    )
    all_templates = db.fetchall(
        """
        SELECT template_key, template_name, classification_key, base_type,
               description, template_dir, preview_html_path, thumbnail_path, sort_order
        FROM page_templates
        WHERE is_active = 1
        ORDER BY classification_key ASC, sort_order ASC, template_name ASC
        """
    )

    blank = {
        "template_key": "blank",
        "template_name": "Blank Starter Page",
        "classification_key": class_key,
        "base_type": "blank",
        "description": "Start with a simple hero/title block and build freely.",
        "template_dir": "",
        "preview_html_path": "",
        "thumbnail_path": "",
    }
    return {
        "classification": class_key,
        "recommended": recommended,
        "all_templates": all_templates,
        "blank_template": blank,
    }


@router.post("/{website_id}/pages/create")
async def create_page_from_template(
    website_id: str,
    body: CreatePageFromTemplateRequest,
    current_user: dict = Depends(require_app_user_or_above),
):
    """Create a new staged page from template disk files and optional shared shell includes."""
    site = _fetch_visible_website(website_id, current_user, "website_id, name, local_path")
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")
    local_path = site.get("local_path") or ""
    if not local_path:
        raise HTTPException(status_code=404, detail="Website has not been built yet")

    expected_manifest_etag = (body.expected_manifest_etag or "").strip().lower()
    if expected_manifest_etag:
        current_manifest_etag = _current_manifest_etag(local_path)
        if expected_manifest_etag != current_manifest_etag:
            raise HTTPException(
                status_code=409,
                detail=f"Staging manifest changed since last load. Refresh and retry. current_manifest_etag={current_manifest_etag}",
            )

    _ensure_template_catalog_seeded()

    root = Path(local_path).resolve()
    root.mkdir(parents=True, exist_ok=True)
    conflict_mode = (body.conflict_mode or "overwrite").strip().lower()
    if conflict_mode not in {"overwrite", "duplicate"}:
        conflict_mode = "overwrite"

    rel_entry = _normalize_entry_path(body.entry_path)
    if conflict_mode == "duplicate" and (root / rel_entry).exists():
        rel_entry = _next_duplicate_path(root, rel_entry)
    target = (root / rel_entry).resolve()
    if root not in [target, *target.parents]:
        raise HTTPException(status_code=400, detail="Invalid page path")
    target.parent.mkdir(parents=True, exist_ok=True)

    template_key = (body.template_key or "blank").strip()
    frag_html = _default_blank_template_html()
    if template_key and template_key != "blank":
        rec = db.fetchone(
            "SELECT preview_html_path FROM page_templates WHERE template_key = %s AND is_active = 1",
            (template_key,),
        )
        if not rec:
            raise HTTPException(status_code=404, detail="Template not found")
        preview_path = str(rec.get("preview_html_path") or "").strip()
        preview_file = (_APP_ROOT / preview_path).resolve() if preview_path else None
        if not preview_file or not preview_file.is_file():
            raise HTTPException(status_code=404, detail="Template preview file missing")
        frag_html = _read_text_file(preview_file, _default_blank_template_html())

    manifest = _read_staged_manifest(local_path)
    home_entry = (manifest.get("entry_html") or STAGING_CONTRACT.entry_html).strip().lstrip("/\\") or STAGING_CONTRACT.entry_html
    home_html = _read_text_file((root / home_entry), "")
    head_html = _extract_head_html(home_html)

    retain_header = bool(body.retain_header)
    retain_menu = bool(body.retain_menu)
    retain_footer = bool(body.retain_footer)
    if retain_menu:
        retain_header = True

    partials_dir = root / "partials"
    include_base = Path(os.path.relpath(partials_dir, target.parent)).as_posix()
    if include_base == ".":
        include_base = "partials"
    include_header = f"{include_base}/header.html"
    include_menu = f"{include_base}/menu.html"
    include_footer = f"{include_base}/footer.html"
    include_loader_src = f"{include_base}/include-partials.js"

    shell_chunks = []
    if retain_header or retain_menu or retain_footer:
        _ensure_site_partials(local_path, home_entry, fallback_title=(site.get("name") or "Website"))
        if retain_header:
            shell_chunks.append(f'<div data-wb-include="{include_header}"></div>')
        if retain_menu:
            shell_chunks.append(f'<div data-wb-include="{include_menu}"></div>')

    shell_chunks.append(frag_html)

    if retain_footer:
        shell_chunks.append(f'<div data-wb-include="{include_footer}"></div>')

    body_html = "\n".join(shell_chunks)
    include_loader = f"<script src=\"{include_loader_src}\"></script>" if (retain_header or retain_menu or retain_footer) else ""
    final_html = f"<!doctype html><html>{head_html}<body>{body_html}{include_loader}</body></html>"

    target.write_text(final_html, encoding="utf-8")

    refreshed = _write_staged_manifest(local_path, home_entry)
    db.execute(
        "UPDATE websites SET build_status = 'staged', updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
        (website_id,),
    )
    return {
        "saved": True,
        "entry_path": rel_entry,
        "path": str(target),
        "staging": refreshed,
    }


@router.post("/{website_id}/deploy")
async def deploy_website(website_id: str, request: Request,
                         current_user: dict = Depends(require_app_user_or_above)):
    import datetime
    user_id = current_user["sub"]
    print(f"[deploy] {datetime.datetime.now().isoformat()} user={user_id} website_id={website_id} from={request.client.host}")
    site = _fetch_visible_website(website_id, current_user)
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")

    local_path = site.get("local_path") or ""

    # ── S3 deploy ──────────────────────────────────────────────────────────
    has_s3_creds = bool(settings.AWS_ACCESS_KEY_ID and settings.S3_BUCKET_NAME)
    if site["hosting_env"] == "s3" and has_s3_creds:
        url = deploy_to_s3(
            local_dir=local_path or settings.OUTPUT_DIR,
            bucket_name=site.get("s3_bucket") or settings.S3_BUCKET_NAME or "",
            access_key=settings.AWS_ACCESS_KEY_ID or "",
            secret_key=settings.AWS_SECRET_ACCESS_KEY or "",
            region=settings.AWS_REGION,
            prefix=website_id,
        )
        if not url:
            raise HTTPException(status_code=500, detail="S3 deployment failed. Check AWS credentials.")
        db.execute(
            "UPDATE websites SET s3_url = %s, status = 'live', updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
            (url, website_id),
        )
        log_event("website_deployed", user_id=user_id, website_id=website_id,
                  ip_address=request.client.host, meta={"url": url})
        return {"url": url, "target": "s3"}

    # ── Local / Go-Live deploy (copy staging → output/published/<website_id>/) ──
    if not local_path or not os.path.isdir(local_path):
        raise HTTPException(status_code=400, detail="No staged build found. Build the website first.")
    import shutil
    published_dir = os.path.join("output", "published", website_id)
    if os.path.exists(published_dir):
        shutil.rmtree(published_dir)
    shutil.copytree(local_path, published_dir)
    bundle_stats = _bundle_local_upload_assets(published_dir)
    # Also bundle all referenced local assets (img, css, js, fonts)
    all_asset_stats = _bundle_all_local_assets(published_dir, local_path)

    # ── Optional Google Drive deploy for full website files ────────────────
    if (site.get("image_storage_backend") or "").strip().lower() == "gdrive":
        cfg_raw = site.get("image_storage_config")
        cfg = {}
        if isinstance(cfg_raw, dict):
            cfg = cfg_raw
        elif isinstance(cfg_raw, str) and cfg_raw.strip():
            try:
                cfg = json.loads(cfg_raw)
            except Exception:
                cfg = {}

        secrets = decrypt_json(site.get("image_storage_secrets_enc"))
        service_account_file = (
            str((secrets or {}).get("service_account_file") or "").strip()
            or os.getenv("GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE", "")
        )
        oauth_token = str((secrets or {}).get("oauth_token") or "").strip()
        folder_id = (
            str(cfg.get("folder_id") or "").strip()
            or os.getenv("GOOGLE_DRIVE_FOLDER_ID", "")
        )

        if folder_id and (service_account_file or oauth_token):
            try:
                gdrive_result = deploy_directory_to_gdrive(
                    local_dir=published_dir,
                    parent_folder_id=folder_id,
                    site_folder_name=f"{site.get('name') or 'website'}-{website_id[:8]}",
                    service_account_file=service_account_file,
                    oauth_token=oauth_token,
                )
            except Exception as exc:
                logger.exception("Google Drive deploy failed for website_id=%s", website_id)
                raise HTTPException(status_code=500, detail=str(exc))
            if gdrive_result and gdrive_result.get("url"):
                gdrive_url = gdrive_result.get("url")
                db.execute(
                    "UPDATE websites SET status = 'live', live_url = %s, updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
                    (gdrive_url, website_id),
                )
                log_event("website_deployed", user_id=user_id, website_id=website_id,
                          ip_address=request.client.host, meta={
                              "url": gdrive_url,
                              "target": "gdrive",
                              "folder_id": gdrive_result.get("folder_id"),
                              "folder_name": gdrive_result.get("folder_name"),
                              "files_uploaded": gdrive_result.get("files_uploaded", 0),
                              "bundled_refs": bundle_stats.get("rewritten_refs", 0),
                              "bundled_files": bundle_stats.get("copied_files", 0),
                              "all_asset_refs": all_asset_stats.get("rewritten_refs", 0),
                              "all_asset_files": all_asset_stats.get("copied_files", 0),
                          })
                return {
                    "url": gdrive_url,
                    "target": "gdrive",
                    "folder_id": gdrive_result.get("folder_id"),
                    "folder_name": gdrive_result.get("folder_name"),
                    "files_uploaded": gdrive_result.get("files_uploaded", 0),
                    "bundled_refs": bundle_stats.get("rewritten_refs", 0),
                    "bundled_files": bundle_stats.get("copied_files", 0),
                    "all_asset_refs": all_asset_stats.get("rewritten_refs", 0),
                    "all_asset_files": all_asset_stats.get("copied_files", 0),
                }
            raise HTTPException(
                status_code=500,
                detail="Google Drive deployment failed. Verify credentials and folder access.",
            )

        missing = []
        if not folder_id:
            missing.append("folder id")
        if not service_account_file and not oauth_token:
            missing.append("credentials (service_account_file or oauth_token)")
        raise HTTPException(
            status_code=400,
            detail=f"Google Drive deployment is configured but missing {' and '.join(missing)}. Set these in Storage settings.",
        )

    live_url = f"/output/published/{website_id}/index.html"
    # Keep local_path pointing to staging so editor/preview still works
    db.execute(
        "UPDATE websites SET status = 'live', live_url = %s, updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
        (live_url, website_id),
    )
    log_event("website_deployed", user_id=user_id, website_id=website_id,
              ip_address=request.client.host, meta={"url": live_url, "target": "local"})
    return {"url": live_url, "target": "local"}


def _prepare_staged_theme(site: dict, website_id: str, theme_key: str) -> list:
    local_path = site.get("local_path") or ""
    if not local_path:
        return []
    root = Path(local_path).resolve()
    if not _is_path_within(_output_staging_root(), root) or root == _output_staging_root():
        raise HTTPException(status_code=400, detail="Invalid staging directory")
    manifest = _read_staged_manifest(str(root))
    entry = Path(_staged_entry_file(str(root), manifest.get("entry_html") or "index.html")).resolve()
    if not _is_path_within(root, entry) or not entry.is_file():
        raise HTTPException(status_code=409, detail="Staged page was not found")
    original_html = entry.read_text(encoding="utf-8")
    soup = BeautifulSoup(original_html, "html.parser")
    changes = []
    seen = set()
    for link in soup.find_all("link", href=True):
        if "stylesheet" not in [value.lower() for value in (link.get("rel") or [])]:
            continue
        href = urlparse(link["href"])
        if href.scheme or href.netloc or href.path.startswith("/"):
            continue
        path = (entry.parent / unquote(href.path)).resolve()
        if not _is_path_within(root, path) or path in seen or not path.is_file() or path.suffix.lower() != ".css":
            continue
        seen.add(path)
        original_css = path.read_text(encoding="utf-8")
        updated_css = apply_theme_to_css(original_css, theme_key)
        if updated_css is not None:
            changes.append((path, original_css, updated_css))
    if not changes:
        raise HTTPException(status_code=409, detail="No supported theme-token stylesheet found in staging")

    marker = 'id="wb-theme-updates"'
    if marker not in original_html:
        if not re.search(r"</head\s*>", original_html, re.I):
            raise HTTPException(status_code=409, detail="Staged page has no head element for live theme updates")
        channel = json.dumps("wb-theme-" + website_id)
        script = (
            f'<script {marker}>'
            f'if("BroadcastChannel" in window){{const channel=new BroadcastChannel({channel});'
            'channel.onmessage=()=>{document.querySelectorAll(\'link[rel~="stylesheet"]\').forEach(link=>{'
            'const url=new URL(link.href,document.baseURI);if(url.origin===location.origin){'
            'url.searchParams.set("wb_theme",Date.now());link.href=url.href;}});};}'
            '</script>\n'
        )
        updated_html = re.sub(r"</head\s*>", lambda match: script + match.group(0), original_html, count=1, flags=re.I)
        changes.append((entry, original_html, updated_html))
    return changes


@router.patch("/{website_id}")
async def update_website(website_id: str, body: UpdateWebsiteRequest,
                         current_user: dict = Depends(require_client_or_above)):
    user_id = current_user["sub"]
    role = current_user.get("role", "app_user")

    if role == "client":
        # Clients may only edit their own linked website
        u = db.fetchone("SELECT client_website_id FROM users WHERE user_id = ?", (user_id,))
        if not u or u.get("client_website_id") != website_id:
            raise HTTPException(status_code=403, detail="Clients can only edit their own website")
        site = db.fetchone("SELECT website_id, local_path FROM websites WHERE website_id = ?", (website_id,))
    elif has_global_website_access(current_user):
        # Superusers can edit any website
        site = db.fetchone("SELECT website_id, local_path FROM websites WHERE website_id = ?", (website_id,))
    else:
        # Regular app_users can only edit their own websites
        site = db.fetchone(
            "SELECT website_id, local_path FROM websites WHERE website_id = %s AND user_id = %s",
            (website_id, user_id),
        )
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")

    updates = {k: v for k, v in body.dict().items() if v is not None}
    if not updates:
        return {"message": "Nothing to update"}

    theme_changes = []
    if "theme" in updates:
        if updates["theme"] not in THEMES:
            raise HTTPException(status_code=400, detail="Unknown theme")
        theme_changes = _prepare_staged_theme(site, website_id, updates["theme"])

    if "image_storage_config" in updates and not isinstance(updates["image_storage_config"], str):
        updates["image_storage_config"] = json.dumps(updates["image_storage_config"] or {})

    if "image_storage_secrets" in updates:
        secrets = updates.pop("image_storage_secrets") or {}
        if not isinstance(secrets, dict):
            raise HTTPException(status_code=400, detail="image_storage_secrets must be a JSON object")
        if secrets:
            if not can_encrypt():
                raise HTTPException(status_code=400, detail="Server encryption key missing. Set STORAGE_SECRETS_KEY")
            updates["image_storage_secrets_enc"] = encrypt_json(secrets)

    set_clause = ", ".join(f"{k} = %s" for k in updates)
    values = tuple(updates.values()) + (website_id,)
    written = []
    try:
        for path, original, updated in theme_changes:
            written.append((path, original))
            path.write_text(updated, encoding="utf-8")
        db.execute(
            f"UPDATE websites SET {set_clause}, updated_at = CURRENT_TIMESTAMP() WHERE website_id = %s",
            values,
        )
    except Exception:
        for path, original in written:
            path.write_text(original, encoding="utf-8")
        raise
    return {"message": "Website updated", "theme_applied": bool(theme_changes)}


@router.delete("/{website_id}")
async def delete_website(website_id: str, current_user: dict = Depends(require_app_user_or_above)):
    user_id = current_user["sub"]

    if has_global_website_access(current_user):
        # Superusers can delete any website
        site = db.fetchone("SELECT website_id FROM websites WHERE website_id = ?", (website_id,))
    else:
        # Regular users can only delete their own websites
        site = db.fetchone(
            "SELECT website_id FROM websites WHERE website_id = %s AND user_id = %s",
            (website_id, user_id),
        )
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")

    # Cascade delete related records before deleting the website
    # This prevents orphaned data and foreign key constraint issues
    related_tables = [
        "monitor_checks",
        "monitor_incidents",
        "website_uploaded_images",
        "website_uploaded_media",
        "activity_log",
        "payment_configs",
        "cart_items",
        "cart_categories",
        "carts",
        "orders",
        "feedback",
        "advertisements",
        "coupons",
        "notification_campaigns",
        "products",
        "product_categories",
    ]

    for table in related_tables:
        db.execute(f"DELETE FROM {table} WHERE website_id = %s", (website_id,))

    # Clear client_website_id for users linked to this website
    db.execute("UPDATE users SET client_website_id = NULL WHERE client_website_id = %s", (website_id,))

    # Finally, delete the website itself
    db.execute("DELETE FROM websites WHERE website_id = %s", (website_id,))
    _plan_limit_cache_bump(user_id, -1)
    return {"message": "Website deleted"}


@router.get("/{website_id}/domain-instructions")
async def domain_instructions(website_id: str, current_user: dict = Depends(get_current_user)):
    site = _fetch_visible_website(website_id, current_user, "domain, s3_bucket")
    if not site or not site["domain"]:
        raise HTTPException(status_code=400, detail="No custom domain set for this website")
    return {
        "instructions": custom_domain_instructions(
            site["domain"], site["s3_bucket"] or "", settings.AWS_REGION
        )
    }


@router.get("/my")
async def list_my_websites(
    page:  int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(require_client_or_above),
):
    """Return websites visible to the current user (paginated).
    - app_user: all their own websites
    - client: only their single linked website (client_website_id)
    - sub-user (owner_id set): their owner's websites
    """
    user_id = current_user["sub"]
    role = current_user.get("role", "app_user")
    offset = (page - 1) * limit

    if role == "client":
        # Clients see only the one website they are linked to
        u = db.fetchone("SELECT client_website_id FROM users WHERE user_id = ?", (user_id,))
        website_id = u.get("client_website_id") if u else None
        if not website_id:
            return {"items": [], "total": 0, "page": page, "pages": 1}
        site = db.fetchone(
            "SELECT website_id, name, title, theme, classification, classification_label, classification_group, build_mode, output_target, "
            "status, domain, s3_url, cart_features, image_storage_backend, image_storage_config, "
            "enable_chatbot, enable_blog, enable_livestream, local_path, build_status, created_at, updated_at "
            "FROM websites WHERE website_id = ?",
            (website_id,),
        )
        items = [site] if site else []
        return {"items": items, "total": len(items), "page": 1, "pages": 1}

    # app_user / superuser — also follow owner_id for sub-users
    u = db.fetchone("SELECT owner_id FROM users WHERE user_id = ?", (user_id,))
    owner_id = u.get("owner_id") if u else None
    effective_id = owner_id if owner_id else user_id

    if has_global_website_access(current_user):
        total_row = db.fetchone("SELECT COUNT(*) AS cnt FROM websites")
        total = total_row["cnt"] if total_row else 0
        items = db.fetchall(
            f"SELECT {WEBSITE_LIST_COLUMNS} FROM websites ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ) or []
        staging_root = _output_staging_root()
        registered_paths = {
            Path(row["local_path"]).resolve()
            for row in (db.fetchall("SELECT local_path FROM websites WHERE local_path IS NOT NULL") or [])
            if row.get("local_path")
        }
        staging_builds = []
        if staging_root.is_dir():
            for folder in sorted(staging_root.iterdir(), key=lambda path: path.name.lower()):
                entry = folder / "index.html"
                if folder.is_symlink() or not folder.is_dir() or entry.is_symlink() or not entry.is_file():
                    continue
                if folder.resolve() in registered_paths:
                    continue
                staging_builds.append({
                    "name": folder.name,
                    "url": f"/output/staging/{quote(folder.name, safe='')}/index.html",
                })
    else:
        total_row = db.fetchone("SELECT COUNT(*) AS cnt FROM websites WHERE user_id = ?", (effective_id,))
        total = total_row["cnt"] if total_row else 0
        items = db.fetchall(
            f"SELECT {WEBSITE_LIST_COLUMNS} FROM websites WHERE user_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (effective_id, limit, offset),
        ) or []
    response = {"items": items, "total": total, "page": page, "pages": max(1, -(-total // limit))}
    if has_global_website_access(current_user):
        response["staging_builds"] = staging_builds
    return response


@router.get("")
async def list_websites(
    page:  int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
):
    user_id = current_user["sub"]
    offset  = (page - 1) * limit

    if has_global_website_access(current_user):
        total_row = db.fetchone("SELECT COUNT(*) AS cnt FROM websites")
        total = total_row["cnt"] if total_row else 0
        items = db.fetchall(
            f"SELECT {WEBSITE_LIST_COLUMNS} FROM websites ORDER BY created_at DESC LIMIT %s OFFSET %s",
            (limit, offset),
        ) or []
    else:
        total_row = db.fetchone(
            "SELECT COUNT(*) AS cnt FROM websites WHERE user_id = %s",
            (user_id,),
        )
        total = total_row["cnt"] if total_row else 0
        items = db.fetchall(
            f"SELECT {WEBSITE_LIST_COLUMNS} FROM websites WHERE user_id = %s ORDER BY created_at DESC LIMIT %s OFFSET %s",
            (user_id, limit, offset),
        ) or []
    return {
        "items": items,
        "total": total,
        "page":  page,
        "pages": max(1, -(-total // limit)),
    }


@router.get("/themes")
async def list_themes():
    return [{"key": k, **{f: v for f, v in v.items() if f == "label"}} for k, v in THEMES.items()]
