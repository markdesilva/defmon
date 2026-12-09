import asyncio
import difflib
import fcntl
import json
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from playwright.async_api import async_playwright
from core.alerter import dispatch_site_alerts
from core.checker import (
    capture_page_async,
    compare_images,
    extract_security_manifest,
    get_network_telemetry,
)

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config" / "targets.json"
DATA_DIR = BASE_DIR / "data"
BASELINE_DIR = DATA_DIR / "baseline"
CURRENT_DIR = DATA_DIR / "current"
DIFFS_DIR = DATA_DIR / "diffs"
STATUS_PATH = DATA_DIR / "status.json"
LOCK_PATH = DATA_DIR / ".monitor.lock"

MAX_HISTORY = 60
DEFAULT_CONCURRENCY = 5
DEFAULT_RETRY_ATTEMPTS = 3
DEFAULT_RETRY_DELAY_SEC = 10

for d in (BASELINE_DIR, CURRENT_DIR, DIFFS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def make_slug(site_id: str, path: str) -> str:
    clean_path = re.sub(r"[^a-zA-Z0-9]", "_", path).strip("_") or "root"
    return f"{site_id}__{clean_path}"


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def load_status() -> dict:
    """Merges configured targets with persisted check results so uninitialized sites/pages appear as PENDING."""
    raw = {"last_run": None, "pages": []}
    if STATUS_PATH.exists():
        raw = json.loads(STATUS_PATH.read_text(encoding="utf-8"))

    existing_by_slug = {p["slug"]: p for p in raw.get("pages", [])}
    cfg = load_config()
    threshold_pct = cfg.get("visual_diff_threshold_pct", 0.5)
    merged_pages = []

    for site in cfg.get("sites", []):
        site_id = site["site_id"]
        base_url = site["base_url"].rstrip("/")
        for page in site.get("pages", []):
            path = page["path"]
            slug = make_slug(site_id, path)
            if slug in existing_by_slug:
                merged_pages.append(existing_by_slug[slug])
            else:
                merged_pages.append({
                    "site_id": site_id,
                    "title": page["title"],
                    "path": path,
                    "url": f"{base_url}{path}",
                    "slug": slug,
                    "status": "PENDING",
                    "alert_sent": False,
                    "http_status": None,
                    "latency_ms": None,
                    "html_kb": None,
                    "resolved_ip": None,
                    "baseline_ip": None,
                    "ip_intact": None,
                    "ssl_days_left": None,
                    "uptime_pct": None,
                    "asset_counts": None,
                    "history": [],
                    "visual_diff_pct": None,
                    "threshold_pct": threshold_pct,
                    "code_intact": None,
                    "code_diff_preview": "",
                    "baseline_initialized": False,
                    "checked_at": None,
                    "images": None,
                    "manifests": None,
                })

    return {"last_run": raw.get("last_run"), "pages": merged_pages}


def save_status_atomic(data: dict):
    tmp = STATUS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(STATUS_PATH)


async def _run_checks_async(
    target_site: str | None = None,
    target_slug: str | None = None,
    force_baseline: bool = False,
) -> dict:
    cfg = load_config()
    threshold_pct = cfg.get("visual_diff_threshold_pct", 0.5)
    retry_attempts = max(1, int(cfg.get("retry_attempts", DEFAULT_RETRY_ATTEMPTS)))
    retry_delay_sec = max(0.0, float(cfg.get("retry_delay_sec", DEFAULT_RETRY_DELAY_SEC)))
    concurrency = cfg.get("concurrency", DEFAULT_CONCURRENCY)
    global_ignore_patterns = cfg.get("global_ignore_manifest_patterns", [])

    raw_status = {"last_run": None, "pages": []}
    if STATUS_PATH.exists():
        raw_status = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    existing_state = {
        p["slug"]: p for p in raw_status.get("pages", []) if p.get("status") != "PENDING"
    }

    now_iso = datetime.now().astimezone().isoformat(timespec="seconds")

    sites_to_check = [
        s for s in cfg.get("sites", [])
        if not target_site or s["site_id"] == target_site
    ]
    net_tasks = [
        asyncio.to_thread(get_network_telemetry, s["base_url"].rstrip("/"))
        for s in sites_to_check
    ]
    net_results = await asyncio.gather(*net_tasks)
    site_telemetry = {
        s["site_id"]: net for s, net in zip(sites_to_check, net_results)
    }

    page_jobs = []
    for site in sites_to_check:
        site_id = site["site_id"]
        base_url = site["base_url"].rstrip("/")
        ignore_selectors = site.get("ignore_selectors", [])
        site_ignore_patterns = global_ignore_patterns + site.get("ignore_manifest_patterns", [])
        for page in site.get("pages", []):
            slug = make_slug(site_id, page["path"])
            if target_slug and slug != target_slug:
                continue
            page_jobs.append((site_id, base_url, ignore_selectors, site_ignore_patterns, page, slug))

    sem = asyncio.Semaphore(concurrency)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)

        async def process_single_page(job):
            site_id, base_url, ignore_selectors, site_ignore_patterns, page, slug = job
            net_info = site_telemetry[site_id]
            prev = existing_state.get(slug, {})
            history = list(prev.get("history", []))
            baseline_ip = prev.get("baseline_ip") or net_info["resolved_ip"]
            # Carry forward alert_sent latch unless baseline is being re-initialized right now
            alert_sent = False if force_baseline else bool(prev.get("alert_sent", False))

            full_url = f"{base_url}{page['path']}"
            curr_png = CURRENT_DIR / f"{slug}.png"
            curr_html = CURRENT_DIR / f"{slug}.raw.html"
            curr_origins = curr_html.with_suffix(".origins.json")
            curr_manifest = CURRENT_DIR / f"{slug}.manifest.txt"

            base_png = BASELINE_DIR / f"{slug}.png"
            base_origins = (BASELINE_DIR / f"{slug}.raw.html").with_suffix(".origins.json")
            base_manifest = BASELINE_DIR / f"{slug}.manifest.txt"
            diff_png = DIFFS_DIR / f"{slug}_diff.png"

            max_tries = 1 if force_baseline else retry_attempts
            http_status = 0
            latency_ms = 0
            html_kb = 0.0
            diff_pct = 100.0
            code_diff = ""
            code_ok = False
            ip_ok = False
            asset_counts = prev.get("asset_counts", {"scripts": 0, "iframes": 0, "forms": 0, "links": 0})
            status = "ALERT"
            is_new_baseline = False

            for attempt in range(1, max_tries + 1):
                if attempt > 1:
                    if retry_delay_sec > 0:
                        await asyncio.sleep(retry_delay_sec)
                    # Re-check DNS telemetry on retry in case of a transient DNS blip
                    net_info = await asyncio.to_thread(get_network_telemetry, base_url)
                    if not prev.get("baseline_ip"):
                        baseline_ip = net_info["resolved_ip"]

                async with sem:
                    http_status, latency_ms, html_kb = await capture_page_async(
                        browser, full_url, ignore_selectors, curr_png, curr_html
                    )

                if http_status > 0 and curr_html.exists():
                    raw_html = curr_html.read_text(encoding="utf-8")
                    manifest_txt, asset_counts = await asyncio.to_thread(
                        extract_security_manifest, raw_html, None, curr_html, site_ignore_patterns
                    )
                    curr_manifest.write_text(manifest_txt, encoding="utf-8")

                    if force_baseline or not base_png.exists() or not base_manifest.exists():
                        shutil.copy2(curr_png, base_png)
                        shutil.copy2(curr_manifest, base_manifest)
                        if curr_origins.exists():
                            shutil.copy2(curr_origins, base_origins)
                        baseline_ip = net_info["resolved_ip"]
                        alert_sent = False
                        is_new_baseline = True

                    diff_pct = await asyncio.to_thread(
                        compare_images, base_png, curr_png, diff_png
                    )
                    base_lines = base_manifest.read_text(encoding="utf-8").splitlines(keepends=True)
                    curr_lines = manifest_txt.splitlines(keepends=True)
                    code_diff = "".join(difflib.unified_diff(
                        base_lines, curr_lines, fromfile="baseline", tofile="current", n=1
                    ))

                    visual_ok = diff_pct <= threshold_pct
                    code_ok = (code_diff == "")
                    http_ok = (200 <= http_status < 400)
                    ip_ok = (net_info["resolved_ip"] == baseline_ip)
                    status = "OK" if (visual_ok and code_ok and http_ok and ip_ok) else "ALERT"
                else:
                    diff_pct = 100.0
                    code_diff = ""
                    code_ok = False
                    ip_ok = False
                    asset_counts = prev.get("asset_counts", {"scripts": 0, "iframes": 0, "forms": 0, "links": 0})
                    status = "ALERT"

                # Stop retrying immediately as soon as a check succeeds
                if status == "OK":
                    break

            history.append({"ts": now_iso, "status": status, "ms": latency_ms})
            history = history[-MAX_HISTORY:]
            ok_ticks = sum(1 for h in history if h["status"] == "OK")
            uptime_pct = round((ok_ticks / len(history)) * 100, 1)

            return slug, {
                "site_id": site_id,
                "title": page["title"],
                "path": page["path"],
                "url": full_url,
                "slug": slug,
                "status": status,
                "alert_sent": alert_sent,
                "http_status": http_status,
                "latency_ms": latency_ms,
                "html_kb": html_kb,
                "resolved_ip": net_info["resolved_ip"],
                "baseline_ip": baseline_ip,
                "ip_intact": ip_ok,
                "ssl_days_left": net_info["ssl_days_left"],
                "uptime_pct": uptime_pct,
                "asset_counts": asset_counts,
                "history": history,
                "visual_diff_pct": diff_pct,
                "threshold_pct": threshold_pct,
                "code_intact": code_ok,
                "code_diff_preview": code_diff[:2500],
                "baseline_initialized": is_new_baseline,
                "checked_at": now_iso,
                "images": {
                    "baseline": f"/data/baseline/{slug}.png",
                    "current": f"/data/current/{slug}.png",
                    "diff": f"/data/diffs/{slug}_diff.png",
                },
                "manifests": {
                    "baseline": f"/data/baseline/{slug}.manifest.txt",
                    "current": f"/data/current/{slug}.manifest.txt",
                },
            }

        results = await asyncio.gather(*(process_single_page(j) for j in page_jobs))
        await browser.close()

    # Dispatch Telegram + Email ONLY for pages in ALERT that have not yet triggered an alert since baseline init
    newly_flagged = [
        rec for _, rec in results
        if rec["status"] == "ALERT" and not rec["alert_sent"]
    ]
    if newly_flagged:
        notified_slugs = await asyncio.to_thread(
            dispatch_site_alerts, cfg.get("alerts", {}), newly_flagged
        )
        for slug, rec in results:
            if slug in notified_slugs:
                rec["alert_sent"] = True

    for slug, record in results:
        existing_state[slug] = record

    ordered_checked = []
    for site in cfg.get("sites", []):
        for page in site.get("pages", []):
            s = make_slug(site["site_id"], page["path"])
            if s in existing_state:
                ordered_checked.append(existing_state[s])

    save_status_atomic({"last_run": now_iso, "pages": ordered_checked})
    return load_status()


