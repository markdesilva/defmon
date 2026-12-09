import argparse
import getpass
import hashlib
import json
import secrets
import sys
from pathlib import Path

from core.manager import (
    CONFIG_PATH,
    promote_current_to_baseline,
    run_checks,
)


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 260_000)
    return salt.hex(), dk.hex()


def cmd_check(args):
    state = run_checks(
        target_site=args.site,
        target_slug=args.slug,
        force_baseline=args.init_baseline,
    )
    alerts = 0
    for p in state.get("pages", []):
        if args.site and p["site_id"] != args.site:
            continue
        if args.slug and p["slug"] != args.slug:
            continue
        if p["status"] == "PENDING":
            continue
        if p["status"] == "ALERT":
            alerts += 1
        print(
            f"[{p['status']}] {p['site_id']} | {p['title']} ({p['url']}) "
            f"-> Diff: {p['visual_diff_pct']}% | HTML/JS OK: {p['code_intact']}"
        )
    sys.exit(1 if alerts > 0 else 0)


def cmd_reset(args):
    if not (args.site or args.slug or args.all):
        print("Error: Specify --site, --slug, or --all", file=sys.stderr)
        sys.exit(2)

    target_site = None if args.all else args.site
    target_slug = None if args.all else args.slug

    if args.recapture:
        run_checks(target_site=target_site, target_slug=target_slug, force_baseline=True)
        print("Fresh baselines captured and saved.")
    else:
        promoted = promote_current_to_baseline(target_site=target_site, target_slug=target_slug)
        print(f"Promoted {len(promoted)} page(s) to baseline: {', '.join(promoted)}")


def cmd_set_password(args):
    if not CONFIG_PATH.exists():
        print(f"[ERROR] Config not found: {CONFIG_PATH}", file=sys.stderr)
        sys.exit(1)

    username = (args.username or input("Dashboard username [admin]: ").strip() or "admin")

    if args.password:
        pw1 = args.password
    else:
        pw1 = getpass.getpass("New dashboard password: ")
        pw2 = getpass.getpass("Confirm dashboard password: ")
        if pw1 != pw2:
            print("[ERROR] Passwords do not match.", file=sys.stderr)
            sys.exit(1)

    if len(pw1) < 8:
        print("[ERROR] Password must be at least 8 characters long.", file=sys.stderr)
        sys.exit(1)

    salt_hex, hash_hex = hash_password(pw1)

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    srv = cfg.setdefault("server", {})
    srv["auth_enabled"] = True
    srv["auth_username"] = username
    srv["auth_salt"] = salt_hex
    srv["auth_password_hash"] = hash_hex

    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] Dashboard password updated for user '{username}'.")
    print("     Note: Restart server.py (or `sudo systemctl restart defacement-web`) if already running.")


def cmd_disable_auth(_args):
    if not CONFIG_PATH.exists():
        print(f"[ERROR] Config not found: {CONFIG_PATH}", file=sys.stderr)
        sys.exit(1)

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    srv = cfg.setdefault("server", {})
    srv["auth_enabled"] = False
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    print("[OK] Dashboard password protection disabled.")


def main():
    parser = argparse.ArgumentParser(description="Website Defacement & HTML Integrity Monitor CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Run defacement & HTML integrity checks")
    p_check.add_argument("--site", help="Filter by site_id")
    p_check.add_argument("--slug", help="Filter by specific page slug")
    p_check.add_argument("--init-baseline", action="store_true", help="Force overwrite baseline with current capture")
    p_check.set_defaults(func=cmd_check)

    p_reset = sub.add_parser("reset-baseline", help="Approve/reset baseline for site or page")
    p_reset.add_argument("--site", help="Reset all pages for a site_id")
    p_reset.add_argument("--slug", help="Reset a specific page slug")
    p_reset.add_argument("--all", action="store_true", help="Reset all configured pages")
    p_reset.add_argument("--recapture", action="store_true", help="Fetch fresh live page instead of promoting last capture")
    p_reset.set_defaults(func=cmd_reset)

    p_pw = sub.add_parser("set-password", help="Set or reset the web dashboard username and password")
    p_pw.add_argument("--username", help="Dashboard username (default: admin)")
    p_pw.add_argument("--password", help="Set password non-interactively (omit for secure prompt)")
    p_pw.set_defaults(func=cmd_set_password)

    p_noauth = sub.add_parser("disable-auth", help="Disable web dashboard password protection")
    p_noauth.set_defaults(func=cmd_disable_auth)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
