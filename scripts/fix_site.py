#!/usr/bin/env python3
"""
fix_site.py - turns the articles in your repo into real, crawlable pages.

Run from the repo root:
    python scripts/fix_site.py                 # dry run: only reports what it found
    python scripts/fix_site.py --write         # writes the files

What --write does:
  1. Finds articles (JSON files, JS arrays like const ARTICLES=[...], standalone .html essays).
  2. Removes duplicates and humanises file-name titles.
  3. Writes generated-articles/<slug>.html (only for articles stored in JSON/JS, not for existing .html files) (full text, own canonical, JSON-LD).
  4. Writes category pages (history.html, local-politics.html, ...) so those links stop returning 404.
  5. Writes sitemap.xml and sitemap.html (every article listed), robots.txt if missing.
  6. Puts a crawlable "All articles" list on index.html (between markers, safe to re-run).
  7. Changes canonical/og:url on existing pages from the old host to this site.
  8. Adds a permanent redirect /index.html -> / in vercel.json.
Articles under --min-words words are NOT published (thin content) and are listed in the report.
Standard library only.
"""
from collections import Counter
import argparse, hashlib, html, json, re, sys
from pathlib import Path
from urllib.parse import urlparse

SKIP_DIRS = {".git", "node_modules", "generated-articles", "clips", "videos", "api", ".github", "__pycache__", "video-jobs", "scripts", "videoapp"}
TITLE_KEYS = ("title", "name", "headline")
BODY_KEYS = ("body", "content", "html", "text", "article", "markdown", "full")
CAT_KEYS = ("category", "section", "cat", "topic", "tag")
DATE_KEYS = ("date", "published", "created", "createdAt", "updated", "time")
DESC_KEYS = ("description", "excerpt", "summary", "subtitle", "dek")
TITLE_FIXES = {"python-sibugay-buyers-gui": "Python SibugayBuyers App: Match Farmers With Buyers"}
HIDDEN_TOKENS = {"deleted", "draft", "drafts", "archive", "archived", "trash", "backup", "backups", "old", "test", "tests", "template", "templates", "partials"}
TOOL_PAGES = {"article-head.html", "newsletter-cta.html", "related-essays.html", "portal.html", "admin.html", "login.html"}
KEEP_PAGES = {"index.html", "privacy.html", "terms.html", "cookies.html", "about.html", "contact.html",
              "accessibility.html", "sitemap.html", "404.html"} | TOOL_PAGES


def is_hidden(parts):
    return any(set(re.split(r"[-_. ]+", x.lower())) & HIDDEN_TOKENS for x in parts) or any(x.startswith(("_", ".")) for x in parts)


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s[:80].strip("-") or "article"


def words(t): return re.findall(r"\w+", re.sub(r"<[^>]+>", " ", t))


def humanise(t):
    t = t.strip()
    if t.lower() in TITLE_FIXES: return TITLE_FIXES[t.lower()]
    if t and " " not in t and re.fullmatch(r"[\w\-]+", t):
        return " ".join(w.capitalize() for w in re.split(r"[-_]+", t))
    return t


def loosen(js):
    js = re.sub(r"//[^\n]*", "", js)
    js = re.sub(r",\s*([}\]])", r"\1", js)
    js = re.sub(r"([{,]\s*)([A-Za-z_]\w*)\s*:", r'\1"\2":', js)
    return js


def bracket_arrays(src):
    i = 0
    while True:
        i = src.find("[", i)
        if i < 0: return
        j = src.find("{", i)
        if j < 0 or src[i + 1:j].strip(): i += 1; continue
        depth, k, q = 0, i, None
        while k < len(src):
            c = src[k]
            if q:
                if c == "\\": k += 1
                elif c == q: q = None
            elif c in "\"'`": q = c
            elif c == "[": depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0: break
            k += 1
        if depth == 0 and k - i > 500: yield src[i:k + 1]; i = k + 1
        else: i += 1