def run_checks(
    target_site: str | None = None,
    target_slug: str | None = None,
    force_baseline: bool = False,
) -> dict:
    """Thread/process-safe wrapper usable from both CLI and FastAPI sync endpoints."""
    with open(LOCK_PATH, "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        return asyncio.run(_run_checks_async(target_site, target_slug, force_baseline))


def promote_current_to_baseline(target_site: str | None = None, target_slug: str | None = None) -> list[str]:
    with open(LOCK_PATH, "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if not STATUS_PATH.exists():
            return []

        raw_state = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        promoted = []

        for item in raw_state.get("pages", []):
            if item.get("status") == "PENDING":
                continue
            if target_site and item["site_id"] != target_site:
                continue
            if target_slug and item["slug"] != target_slug:
                continue

            slug = item["slug"]
            curr_png = CURRENT_DIR / f"{slug}.png"
            curr_origins = (CURRENT_DIR / f"{slug}.raw.html").with_suffix(".origins.json")
            curr_manifest = CURRENT_DIR / f"{slug}.manifest.txt"
            base_png = BASELINE_DIR / f"{slug}.png"
            base_origins = (BASELINE_DIR / f"{slug}.raw.html").with_suffix(".origins.json")
            base_manifest = BASELINE_DIR / f"{slug}.manifest.txt"
            diff_png = DIFFS_DIR / f"{slug}_diff.png"

            if curr_png.exists() and curr_manifest.exists():
                shutil.copy2(curr_png, base_png)
                shutil.copy2(curr_manifest, base_manifest)
                if curr_origins.exists():
                    shutil.copy2(curr_origins, base_origins)
                compare_images(base_png, curr_png, diff_png)
                item["baseline_ip"] = item.get("resolved_ip", item.get("baseline_ip"))
                item["ip_intact"] = True
                item["status"] = "OK" if (200 <= item["http_status"] < 400) else "ALERT"
                item["alert_sent"] = False  # Re-arm alerts now that baseline was re-initialized/approved
                item["visual_diff_pct"] = 0.0
                item["code_intact"] = True
                item["code_diff_preview"] = ""
                item["checked_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
                promoted.append(slug)

        save_status_atomic(raw_state)
        return promoted
