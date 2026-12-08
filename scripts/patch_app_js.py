#!/usr/bin/env python3
"""
patch_app_js.py - hides sections with fewer than 3 articles from the public menu and home shelf.

    python scripts/patch_app_js.py            # patches app.js in the repo root
    python scripts/patch_app_js.py path/to/app.js

Safe to run twice. If a line it expects is not found, it says so and leaves that part alone.
Sections still exist and still work if someone opens their page; they just are not advertised
until they have at least MIN_PUBLIC_ARTICLES articles. Change the number below to taste.
"""
import re, sys
from pathlib import Path

MIN_PUBLIC_ARTICLES = 3
path = Path(sys.argv[1] if len(sys.argv) > 1 else "app.js")
src = path.read_text("utf-8")
MARK = "/* public-sections-patch */"
if MARK in src:
    print("app.js is already patched; nothing to do."); sys.exit(0)

helper = f'''{MARK}
const MIN_PUBLIC_ARTICLES = {MIN_PUBLIC_ARTICLES};
function visibleCategories(counts) {{
  // Before the articles load, show everything so the menu does not flash empty.
  if (!articles.length) return CATEGORIES;
  return CATEGORIES.filter(c => (counts[c.slug] || 0) >= MIN_PUBLIC_ARTICLES);
}}

'''
done, missed = 0, []

anchor = "function renderCategoryNav() {"
if anchor in src:
    src = src.replace(anchor, helper + anchor, 1); done += 1
else:
    missed.append("renderCategoryNav")

for old, label in (("spineOut.innerHTML = CATEGORIES.map(c => `", "side menu"),
                   ("mobileOut.innerHTML = CATEGORIES.map(c => `", "mobile menu"),
                   ("shelfOut.innerHTML = CATEGORIES.map(c => `", "home shelf")):
    if old in src:
        src = src.replace(old, old.replace("CATEGORIES.map", "visibleCategories(counts).map"), 1); done += 1
    else:
        missed.append(label)

if MARK in src and done >= 2:
    path.write_text(src, "utf-8")
    print(f"Patched {path}: {done} changes." + (f" Not found (left alone): {missed}" if missed else ""))
else:
    print(f"Nothing changed. Could not find: {missed}")
