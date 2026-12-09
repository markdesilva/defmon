import asyncio
import hashlib
import json
import re
import socket
import ssl
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from bs4 import BeautifulSoup
from PIL import Image
from pixelmatch.contrib.PIL import pixelmatch
from playwright.async_api import Browser

# Universal cache-buster / nonce query keys rotated by CDNs, WAFs, and CMS asset loaders
DYNAMIC_QUERY_KEYS = {
    "cb", "ns", "ts", "t", "_", "rand", "random", "nonce",
    "cache", "cachebuster", "v", "ver", "version", "build", "hash"
}


def _normalize_url(raw_url: str) -> str:
    """Strips volatile cache-buster/nonce query params while preserving script path & meaningful params."""
    try:
        parsed = urlparse(raw_url.strip())
        if not parsed.query:
            return raw_url.strip()
        filtered_qs = [
            (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if k.lower() not in DYNAMIC_QUERY_KEYS
        ]
        return urlunparse(parsed._replace(query=urlencode(filtered_qs)))
    except Exception:
        return raw_url.strip()


def get_network_telemetry(url: str) -> dict:
    """Resolves server IP and checks TLS certificate expiry days."""
    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    resolved_ip = "N/A"
    try:
        resolved_ip = socket.gethostbyname(host)
    except Exception:
        resolved_ip = "DNS_ERR"

    ssl_days_left = None
    if parsed.scheme == "https" and resolved_ip != "DNS_ERR":
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((host, port), timeout=5) as sock:
                with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                    cert = ssock.getpeercert()
                    not_after = cert.get("notAfter")
                    if not_after:
                        exp_dt = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                        ssl_days_left = (exp_dt - datetime.now(timezone.utc)).days
        except Exception:
            ssl_days_left = -1

    return {"resolved_ip": resolved_ip, "ssl_days_left": ssl_days_left}


def extract_security_manifest(
    html: str,
    net_origins: list[str] | set[str] | None = None,
    html_path: Path | None = None,
    ignore_patterns: list[str] | None = None,
) -> tuple[str, dict]:
    """Extracts normalized DOM elements, visible text blocks, and runtime network origins."""
    soup = BeautifulSoup(html, "html.parser")
    entries = set()
    counts = {"scripts": 0, "iframes": 0, "forms": 0, "links": 0}
    compiled_ignores = [re.compile(p) for p in (ignore_patterns or []) if p]

    for tag in soup.find_all("script"):
        src = tag.get("src")
        stype = tag.get("type", "text/javascript")
        if src:
            clean_src = _normalize_url(src)
            counts["scripts"] += 1
            entries.add(f"[SCRIPT-EXT]  type={stype} src={clean_src}")
        else:
            code = re.sub(r"\s+", " ", (tag.string or "")).strip()
            if not code:
                continue
            # Ignore tiny conditional WAF/browser referrer shims
            if len(code) < 250 and "__defineGetter__" in code and "referrer" in code:
                continue
            # Normalize per-request CSP nonces or hex tokens inside inline config blocks
            normalized_code = re.sub(r'(["\']?nonce["\']?\s*[:=]\s*["\'])[a-zA-Z0-9+/=_-]{8,}(["\'])', r'\1<NONCE>\2', code)
            counts["scripts"] += 1
            digest = hashlib.sha256(normalized_code.encode("utf-8")).hexdigest()[:16]
            snippet = normalized_code[:60] + ("..." if len(normalized_code) > 60 else "")
            entries.add(f"[SCRIPT-INL]  type={stype} sha256={digest} | {snippet}")

    for tag in soup.find_all("iframe"):
        counts["iframes"] += 1
        src = _normalize_url(tag.get("src") or "about:blank")
        sandbox = ",".join(tag.get("sandbox", [])) if isinstance(tag.get("sandbox"), list) else (tag.get("sandbox") or "none")
        entries.add(f"[IFRAME]      src={src} sandbox={sandbox}")

    for tag in soup.find_all("form"):
        counts["forms"] += 1
        action = _normalize_url(tag.get("action") or "<self>")
        method = (tag.get("method") or "GET").upper().strip()
        inputs = ",".join(
            f"{inp.get('name') or inp.get('id') or 'unnamed'}:{inp.get('type', 'text')}"
            for inp in tag.find_all(["input", "select", "textarea"])
        )
        entries.add(f"[FORM]        method={method} action={action} fields=[{inputs}]")

    for tag in soup.find_all("link", href=True):
        rel = ",".join(tag.get("rel", [])) if isinstance(tag.get("rel"), list) else (tag.get("rel") or "unknown")
        entries.add(f"[LINK-REL]    rel={rel} href={_normalize_url(tag['href'])}")

    for tag in soup.find_all("meta"):
        http_equiv = (tag.get("http-equiv") or "").lower().strip()
        name = (tag.get("name") or "").lower().strip()
        content = (tag.get("content") or "").strip()
        if http_equiv in ("refresh", "content-security-policy") or name in ("robots", "generator"):
            entries.add(f"[META]        {http_equiv or name}={content}")

    for tag in soup.find_all("a", href=True):
        href = tag["href"].strip()
        if href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        counts["links"] += 1
        text = re.sub(r"\s+", " ", tag.get_text()).strip()
        if not text:
            img = tag.find("img")
            text = img.get("alt", "").strip() if img else "<no-text>"
        text = text[:40] + ("..." if len(text) > 40 else "")
        entries.add(f"[ANCHOR]      href={href} text=\"{text}\"")

    # Capture visible text integrity across semantic blocks and leaf div/span text nodes
    text_soup = BeautifulSoup(html, "html.parser")
    for non_visible in text_soup(["script", "style", "noscript", "template"]):
        non_visible.decompose()

    if text_soup.title and text_soup.title.string:
        title_txt = re.sub(r"\s+", " ", text_soup.title.string).strip()
        if title_txt:
            entries.add(f"[PAGE-TITLE]  {title_txt}")

    block_tags = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "td", "th", "blockquote", "footer", "div", "span"]
    nested_block_tags = [
        "h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "td", "th", "blockquote",
        "div", "span", "section", "article", "ul", "ol", "table", "nav", "form"
    ]

    for block in text_soup.find_all(block_tags):
        # Skip container elements that wrap other tracked text/structural nodes
        if block.find(nested_block_tags):
            continue
        txt = re.sub(r"\s+", " ", block.get_text()).strip()
        if not txt:
            continue
        digest = hashlib.sha256(txt.encode("utf-8")).hexdigest()[:12]
        preview = txt[:70] + ("..." if len(txt) > 70 else "")
        entries.add(f"[TEXT-BLOCK]  tag={block.name} sha256={digest} | {preview}")

    # Include runtime network origins contacted during page execution (catches DOM-injected external C2/skimmers)
    resolved_origins = net_origins
    if resolved_origins is None and html_path is not None:
        origins_sidecar = html_path.with_suffix(".origins.json")
        if origins_sidecar.exists():
            try:
                resolved_origins = json.loads(origins_sidecar.read_text(encoding="utf-8"))
            except Exception:
                resolved_origins = []

    if resolved_origins:
        for origin in sorted(set(resolved_origins)):
            if origin:
                entries.add(f"[NET-ORIGIN]  {origin}")

    if compiled_ignores:
        entries = {
            e for e in entries
            if not any(rx.search(e) for rx in compiled_ignores)
        }

    manifest_str = "\n".join(sorted(entries)) + ("\n" if entries else "")
    return manifest_str, counts


