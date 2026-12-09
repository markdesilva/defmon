================================================================================
WEBSITE DEFACEMENT & HTML INTEGRITY MONITOR

Initial code: Hayden De Silva, 8th Dec 2026
Modified: Mark De Silva & Google Gemini, 9th Dec 2026
UI, alerts and logging: Google Gemini
================================================================================

1. OVERVIEW
--------------------------------------------------------------------------------
An automated, self-hosted website defacement, uptime, and DOM integrity
monitoring system built for Linux. It uses headless Chromium (Playwright) to
capture full-page screenshots and rendered HTML, detects visual pixel changes
(Pillow + Pixelmatch), audits DOM elements (scripts, iframes, forms, links,
meta tags, visible text blocks, and runtime network origins), verifies DNS IP
stability and TLS expiration, and dispatches deduplicated Telegram and Email
alerts.

Directory Layout:
  /opt/defacement-monitor/
  |-- cli.py                 # CLI for scans, baseline resets, & dashboard auth
  |-- server.py              # FastAPI backend + Uvicorn HTTPS web server
  |-- config/
  |   `-- targets.json       # Server/SSL, auth, sites, ignore rules, alerts
  |-- core/
  |   |-- checker.py         # Playwright capture, image diff, DOM audit, DNS/TLS
  |   |-- manager.py         # Async worker pool, file locks, rolling history
  |   `-- alerter.py         # Telegram & SMTP Email notification dispatcher
  |-- web/
  |   `-- index.html         # Two-level Proxmox/Uptime-Kuma style NOC dashboard
  `-- data/                  # Auto-generated baselines, captures, diffs, status


2. INSTALLATION (LINUX / UBUNTU / DEBIAN)
--------------------------------------------------------------------------------
Step 1: Create the project directory and Python virtual environment

---------------------------------------
sudo mkdir -p /opt/defacement-monitor
sudo chown -R $USER:$USER /opt/defacement-monitor
cd /opt/defacement-monitor

python3 -m venv .venv
source .venv/bin/activate
---------------------------------------

Step 2: Install Python dependencies and Playwright Chromium binaries

---------------------------------------
pip install --upgrade pip
pip install fastapi uvicorn playwright pillow pixelmatch beautifulsoup4

# Install headless Chromium and required OS system libraries
playwright install chromium
sudo .venv/bin/playwright install-deps chromium
---------------------------------------

Step 3: Create the directory structure

---------------------------------------
mkdir -p config core web data/baseline data/current data/diffs
---------------------------------------


3. CONFIGURATION (config/targets.json)
--------------------------------------------------------------------------------
Edit /opt/defacement-monitor/config/targets.json to configure HTTPS/SSL,
monitored sites, concurrency, visual diff thresholds, ignore rules, and
Telegram/Email alerts.

Notes:
- Set "ssl_enabled": true and point "ssl_certfile" and "ssl_keyfile" to your
  Let's Encrypt fullchain.pem and privkey.pem to serve the dashboard over HTTPS
  directly via Uvicorn.
- Dashboard authentication fields ("auth_enabled", "auth_username", "auth_salt",
  "auth_password_hash") are managed automatically via `cli.py set-password`.
- For a local Mail Transfer Agent (Postfix/Exim) on the same Linux host, set
  "smtp_host": "localhost", "smtp_port": 25, "use_tls": false, and leave
  "smtp_user" and "smtp_password" empty.

---------------------------------------
{
  "visual_diff_threshold_pct": 0.5,
  "concurrency": 5,
  "global_ignore_manifest_patterns": [
    "^\\[SCRIPT-EXT\\].*src=/_Incapsula_Resource"
  ],
  "server": {
    "host": "0.0.0.0",
    "port": 8443,
    "ssl_enabled": true,
    "ssl_certfile": "/etc/letsencrypt/live/monitor.yourdomain.com/fullchain.pem",
    "ssl_keyfile": "/etc/letsencrypt/live/monitor.yourdomain.com/privkey.pem",
    "auth_enabled": false
  },
  "alerts": {
    "dashboard_url": "https://monitor.yourdomain.com:8443",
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
      "base_url": "https://www.example.com",
      "ignore_selectors": [
        ".cookie-banner",
        "#live-chat",
        "[data-timestamp]"
      ],
      "ignore_manifest_patterns": [
        "^\\[LINK-REL\\]\\s+rel=https://api\\.w\\.org/",
        "^\\[LINK-REL\\]\\s+rel=alternate\\s+href=.*/wp-json/"
      ],
      "pages": [
        { "path": "/", "title": "Home" },
        { "path": "/about-us", "title": "About Us" }
      ]
    }
  ]
}
---------------------------------------

