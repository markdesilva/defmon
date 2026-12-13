# Website Defacement & HTML Integrity Monitor

> **Credits**
> * **Initial code:** Hayden De Silva (8 Dec 2026)
> * **Modified:** Mark De Silva & Google Gemini (9 Dec 2026)
> * **UI, alerts, and logging:** Google Gemini

An automated, self-hosted website defacement, uptime, and DOM integrity monitoring system built for Linux. 

The initial developer (Hayden De Silva) written code was modified and enhanced by Google Gemini.

It uses headless Chromium (Playwright) to capture full-page screenshots and rendered HTML, detects visual pixel changes (Pillow + Pixelmatch), audits DOM elements (scripts, iframes, forms, links, meta tags, visible text blocks, and runtime network origins), verifies DNS IP stability and TLS expiration, and dispatches deduplicated Telegram and Email alerts.

---

## 1. Directory Layout

```text
/opt/defacement-monitor/
├── cli.py                        # CLI for scans, baseline resets, & dashboard auth
├── server.py                     # FastAPI backend + Uvicorn HTTPS web server
├── config/
│   ├── targets.example.json      # Sanitized configuration template
│   └── targets.json              # Local configuration (git-ignored)
├── core/
│   ├── checker.py                # Playwright capture, image diff, DOM audit, DNS/TLS
│   ├── manager.py                # Async worker pool, file locks, rolling history
│   └── alerter.py                # Telegram & SMTP Email notification dispatcher
├── web/
│   └── index.html                # Two-level NOC dashboard
└── data/                         # Auto-generated baselines, captures, diffs, status (git-ignored)# Website Defacement & HTML Integrity Monitor

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)

> **Credits**
> * **Initial code:** Hayden De Silva (8 Dec 2026)
> * **Modified:** Mark De Silva & Google Gemini (9 Dec 2026)
> * **UI, alerts, and logging:** Google Gemini

An automated, self-hosted website defacement, uptime, and DOM integrity monitoring system built for Linux. It uses headless Chromium (Playwright) to capture full-page screenshots and rendered HTML, detects visual pixel changes (Pillow + Pixelmatch), audits DOM elements (scripts, iframes, forms, links, meta tags, visible text blocks, and runtime network origins), verifies DNS IP stability and TLS expiration, and dispatches deduplicated Telegram and Email alerts.

```

## 2. Installation (Linux / Ubuntu / Debian)

### Step 1: Clone the repository and create a virtual environment

```bash
sudo mkdir -p /opt/defacement-monitor
sudo chown -R $USER:$USER /opt/defacement-monitor
git clone [https://github.com/YOUR_USERNAME/defacement-monitor.git](https://github.com/YOUR_USERNAME/defacement-monitor.git) /opt/defacement-monitor
cd /opt/defacement-monitor

python3 -m venv .venv
source .venv/bin/activate
```

### Step 2: Install Python dependencies and Playwright Chromium binaries

```bash
pip install --upgrade pip
pip install fastapi uvicorn playwright pillow pixelmatch beautifulsoup4

# Install headless Chromium and required OS system libraries
playwright install chromium
sudo .venv/bin/playwright install-deps chromium
```

### Step 3: Initialize directories and local configuration

```bash
mkdir -p config core web data/baseline data/current data/diffs
cp config/targets.example.json config/targets.json
```

---

## 3. Configuration (`config/targets.json`)

Edit `/opt/defacement-monitor/config/targets.json` to configure HTTPS/SSL, monitored sites, concurrency, visual diff thresholds, ignore rules, and Telegram/Email alerts.

### Notes
* Set `"ssl_enabled": true` and point `"ssl_certfile"` and `"ssl_keyfile"` to your Let's Encrypt `fullchain.pem` and `privkey.pem` to serve the dashboard over HTTPS directly via Uvicorn.
* Dashboard authentication fields (`"auth_enabled"`, `"auth_username"`, `"auth_salt"`, `"auth_password_hash"`) are managed automatically via `cli.py set-password`.
* For a local Mail Transfer Agent (Postfix/Exim) on the same Linux host, set `"smtp_host": "localhost"`, `"smtp_port": 25`, `"use_tls": false`, and leave `"smtp_user"` and `"smtp_password"` empty.
* Timestamps are generated automatically using the host system's configured local timezone (`astimezone()`).

