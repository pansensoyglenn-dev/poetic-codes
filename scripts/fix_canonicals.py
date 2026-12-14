from pathlib import Path
from urllib.parse import urljoin
from bs4 import BeautifulSoup


def get_canonical_tags(soup: BeautifulSoup):
    """Return all <link rel="canonical"> tags in the document."""
    return soup.find_all(
        "link",
        rel=lambda v: v and "canonical" in [x.lower() for x in (v if isinstance(v, list) else [v])],
    )


def build_target_url(folder: Path, html_file: Path, base_url: str) -> str:
    """Compute the expected self-referencing canonical URL for an HTML file."""
    base = base_url.rstrip("/") + "/"
    rel_path = html_file.relative_to(folder).as_posix()
    path_for_url = f"articles/{rel_path}" if folder.name == "articles" else rel_path
    return urljoin(base, path_for_url)


def audit_html_files(folder: Path, base_url: str) -> list[dict]:
    """Scan HTML files and print a complete audit of current canonical tags."""
    records = []
    counts = {"ok": 0, "mismatch": 0, "missing": 0, "duplicate": 0}

    print(f"=== AUDIT REPORT: {folder} (base: {base_url}) ===\n")

    for html_file in sorted(folder.rglob("*.html")):
        rel_path = html_file.relative_to(folder).as_posix()
        soup = BeautifulSoup(html_file.read_text(encoding="utf-8"), "html.parser")
        tags = get_canonical_tags(soup)
        hrefs = [tag.get("href") for tag in tags]
        target_url = build_target_url(folder, html_file, base_url)

        if len(hrefs) == 0:
            status = "MISSING"
            counts["missing"] += 1
        elif len(hrefs) > 1:
            status = "DUPLICATE"
            counts["duplicate"] += 1
        elif hrefs[0] != target_url:
            status = "MISMATCH"
            counts["mismatch"] += 1
        else:
            status = "OK"
            counts["ok"] += 1

        print(f"[{status}] {rel_path}")
        print(f"   Current href(s): {hrefs if hrefs else 'None'}")
        print(f"   Expected href  : {target_url}\n")

        records.append(
            {
                "file": html_file,
                "rel_path": rel_path,
                "soup": soup,
                "tags": tags,
                "hrefs": hrefs,
                "target_url": target_url,
                "status": status,
            }
        )

    print("=== AUDIT SUMMARY ===")
    print(f"Total HTML files : {len(records)}")
    print(f"OK               : {counts['ok']}")
    print(f"Mismatch         : {counts['mismatch']}")
    print(f"Missing          : {counts['missing']}")
    print(f"Duplicate        : {counts['duplicate']}\n")
    return records


def apply_canonical_fixes(records: list[dict], dry_run: bool = True) -> None:
    """Update missing, mismatched, or duplicate canonical tags based on audit records."""
    changed = 0

    for item in records:
        if item["status"] == "OK":
            continue

        soup = item["soup"]
        tags = item["tags"]
        target_url = item["target_url"]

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

        changed += 1
        mode = "DRY RUN" if dry_run else "UPDATED"
        print(f"[{mode}] {item['rel_path']}: {item['hrefs']} -> {target_url}")

        if not dry_run:
            item["file"].write_text(str(soup), encoding="utf-8")

    print(f"\n{'Previewed' if dry_run else 'Applied'} changes to {changed} file(s).")


if __name__ == "__main__":
    target_folder = Path("./articles")
    site_base_url = "https://poetic-codes.pages.dev"

    # Step 1: Always run the full audit first
    audit_records = audit_html_files(target_folder, site_base_url)

    # Step 2: Set apply_changes=True and dry_run=False when ready to write files
    apply_changes = False
    dry_run_mode = True

    if apply_changes:
        apply_canonical_fixes(audit_records, dry_run=dry_run_mode)
    else:
        print("Audit only (no files modified). Set apply_changes=True to fix flagged files.")
