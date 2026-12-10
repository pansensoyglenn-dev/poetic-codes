#!/usr/bin/env python3
"""Ensure every article HTML file uses ca-pub-6428799122405621 AdSense script."""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path
from typing import List, Tuple

TARGET_CLIENT = "ca-pub-6428799122405621"
TARGET_SNIPPET = (
    f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={TARGET_CLIENT}"\n'
    '     crossorigin="anonymous"></script>'
)

EXCLUDED_DIRS = {".git", ".github", "scripts", "node_modules", "__pycache__"}

# Matches any <script ...>...</script> tag referencing adsbygoogle.js or pagead2.googlesyndication.com
OLD_ADSENSE_SCRIPT_RE = re.compile(
    r'[ \t]*<script\b[^>]*\bsrc=["\'][^"\']*pagead2\.googlesyndication\.com/pagead/js/adsbygoogle\.js[^"\']*["\'][^>]*>\s*</script>[ \t]*\r?\n?',
    re.IGNORECASE,
)

HEAD_CLOSE_RE = re.compile(r"(</head>)", re.IGNORECASE)


def has_target_adsense(html_text: str) -> bool:
    return (
        "pagead2.googlesyndication.com/pagead/js/adsbygoogle.js" in html_text
        and TARGET_CLIENT in html_text
    )


def update_article_adsense(html_text: str) -> Tuple[str, str]:
    """
    Return (updated_html, status):
      - "unchanged": already uses TARGET_CLIENT
      - "replaced": removed old/other AdSense script(s) and injected TARGET_SNIPPET
      - "injected": had no AdSense script and injected TARGET_SNIPPET
    """
    if has_target_adsense(html_text):
        return html_text, "unchanged"

    cleaned, removed_count = OLD_ADSENSE_SCRIPT_RE.subn("", html_text)

    match = HEAD_CLOSE_RE.search(cleaned)
    if match:
        start = match.start(1)
        line_start = cleaned.rfind("\n", 0, start) + 1
        indent = re.match(r"[ \t]*", cleaned[line_start:start]).group(0)
        indented_snippet = "\n".join(f"{indent}  {line}" for line in TARGET_SNIPPET.splitlines())
        updated = f"{cleaned[:start]}{indented_snippet}\n{cleaned[start:]}"
    else:
        updated = f"{TARGET_SNIPPET}\n{cleaned}"

    status = "replaced" if removed_count > 0 else "injected"
    return updated, status


def collect_article_files(articles_dir: Path) -> List[Path]:
    files: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(articles_dir):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
        for filename in sorted(filenames):
            if filename.endswith(".html"):
                files.append(Path(dirpath) / filename)
    return files


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Replace old AdSense scripts and inject ca-pub-6428799122405621 into articles."
    )
    parser.add_argument(
        "--articles-dir",
        default="articles",
        help="Directory containing article HTML files (default: articles)",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write changes to disk (default is dry-run preview)",
    )
    args = parser.parse_args()

    target_dir = Path(args.articles_dir).resolve()
    if not target_dir.exists() or not target_dir.is_dir():
        print(f"Error: directory not found: {target_dir}")
        return 1

    html_files = collect_article_files(target_dir)
    mode = "WRITE" if args.write else "DRY-RUN"
    print(f"=== inject_adsense.py ({mode}) ===")
    print(f"Target: {target_dir} ({len(html_files)} HTML file(s) found)")

    unchanged_count = 0
    replaced_count = 0
    injected_count = 0

    for path in html_files:
        original = path.read_text(encoding="utf-8", errors="replace")
        updated, status = update_article_adsense(original)
        rel = path.relative_to(target_dir)

        if status == "unchanged":
            unchanged_count += 1
            continue

        if status == "replaced":
            replaced_count += 1
        else:
            injected_count += 1

        if args.write:
            path.write_text(updated, encoding="utf-8")
            print(f"  [{status.upper()}] {rel}")
        else:
            print(f"  [WOULD {status.upper()}] {rel}")

    print(
        f"Summary: {unchanged_count} already using {TARGET_CLIENT}, "
        f"{replaced_count} replaced old AdSense, {injected_count} newly injected."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