### Example `config/targets.json`

```json
{
  "visual_diff_threshold_pct": 0.5,
  "retry_attempts": 3,
  "retry_delay_sec": 10,
  "concurrency": 5,
  "global_ignore_manifest_patterns": [
    "^\\[SCRIPT-EXT\\].*src=/_Incapsula_Resource",
    "^\\[LINK-REL\\]\\s+rel=https://api\\.w\\.org/",
    "^\\[LINK-REL\\]\\s+rel=alternate\\s+href=.*/wp-json/",
    "^\\[LINK-REL\\]\\s+rel=(EditURI|wlwmanifest|pingback|shortlink)\\b",
    "^\\[SCRIPT-INL\\]\\s+type=application/json\\s+sha256=[0-9a-f]+\\s+\\|\\s+\\{\"baseUrl\":\"https://s\\.w\\.org/images/core/emoji/",
    "^\\[SCRIPT-INL\\]\\s+type=module\\s+sha256=[0-9a-f]+\\s+\\|\\s+/\\*! This file is auto-generated \\*/ var e=\"script#wp-emoji-settings\"",
    "^\\[SCRIPT-INL\\]\\s+type=speculationrules\\s+sha256=[0-9a-f]+\\s+\\|\\s+\\{\"prefetch\":\\[\\{\"source\":\"document\"",
    "^\\[META\\]\\s+name=generator\\s+content=\"WordPress",
    "^\\[LINK-REL\\]\\s+rel=prefetch\\s+href=https://siteassets\\.parastorage\\.com/pages/pages/thunderbolt\\?"
  ],
  "server": {
    "host": "127.0.0.1",
    "port": 8443,
    "ssl_enabled": true,
    "ssl_certfile": "/etc/letsencrypt/live/[monitor.yourdomain.com/fullchain.pem](https://monitor.yourdomain.com/fullchain.pem)",
    "ssl_keyfile": "/etc/letsencrypt/live/[monitor.yourdomain.com/privkey.pem](https://monitor.yourdomain.com/privkey.pem)",
    "auth_enabled": false
  },
  "alerts": {
    "dashboard_url": "[https://monitor.yourdomain.com:8443](https://monitor.yourdomain.com:8443)",
    "telegram": {
      "enabled": true,
      "bot_token": "YOUR_TELEGRAM_BOT_TOKEN",
      "chat_id": "YOUR_TELEGRAM_CHAT_ID"
    },
    "email": {
      "enabled": true,
      "smtp_host": "localhost",
      "smtp_port": 25,
      "smtp_user": "",
      "smtp_password": "",
      "use_tls": false,
      "from_addr": "Defacement Monitor <monitor@yourdomain.com>",
      "to_addrs": [
        "secops@yourdomain.com"
      ]
    }
  },
  "sites": [
    {
      "site_id": "Corporate Portal",
      "base_url": "[https://www.example.com](https://www.example.com)",
      "ignore_selectors": [
        ".cookie-banner",
        "#live-chat",
        "[data-timestamp]"
      ],
      "ignore_manifest_patterns": [],
      "pages": [
        { "path": "/", "title": "Home" },
        { "path": "/about-us", "title": "About Us" }
      ]
    }
  ]
}
```

### Monitoring Authenticated Sites (HTML Form Login & HTTP Basic Auth)

You can monitor pages behind a login wall by adding an optional `"auth"` block inside any site object in `config/targets.json` (sites without `"auth"` continue running unauthenticated as normal).

#### Option A: HTML Form Login (`"type": "form"` — default)
Authenticates once per scan run using headless Chromium, keeps `storage_state` **strictly in RAM** (never written to disk), and immediately invalidates the server-side session via `logout_url` in a `finally:` block once all pages for that site are checked:

```json
    {
      "site_id": "Internal Portal",
      "base_url": "https://portal.example.com",
      "auth": {
        "login_url": "https://portal.example.com/login.php",
        "username_selector": "input[name='userid']",
        "password_selector": "input[name='userpass']",
        "submit_selector": "input[name='button']",
        "username": "monitor_svc",
        "password": "YourServiceAccountPassword",
        "post_login_selector": ".dashboard-nav",
        "logout_url": "https://portal.example.com/logout.php"
      },
      "ignore_selectors": [
        ".session-timer"
      ],
      "ignore_manifest_patterns": [],
      "pages": [
        { "path": "/dashboard", "title": "Dashboard" }
      ]
    }
```

