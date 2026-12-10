#!/usr/bin/env python3
"""Find and optionally remove duplicate HTML files in the repository."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

PROTECTED_ROOT_FILES: Set[str] = {
    "index.html",
    "404.html",
    "about.html",
    "accessibility.html",
    "contact.html",
    "cookies.html",
    "essays.html",
    "portal.html",
    "privacy.html",
    "sitemap.html",
    "terms.html",
    "ai.html",
    "culinary.html",
    "culture.html",
    "economy.html",
    "farming.html",
    "global-politics.html",
    "history.html",
    "local-politics.html",
    "music-video.html",
    "philosophy.html",
    "programming.html",
    "weather.html",
}

EXCLUDED_DIRS: Set[str] = {
    ".git",
    ".github",
    "scripts",
    "node_modules",
    "__pycache__",
}

CANONICAL_RE = re.compile(
    r'<link[^>]+rel=["\']canonical["\'][^>]*href=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
DATED_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-(.+)$")


def normalize_url(url: str) -> str:
    cleaned = url.strip()
    cleaned = re.sub(r"^https?://[^/]+", "", cleaned)
    if cleaned != "/" and cleaned.endswith("/"):
        cleaned = cleaned[:-1]
    if cleaned.endswith(".html"):
        cleaned = cleaned[:-5]
    return cleaned or "/"


def extract_canonical_key(html_text: str) -> Optional[str]:
    match = CANONICAL_RE.search(html_text)
    if not match:
        return None
    return normalize_url(match.group(1))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_protected(rel_path: Path) -> bool:
    parts = rel_path.parts
    if any(part in EXCLUDED_DIRS for part in parts):
        return True
    name = rel_path.name
    if len(parts) == 1 and name in PROTECTED_ROOT_FILES:
        return True
    if name.startswith("google") and name.endswith(".html"):
        return True
    if name in {"article-head.html", "newsletter-cta.html", "related-essays.html"}:
        return True
    return False


def choose_keeper(paths: List[Path], root: Path) -> Path:
    """Choose which file to keep among duplicates.

    Priority:
    1. File inside articles/
    2. Non-dated filename (no YYYY-MM-DD- prefix)
    3. Shorter relative path
    4. Alphabetical path
    """
    def sort_key(p: Path) -> Tuple[int, int, int, str]:
        rel = p.relative_to(root).as_posix()
        in_articles = 0 if rel.startswith("articles/") else 1
        dated = 1 if DATED_PREFIX_RE.match(p.name) else 0
        return (in_articles, dated, len(rel), rel)

    return sorted(paths, key=sort_key)[0]


def collect_html_files(root: Path) -> List[Path]:
    files: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
        for filename in sorted(filenames):
            if not filename.endswith(".html"):
                continue
            full_path = Path(dirpath) / filename
            rel_path = full_path.relative_to(root)
            if is_protected(rel_path):
                continue
            files.append(full_path)
    return files


def find_duplicates(root: Path, mode: str) -> List[Tuple[Path, Path, str]]:
    """Return list of (delete_path, keep_path, reason)."""
    html_files = collect_html_files(root)
    groups: Dict[str, List[Path]] = {}

    for path in html_files:
        text = path.read_text(encoding="utf-8", errors="replace")
        key: Optional[str] = None

        if mode in ("canonical", "both"):
            canon = extract_canonical_key(text)
            if canon:
                key = f"canon:{canon}"

        if key is None and mode in ("hash", "both"):
            key = f"sha256:{sha256_file(path)}"

        if key is not None:
            groups.setdefault(key, []).append(path)

    deletions: List[Tuple[Path, Path, str]] = []
    already_marked: Set[Path] = set()

    for key, paths in groups.items():
        if len(paths) < 2:
            continue
        keeper = choose_keeper(paths, root)
        reason = key.split(":", 1)[0]
        for candidate in paths:
            if candidate != keeper and candidate not in already_marked:
                already_marked.add(candidate)
                deletions.append((candidate, keeper, reason))

    deletions.sort(key=lambda item: item[0].relative_to(root).as_posix())
    return deletions


def main() -> int:
    parser = argparse.ArgumentParser(description="Remove duplicate HTML files.")
    parser.add_argument("--from-dir", default=".", help="Repository root directory")
    parser.add_argument(
        "--mode",
        choices=["canonical", "hash", "both"],
        default="both",
        help="Duplicate detection strategy (default: both)",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Actually delete duplicate files (default is dry-run)",
    )
    args = parser.parse_args()

    root = Path(args.from_dir).resolve()
    deletions = find_duplicates(root, args.mode)

    mode_label = "WRITE" if args.write else "DRY-RUN"
    print(f"=== delete_duplicates.py ({mode_label}) ===")
    print(f"Root: {root}")
    print(f"Mode: {args.mode}")

    if not deletions:
        print("No duplicate files found.")
        return 0

    for delete_path, keep_path, reason in deletions:
        rel_del = delete_path.relative_to(root).as_posix()
        rel_keep = keep_path.relative_to(root).as_posix()
        action = "DELETE" if args.write else "WOULD DELETE"
        print(f"  [{action}] {rel_del}  <-- duplicate of {rel_keep} ({reason})")
        if args.write:
            delete_path.unlink()

    summary_verb = "deleted" if args.write else "would be deleted"
    print(f"Summary: {len(deletions)} file(s) {summary_verb}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
