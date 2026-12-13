#!/usr/bin/env python3
"""
Convert unified manifest diff snippets into tightly-scoped regex patterns
for config/targets.json (`global_ignore_manifest_patterns` or per-site `ignore_manifest_patterns`).
"""
import argparse
import json
import re
import sys
from pathlib import Path

DELIMITER = "===NEXT_DIFF==="


def line_to_regex(raw_line: str) -> str | None:
    """Convert a single + or - manifest diff line into a safe, generalized regex."""
    # Strip leading '+' or '-' and surrounding whitespace
    content = raw_line[1:].strip()
    if not content:
        return None

    # Remove trailing truncation ellipsis '...' if copied from dashboard diff preview
    truncated = content.endswith("...")
    if truncated:
        content = content[:-3]

    # Match manifest tag prefix: e.g. [SCRIPT-INL], [SCRIPT-EXT], [LINK-REL], [TEXT-BLOCK], [NET-ORIGIN], etc.
    m = re.match(r"^(\[[A-Z-]+\])\s+(.*)$", content)
    if not m:
        return None

    tag, rest = m.group(1), m.group(2)
    esc_tag = re.escape(tag)

    # Case 1: Inline scripts / text blocks with sha256=... | <snippet>
    m_hash = re.match(r"^(.*?\bsha256=)[0-9a-f]+\s+\|\s+(.*)$", rest)
    if m_hash:
        meta_prefix, body = m_hash.group(1), m_hash.group(2)
        # Escape metadata prefix and normalize flexible whitespace
        esc_meta = re.sub(r"\\\s+", r"\\s+", re.escape(meta_prefix))

        # Keep a stable identifier prefix from the body (up to 45 chars, stopping before dynamic JSON values)
        # e.g. `var mappl10n = {"delete_prompt":...` -> `var mappl10n =`
        js_assign = re.match(r"^((?:var|let|const|window\.)\s*[A-Za-z0-9_.$]+\s*=)", body)
        html_tag = re.match(r"^(<[a-zA-Z0-9-]+\s+(?:class|id)=['\"][^'\"]+['\"]>)", body)

        if js_assign:
            stable_body = re.escape(js_assign.group(1))
        elif html_tag:
            # Allow single or double quotes around class/id attributes
            stable_body = re.escape(html_tag.group(1)).replace("\\'", "['\"]").replace('\\"', "['\"]")
        else:
            snippet = body[:45].rstrip()
            stable_body = re.escape(snippet)

        return f"^{esc_tag}\\s+{esc_meta}[0-9a-f]+\\s+\\|\\s+{stable_body}"

    # Case 2: External resources / links / anchors / iframes with URLs or query params
    # Strip query-string cache-busters/nonces after '?' if present
    if "?" in rest and any(k in rest for k in ("src=", "href=", "action=")):
        base_part = rest.split("?", 1)[0]
        esc_base = re.sub(r"\\\s+", r"\\s+", re.escape(base_part))
        return f"^{esc_tag}\\s+{esc_base}\\?"

    # Case 3: General manifest line (e.g. [LINK-REL], [META], [NET-ORIGIN])
    esc_rest = re.sub(r"\\\s+", r"\\s+", re.escape(rest))
    return f"^{esc_tag}\\s+{esc_rest}" + ("" if truncated else "$")


def parse_diffs(text: str) -> list[str]:
    patterns: list[str] = []
    seen: set[str] = set()

    blocks = text.split(DELIMITER)
    for block in blocks:
        for line in block.splitlines():
            # Only process added (+) or removed (-) diff lines, skip +++ / --- headers and @@ hunks
            if not line or line.startswith(("+++", "---", "@@")):
                continue
            if line[0] not in ("+", "-"):
                continue

            regex = line_to_regex(line)
            if regex and regex not in seen:
                seen.add(regex)
                patterns.append(regex)

    return patterns


def update_targets_json(config_path: Path, patterns: list[str], site_id: str | None) -> int:
    data = json.loads(config_path.read_text(encoding="utf-8"))
    added = 0

    if site_id:
        matched_site = None
        for site in data.get("sites", []):
            if site.get("site_id") == site_id:
                matched_site = site
                break
        if not matched_site:
            available = [s.get("site_id") for s in data.get("sites", [])]
            raise ValueError(f"Site '{site_id}' not found. Available sites: {available}")

        target_list = matched_site.setdefault("ignore_manifest_patterns", [])
    else:
        target_list = data.setdefault("global_ignore_manifest_patterns", [])

    existing = set(target_list)
    for pat in patterns:
        if pat not in existing:
            target_list.append(pat)
            existing.add(pat)
            added += 1

    config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return added


def main():
    parser = argparse.ArgumentParser(
        description="Generate ignore_manifest_patterns regexes from pasted unified diff blocks."
    )
    parser.add_argument("diff_file", type=Path, help="Path to text file containing diffs separated by ===NEXT_DIFF===")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config/targets.json"),
        help="Path to targets.json (default: config/targets.json)",
    )
    parser.add_argument(
        "--site",
        type=str,
        default=None,
        help="Target site_id to update (omit to update global_ignore_manifest_patterns)",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write generated patterns directly into targets.json (otherwise dry-run print only)",
    )
    args = parser.parse_args()

    if not args.diff_file.exists():
        print(f"Error: Input file not found: {args.diff_file}", file=sys.stderr)
        sys.exit(1)

    raw_text = args.diff_file.read_text(encoding="utf-8")
    patterns = parse_diffs(raw_text)

    if not patterns:
        print("No +/- manifest diff lines found in input.")
        sys.exit(0)

    print("Generated regex patterns (JSON-ready):\n")
    print(json.dumps(patterns, indent=2))

    if args.write:
        added = update_targets_json(args.config, patterns, args.site)
        scope = f"site '{args.site}'" if args.site else "global_ignore_manifest_patterns"
        print(f"\nAdded {added} new pattern(s) to {scope} in {args.config}.")
    else:
        print("\n(Dry run — pass --write to inject directly into config/targets.json)")


if __name__ == "__main__":
    main()