* `submit_selector` *(optional)*: If omitted, Playwright presses `Enter` inside the password field.
* `post_login_selector` *(optional)*: CSS selector visible only after a successful login (useful for SPAs or verifying login succeeded before capturing pages).
* `logout_url` / `logout_selector` *(optional)*: Endpoint or button clicked immediately after scanning to terminate the session server-side.

#### Option B: HTTP Basic Authentication (`"type": "basic"`)
Passes credentials natively via Playwright `http_credentials` on every request for that site and destroys the browser context upon completion:

```json
    {
      "site_id": "Staging Server",
      "base_url": "https://staging.example.com",
      "auth": {
        "type": "basic",
        "username": "monitor_svc",
        "password": "YourBasicAuthPassword"
      },
      "ignore_selectors": [],
      "ignore_manifest_patterns": [],
      "pages": [
        { "path": "/", "title": "Home" }
      ]
    }
```

#### Security Best Practices for Authenticated Sites
* **Restrict `targets.json` permissions:** Ensure only the service user can read stored credentials:
  ```bash
  chmod 600 /opt/defacement-monitor/config/targets.json
  ```
* **Use a dedicated read-only service account:** Never monitor with an administrative account.
* **Re-capture baselines after configuring `"auth"`:** Run `.venv/bin/python cli.py check --site "<SITE_ID>" --init-baseline` so the authenticated page replaces any pre-login baseline capture.

### Validate JSON Syntax

```bash
python3 -m json.tool /opt/defacement-monitor/config/targets.json > /dev/null && echo "Config valid"
```

### Grant Non-Root Read Access to Let's Encrypt Certificates

If running `server.py` as a non-root user with Let's Encrypt certificates, grant read access via a shared group:

```bash
sudo groupadd -f ssl-cert
sudo usermod -aG ssl-cert $USER
sudo chgrp -R ssl-cert /etc/letsencrypt/live /etc/letsencrypt/archive
sudo chmod -R 750 /etc/letsencrypt/live /etc/letsencrypt/archive
sudo chmod 640 /etc/letsencrypt/archive/*/privkey*.pem
```

---

## 4. Tuning False Positives with Ignore Rules

Modern websites sit behind reverse proxies, CDNs, and Web Application Firewalls (WAFs) that inject dynamic scripts intermittently, and often display dynamic UI widgets (live chat bubbles, cookie banners, rotating announcements). Because the monitor validates both visual pixels and raw HTML/DOM manifests independently, `targets.json` provides two separate ignore mechanisms so you can eliminate false positives cleanly without editing Python source code.

### A. Visual Layer Ignores: `ignore_selectors` (Per-Site CSS Selectors)
* **Why it is necessary:** Dynamic on-screen elements (such as live clocks, chat widgets, cookie notices, or rotating news tickers) change pixels between scans and can push `Visual Diff %` above the `0.5%` threshold even when the underlying page is untouched.
* **How it works:** Right before Playwright captures the full-page PNG screenshot, it injects `visibility: hidden !important;` for every CSS selector listed in `ignore_selectors`. Using `visibility: hidden` (instead of `display: none`) preserves the element's bounding box so the rest of the page layout does not shift.
  > **Note:** `ignore_selectors` only affects the PNG screenshot; it does **not** strip elements from the HTML security manifest.
* **Example:**
  ```json
  "ignore_selectors": [".cookie-banner", "#live-chat", "[data-timestamp]"]
  ```