Validate JSON syntax after any edit:

---------------------------------------
python3 -m json.tool /opt/defacement-monitor/config/targets.json > /dev/null && echo "Config valid"
---------------------------------------

If running server.py as a non-root user with Let's Encrypt certificates, grant
read access to /etc/letsencrypt via a shared group:

---------------------------------------
sudo groupadd -f ssl-cert
sudo usermod -aG ssl-cert $USER
sudo chgrp -R ssl-cert /etc/letsencrypt/live /etc/letsencrypt/archive
sudo chmod -R 750 /etc/letsencrypt/live /etc/letsencrypt/archive
sudo chmod 640 /etc/letsencrypt/archive/*/privkey*.pem
---------------------------------------


4. TUNING FALSE POSITIVES WITH IGNORE RULES (targets.json)
--------------------------------------------------------------------------------
Modern websites sit behind reverse proxies, CDNs, and Web Application Firewalls
(WAFs) that inject dynamic scripts intermittently, and often display dynamic UI
widgets (live chat bubbles, cookie banners, rotating announcements). Because the
monitor validates both visual pixels and raw HTML/DOM manifests independently,
targets.json provides two separate ignore mechanisms so you can eliminate
false positives cleanly without editing Python source code.

A. VISUAL LAYER IGNORES: "ignore_selectors" (Per-Site CSS Selectors)
   - Why it is necessary:
       Dynamic on-screen elements (such as live clocks, chat widgets, cookie
       notices, or rotating news tickers) change pixels between scans and can
       push Visual Diff % above the 0.5% threshold even when the underlying page
       is untouched.
   - How it works:
       Right before Playwright captures the full-page PNG screenshot, it
       injects `visibility: hidden !important;` for every CSS selector listed in
       `ignore_selectors`. Using `visibility: hidden` (instead of `display: none`)
       preserves the element's bounding box so the rest of the page layout does
       not shift.
       * Note: `ignore_selectors` only affects the PNG screenshot; it does NOT
         strip elements from the HTML security manifest.
   - Example:
       "ignore_selectors": [".cookie-banner", "#live-chat", "[data-timestamp]"]

B. CODE / MANIFEST LAYER IGNORES:
   "global_ignore_manifest_patterns" & "ignore_manifest_patterns" (Regex)
   - Why they are necessary:
       Upstream WAFs and CDNs (such as Imperva/Incapsula, Cloudflare, or Akamai)
       inject bot-detection or Real User Monitoring (RUM) `<script>` tags
       conditionally—for example, only on edge cache misses or specific bot-risk
       scores. Because the entire `<script>` tag appears on one scan and is
       omitted on the next, it causes false-positive "HTML / JS: Modified"
       alerts. Similarly, CMS metadata tags (like WordPress REST API `wp-json`
       discovery `<link>` headers) may toggle during plugin updates.
   - How they work:
       Each value is a Python regular expression matched against normalized
       lines in the DOM security manifest (`[SCRIPT-EXT]`, `[SCRIPT-INL]`,
       `[LINK-REL]`, `[NET-ORIGIN]`, `[TEXT-BLOCK]`, etc.). Any line matching a
       pattern is excluded before baseline comparison:
         * `global_ignore_manifest_patterns` (top-level array): Applies across
           ALL monitored sites (ideal for shared institutional WAF/CDN paths).
         * `ignore_manifest_patterns` (per-site array): Applies ONLY to that
           specific site (ideal for CMS-specific discovery headers).
   - Common Regex Examples:
       1. Ignore Imperva / Incapsula conditional WAF script injections:
            "^\\[SCRIPT-EXT\\].*src=/_Incapsula_Resource"
       2. Ignore Cloudflare Bot Management / challenge-platform scripts:
            "^\\[SCRIPT-EXT\\].*src=/cdn-cgi/(challenge-platform|scripts)/"
       3. Ignore WordPress REST API / oEmbed discovery <link> tags:
            "^\\[LINK-REL\\]\\s+rel=https://api\\.w\\.org/"
            "^\\[LINK-REL\\]\\s+rel=alternate\\s+href=.*/wp-json/"
   - Security Best Practice:
       Keep regexes tightly scoped to the exact manifest tag prefix and path
       (e.g., `^\[SCRIPT-EXT\].*src=/_Incapsula_Resource`) rather than broad
       wildcards so unauthorized external scripts and `[NET-ORIGIN]` anomalies
       are never masked.
   - Applying Changes:
       Whenever you add or edit `global_ignore_manifest_patterns` or
       `ignore_manifest_patterns`, restart the web service and re-capture
       baselines so existing baseline manifests strip the ignored lines:
         sudo systemctl restart defacement-web.service
         .venv/bin/python cli.py reset-baseline --all --recapture


