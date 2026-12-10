#!/usr/bin/env python3
"""Normalize and repair <link rel="canonical"> tags across static HTML files."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

CANONICAL_RE = re.compile(
    r'<link\b[^>]*\brel\s*=\s*["\'][^"\']*\bcanonical\b[^"\']*["\'][^>]*>',
    re.IGNORECASE,
)
HREF_ATTR_RE = re.compile(
    r'\bhref\s*=\s*(?:"([^"]*)"|\'([^\']*)\')',
    re.IGNORECASE,
)
HEAD_CLOSE_RE = re.compile(r"</head\s*>", re.IGNORECASE)
INTERNAL_HREF_RE = re.compile(
    r'(\b(?:href)\s*=\s*)(["\'])([^"\']*)(["\'])',
    re.IGNORECASE,
)

DEFAULT_SKIP_DIRS = {
    ".git",
    ".github",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
}


def parse_csv_hosts(raw: str) -> set[str]:
    hosts: set[str] = set()
    for part in raw.split(","):
        item = part.strip().lower()
        if not item:
            continue
        if "://" in item:
            item = urlsplit(item).netloc.lower()
        item = item.split("/")[0].strip()
        if item:
            hosts.add(item)
    return hosts


def normalize_site_base(site_url: str) -> tuple[str, str]:
    cleaned = site_url.strip().rstrip("/")
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"
    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower() or "https"
    netloc = parts.netloc.lower()
    base_path = parts.path.rstrip("/")
    if not netloc:
        raise ValueError(f"Invalid --site URL: {site_url!r}")
    return f"{scheme}://{netloc}{base_path}", netloc


def file_to_canonical_path(
    html_file: Path,
    root_dir: Path,
    keep_html: bool = False,
) -> str:
    rel = html_file.relative_to(root_dir).as_posix()
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        prefix = rel[: -len("index.html")]
        return f"/{prefix}"
    if not keep_html and rel.endswith(".html"):
        return f"/{rel[:-5]}"
    return f"/{rel}"


def clean_target_path(
    path: str,
    keep_html: bool = False,
) -> str:
    if not path:
        return "/"
    if path == "/index.html":
        return "/"
    if path.endswith("/index.html"):
        return path[: -len("index.html")] or "/"
    if not keep_html and path.endswith(".html") and path != "/404.html":
        return path[:-5]
    if not path.startswith("/"):
        return f"/{path}"
    return path


def resolve_canonical_url(
    raw_href: str | None,
    fallback_path: str,
    site_base: str,
    site_host: str,
    old_hosts: set[str],
    keep_html: bool = False,
) -> str:
    if not raw_href or not raw_href.strip():
        return f"{site_base}{clean_target_path(fallback_path, keep_html=keep_html)}"

    href = raw_href.strip()
    parts = urlsplit(href)
    host = parts.netloc.lower()

    # Relative path or root-relative path
    if not host:
        target_path = clean_target_path(parts.path or fallback_path, keep_html=keep_html)
        return urlunsplit(("https", site_host, target_path, parts.query, ""))

    # Strip old hosts or normalize main site host
    if host in old_hosts or host == site_host:
        target_path = clean_target_path(parts.path or fallback_path, keep_html=keep_html)
        return urlunsplit(("https", site_host, target_path, parts.query, ""))

    # External host not listed in old_hosts: keep host, normalize scheme/path if needed
    target_path = clean_target_path(parts.path or "/", keep_html=keep_html)
    scheme = parts.scheme.lower() if parts.scheme else "https"
    return urlunsplit((scheme, host, target_path, parts.query, ""))


def rewrite_internal_links(
    html: str,
    site_base: str,
    site_host: str,
    old_hosts: set[str],
    keep_html: bool = False,
) -> tuple[str, int]:
    replacements = 0

    def _sub(match: re.Match[str]) -> str:
        nonlocal replacements
        prefix, quote, val, end_quote = match.groups()
        stripped = val.strip()
        if (
            not stripped
            or stripped.startswith("#")
            or stripped.startswith(("mailto:", "tel:", "javascript:", "data:"))
        ):
            return match.group(0)

        parts = urlsplit(stripped)
        host = parts.netloc.lower()
        if host and host in old_hosts:
            new_path = clean_target_path(parts.path or "/", keep_html=keep_html)
            new_val = urlunsplit(("https", site_host, new_path, parts.query, parts.fragment))
            if new_val != val:
                replacements += 1
                return f"{prefix}{quote}{new_val}{end_quote}"
        elif not host and not keep_html and parts.path.endswith(".html"):
            new_path = clean_target_path(parts.path, keep_html=False)
            new_val = urlunsplit(("", "", new_path, parts.query, parts.fragment))
            if new_val != val:
                replacements += 1
                return f"{prefix}{quote}{new_val}{end_quote}"
        return match.group(0)

    updated = INTERNAL_HREF_RE.sub(_sub, html)
    return updated, replacements


def process_html_file(
    html_file: Path,
    root_dir: Path,
    site_base: str,
    site_host: str,
    old_hosts: set[str],
    keep_html: bool = False,
    rewrite_links: bool = False,
) -> tuple[bool, str]:
    original = html_file.read_text(encoding="utf-8", errors="replace")
    fallback_path = file_to_canonical_path(html_file, root_dir, keep_html=keep_html)

    matches = list(CANONICAL_RE.finditer(original))
    if matches:
        first_match = matches[0]
        href_m = HREF_ATTR_RE.search(first_match.group(0))
        existing_href = (href_m.group(1) if href_m and href_m.group(1) is not None else (href_m.group(2) if href_m else None))
        expected_canonical = resolve_canonical_url(
            raw_href=existing_href,
            fallback_path=fallback_path,
            site_base=site_base,
            site_host=site_host,
            old_hosts=old_hosts,
            keep_html=keep_html,
        )
        new_tag = f'<link rel="canonical" href="{expected_canonical}">'

        # Replace first canonical tag and remove extra duplicate canonical tags if present
        parts: list[str] = []
        last_idx = 0
        for idx, m in enumerate(matches):
            parts.append(original[last_idx : m.start()])
            if idx == 0:
                parts.append(new_tag)
            last_idx = m.end()
        parts.append(original[last_idx:])
        updated = "".join(parts)
    else:
        expected_canonical = f"{site_base}{fallback_path}"
        new_tag = f'  <link rel="canonical" href="{expected_canonical}">\n'
        head_close = HEAD_CLOSE_RE.search(original)
        if head_close:
            updated = (
                original[: head_close.start()]
                + new_tag
                + original[head_close.start() :]
            )
        else:
            updated = new_tag + original

    link_edits = 0
    if rewrite_links:
        updated, link_edits = rewrite_internal_links(
            updated,
            site_base=site_base,
            site_host=site_host,
            old_hosts=old_hosts,
            keep_html=keep_html,
        )

    changed = updated != original
    rel_name = html_file.relative_to(root_dir).as_posix()
    summary = f"{rel_name} -> {expected_canonical}" + (
        f" (+{link_edits} links)" if link_edits else ""
    )
    return changed, summary if not changed else summary + " [UPDATED]"


def discover_html_files(root_dir: Path, skip_dirs: set[str]) -> list[Path]:
    results: list[Path] = []
    for current_root, dirs, files in os.walk(root_dir):
        dirs[:] = [d for d in sorted(dirs) if d not in skip_dirs and not d.startswith(".")]
        for fname in sorted(files):
            if fname.lower().endswith((".html", ".htm")):
                results.append(Path(current_root) / fname)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fix and normalize canonical tags across HTML files."
    )
    parser.add_argument(
        "--from-dir",
        default=".",
        help="Root directory containing HTML files (default: .)",
    )
    parser.add_argument(
        "--site",
        default="https://poetic-codes.pages.dev",
        help="Target canonical site base URL",
    )
    parser.add_argument(
        "--old-host",
        default="blogspot.com",
        help="Comma-separated old hosts to replace in canonical tags",
    )
    parser.add_argument(
        "--keep-html",
        action="store_true",
        help="Keep .html suffixes instead of clean extensionless URLs",
    )
    parser.add_argument(
        "--rewrite-links",
        action="store_true",
        help="Also rewrite old-host and .html internal href links",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write changes to disk (default is dry run)",
    )
    args = parser.parse_args(argv)

    root_dir = Path(args.from_dir).resolve()
    if not root_dir.is_dir():
        print(f"Error: directory not found: {root_dir}", file=sys.stderr)
        return 1

    try:
        site_base, site_host = normalize_site_base(args.site)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    old_hosts = parse_csv_hosts(args.old_host)
    html_files = discover_html_files(root_dir, DEFAULT_SKIP_DIRS)

    mode_label = "WRITE" if args.write else "DRY-RUN"
    print(f"=== fix_canonical.py ({mode_label}) ===")
    print(f"Root:       {root_dir}")
    print(f"Site:       {site_base} (host: {site_host})")
    print(f"Old hosts:  {sorted(old_hosts) if old_hosts else '(none)'}")
    print(f"HTML files: {len(html_files)}")

    changed_count = 0
    for html_file in html_files:
        original_text = html_file.read_text(encoding="utf-8", errors="replace")
        fallback_path = file_to_canonical_path(
            html_file, root_dir, keep_html=args.keep_html
        )

        matches = list(CANONICAL_RE.finditer(original_text))
        if matches:
            first_match = matches[0]
            href_m = HREF_ATTR_RE.search(first_match.group(0))
            existing_href = (
                href_m.group(1)
                if href_m and href_m.group(1) is not None
                else (href_m.group(2) if href_m else None)
            )
            expected_canonical = resolve_canonical_url(
                raw_href=existing_href,
                fallback_path=fallback_path,
                site_base=site_base,
                site_host=site_host,
                old_hosts=old_hosts,
                keep_html=args.keep_html,
            )
            new_tag = f'<link rel="canonical" href="{expected_canonical}">'
            parts: list[str] = []
            last_idx = 0
            for idx, m in enumerate(matches):
                parts.append(original_text[last_idx : m.start()])
                if idx == 0:
                    parts.append(new_tag)
                last_idx = m.end()
            parts.append(original_text[last_idx:])
            updated_text = "".join(parts)
        else:
            expected_canonical = f"{site_base}{fallback_path}"
            new_tag = f'  <link rel="canonical" href="{expected_canonical}">\n'
            head_close = HEAD_CLOSE_RE.search(original_text)
            if head_close:
                updated_text = (
                    original_text[: head_close.start()]
                    + new_tag
                    + original_text[head_close.start() :]
                )
            else:
                updated_text = new_tag + original_text

        if args.rewrite_links:
            updated_text, _ = rewrite_internal_links(
                updated_text,
                site_base=site_base,
                site_host=site_host,
                old_hosts=old_hosts,
                keep_html=args.keep_html,
            )

        if updated_text != original_text:
            changed_count += 1
            rel_name = html_file.relative_to(root_dir).as_posix()
            print(f"  [CHANGE] {rel_name} -> {expected_canonical}")
            if args.write:
                html_file.write_text(updated_text, encoding="utf-8")

    print(f"Summary: {changed_count} file(s) {'updated' if args.write else 'would be updated'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