### B. Code / Manifest Layer Ignores: `global_ignore_manifest_patterns` & `ignore_manifest_patterns` (Regex)
* **Why they are necessary:** Upstream WAFs and CDNs (such as Imperva/Incapsula, Cloudflare, or Akamai) inject bot-detection or Real User Monitoring (RUM) `<script>` tags conditionally—for example, only on edge cache misses or specific bot-risk scores. Because the entire `<script>` tag appears on one scan and is omitted on the next, it causes false-positive `HTML / JS: Modified` alerts. Similarly, CMS metadata tags (like WordPress REST API `wp-json` discovery `<link>` headers) may toggle during plugin updates.
* **How they work:** Each value is a Python regular expression matched against normalized lines in the DOM security manifest (`[SCRIPT-EXT]`, `[SCRIPT-INL]`, `[LINK-REL]`, `[NET-ORIGIN]`, `[TEXT-BLOCK]`, etc.). Any line matching a pattern is excluded before baseline comparison:
  * `global_ignore_manifest_patterns` *(top-level array)*: Applies across **all** monitored sites (ideal for shared institutional WAF/CDN paths).
  * `ignore_manifest_patterns` *(per-site array)*: Applies **only** to that specific site (ideal for CMS-specific discovery headers).
* **Common Regex Examples:**
  1. **Imperva / Incapsula conditional WAF script injections:**
     ```json
     "^\\[SCRIPT-EXT\\].*src=/_Incapsula_Resource"
     ```
  2. **Cloudflare Bot Management / challenge-platform scripts:**
     ```json
     "^\\[SCRIPT-EXT\\].*src=/cdn-cgi/(challenge-platform|scripts)/"
     ```
  3. **WordPress REST API / oEmbed discovery `<link>` tags:**
     ```json
     "^\\[LINK-REL\\]\\s+rel=https://api\\.w\\.org/",
     "^\\[LINK-REL\\]\\s+rel=alternate\\s+href=.*/wp-json/"
     ```
* **Security Best Practice:** Keep regexes tightly scoped to the exact manifest tag prefix and path (e.g., `^\[SCRIPT-EXT\].*src=/_Incapsula_Resource`) rather than broad wildcards so unauthorized external scripts and `[NET-ORIGIN]` anomalies are never masked.
* **What is already filtered:** Common Wordpress, Incapsula, Cloudflare and WIX injections are already filtered in the `global_ignore_manifest_patterns`, you can append more depending on your sites or restrict filters to individual sites by adding to `ignore_manifest_patterns`.
* **Applying Changes:** Whenever you add or edit `global_ignore_manifest_patterns` or `ignore_manifest_patterns`, restart the web service and re-capture baselines so existing baseline manifests strip the ignored lines:
  ```bash
  sudo systemctl restart defacement-web.service
  .venv/bin/python cli.py reset-baseline --all --recapture
  ```
  
### C. Generating Ignore Regexes Automatically from Diff Captures (`generate_ignores.py`)

Instead of writing regular expressions manually when a benign CMS or plugin update triggers a manifest diff, you can paste one or more unified diff snippets from the dashboard (or alert emails) into a text file and run `generate_ignores.py`.

#### 1. Prepare a Diff Input File (`diffs.txt`)
Copy the diff lines (`+` / `-` lines) from the dashboard's diff box into a text file. If you are combining multiple diff captures from different pages or sites, separate each block with `===NEXT_DIFF===`:

```text
@@ -77,5 +77,4 @@
 [SCRIPT-INL]  type=text/html sha256=bb16c90e90711ac0 | <div class="mapp-title">{{{poi.name}}}</div>
+[SCRIPT-INL]  type=text/html sha256=cb044f3f0c0e602f | <div class='mapp-title'>{{#poi.url}}<a href='{{{poi.url}}}' ...
-[SCRIPT-INL]  type=text/html sha256=e55a7e2e04133787 | <div class='mapp-title'><a href='{{{poi.url}}}' target='_bla...
-[SCRIPT-INL]  type=text/javascript sha256=378d25223147baea | var mappl10n = {"delete_prompt":"...
+[SCRIPT-INL]  type=text/javascript sha256=e216765f2f8d35b3 | var mappl10n = {"delete_prompt":"...
===NEXT_DIFF===
@@ -12,1 +12,2 @@
+[SCRIPT-EXT]  src=[https://example.com/widget.js?ver=1.2.4](https://example.com/widget.js?ver=1.2.4)
```

#### 2. Preview Generated Regexes (Dry Run)
Run the script without `--write` to inspect and verify the generated patterns before modifying `config/targets.json`:

```bash
cd /opt/defacement-monitor
python3 generate_ignores.py diffs.txt
```