def looks_like_articles(lst):
    if not isinstance(lst, list) or len(lst) < 2: return False
    good = 0
    for x in lst:
        if isinstance(x, dict) and any(k in x for k in TITLE_KEYS) and \
           any(isinstance(x.get(k), str) and len(x[k]) > 200 for k in BODY_KEYS):
            good += 1
    return good >= max(2, len(lst) // 2)


def find_lists(obj):
    if looks_like_articles(obj): yield obj
    elif isinstance(obj, dict):
        for v in obj.values(): yield from find_lists(v)
    elif isinstance(obj, list):
        for v in obj: yield from find_lists(v)


def pick(d, keys):
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip(): return v.strip()
    return ""


def discover(root):
    found, sources = [], []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or set(p.relative_to(root).parts[:-1]) & SKIP_DIRS: continue
        if p.suffix.lower() not in (".json", ".js", ".html", ".mjs"): continue
        if p.stat().st_size > 30_000_000: continue
        try: src = p.read_text("utf-8", "replace")
        except Exception: continue
        lists = []
        if p.suffix.lower() == ".json":
            try: lists = list(find_lists(json.loads(src)))
            except Exception: pass
        else:
            for chunk in bracket_arrays(src):
                for attempt in (chunk, loosen(chunk)):
                    try:
                        obj = json.loads(attempt)
                        lists += list(find_lists(obj)); break
                    except Exception: continue
        for lst in lists:
            sources.append((str(p.relative_to(root)), len(lst)))
            for d in lst:
                if not isinstance(d, dict): continue
                t, b = pick(d, TITLE_KEYS), pick(d, BODY_KEYS)
                if t and b:
                    found.append(dict(title=t, body=b, cat=pick(d, CAT_KEYS) or "Essays", date=pick(d, DATE_KEYS),
                                      desc=pick(d, DESC_KEYS), slug=pick(d, ("slug", "id")), src=str(p.relative_to(root))))
    return found, sources


def clean_body(b):
    b = re.sub(r"(?is)<(script|style|iframe)\b.*?</\1>", "", b)
    b = re.sub(r"(?i)\son\w+\s*=\s*(\"[^\"]*\"|'[^']*')", "", b)
    if not re.search(r"(?i)<(p|h[1-6]|div|br|ul|ol|blockquote)\b", b):
        paras = [x.strip() for x in re.split(r"\n\s*\n", b) if x.strip()]
        if len(paras) < 2: paras = [x.strip() for x in b.split("\n") if x.strip()]
        b = "\n".join(f"<p>{html.escape(x)}</p>" for x in paras)
    return b


def desc_of(a):
    d = a["desc"] or re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", a["body"]))).strip()
    d = d[:155].rsplit(" ", 1)[0] if len(d) > 155 else d
    return d


CSS = ("body{font:18px/1.7 Georgia,serif;max-width:46rem;margin:0 auto;padding:1rem 1.2rem;color:#222;background:#fffdf8}"
       "a{color:#7a3e00}nav,footer{font:15px system-ui,sans-serif}nav a,footer a{margin-right:1rem}"
       "h1{line-height:1.2}.meta{color:#777;font:14px system-ui}li{margin:.35rem 0}")


CAT_INTRO = {
    "Programming": "Plain-language Python lessons and essays about how software works, from first programs to object-oriented design. Hands-on tutorials also live on Poetic Bytes.",
    "History": "Essays on how the Philippines and the wider world came to be: pre-colonial trade, colonial rule, empires, and the long consequences that still shape daily life.",
    "Economy": "Long-form looks at wages, taxes, poverty, industrialization and growth, in the Philippines and in the countries it is often compared with.",
    "Culinary": "The history and meaning of Filipino food: where a dish comes from, how it travelled, and what it says about the people who cook it.",
    "Culture": "Essays on belief, language, family, memory and everyday habits, and how they shape the way a society lives and changes.",
    "Local Politics": "Essays on governance, accountability and public life in the Philippines, written from the provinces rather than the capital.",
    "Global Politics": "Essays on elections, ideologies and power abroad, and what they can teach readers at home.",
    "Philosophy": "Slower essays on freedom, ethics and how we decide what to believe.",
    "AI": "Essays on what artificial intelligence costs, what it can do, and the questions it raises about work, choice and the environment.",
    "Farming": "Practical and historical notes on crops, weather and work in the field, drawn from life in Zamboanga Sibugay.",
    "Music Video": "Notes on songs and music videos: the stories behind them and why they last.",
    "Weather": "Notes on weather and climate in the Philippines and how they affect daily life and farming.",
}


def page(site, path, title, desc, body, adsense="", ld="", cats=(), robots="index,follow"):
    nav = '<nav><a href="/">Home</a>' + "".join(f'<a href="/{slugify(c)}.html">{html.escape(c)}</a>' for c in cats) + "</nav>"
    foot = ('<footer><hr><a href="/about.html">About</a><a href="/contact.html">Contact</a>'
            '<a href="/privacy.html">Privacy</a><a href="/terms.html">Terms</a><a href="/sitemap.html">Sitemap</a></footer>')
    ads = f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={adsense}" crossorigin="anonymous"></script>' if adsense else ""
    url = site + "/" + path.lstrip("/")
    return (f'<!doctype html><!--fix-site-generated--><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title><meta name="description" content="{html.escape(desc, quote=True)}">'
            f'<meta name="robots" content="{robots}"><link rel="canonical" href="{url}">'
            f'<meta property="og:title" content="{html.escape(title, quote=True)}"><meta property="og:description" content="{html.escape(desc, quote=True)}">'
            f'<meta property="og:url" content="{url}"><meta property="og:type" content="article"><style>{CSS}</style>{ads}{ld}</head>'
            f'<body>{nav}{body}{foot}</body></html>')


CAT_WORDS = {
    "Programming": ["python", "code", "coding", "function", "tkinter", "javascript", "programming", "script", "algorithm"],
    "AI": ["artificial intelligence", "machine learning", "chatgpt", "neural", " ai "],
    "Culinary": ["recipe", "cook", "adobo", "kitchen", "dish", "ingredient", "cuisine"],
    "Farming": ["farm", "crop", "harvest", "plantation", "sugarcane", "coconut", "irrigation"],
    "Weather": ["weather", "typhoon", "rainfall", "climate", "monsoon"],
    "Music Video": ["music video", "lyrics", "song"],
    "Local Politics": ["barangay", "mayor", "sibugay", "zamboanga", "local government", "congress", "philippine politics"],
    "Global Politics": ["united nations", "geopolit", "diplomacy", "foreign policy", "nato", "china", "election"],
    "Economy": ["economy", "gdp", "inflation", "trade", "poverty", "income", "wages", "market"],
    "Philosophy": ["philosophy", "ethics", "stoic", "meaning", "virtue", "consciousness"],
    "History": ["history", "century", "colonial", "war", "empire", "ancient", "revolution"],
    "Culture": ["culture", "tradition", "festival", "language", "family", "custom", "art"],
}


CAT_SLUGS = {slugify(k) for k in list(CAT_WORDS) + ["Essays", "Weather"]}


def guess_cat(title, text):
    hay = " " + (title + " ") * 3 + text[:3000].lower() + " "
    hay = hay.lower()
    best, score = "Essays", 0
    for c, ws in CAT_WORDS.items():
        n = sum(hay.count(w) for w in ws)
        if n > score: best, score = c, n
    return best if score >= 3 else "Essays"


def harvest_dir(d, root):
    """Standalone .html articles (what the portal publishes to GitHub Pages)."""
    out = []
    rootp = Path(root).resolve()
    for p in sorted(Path(d).rglob("*.html")):
        rel_parts = p.relative_to(Path(d)).parts
        if set(rel_parts[:-1]) & SKIP_DIRS or is_hidden(rel_parts[:-1]): continue
        if p.name.lower() in KEEP_PAGES or p.name.lower().startswith(("google", "404")): continue
        if len(rel_parts) == 1 and p.stem.lower() in CAT_SLUGS: continue
        if "<!--fix-site-generated-->" in p.read_text("utf-8", "replace")[:300]: continue
        raw = p.read_text("utf-8", "replace")
        t = re.search(r"(?is)<title>(.*?)</title>", raw); h1 = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", raw)
        title = html.unescape(re.sub(r"<[^>]+>", "", (h1 or t).group(1) if (h1 or t) else p.stem)).strip()
        title = re.split(r"\s[|\u2014-]\s(?:Poetic|The Commonplace)", title)[0].strip()
        m = re.search(r"(?is)<article\b[^>]*>(.*)</article>", raw) or re.search(r"(?is)<main\b[^>]*>(.*)</main>", raw) or re.search(r"(?is)<body\b[^>]*>(.*)</body>", raw)
        body = m.group(1) if m else raw
        for tag in ("script", "style", "nav", "header", "footer", "aside", "form", "button", "noscript", "iframe", "ins", "svg"):
            body = re.sub(rf"(?is)<{tag}\b.*?</{tag}>", "", body)
        body = re.sub(r"(?is)<h1[^>]*>.*?</h1>", "", body, count=1)
        body = re.sub(r"(?is)<(div|section)[^>]*(advert|adsbygoogle|ad-box|cookie)[^>]*>.*?</\1>", "", body)
        if len(words(body)) < 80 or len(re.findall(r"(?i)<a\s", body)) > 25: continue
        def meta(*names):
            for n in names:
                r = re.search(rf'(?is)<meta[^>]+(?:name|property)=["\']{n}["\'][^>]+content=["\']([^"\']*)', raw)
                if r and r.group(1).strip(): return html.unescape(r.group(1).strip())
            return ""
        cat = meta("article:section", "category", "section")
        for part in rel_parts[:-1]:
            for cname in CAT_WORDS:
                if slugify(part) == slugify(cname) and not cat: cat = cname
        if not cat:
            kw = meta("keywords")
            cat = guess_cat(title, re.sub(r"<[^>]+>", " ", body))
        dm = re.search(r"\d{4}-\d{2}-\d{2}", meta("article:published_time", "date", "datePublished") or raw[:5000])
        item = dict(title=title, body=body, cat=cat, date=dm.group(0) if dm else "",
                    desc=meta("description", "og:description"), slug=slugify(p.stem), src=str(p))
        try:
            relp = p.resolve().relative_to(rootp).as_posix()
            item["href"] = "/" + relp; item["inplace"] = True
        except ValueError:
            pass
        out.append(item)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="https://poetic-codes.vercel.app")
    ap.add_argument("--old-host", default="poetic-codes.pages.dev", help="comma-separated hosts to remove from canonical tags, e.g. poetic-codes.pages.dev,glenn.blogspot.com")
    ap.add_argument("--min-words", type=int, default=250)
    ap.add_argument("--adsense", default="", help="ca-pub-XXXXXXXXXXXXXXXX (optional)")
    ap.add_argument("--root", default=".")
    ap.add_argument("--from-dir", action="append", default=[], help="folder of standalone .html articles (repeatable)")
    ap.add_argument("--bytes-site", default="", help="e.g. https://poetic-bytes.vercel.app - send other missing lesson links to the same page there (check they exist first)")
    ap.add_argument("--unlink-broken", action="store_true", help="remove links (and menu items) that point to pages that do not exist and have no match")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    root, site = Path(a.root).resolve(), a.site.rstrip("/")
    host = urlparse(site).netloc
    rep = []

    inv, hidden_dirs, data_hits = {}, {}, []
    for q in root.rglob("*"):
        if not q.is_file(): continue
        parts = q.relative_to(root).parts
        if parts[0] == ".git": continue
        if q.suffix.lower() == ".html" and len(parts) > 1 and is_hidden(parts[:-1]):
            hidden_dirs[parts[0]] = hidden_dirs.get(parts[0], 0) + 1
        top = parts[0] if len(parts) > 1 else "(root)"
        inv.setdefault(top, Counter())[q.suffix.lower() or "none"] += 1
        if q.suffix.lower() in (".html", ".js", ".json", ".mjs") and q.stat().st_size < 3_000_000 and len(parts) < 3:
            try: tx = q.read_text("utf-8", "replace")
            except Exception: continue
            for kw in ("firebaseio.com", "firestore", "blogspot.com", "blogger.com/feeds", "indexedDB", "workers.dev", "fetch("):
                if kw in tx: data_hits.append((str(q.relative_to(root)), kw))
    rep.append("Repo inventory (folder: file types): " + "; ".join(f"{k}: {dict(v)}" for k, v in sorted(inv.items(), key=lambda kv: -sum(kv[1].values()))[:12]))
    if hidden_dirs: rep.append(f"Folders that look like deleted/draft/old and were IGNORED (still public if deployed; delete or block them): {hidden_dirs}")
    if data_hits: rep.append("Files that load articles from somewhere else: " + str(sorted(set(data_hits))[:15]))
    found, sources = discover(root)
    for d in a.from_dir:
        got = harvest_dir(d, root); found += got; sources.append((d, len(got)))
    rep.append(f"Article sources: {sources or 'NONE FOUND'}")
    # humanise + dedupe (same normalised title or same body)
    seen, arts, dups, duphrefs, dupmap = {}, [], [], set(), {}
    for f in sorted(found, key=lambda x: -len(x["body"])):
        f["title"] = humanise(re.sub(r"\s+", " ", f["title"]))
        key = re.sub(r"\W+", "", f["title"].lower())[:60]
        bkey = hashlib.md5(re.sub(r"\W+", "", re.sub(r"<[^>]+>", "", f["body"]).lower())[:2000].encode()).hexdigest()
        if key in seen or bkey in seen:
            dups.append(f["title"] + " [" + f["src"] + "]"); duphrefs.add(f.get("href"))
            kept = seen.get(key) or seen.get(bkey)
            if f.get("inplace") and kept and kept.get("href"): dupmap[f["href"]] = kept["href"]
            continue
        seen[key] = seen[bkey] = f; arts.append(f)
    thin = [x for x in arts if len(words(x["body"])) < a.min_words]
    arts = [x for x in arts if len(words(x["body"])) >= a.min_words]
    used = set()
    for x in arts:
        s = slugify(x["slug"] or x["title"]); n = 2; b = s
        while s in used: s = f"{b}-{n}"; n += 1
        used.add(s); x["slug"] = s; x.setdefault("href", f"/generated-articles/{s}.html")
    cats = {}
    for x in arts: cats.setdefault(x["cat"].strip().title() if x["cat"].islower() else x["cat"].strip(), []).append(x); 
    for c, lst in cats.items():
        for x in lst: x["cat"] = c
    rep += [f"Articles found: {len(found)}; duplicates removed: {len(dups)} {dups[:5]}",
            f"Too thin (under {a.min_words} words, NOT published): {len(thin)} {[t['title'][:40] + ' [' + t['src'] + ']' for t in thin[:12]]}",
            f"Duplicate pages (they stay live, so their canonical now points to the original): {dups[:25]}",
            f"Articles to publish: {len(arts)} in {len(cats)} categories: { {c: len(l) for c, l in cats.items()} }"]
    small = [c for c, l in cats.items() if len(l) < 3]
    if small: rep.append(f"Categories with fewer than 3 articles (consider hiding from the menu): {small}")

    # existing standalone pages
    existing = []
    for p in sorted(root.glob("*.html")):
        if p.name in KEEP_PAGES or p.name.startswith("google") or ("/" + p.name) in ({x["href"] for x in arts + thin} | duphrefs) or slugify(p.stem) + ".html" in {slugify(c) + ".html" for c in cats}: continue
        txt = p.read_text("utf-8", "replace")
        t = re.search(r"(?is)<title>(.*?)</title>", txt)
        existing.append((p.name, html.unescape(t.group(1)).strip() if t else p.stem, len(words(txt))))
    rep.append(f"Existing standalone pages kept and added to the index: {[e[0] for e in existing][:12]}")

    # canonical rewrite on existing pages
    changed = []
    _hosts = "|".join(re.escape(h.strip()) for h in a.old_host.split(",") if h.strip())
    canon_re = re.compile(r"(<link[^>]+rel=[\"']canonical[\"'][^>]+href=[\"'])https?://(?:[\w-]+\.)*(?:" + _hosts + r")(/[^\"']*)?([\"'])")
    canon_files = {str(q): q for q in root.glob("*.html") if q.name not in TOOL_PAGES and not q.name.startswith("google")}
    for x in arts + thin:
        if x.get("inplace"): canon_files[str(root / x["href"].lstrip("/"))] = root / x["href"].lstrip("/")
    for p in list(canon_files.values()):
        rel = p.relative_to(root).as_posix()
        txt = p.read_text("utf-8", "replace")
        new = canon_re.sub(
                     lambda m: f'{m.group(1)}{site}{("/" + rel) if rel != "index.html" else "/"}{m.group(3)}', txt)
        if "og:url" in new:
            for oh in [h.strip() for h in a.old_host.split(",") if h.strip()]: new = new.replace(f"https://{oh}/", f"{site}/")
        if new != txt: changed.append(rel); 
        if new != txt and a.write: p.write_text(new, "utf-8")
    def edit_head(rel, fn):
        fp = root / rel.lstrip("/")
        if not fp.exists(): return False
        t0 = fp.read_text("utf-8", "replace"); t1 = fn(t0)
        if t1 != t0 and a.write: fp.write_text(t1, "utf-8")
        return t1 != t0
    def set_canonical(url):
        def fn(t):
            tag = f'<link rel="canonical" href="{url}">'
            if re.search(r'(?i)<link[^>]+rel=["\']canonical["\']', t):
                return re.sub(r'(?i)<link[^>]+rel=["\']canonical["\'][^>]*>', tag, t, count=1)
            return re.sub(r"(?i)</head>", tag + "</head>", t, count=1)
        return fn
    def add_noindex(t):
        if re.search(r'(?i)<meta[^>]+name=["\']robots["\']', t):
            return re.sub(r'(?i)(<meta[^>]+name=["\']robots["\'][^>]+content=["\'])[^"\']*', r"\1noindex,follow", t, count=1)
        return re.sub(r"(?i)</head>", '<meta name="robots" content="noindex,follow"></head>', t, count=1)
    def ensure_head(title, desc):
        def fn(t):
            if re.search(r"(?is)<title>\s*\S", t) is None:
                tag = f"<title>{html.escape(title)}</title>"
                if re.search(r"(?is)<title>\s*</title>", t): t = re.sub(r"(?is)<title>\s*</title>", tag, t, count=1)
                else: t = re.sub(r"(?i)(<head[^>]*>)", lambda m: m.group(1) + tag, t, count=1)
            if not re.search(r'(?is)<meta[^>]+name=["\']description["\'][^>]+content=["\'][^"\']+', t):
                t = re.sub(r"(?i)(<head[^>]*>)", lambda m: m.group(1) + f'<meta name="description" content="{html.escape(desc, quote=True)}">', t, count=1)
            return t
        return fn
    head_fixed = [x["href"] for x in arts + thin if x.get("inplace") and edit_head(x["href"], ensure_head(x["title"], desc_of(x)))]
    rep.append(f"Pages that were missing a title or description and now have one: {len(head_fixed)} {head_fixed[:12]}")
    dup_done = [d for d, k in dupmap.items() if edit_head(d, set_canonical(site + k))]
    thin_done = [x["href"] for x in thin if x.get("inplace") and edit_head(x["href"], add_noindex)]
    rep.append(f"Duplicate pages now point their canonical to the original (nothing deleted, links still work): {len(dup_done)} {dup_done[:12]}")
    rep.append(f"Thin pages set to noindex until you expand them: {thin_done}")
    rep.append(f"Pages whose canonical/og:url moves from {a.old_host} to {host}: {changed}")

    if not arts:
        rep.append("\nNo articles could be read from the repo, so nothing was generated.")
        rep.append("They may live only in the app's browser storage. Export them to a JSON file, put it in the repo, and run again.")
        print("\n".join(rep)); return

    allcats = sorted(cats)
    urls = [(site + "/", "")] + [(f"{site}/{slugify(c)}.html", "") for c in allcats if len(cats[c]) >= 3] + \
           [(site + x["href"], x["date"][:10] if re.match(r"\d{4}-\d{2}-\d{2}", x["date"]) else "") for x in arts] + \
           [(f"{site}/{e[0]}", "") for e in existing] + [(f"{site}/{n}", "") for n in ("about.html", "contact.html", "privacy.html") if (root / n).exists()]
    out = {}
    for x in arts:
        if x.get("inplace"): continue
        d = desc_of(x)
        related = [y for y in cats[x["cat"]] if y is not x][:4]
        rel = ("<h2>More in " + html.escape(x["cat"]) + "</h2><ul>" + "".join(f'<li><a href="{y["href"]}">{html.escape(y["title"])}</a></li>' for y in related) + "</ul>") if related else ""
        ld = '<script type="application/ld+json">' + json.dumps({"@context": "https://schema.org", "@type": "Article", "headline": x["title"],
             "author": {"@type": "Person", "name": "Glenn Junsay Pansensoy"}, "description": d,
             "mainEntityOfPage": f"{site}/generated-articles/{x['slug']}.html", **({"datePublished": x["date"][:10]} if re.match(r"\d{4}-\d{2}-\d{2}", x["date"]) else {})}) + "</script>"
        meta = f'<p class="meta">{html.escape(x["cat"])}{(" · " + html.escape(x["date"][:10])) if x["date"] else ""} · By Glenn Junsay Pansensoy</p>'
        out[f"generated-articles/{x['slug']}.html"] = page(site, f"generated-articles/{x['slug']}.html", x["title"], d,
            f"<main><article><h1>{html.escape(x['title'])}</h1>{meta}{clean_body(x['body'])}</article>{rel}</main>", a.adsense, ld, allcats)
    for c in allcats:
        lis = "".join(f'<li><a href="{y["href"]}">{html.escape(y["title"])}</a><br><span class="meta">{html.escape(desc_of(y))}</span></li>' for y in cats[c])
        n_c = len(cats[c])
        intro = CAT_INTRO.get(c, f"Essays and articles on {c.lower()} by Glenn Junsay Pansensoy.")
        out[slugify(c) + ".html"] = page(site, slugify(c) + ".html", f"{c} Articles | The Commonplace",
            f"{n_c} {'essay' if n_c == 1 else 'essays'} on {c.lower()} by Glenn Junsay Pansensoy. " + intro[:90],
            f"<main><h1>{html.escape(c)}</h1><p>{html.escape(intro)}</p><p class=\"meta\">{n_c} {'article' if n_c == 1 else 'articles'} in this section. Each title opens the full article.</p><ul>{lis}</ul></main>",
            a.adsense, "", allcats, "index,follow" if n_c >= 3 else "noindex,follow")
    idx = "".join(f"<h2>{html.escape(c)}</h2><ul>" + "".join(f'<li><a href="{y["href"]}">{html.escape(y["title"])}</a></li>' for y in cats[c]) + "</ul>" for c in allcats)
    if existing: idx += "<h2>More pages</h2><ul>" + "".join(f'<li><a href="/{n}">{html.escape(t)}</a></li>' for n, t, _ in existing) + "</ul>"
    out["sitemap.html"] = page(site, "sitemap.html", "Site Map: All Articles | The Commonplace",
        f"Every article on The Commonplace, grouped by topic. {len(arts)} articles.", f"<main><h1>Site map</h1>{idx}</main>", a.adsense, "", allcats)
    out["sitemap.xml"] = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + \
        "".join(f"<url><loc>{html.escape(u)}</loc>{('<lastmod>' + d + '</lastmod>') if d else ''}</url>\n" for u, d in urls) + "</urlset>\n"
    if not (root / "robots.txt").exists(): out["robots.txt"] = f"User-agent: *\nAllow: /\nDisallow: /portal.html\nDisallow: /deleted-essays/\n\nSitemap: {site}/sitemap.xml\n"

    # home page: crawlable list between markers
    home = root / "index.html"
    block = '<!--static-articles--><section id="all-articles" style="max-width:46rem;margin:2rem auto;padding:0 1rem"><h2>All articles</h2>' + idx.replace("<h2>", "<h3>").replace("</h2>", "</h3>") + '</section><!--/static-articles-->'
    if home.exists():
        h = home.read_text("utf-8", "replace")
        h2 = re.sub(r"<!--static-articles-->.*?<!--/static-articles-->", lambda m: block, h, flags=re.S) if "<!--static-articles-->" in h \
            else (h.replace("</body>", block + "</body>", 1) if "</body>" in h else h + block)
        out["index.html"] = h2
    else: rep.append("index.html not found; skipped the home page list.")

    import difflib, posixpath
    exist = {q.relative_to(root).as_posix() for q in root.rglob("*") if q.is_file() and ".git" not in q.parts} | set(out.keys())
    stems = {}
    for e in exist:
        if e.endswith(".html"): stems.setdefault(posixpath.dirname(e), {})[posixpath.basename(e)[:-5]] = e
    broken, mail_files, occ = {}, set(), []
    for q in root.rglob("*.html"):
        parts = q.relative_to(root).parts
        if is_hidden(parts[:-1]) or set(parts[:-1]) & SKIP_DIRS or q.name in TOOL_PAGES: continue
        txt = q.read_text("utf-8", "replace"); parent = posixpath.dirname(q.relative_to(root).as_posix())
        for m in re.finditer(r"(?i)<a\s[^>]*?href=[\"']([^\"']+)[\"']", txt):
            h = m.group(1).strip()
            if re.fullmatch(r"[\w.+-]+@[\w-]+\.[\w.-]+", h): mail_files.add(q); continue
            if re.match(r"(?i)(mailto:|tel:|javascript:|#|data:|//)", h): continue
            u = urlparse(h)
            if u.scheme in ("http", "https") and u.netloc != host: continue
            if u.scheme not in ("", "http", "https") or not u.path: continue
            tgt = u.path.lstrip("/") if u.path.startswith("/") else posixpath.normpath(posixpath.join(parent, u.path))
            if tgt in ("", "."): tgt = "index.html"
            elif tgt.endswith("/"): tgt += "index.html"
            if tgt not in exist:
                broken.setdefault(tgt, set()).add(q.relative_to(root).as_posix()); occ.append((q, m.group(1), tgt))
    new_reds, unmatched, to_bytes = [], [], []
    allnames = {}
    for e in exist:
        if e.endswith(".html"): allnames.setdefault(posixpath.basename(e), []).append(e)
    for tgt, srcs in sorted(broken.items()):
        d, base_ = posixpath.dirname(tgt), posixpath.basename(tgt)
        if tgt in ("articles", "articles/index.html"):
            new_reds.append({"source": "/" + tgt, "destination": "/sitemap.html", "permanent": True}); continue
        if base_.endswith(".html"):
            same = allnames.get(base_, [])
            if len(same) == 1: new_reds.append({"source": "/" + tgt, "destination": "/" + same[0], "permanent": True}); continue
            pool = {}
            for dd in (d, "", None):
                src_dirs = stems.get(dd, {}) if dd is not None else {k: v for x in stems.values() for k, v in x.items()}
                for k, v in src_dirs.items(): pool.setdefault(k, v)
            stem = base_[:-5]
            pref = [k for k in pool if len(stem) >= 12 and (k.startswith(stem) or (stem.startswith(k) and len(k) >= 12))]
            best = pref[0] if len(pref) == 1 else (difflib.get_close_matches(stem, list(pool), n=1, cutoff=0.88) or [None])[0]
            if best: new_reds.append({"source": "/" + tgt, "destination": "/" + pool[best], "permanent": True}); continue
            if a.bytes_site:
                new_reds.append({"source": "/" + tgt, "destination": a.bytes_site.rstrip("/") + "/" + base_, "permanent": False}); to_bytes.append(tgt); continue
        unmatched.append((tgt, sorted(srcs)[:2]))
    if a.unlink_broken and unmatched:
        dead = {t for t, _ in unmatched}; per_file = {}
        for q, raw, tgt in occ:
            if tgt in dead: per_file.setdefault(q, set()).add(raw)
        changed_files = []
        for q, raws in per_file.items():
            t0 = q.read_text("utf-8", "replace"); t1 = t0
            for raw in raws:
                r = re.escape(raw)
                t1 = re.sub(r"(?is)<li[^>]*>\s*<a\s[^>]*?href=[\"']" + r + r"[\"'][^>]*>(?:(?!</a>).)*</a>\s*</li>", "", t1)
                t1 = re.sub(r"(?is)<a\s[^>]*?href=[\"']" + r + r"[\"'][^>]*>((?:(?!</a>).)*)</a>", r"\1", t1)
            if t1 != t0:
                changed_files.append(q.relative_to(root).as_posix())
                if a.write: q.write_text(t1, "utf-8")
        rep.append(f"Links to pages that do not exist were removed from {len(changed_files)} files: {changed_files[:15]}")
        unmatched = []
    rep.append(f"Broken internal links: {len(broken)} targets. Redirects added for {len(new_reds)} ({len(to_bytes)} sent to {a.bytes_site or "no other site"}); still broken (fix the link or create the page): {len(unmatched)}")
    for tgt, srcs in unmatched[:40]: rep.append(f"   /{tgt}  <- linked from {srcs}")
    if mail_files:
        rep.append(f"Email links missing 'mailto:' (fixed): {sorted(str(q.relative_to(root)) for q in mail_files)}")
        if a.write:
            for q in mail_files:
                t0 = q.read_text("utf-8", "replace")
                q.write_text(re.sub(r"(?i)(<a\s[^>]*?href=[\"'])([\w.+-]+@[\w-]+\.[\w.-]+)([\"'])", r"\1mailto:\2\3", t0), "utf-8")

    vj = root / "vercel.json"
    try: cfg = json.loads(vj.read_text("utf-8")) if vj.exists() else {}
    except Exception: cfg = {}; rep.append("vercel.json could not be read; left unchanged.") ; vj = None
    if vj is not None:
        reds = cfg.setdefault("redirects", [])
        for nr in new_reds:
            if not any(r.get("source") == nr["source"] for r in reds): reds.append(nr)
        if not any(r.get("source") == "/index.html" for r in reds): reds.append({"source": "/index.html", "destination": "/", "permanent": True})
        out["vercel.json"] = json.dumps(cfg, indent=2) + "\n"

    for pth in out.keys(): rep.append(("WRITE " if a.write else "would write ") + pth) if pth.count("/") == 0 or pth.endswith("sitemap.xml") else None
    rep.append(f"... plus {len([x for x in arts if not x.get('inplace')])} new article pages in generated-articles/ (articles that are already HTML files stay where they are)")
    if a.write:
        for rel, content in out.items():
            f = root / rel; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(content, "utf-8")
        (root / "fix_report.md").write_text("\n".join(rep), "utf-8")
    else: rep.append("\nDRY RUN: nothing written. Run again with --write.")
    print("\n".join(rep))


if __name__ == "__main__":
    main()
