import json
import smtplib
import urllib.parse
import urllib.request
from email.message import EmailMessage
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DIFFS_DIR = BASE_DIR / "data" / "diffs"


def _format_alert_summary(site_id: str, flagged_pages: list[dict], dashboard_url: str) -> tuple[str, str]:
    """Returns (plain_text_body, telegram_html_body)."""
    lines_plain = [
        f"🚨 DEFACEMENT / INTEGRITY ALERT: {site_id}",
        f"Flagged Pages: {len(flagged_pages)}",
        "",
    ]
    lines_tg = [
        f"🚨 <b>DEFACEMENT / INTEGRITY ALERT: {_esc_html(site_id)}</b>",
        f"<b>Flagged Pages:</b> {len(flagged_pages)}",
        "",
    ]

    for p in flagged_pages:
        reasons = []
        if not (200 <= (p.get("http_status") or 0) < 400):
            reasons.append(f"HTTP {p.get('http_status') or 'ERR'}")
        if (p.get("visual_diff_pct") or 0) > (p.get("threshold_pct") or 0.5):
            reasons.append(f"Visual Diff {p['visual_diff_pct']}% (>{p['threshold_pct']}%)")
        if p.get("code_intact") is False:
            reasons.append("HTML/JS Manifest Modified")
        if p.get("ip_intact") is False:
            reasons.append(f"DNS IP Changed ({p.get('baseline_ip')} -> {p.get('resolved_ip')})")

        reason_str = ", ".join(reasons) if reasons else "Anomaly Detected"

        lines_plain.extend([
            f"• {p['title']} ({p['url']})",
            f"  Reason: {reason_str}",
        ])
        if p.get("code_diff_preview"):
            snippet = p["code_diff_preview"].strip()[:400]
            lines_plain.append(f"  Code Diff:\n{snippet}")
        lines_plain.append("")

        lines_tg.extend([
            f"• <b>{_esc_html(p['title'])}</b> — <a href=\"{_esc_html(p['url'])}\">{_esc_html(p['path'])}</a>",
            f"  Reason: <code>{_esc_html(reason_str)}</code>",
        ])

    lines_plain.append(f"Dashboard: {dashboard_url}/#site={urllib.parse.quote(site_id)}")
    lines_plain.append("Note: Further alerts for these pages are muted until baseline is re-initialized.")

    lines_tg.append("")
    lines_tg.append(f"🔗 <a href=\"{_esc_html(dashboard_url)}\">Open NOC Dashboard</a>")
    lines_tg.append("<i>Muted until baseline is re-initialized via Dashboard or CLI.</i>")

    return "\n".join(lines_plain), "\n".join(lines_tg)


def _esc_html(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def send_telegram_alert(tg_cfg: dict, html_message: str) -> bool:
    if not tg_cfg.get("enabled"):
        return False
    token = tg_cfg.get("bot_token", "").strip()
    chat_id = str(tg_cfg.get("chat_id", "")).strip()
    if not token or not chat_id:
        return False

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": html_message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")

    req = urllib.request.Request(api_url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception as exc:
        print(f"[ALERTER] Telegram send failed: {exc}")
        return False


def send_email_alert(email_cfg: dict, site_id: str, plain_body: str, flagged_pages: list[dict]) -> bool:
    if not email_cfg.get("enabled"):
        return False
    host = email_cfg.get("smtp_host", "").strip()
    port = int(email_cfg.get("smtp_port", 587))
    to_addrs = email_cfg.get("to_addrs", [])
    if not host or not to_addrs:
        return False

    msg = EmailMessage()
    msg["Subject"] = f"[ALERT] Website Defacement Detected: {site_id} ({len(flagged_pages)} page(s))"
    msg["From"] = email_cfg.get("from_addr") or email_cfg.get("smtp_user")
    msg["To"] = ", ".join(to_addrs)
    msg.set_content(plain_body)

    # Attach visual diff PNGs for flagged pages (up to 3 attachments to keep email lightweight)
    for p in flagged_pages[:3]:
        diff_file = DIFFS_DIR / f"{p['slug']}_diff.png"
        if diff_file.exists():
            msg.add_attachment(
                diff_file.read_bytes(),
                maintype="image",
                subtype="png",
                filename=f"{p['slug']}_diff.png",
            )

    try:
        with smtplib.SMTP(host, port, timeout=15) as server:
            if email_cfg.get("use_tls", True):
                server.starttls()
            user = email_cfg.get("smtp_user", "").strip()
            pwd = email_cfg.get("smtp_password", "").strip()
            if user and pwd:
                server.login(user, pwd)
            server.send_message(msg)
        return True
    except Exception as exc:
        print(f"[ALERTER] Email send failed: {exc}")
        return False


def dispatch_site_alerts(alerts_cfg: dict, newly_flagged_pages: list[dict]) -> set[str]:
    """
    Groups newly flagged pages by site_id, sends Telegram + Email once per site,
    and returns the set of page slugs whose alerts were dispatched.
    """
    if not alerts_cfg or not newly_flagged_pages:
        return set()

    by_site: dict[str, list[dict]] = {}
    for p in newly_flagged_pages:
        by_site.setdefault(p["site_id"], []).append(p)

    dashboard_url = alerts_cfg.get("dashboard_url", "http://localhost:8080").rstrip("/")
    tg_cfg = alerts_cfg.get("telegram", {})
    email_cfg = alerts_cfg.get("email", {})
    notified_slugs: set[str] = set()

    for site_id, pages in by_site.items():
        plain_body, tg_body = _format_alert_summary(site_id, pages, dashboard_url)
        tg_ok = send_telegram_alert(tg_cfg, tg_body)
        email_ok = send_email_alert(email_cfg, site_id, plain_body, pages)

        # Mark as notified if at least one enabled channel succeeded (or if both channels are disabled)
        any_enabled = tg_cfg.get("enabled") or email_cfg.get("enabled")
        if tg_ok or email_ok or not any_enabled:
            for p in pages:
                notified_slugs.add(p["slug"])

    return notified_slugs