Example output:
```json
[
  "^\\[SCRIPT-INL\\]\\s+type=text/html\\s+sha256=[0-9a-f]+\\s+\\|\\s+<div class=['\"]mapp-title['\"]>",
  "^\\[SCRIPT-INL\\]\\s+type=text/javascript\\s+sha256=[0-9a-f]+\\s+\\|\\s+var mappl10n =",
  "^\\[SCRIPT-EXT\\]\\s+src=https://example\\.com/widget\\.js\\?"
]
```

#### 3. Inject into `config/targets.json` & Refresh Baselines
Once verified, pass `--write` to deduplicate and append the patterns directly into `config/targets.json`, then restart the web service and re-capture baselines:

```bash
# Add to a single site's ignore_manifest_patterns:
python3 generate_ignores.py diffs.txt --site "Corporate Portal" --write

# Or add to global_ignore_manifest_patterns across all sites (omit --site):
python3 generate_ignores.py diffs.txt --write

# Validate JSON, restart the dashboard service, and re-capture baseline:
.venv/bin/python -m json.tool config/targets.json > /dev/null && echo "Config valid"
sudo systemctl restart defacement-web.service
.venv/bin/python cli.py reset-baseline --site "Corporate Portal" --recapture
```
```
---

## 5. Dashboard Password Protection & Starting the Server

### Step 1: Set dashboard credentials
Set a username and password for the web dashboard (stored as a salted PBKDF2-HMAC-SHA256 hash in `config/targets.json`). This protects the web UI, all `/api/*` endpoints, and all `/data/*` screenshots and visual diffs via HTTP Basic Auth over HTTPS:

```bash
cd /opt/defacement-monitor
.venv/bin/python cli.py set-password
```

### Step 2: Start the server
Start `server.py` directly; it reads host, port, SSL certificate paths, and authentication settings from `config/targets.json` and launches Uvicorn:

```bash
cd /opt/defacement-monitor
.venv/bin/python server.py
```

Access the dashboard in your browser at `https://monitor.yourdomain.com:8443`.

---

## 6. Understanding Dashboard Stats, Graphs & Buttons

### A. Site Overview Cards (Level 1)
* **Status Badge:**
  * `OK` — All checked pages match visual, DOM, HTTP, and DNS rules.
  * `ALERT` — One or more pages triggered an integrity/uptime anomaly.
  * `NOT INITIALIZED` — Site is in `targets.json` but has no baseline captured yet.
* **Resolved IP / DNS Check:** Displays the live A-record IPv4 address resolved during the check and compares it against `baseline_ip` to detect DNS hijacking or unauthorized A-record changes.
* **TLS / SSL Days Left:** Connects via TLS to the target domain and calculates days remaining until the server certificate expires.
* **Uptime %:** Percentage of `OK` checks out of the recorded rolling scan history window for that site/page.
* **Avg Latency (ms):** Mean page load time in milliseconds across the site's monitored pages (measured from navigation start until DOM `networkidle` in Chromium).
* **Heartbeat Bar:** A full-width horizontal strip of vertical pills representing consecutive check cycles (oldest on the left, newest on the right):
  * **Green:** All pages passed (`OK`)
  * **Red:** One or more pages flagged (`ALERT`)
  * **Grey:** Not yet populated
* **Latency Sparkline Graph:** An inline SVG line/area chart plotting page load response time (in `ms`) across the rolling history window. Upward spikes indicate server slowdown, network congestion, or heavy third-party script delays.

### B. Page Drill-Down Cards (Level 2 — Click Any Site Card)
* **Visual Diff %:** Percentage of pixels that differ between the Baseline screenshot and the Current screenshot (after masking `ignore_selectors`). Flagged as `ALERT` if `Visual Diff %` exceeds `visual_diff_threshold_pct` (default: `0.5%`).
* **HTML / JS Manifest Status (`INTACT` vs. `MODIFIED`):** Compares the structural DOM security manifest extracted from rendered HTML:
  * `[SCRIPT-EXT]` — External `<script src="...">` URLs
  * `[SCRIPT-INL]` — SHA-256 hashes of inline `<script>` blocks
  * `[IFRAME]` — Embedded `<iframe>` sources
  * `[FORM]` — `<form action="..." method="...">` endpoints
  * `[LINK-REL]` — External stylesheets/preloads (`<link href="...">`)
  * `[META]` — Meta refresh redirects & CSP tags
  * `[ANCHOR]` — Outbound external `<a href="...">` domains
  * `[PAGE-TITLE]` — Document `<title>` text
  * `[TEXT-BLOCK]` — SHA-256 hashes of visible text nodes
  * `[NET-ORIGIN]` — Runtime network origins (`scheme://host`) contacted
* **Asset Counts:** Live counts of Scripts, Iframes, Forms, and Links detected on the page.
* **Preview Viewport Tabs:**
  * **Current** — Latest full-page screenshot (click image to zoom)
  * **Baseline** — Approved baseline screenshot
  * **Visual Diff** — Pixelmatch diff highlighting altered pixels in red
  * **Manifest** — Full scrollable text of the current DOM security manifest

### C. What "Approve Site" (and "Set as Baseline") Does
Clicking **[Approve Site]** promotes the latest captured state in `data/current/` to become the new approved baseline without re-crawling the live website:
1. Copies `data/current/<slug>.png` and `.manifest.txt` to `data/baseline/`.
2. Resets `visual_diff_pct` to `0.0%` and clears `code_diff_preview`.
3. Locks the current resolved IP as the new `baseline_ip` (`ip_intact = true`).
4. Resets page status from `ALERT` back to `OK` (if HTTP status is `200–399`).
5. Resets `alert_sent` from `true` back to `false`, re-arming Telegram and Email alerts for future anomalies.

> **Tip:** If the last scan captured a temporary outage, click **[Scan Site]** first so `data/current/` holds a clean capture, then click **[Approve Site]**.

---

## 7. Command Line (CLI) vs. Web Dashboard Equivalents

Both `cli.py` and `server.py` share a file lock (`data/.monitor.lock`) so CLI commands and Web UI actions never conflict or corrupt `status.json`.

### A. Initializing Baselines (First-Time Setup)

```bash
# Initialize all configured sites/pages
.venv/bin/python cli.py check --init-baseline

# Initialize a single site (wrap site_id in quotes if it has spaces)
.venv/bin/python cli.py check --site "Corporate Portal" --init-baseline

# Initialize a single page by slug
.venv/bin/python cli.py check --slug "Corporate_Portal__root" --init-baseline
```

* **Web Dashboard Equivalent:**
  * **All Sites:** Click **[Init / Reset All Baselines]** in the top-right bar.
  * **Single Site:** Click **[Initialize Site Baseline]** on the dashed `PENDING` site card (or **[Init All Site Baselines]** inside the site view).
  * **Single Page:** Click the site card → click **[Capture Initial Baseline]** on the specific `PENDING` page card.

### B. Running Live Defacement & Integrity Checks

*(CLI returns exit code `0` if all `OK`, exit code `1` if any `ALERT` is active.)*

```bash
# Check all configured sites and pages
.venv/bin/python cli.py check

# Check a single site
.venv/bin/python cli.py check --site "Corporate Portal"

# Check a single page
.venv/bin/python cli.py check --slug "Corporate_Portal__root"
```

* **Web Dashboard Equivalent:**
  * **All Sites:** Click **[Run Full Scan]** in the top-right bar.
  * **Single Site:** Click **[Scan Site]** on the site card (or **[Scan \<Site\>]** inside the site's detail page).
  * **Single Page:** Click the site card → click **[Re-check]** on the page card.

### C. Resetting / Approving Baselines After Legitimate Changes

**Promote existing capture in `data/current/`** *(exact CLI equivalent of clicking "Approve Site" or "Set as Baseline" on the web dashboard)*:

```bash
.venv/bin/python cli.py reset-baseline --slug "Corporate_Portal__root"
.venv/bin/python cli.py reset-baseline --site "Corporate Portal"
.venv/bin/python cli.py reset-baseline --all
```

**Fetch fresh live capture from the web and save as new baseline:**

```bash
.venv/bin/python cli.py reset-baseline --slug "Corporate_Portal__root" --recapture
.venv/bin/python cli.py reset-baseline --site "Corporate Portal" --recapture
.venv/bin/python cli.py reset-baseline --all --recapture
```

* **Web Dashboard Equivalent:**
  * **Single Page:** Open the site → click **[Set as Baseline]** on the page card.
  * **Single Site:** Click **[Approve Site]** on the site card (or **[Approve Site Baseline]** in the top toolbar inside the site view).
  * **All Sites:** Click **[Init / Reset All Baselines]** in the top-right bar.

### D. Managing Dashboard Password Protection (CLI)

Changes take effect immediately on the next HTTP/HTTPS request without needing to restart `server.py`:

```bash
# Interactive prompt to set or reset username and password (min 8 chars)
.venv/bin/python cli.py set-password

# Non-interactive password set/reset
.venv/bin/python cli.py set-password --username admin --password "YourStrongPassword123"

# Disable password protection
.venv/bin/python cli.py disable-auth
```

---

## 8. Alerting & Deduplication Behavior

* **In-Run Verification (retry_attempts & retry_delay_sec):** Clean pages pass on the first check with zero extra delay. If a page fails on its initial attempt (visual diff > threshold, modified HTML/JS manifest, HTTP error, or DNS IP change), the monitor automatically re-verifies that page up to retry_attempts times (default: 3) with a retry_delay_sec pause (default: 10 seconds) between attempts within the same scan run. If a transient CDN/WAF glitch recovers on a retry, the page is marked OK and no alert is sent.
* **Alert Dispatch & Deduplication:** Only if a page fails all configured retry attempts in a run does its status transition to ALERT, sending 1 Telegram message and 1 Email (with visual diff PNGs attached) for that site.
* **Post-Alert Muting:** Further notifications for flagged pages are suppressed ("alert_sent": true) across subsequent scans until you approve or re-initialize the baseline via the Web Dashboard or CLI.

---

## 9. Running on Boot & Scheduling Automated Scans

Replace `YOUR_LINUX_USER` below with the Linux user owning `/opt/defacement-monitor`.

### A. Web Dashboard Auto-Start (`systemd` Service)

```bash
sudo tee /etc/systemd/system/defacement-web.service > /dev/null <<'EOF'
[Unit]
Description=Defacement & Uptime Monitor HTTPS Web Dashboard
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=YOUR_LINUX_USER
Group=ssl-cert
WorkingDirectory=/opt/defacement-monitor
ExecStart=/opt/defacement-monitor/.venv/bin/python /opt/defacement-monitor/server.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now defacement-web.service
```

#### Optional: Auto-restart `defacement-web.service` when Certbot renews SSL certs

```bash
sudo mkdir -p /etc/letsencrypt/renewal-hooks/deploy
sudo tee /etc/letsencrypt/renewal-hooks/deploy/restart-defacement-web.sh > /dev/null <<'EOF'
#!/bin/sh
systemctl restart defacement-web.service
EOF
sudo chmod +x /etc/letsencrypt/renewal-hooks/deploy/restart-defacement-web.sh
```

### B. Scheduling Automated Checks

#### Option 1: `systemd` Timer (Recommended)
Prevents overlapping scans if a run exceeds 5 minutes, waits for network readiness on boot, handles exit code `1` cleanly, and rotates logs via `journald`:

```bash
sudo tee /etc/systemd/system/defacement-check.service > /dev/null <<'EOF'
[Unit]
Description=Run Website Defacement & HTML Integrity Check
After=network-online.target

[Service]
Type=oneshot
User=YOUR_LINUX_USER
WorkingDirectory=/opt/defacement-monitor
ExecStart=/opt/defacement-monitor/.venv/bin/python /opt/defacement-monitor/cli.py check
# cli.py exits with 1 when an ALERT is detected; treat 0 and 1 as normal runs
SuccessExitStatus=0 1
EOF

sudo tee /etc/systemd/system/defacement-check.timer > /dev/null <<'EOF'
[Unit]
Description=Schedule Website Defacement Checks Every 5 Minutes

[Timer]
OnBootSec=1min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now defacement-check.timer
```

#### Option 2: Crontab (Single-Line Alternative)
Runs every 5 minutes and appends output to a log file (`data/.monitor.lock` prevents concurrent runs from colliding):

```bash
(crontab -l 2>/dev/null; echo "*/5 * * * * cd /opt/defacement-monitor && .venv/bin/python cli.py check >> /var/log/defacement-monitor.log 2>&1") | crontab -
```

### C. Service & Log Management Commands

```bash
# Check web dashboard status and live logs
sudo systemctl status defacement-web.service
sudo journalctl -u defacement-web.service -f