5. DASHBOARD PASSWORD PROTECTION & STARTING THE SERVER
--------------------------------------------------------------------------------
Step 1: Set a username and password for the web dashboard (stored as a salted
PBKDF2-HMAC-SHA256 hash in config/targets.json). This protects the web UI, all
/api/* endpoints, and all /data/* screenshots and visual diffs via HTTP Basic
Auth over HTTPS:

---------------------------------------
cd /opt/defacement-monitor
.venv/bin/python cli.py set-password
---------------------------------------

Step 2: Start server.py directly; it reads host, port, SSL certificate paths,
and authentication settings from config/targets.json and launches Uvicorn:

---------------------------------------
cd /opt/defacement-monitor
.venv/bin/python server.py
---------------------------------------

Access the dashboard in your browser at:
  https://monitor.yourdomain.com:8443


6. UNDERSTANDING DASHBOARD STATS, GRAPHS & BUTTONS
--------------------------------------------------------------------------------
A. SITE OVERVIEW CARDS (LEVEL 1)
- Status Badge:
       OK             - All checked pages match visual, DOM, HTTP, and DNS rules.
       ALERT          - One or more pages triggered an integrity/uptime anomaly.
       NOT INITIALIZED- Site is in targets.json but has no baseline captured yet.
- Resolved IP / DNS Check:
       Displays the live A-record IPv4 address resolved during the check. Compares
       against the IP recorded when the baseline was initialized (baseline_ip)
       to detect DNS hijacking or unauthorized A-record changes.
- TLS / SSL Days Left:
       Connects via TLS to the target domain and calculates days remaining until
       the server certificate expires (warns when nearing expiration).
- Uptime %:
       Percentage of OK checks out of the last 30 recorded scan ticks for that
       site/page.
- Avg Latency (ms):
       Mean page load time in milliseconds across the site's monitored pages
       (measured from navigation start until DOM networkidle in Chromium).
- 30-Tick Heartbeat Bar:
       A horizontal strip of up to 30 vertical bars representing the last 30
       consecutive check cycles (oldest on the left, newest on the right):
         Green  = All pages passed (OK)
         Red    = One or more pages flagged (ALERT)
         Grey   = Not yet populated (fewer than 30 checks run so far)
- Latency Sparkline Graph:
       An inline SVG line/area chart plotting page load response time (in ms)
       across the rolling 30-tick history window.
         - Upward spikes indicate server slowdown, network congestion, or heavy
           third-party script delays.
         - Flat/low curves indicate consistent response times.
         - Hovering or inspecting ticks correlates slowdowns with status changes.

B. PAGE DRILL-DOWN CARDS (LEVEL 2 - CLICK ANY SITE CARD)
- Visual Diff %:
       Percentage of pixels that differ between the Baseline screenshot and the
       Current screenshot (after masking ignore_selectors). Flagged as ALERT if
       Visual Diff % exceeds visual_diff_threshold_pct (default: 0.5%).
- HTML / JS Manifest Status (INTACT vs. MODIFIED):
       Compares the structural DOM security manifest extracted from rendered HTML:
         [SCRIPT-EXT] - External <script src="..."> URLs
         [SCRIPT-INL] - SHA-256 hashes of inline <script> blocks
         [IFRAME]     - Embedded <iframe> sources
         [FORM]       - <form action="..." method="..."> endpoints
         [LINK-REL]   - External stylesheets/preloads (<link href="...">)
         [META]       - Meta refresh redirects & CSP tags
         [ANCHOR]     - Outbound external <a href="..."> domains
         [PAGE-TITLE] - Document <title> text
         [TEXT-BLOCK] - SHA-256 hashes of visible text nodes
         [NET-ORIGIN] - Runtime network origins (scheme://host) contacted
       Any injected script, altered form action, tampered text, or defaced link
       flags ALERT and displays a unified diff snippet below the card metrics.
- Asset Counts:
       Live counts of Scripts, Iframes, Forms, and Links detected on the page.
- Preview Viewport Tabs:
       [Current]     - Latest full-page screenshot (click image to zoom)
       [Baseline]    - Approved baseline screenshot
       [Visual Diff] - Pixelmatch diff highlighting altered pixels in red
       [Manifest]    - Full scrollable text of the current DOM security manifest

C. WHAT "APPROVE SITE" (AND "SET AS BASELINE") DOES
   Clicking [Approve Site] promotes the latest captured state in data/current/
   to become the new approved baseline without re-crawling the live website:
1. Copies data/current/<slug>.png and .manifest.txt -> data/baseline/.
2. Resets visual_diff_pct to 0.0% and clears code_diff_preview.
3. Locks the current resolved IP as the new baseline_ip (ip_intact = true).
4. Resets page status from ALERT back to OK (if HTTP status is 200-399).
5. Resets alert_sent from true back to false, re-arming Telegram and Email
   alerts for future anomalies.
   (Tip: If the last scan captured a temporary outage, click [Scan Site] first
   so data/current/ holds a clean capture, then click [Approve Site].)


7. COMMAND LINE (CLI) vs. WEB DASHBOARD EQUIVALENTS
--------------------------------------------------------------------------------
Both cli.py and server.py share a file lock (data/.monitor.lock) so CLI commands
and Web UI actions never conflict or corrupt status.json.

A. INITIALIZING BASELINES (FIRST-TIME SETUP)
   CLI:
---------------------------------------
# Initialize all configured sites/pages
.venv/bin/python cli.py check --init-baseline

# Initialize a single site (wrap site_id in quotes if it has spaces)
.venv/bin/python cli.py check --site "Corporate Portal" --init-baseline

# Initialize a single page by slug
.venv/bin/python cli.py check --slug "Corporate_Portal__root" --init-baseline
---------------------------------------

   Web Dashboard Equivalent:
- All Sites:   Click [Init / Reset All Baselines] in the top-right bar.
- Single Site: Click [Initialize Site Baseline] on the dashed PENDING site
               card (or [Init All Site Baselines] inside the site view).
- Single Page: Click the site card -> click [Capture Initial Baseline] on
               the specific PENDING page card.


B. RUNNING LIVE DEFACEMENT & INTEGRITY CHECKS
   (CLI returns exit code 0 if all OK, exit code 1 if any ALERT is active.)

   CLI:
---------------------------------------
# Check all configured sites and pages
.venv/bin/python cli.py check

# Check a single site
.venv/bin/python cli.py check --site "Corporate Portal"

# Check a single page
.venv/bin/python cli.py check --slug "Corporate_Portal__root"
---------------------------------------

   Web Dashboard Equivalent:
- All Sites:   Click [Run Full Scan] in the top-right bar.
- Single Site: Click [Scan Site] on the site card (or [Scan <Site>] inside
               the site's detail page).
- Single Page: Click the site card -> click [Re-check] on the page card.


C. RESETTING / APPROVING BASELINES AFTER LEGITIMATE CHANGES
   CLI (Promote existing capture in data/current/ - exact CLI equivalent of
   clicking "Approve Site" or "Set as Baseline" on the web dashboard):
---------------------------------------
.venv/bin/python cli.py reset-baseline --slug "Corporate_Portal__root"
.venv/bin/python cli.py reset-baseline --site "Corporate Portal"
.venv/bin/python cli.py reset-baseline --all
---------------------------------------

   CLI (Fetch fresh live capture from the web and save as new baseline):
---------------------------------------
.venv/bin/python cli.py reset-baseline --slug "Corporate_Portal__root" --recapture
.venv/bin/python cli.py reset-baseline --site "Corporate Portal" --recapture
.venv/bin/python cli.py reset-baseline --all --recapture
---------------------------------------

   Web Dashboard Equivalent:
- Single Page: Open the site -> click [Set as Baseline] on the page card.
- Single Site: Click [Approve Site] on the site card (or [Approve Site
               Baseline] in the top toolbar inside the site view).
- All Sites:   Click [Init / Reset All Baselines] in the top-right bar.


D. MANAGING DASHBOARD PASSWORD PROTECTION (CLI)
   Changes take effect immediately on the next HTTP/HTTPS request without
   needing to restart server.py.

   CLI:
---------------------------------------
# Interactive prompt to set or reset username and password (min 8 chars)
.venv/bin/python cli.py set-password

# Non-interactive password set/reset
.venv/bin/python cli.py set-password --username admin --password "YourStrongPassword123"

# Disable password protection
.venv/bin/python cli.py disable-auth
---------------------------------------


8. ALERTING & DEDUPLICATION BEHAVIOR
--------------------------------------------------------------------------------
- When any page transitions from OK to ALERT (visual diff > threshold, modified
  HTML/JS manifest, HTTP error, or DNS IP change), the system sends 1 Telegram
  message and 1 Email (with visual diff PNGs attached) for that site.
- Further notifications for flagged pages are suppressed ("alert_sent": true)
  across subsequent scans until you approve or re-initialize the baseline via
  the Web Dashboard or CLI.


9. RUNNING ON BOOT & SCHEDULING AUTOMATED SCANS
--------------------------------------------------------------------------------
Replace YOUR_LINUX_USER below with the Linux user owning /opt/defacement-monitor.

A. WEB DASHBOARD AUTO-START (SYSTEMD SERVICE)
   Keeps the HTTPS web dashboard running continuously in the background and
   restarts it automatically on boot or crash:

---------------------------------------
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
---------------------------------------

   Optional: Auto-restart defacement-web.service whenever Certbot renews SSL certs

---------------------------------------
sudo mkdir -p /etc/letsencrypt/renewal-hooks/deploy
sudo tee /etc/letsencrypt/renewal-hooks/deploy/restart-defacement-web.sh > /dev/null <<'EOF'
#!/bin/sh
systemctl restart defacement-web.service
EOF
sudo chmod +x /etc/letsencrypt/renewal-hooks/deploy/restart-defacement-web.sh
---------------------------------------


B. SCHEDULING AUTOMATED CHECKS (CHOOSE OPTION 1 OR OPTION 2)

   Option 1: Systemd Timer (Recommended)
   Prevents overlapping scans if a run exceeds 5 minutes, waits for network
   readiness on boot, handles exit code 1 cleanly, and rotates logs via journald:

---------------------------------------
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
---------------------------------------

   Option 2: Crontab (Simple Single-Line Alternative)
   Runs every 5 minutes and appends output to a log file (data/.monitor.lock
   prevents concurrent runs from colliding):

---------------------------------------
(crontab -l 2>/dev/null; echo "*/5 * * * * cd /opt/defacement-monitor && .venv/bin/python cli.py check >> /var/log/defacement-monitor.log 2>&1") | crontab -
---------------------------------------


C. SERVICE & LOG MANAGEMENT COMMANDS

---------------------------------------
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
---------------------------------------
