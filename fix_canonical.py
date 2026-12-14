import argparse
import re
from pathlib import Path
from urllib.parse import urljoin
from bs4 import BeautifulSoup

DEFAULT_SITE_URL = "https://poetic-codes.vercel.app"
DEFAULT_OLD_HOSTS = ["blogspot.com", "poetic-codes.pages.dev"]
DEFAULT_EXCLUDES = [
    r"^404\.html$",
    r"^google[0-9a-f]+\.html$",
    r"^article-head\.html$",
    r"^newsletter-cta\.html$",
    r"^related-essays\.html$",
]
SKIP_DIRS = {".git", ".github", "node_modules", "__pycache__", "video-jobs", "footage", "clips", "narration"}


def get_canonical_tags(soup: BeautifulSoup):
    """Return all <link rel="canonical"> tags in the document."""
    return soup.find_all(
        "link",
        rel=lambda v: v and "canonical" in [x.lower() for x in (v if isinstance(v, list) else [v])],
    )


def build_clean_canonical_url(base_url: str, rel_path: str) -> str:
    """Build an extensionless canonical URL from a relative HTML path."""
    base = base_url.rstrip("/") + "/"
    posix = rel_path.lstrip("/")

    if posix == "index.html":
        clean_path = ""
    elif posix.endswith("/index.html"):
        clean_path = posix[: -len("index.html")]
    elif posix.endswith(".html"):
        clean_path = posix[: -len(".html")]
    else:
        clean_path = posix

    return urljoin(base, clean_path)


def is_excluded(rel_path: str, compiled_excludes: list[re.Pattern]) -> bool:
    return any(pat.search(rel_path) for pat in compiled_excludes)


def iter_html_files(root_dir: Path):
    """Yield HTML files while skipping hidden, build, workflow, and media directories."""
    for path in sorted(root_dir.rglob("*.html")):
        parts = set(path.relative_to(root_dir).parts[:-1])
        if parts & SKIP_DIRS:
            continue
        yield path


def run(
    root_dir: Path,
    site_url: str = DEFAULT_SITE_URL,
    old_hosts: list[str] | None = None,
    excludes: list[str] | None = None,
    apply: bool = False,
) -> None:
    old_hosts = old_hosts if old_hosts is not None else DEFAULT_OLD_HOSTS
    compiled_excludes = [re.compile(p) for p in (excludes if excludes is not None else DEFAULT_EXCLUDES)]

    html_files = list(iter_html_files(root_dir))
    changes = []

    for html_file in html_files:
        rel_path = html_file.relative_to(root_dir).as_posix()
        if is_excluded(rel_path, compiled_excludes):
            continue

        raw_html = html_file.read_text(encoding="utf-8")
        soup = BeautifulSoup(raw_html, "html.parser")
        target_url = build_clean_canonical_url(site_url, rel_path)
        tags = get_canonical_tags(soup)

        current_hrefs = [t.get("href", "") for t in tags]
        needs_update = len(tags) != 1 or current_hrefs[0] != target_url

        if needs_update:
            changes.append((html_file, rel_path, soup, tags, target_url))

    mode_label = "APPLY" if apply else "DRY-RUN"
    print(f"=== fix_canonical.py ({mode_label}) ===")
    print(f"Root:       {root_dir}")
    print(f"Site:       {site_url}")
    print(f"Old hosts:  {old_hosts}")
    print(f"HTML files: {len(html_files)}")

    for html_file, rel_path, soup, tags, target_url in changes:
        action = "UPDATE" if apply else "CHANGE"
        print(f"  [{action}] {rel_path} -> {target_url}")

        if apply:
            head = soup.head
            if head is None:
                head = soup.new_tag("head")
                if soup.html:
                    soup.html.insert(0, head)
                else:
                    soup.insert(0, head)

            for extra in tags[1:]:
                extra.decompose()

            if tags:
                tags[0]["href"] = target_url
            else:
                head.append(soup.new_tag("link", rel="canonical", href=target_url))

            html_file.write_text(str(soup), encoding="utf-8")

    verb = "updated" if apply else "would be updated"
    print(f"Summary: {len(changes)} file(s) {verb}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Audit and update canonical tags.")
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository or site root")
    parser.add_argument("--site", default=DEFAULT_SITE_URL, help="Canonical target base URL")
    parser.add_argument("--apply", action="store_true", help="Write changes to HTML files")
    args = parser.parse_args()

    run(root_dir=args.root.resolve(), site_url=args.site, apply=args.apply)