# Restart web dashboard after editing config/targets.json or renewing SSL certs
sudo systemctl restart defacement-web.service

# Check systemd timer schedule and scan logs (if using Option 1)
sudo systemctl list-timers defacement-check.timer
sudo journalctl -u defacement-check.service -n 50

# View cron scan logs (if using Option 2)
tail -f /var/log/defacement-monitor.log
```

---

## 10. Running Behind a Reverse Proxy (Apache & Nginx)

If you already run Apache or Nginx on port `443` with TLS enabled, you can serve the dashboard under a subpath (such as `https://monitor.yourdomain.com/defmon/`) and let the reverse proxy terminate SSL.

### Step 1: Configure `config/targets.json` for Local Loopback HTTP

Bind Uvicorn strictly to `127.0.0.1` with `"ssl_enabled": false` so port `8443` is not exposed directly to the network, and update `"dashboard_url"` so Telegram and Email links point to the proxied URL:

```json
  "server": {
    "host": "127.0.0.1",
    "port": 8443,
    "ssl_enabled": false,
    "auth_enabled": true,
    "auth_username": "admin",
    "auth_salt": "...",
    "auth_password_hash": "..."
  },
  "alerts": {
    "dashboard_url": "[https://monitor.yourdomain.com/defmon](https://monitor.yourdomain.com/defmon)",
```