def compare_images(baseline_path: Path, current_path: Path, diff_path: Path) -> float:
    img_base = Image.open(baseline_path).convert("RGBA")
    img_curr = Image.open(current_path).convert("RGBA")

    if img_base.size != img_curr.size:
        max_w = max(img_base.width, img_curr.width)
        max_h = max(img_base.height, img_curr.height)
        padded_base = Image.new("RGBA", (max_w, max_h), (255, 0, 255, 255))
        padded_curr = Image.new("RGBA", (max_w, max_h), (0, 255, 255, 255))
        padded_base.paste(img_base, (0, 0))
        padded_curr.paste(img_curr, (0, 0))
        img_base, img_curr = padded_base, padded_curr

    w, h = img_base.size
    img_diff = Image.new("RGBA", (w, h))
    mismatched_pixels = pixelmatch(img_base, img_curr, img_diff, threshold=0.1, includeAA=False)
    img_diff.save(diff_path)
    total_pixels = w * h
    return round((mismatched_pixels / total_pixels) * 100, 4) if total_pixels else 0.0


async def capture_page_async(
    browser: Browser,
    url: str,
    ignore_selectors: list[str],
    out_png: Path,
    out_html: Path,
) -> tuple[int, int, float]:
    """Captures raw server HTML, runtime network origins, and hydrated static screenshot."""
    context = await browser.new_context(
        viewport={"width": 1280, "height": 800},
        user_agent="DefacementMonitor/1.0 (Internal Security Check)"
    )

    await context.add_init_script(
        """(() => {
            window.__dmFrozen = false;
            const origSetInterval = window.setInterval;
            const origSetTimeout = window.setTimeout;
            const origRAF = window.requestAnimationFrame;

            window.setInterval = function(fn, delay, ...args) {
                if (window.__dmFrozen || (typeof delay === 'number' && delay >= 1000)) {
                    return 0;
                }
                return origSetInterval.call(window, fn, delay, ...args);
            };
            window.setTimeout = function(fn, delay, ...args) {
                if (window.__dmFrozen && typeof delay === 'number' && delay >= 500) {
                    return 0;
                }
                return origSetTimeout.call(window, fn, delay, ...args);
            };
            window.requestAnimationFrame = function(cb) {
                if (window.__dmFrozen) return 0;
                return origRAF.call(window, cb);
            };
        })();"""
    )

    page = await context.new_page()

    # Track unique runtime network origins (scheme://host) contacted by the page & third-party JS
    contacted_origins: set[str] = set()

    def _on_request(req):
        try:
            parsed = urlparse(req.url)
            if parsed.scheme in ("http", "https") and parsed.netloc:
                contacted_origins.add(f"{parsed.scheme}://{parsed.netloc.lower()}")
        except Exception:
            pass

    page.on("request", _on_request)

    # Capture the exact server-sent HTML body on the main navigation response before JS mutates the DOM
    captured_docs: list[str] = []

    async def _on_response(resp):
        try:
            if resp.request.is_navigation_request() and resp.request.frame == page.main_frame:
                if 200 <= resp.status < 400:
                    body = await resp.text()
                    if body:
                        captured_docs.append(body)
        except Exception:
            pass

    page.on("response", _on_response)

    t0 = time.perf_counter()
    try:
        response = await page.goto(url, wait_until="load", timeout=25000)
        status_code = response.status if response else 0
    except Exception:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        await context.close()
        return 0, latency_ms, 0.0

    try:
        await page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass

    # Generic hydration: promote lazy images/backgrounds, scroll full page, decode images, and freeze media/timers
    try:
        await page.evaluate(
            """async () => {
                document.querySelectorAll('img').forEach(img => {
                    img.loading = 'eager';
                    const lazySrc = img.getAttribute('data-src') || img.getAttribute('data-lazy-src') || img.getAttribute('data-original');
                    if (lazySrc && (!img.getAttribute('src') || img.getAttribute('src').startsWith('data:'))) {
                        img.setAttribute('src', lazySrc);
                    }
                    const lazySrcset = img.getAttribute('data-srcset') || img.getAttribute('data-lazy-srcset');
                    if (lazySrcset && !img.getAttribute('srcset')) {
                        img.setAttribute('srcset', lazySrcset);
                    }
                });

                document.querySelectorAll('source[data-srcset]').forEach(srcEl => {
                    if (!srcEl.getAttribute('srcset')) {
                        srcEl.setAttribute('srcset', srcEl.getAttribute('data-srcset'));
                    }
                });

                document.querySelectorAll('[data-bg], [data-background], [data-background-image]').forEach(el => {
                    const bg = el.getAttribute('data-bg') || el.getAttribute('data-background') || el.getAttribute('data-background-image');
                    if (bg) el.style.backgroundImage = `url("${bg}")`;
                });

                const step = 400;
                for (let y = 0; y <= document.body.scrollHeight; y += step) {
                    window.scrollTo(0, y);
                    await new Promise(r => setTimeout(r, 250));
                }
                window.scrollTo(0, document.body.scrollHeight);
                await new Promise(r => setTimeout(r, 400));
                window.scrollTo(0, 0);
                await new Promise(r => setTimeout(r, 300));

                const imgs = Array.from(document.images);
                await Promise.all(imgs.map(async (img) => {
                    if (!img.complete || img.naturalWidth === 0) {
                        await new Promise(resolve => {
                            img.addEventListener('load', resolve, { once: true });
                            img.addEventListener('error', resolve, { once: true });
                            setTimeout(resolve, 5000);
                        });
                    }
                    if (img.decode) {
                        try { await img.decode(); } catch (e) {}
                    }
                }));

                window.__dmFrozen = true;
                document.querySelectorAll('video').forEach(v => { try { v.pause(); } catch (e) {} });
            }"""
        )
    except Exception:
        pass

    latency_ms = int((time.perf_counter() - t0) * 1000)

    css_rules = [
        "*, *::before, *::after { animation: none !important; transition: none !important; caret-color: transparent !important; }"
    ]
    if ignore_selectors:
        joined = ", ".join(ignore_selectors)
        css_rules.append(f"{joined} {{ visibility: hidden !important; }}")

    await page.add_style_tag(content="\n".join(css_rules))
    await page.wait_for_timeout(300)

    await page.screenshot(path=str(out_png), full_page=True, animations="disabled")

    # Use the last main-frame navigation HTML (handles HTTP->HTTPS or CDN redirects automatically)
    html_content = captured_docs[-1] if captured_docs else await page.content()
    out_html.write_text(html_content, encoding="utf-8")

    # Persist contacted runtime origins sidecar so extract_security_manifest reads it automatically
    origins_sidecar = out_html.with_suffix(".origins.json")
    origins_sidecar.write_text(json.dumps(sorted(contacted_origins)), encoding="utf-8")

    html_kb = round(len(html_content.encode("utf-8")) / 1024, 1)
    await context.close()
    return status_code, latency_ms, html_kb