Restart the backend service after saving `config/targets.json`:
```bash
sudo systemctl restart defacement-web.service
```

> **Notes:**
> * `web/index.html` uses relative paths (`api/...` and `data/...`), so mounting under `/defmon/` works automatically without modifying `server.py`.
> * FastAPI's HTTP Basic Auth (`cli.py set-password`) continues working transparently through the reverse proxy.
> * Increase the upstream proxy read timeout to at least `300s` so long multi-site Playwright scans do not trigger a `504 Gateway Timeout`.

### Step 2A: Apache VirtualHost Configuration

Enable the required Apache modules:
```bash
sudo a2enmod proxy proxy_http headers rewrite
```

Add the following inside your existing `<VirtualHost *:443>` block (`ProxyTimeout` must sit at `<VirtualHost>` level, outside `<Location>`):

```apache
    # Normalize /defmon -> /defmon/ so relative URLs resolve inside /defmon/
    RewriteEngine On
    RewriteRule ^/defmon$ /defmon/ [R=301,L]

    ProxyPreserveHost On
    ProxyTimeout 300

    <Location /defmon/>
        ProxyPass [http://127.0.0.1:8443/](http://127.0.0.1:8443/)
        ProxyPassReverse [http://127.0.0.1:8443/](http://127.0.0.1:8443/)
        RequestHeader set X-Forwarded-Proto "https"
        RequestHeader set X-Forwarded-Prefix "/defmon"
        Header set Cache-Control "no-store, no-cache, must-revalidate"
    </Location>
```

Test and reload Apache:
```bash
sudo apache2ctl configtest && sudo systemctl reload apache2
```

### Step 2B: Nginx Server Block Configuration

Add the following `location` blocks inside your existing `server { listen 443 ssl; ... }` block (note the trailing slash on `proxy_pass http://127.0.0.1:8443/;` so Nginx strips `/defmon/` when forwarding upstream):

```nginx
    location = /defmon {
        return 301 /defmon/;
    }

    location /defmon/ {
        proxy_pass [http://127.0.0.1:8443/](http://127.0.0.1:8443/);
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Prefix /defmon;
        proxy_read_timeout 300s;
        proxy_connect_timeout 60s;
        proxy_send_timeout 300s;
        add_header Cache-Control "no-store, no-cache, must-revalidate" always;
    }
```

Test and reload Nginx:
```bash
sudo nginx -t && sudo systemctl reload nginx
```

---

## 11. License

This project is licensed under the **GNU General Public License v3.0** — see the [LICENSE](LICENSE) file for details.
