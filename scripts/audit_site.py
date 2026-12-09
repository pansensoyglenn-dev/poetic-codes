#!/usr/bin/env python3
"""
audit_site.py - finds the usual reasons AdSense says "Your account wasn't approved".

Usage:
    python audit_site.py https://poetic-codes.vercel.app
    python audit_site.py https://poetic-codes.vercel.app --max 200 --out report

Uses only the Python standard library. Writes report.md and report.json.
It cannot see AdSense's private reason. It finds the problems a reviewer can see.
"""
import argparse, hashlib, json, re, sys, urllib.error, urllib.parse, urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

UA = "Mozilla/5.0 (compatible; SiteAudit/1.0)"
HIGH, MED, LOW = "HIGH", "MEDIUM", "LOW"

FIX = {
    "http_error": "The page does not load. Fix the link or delete the entry that points to it.",
    "noindex": "Remove the noindex tag. Google cannot index this page.",
    "no_title": "Add a real <title> that says what the article is about.",
    "placeholder_title": "The title looks like a file name. Give it a real, readable title.",
    "title_length": "Aim for 30 to 65 characters in the title.",
    "duplicate_title": "Two or more pages share one title. Delete the copies or rename them.",
    "duplicate_content": "These pages carry (almost) the same text. Keep one and delete the others.",
    "no_description": "Add a meta description of about 150 characters.",
    "thin": "Too little text. Add real explanation (500+ words) or hide the page from the site.",
    "very_thin": "Almost no text. A reviewer sees this as an empty page. Fill it or remove it.",
    "js_only": "Text is loaded by JavaScript, so a crawler may see an empty page. Put the article text in the HTML.",
    "dev_text": "Leftover developer or error text is visible. Remove it.",
    "empty_ad": "An 'Advertisement' label with no ad is visible. Hide it until AdSense approves you.",
    "mixed": "A resource loads over http:// on an https page. Change it to https://.",
    "canonical_other": "Canonical points to another site, so this page is a copy. Fine if intended, but it will not count as original content.",
    "no_canonical": "Add <link rel=canonical> that points to the page's own URL.",
    "no_h1": "Use exactly one <h1> as the page heading.",
    "alt": "Add alt text to images.",
    "robots_block": "robots.txt blocks crawlers. AdSense cannot review a blocked site.",
    "no_robots": "Add a simple robots.txt.",
    "no_sitemap": "Add sitemap.xml and submit it in Search Console.",
    "no_ads_txt": "ads.txt is missing. After approval, add the line AdSense gives you.",
    "ads_txt_mismatch": "The publisher ID in ads.txt differs from the one in your AdSense code.",
    "no_adsense_code": "The AdSense verification code is not on the home page.",
    "no_privacy": "No Privacy Policy link found. This is required.",
    "no_about": "No About page link found. Reviewers want to see who runs the site.",
    "no_contact": "No Contact page link found.",
    "free_subdomain": "The site is on a free subdomain. A custom domain you own (about $10 a year) is trusted more.",
    "few_pages": "Few pages found. Google wants a site with enough original content.",
    "empty_section": "Some sections have no articles. Hide empty sections.",
    "broken_internal": "Internal links that fail. Fix or remove them.",
}


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""; self.meta = {}; self.canonical = ""; self.links = []
        self.h1 = 0; self.imgs = 0; self.noalt = 0; self.scripts = []
        self.ins_ads = 0; self.text = []; self.http_res = []
        self._skip = 0; self._title = False; self._a = None; self.link_text = {}
    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag in ("script", "style", "noscript"):
            self._skip += 1
            if tag == "script" and a.get("src"): self.scripts.append(a["src"])
        elif tag == "title": self._title = True
        elif tag == "meta":
            k = (a.get("name") or a.get("property") or "").lower()
            if k: self.meta[k] = a.get("content", "")
        elif tag == "link" and "canonical" in (a.get("rel") or "").lower():
            self.canonical = a.get("href", "")
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"]); self._a = a["href"]; self.link_text.setdefault(a["href"], "")
        elif tag == "h1": self.h1 += 1
        elif tag == "img":
            self.imgs += 1
            if not (a.get("alt") or "").strip(): self.noalt += 1
            if (a.get("src") or "").startswith("http://"): self.http_res.append(a["src"])
        elif tag == "ins" and "adsbygoogle" in (a.get("class") or ""): self.ins_ads += 1
        if tag in ("script", "link", "iframe"):
            u = a.get("src") or a.get("href") or ""
            if u.startswith("http://"): self.http_res.append(u)
    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"): self._skip = max(0, self._skip - 1)
        elif tag == "title": self._title = False
        elif tag == "a": self._a = None
    def handle_data(self, d):
        if self._title: self.title += d
        if self._skip: return
        self.text.append(d)
        if self._a: self.link_text[self._a] += d


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(3_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
            return r.status, r.geturl(), dict(r.headers), body
    except urllib.error.HTTPError as e:
        return e.code, url, dict(e.headers or {}), ""
    except Exception as e:
        return 0, url, {}, "ERR " + str(e)


def norm(u):
    u, _ = urllib.parse.urldefrag(u)
    return u.rstrip("/") if urllib.parse.urlparse(u).path not in ("", "/") else u.rstrip("/") + "/"


def words(text): return re.findall(r"\w+", text)


DEV = re.compile(r"(lorem ipsum|undefined|\[object object\]|\{\{|failed to load|worker: failed|"
                 r"traceback|syntaxerror|todo:|nan nan|localhost|api key|admin panel|sign in with)", re.I)


def analyse(url, status, final, headers, body):
    p = Page()
    try: p.feed(body)
    except Exception: pass
    text = re.sub(r"\s+", " ", " ".join(p.text)).strip()
    n = len(words(text)); low = text.lower()
    out = []
    def add(sev, code, detail=""): out.append((sev, code, detail))
    title = re.sub(r"\s+", " ", p.title).strip()
    if status >= 400 or status == 0:
        add(HIGH, "http_error", f"status {status}"); return dict(url=url, status=status, issues=out, words=0, title="", links=[], hash="", shingles=set())
    if "noindex" in p.meta.get("robots", "").lower() or "noindex" in headers.get("X-Robots-Tag", "").lower():
        add(HIGH, "noindex")
    if not title: add(HIGH, "no_title")
    elif " " not in title or title.lower().endswith(".html") or re.fullmatch(r"[\w\-]+", title):
        add(HIGH, "placeholder_title", title)
    elif not 20 <= len(title) <= 70: add(LOW, "title_length", f"{len(title)} chars: {title[:60]}")
    if not p.meta.get("description", "").strip(): add(MED, "no_description")
    path = urllib.parse.urlparse(url).path
    is_home = path in ("", "/")
    linkwords = sum(len(words(t)) for t in p.link_text.values())
    listing = len(p.links) > 30 or (len(p.links) >= 8 and n and linkwords / n > 0.3)
    legal = re.search(r"/(privacy|terms|cookies|accessibility|sitemap|404)\.html$", path)
    if legal:
        if n < 120: add(HIGH, "very_thin", f"{n} words")
    elif not listing and not is_home:
        if n < 150: add(HIGH, "very_thin", f"{n} words")
        elif n < 400: add(MED, "thin", f"{n} words")
    if n < 150 and len(p.scripts) + body.lower().count("<script") >= 3:
        add(HIGH if not is_home else MED, "js_only", f"{n} words visible without running JavaScript")
    if p.h1 == 0: add(LOW, "no_h1")
    if p.imgs and p.noalt / p.imgs > 0.3: add(LOW, "alt", f"{p.noalt}/{p.imgs} images")
    if not p.canonical: add(LOW, "no_canonical")
    elif urllib.parse.urlparse(p.canonical).netloc not in ("", urllib.parse.urlparse(url).netloc):
        add(MED, "canonical_other", p.canonical)
    m = DEV.findall(text)
    if m: add(MED, "dev_text", ", ".join(sorted({x.lower() for x in m})))
    if "advertisement" in low and p.ins_ads == 0 and "googlesyndication" not in body and "iframe" not in body.lower():
        add(MED, "empty_ad", "'Advertisement' shown with no ad")
    if url.startswith("https://") and p.http_res: add(LOW, "mixed", p.http_res[0])
    toks = words(low)
    sh = {hash(" ".join(toks[i:i + 5])) for i in range(0, max(0, len(toks) - 5), 3)} if n >= 150 else set()
    return dict(url=url, status=status, title=title, words=n, issues=out, links=p.links,
                hash=hashlib.md5(" ".join(toks).encode()).hexdigest() if n >= 50 else "",
                shingles=sh, scripts=p.scripts, link_text=p.link_text, body=body)


def sitemap_urls(base, body):
    urls = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body)
    out = []
    for u in urls:
        if u.endswith(".xml"):
            s, _, _, b = fetch(u)
            if s == 200: out += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", b)
        else: out.append(u)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url"); ap.add_argument("--max", type=int, default=150)
    ap.add_argument("--out", default="report")
    a = ap.parse_args()
    base = a.url.rstrip("/") + "/"
    host = urllib.parse.urlparse(base).netloc
    site = []  # (sev, code, detail)
    def sadd(s, c, d=""): site.append((s, c, d))

    print("Checking home page ...")
    st, fin, hd, home = fetch(base)
    if st != 200:
        print(f"Home page failed: {st} {home[:200]}"); sys.exit(1)
    if host.endswith((".vercel.app", ".pages.dev", ".github.io", ".web.app", ".netlify.app", ".blogspot.com")):
        sadd(MED, "free_subdomain", host)

    st, _, _, rob = fetch(base + "robots.txt")
    if st != 200 or "user-agent" not in rob.lower(): sadd(LOW, "no_robots")
    elif re.search(r"(?im)^user-agent:\s*\*\s*(?:\r?\n(?!user-agent).*)*?^disallow:\s*/\s*$", rob): sadd(HIGH, "robots_block", "Disallow: /")
    smap = re.findall(r"(?im)^sitemap:\s*(\S+)", rob if st == 200 else "") or [base + "sitemap.xml"]
    cand = []
    for s in smap:
        c, _, _, b = fetch(s)
        if c == 200 and "<loc>" in b: cand += sitemap_urls(base, b)
    if not cand: sadd(MED, "no_sitemap")

    st, _, _, ads = fetch(base + "ads.txt")
    pubs_home = set(re.findall(r"ca-pub-(\d{10,20})", home))
    if st != 200 or "google.com" not in ads: sadd(LOW, "no_ads_txt")
    else:
        pubs_ads = set(re.findall(r"pub-(\d{10,20})", ads))
        if pubs_home and pubs_ads and not pubs_home & pubs_ads: sadd(HIGH, "ads_txt_mismatch", f"{pubs_home} vs {pubs_ads}")
    if not pubs_home: sadd(HIGH, "no_adsense_code", "no ca-pub-... on the home page (ignore if you only use Auto ads via another file)")

    # crawl
    seen, queue, pages, refs = set(), [norm(base)] + [norm(u) for u in cand], {}, defaultdict(set)
    queue = [u for u in dict.fromkeys(queue) if urllib.parse.urlparse(u).netloc == host]
    while queue and len(pages) < a.max:
        batch = [u for u in queue if u not in seen][: min(20, a.max - len(pages))]
        queue = [u for u in queue if u not in batch]
        if not batch: break
        seen.update(batch)
        with ThreadPoolExecutor(8) as ex:
            res = list(ex.map(fetch, batch))
        for u, (s, f, h, b) in zip(batch, res):
            if s == 200 and norm(f) != norm(u):
                pages[u] = dict(url=u, status=200, redirected=f, issues=[], words=0, title="", links=[], hash="", shingles=set())
                continue
            r = analyse(u, s, f, h, b); pages[u] = r
            for l in r.get("links", []):
                full = urllib.parse.urljoin(u, l)
                if urllib.parse.urlparse(full).scheme in ("http", "https") and urllib.parse.urlparse(full).netloc == host:
                    full = norm(full)
                    refs[full].add(u)
                    if not re.search(r"\.(png|jpe?g|gif|svg|webp|css|js|pdf|zip|mp4|ico|xml|txt)$", full, re.I) and full not in seen:
                        queue.append(full)
            # article links hidden inside same-origin JS/JSON data
            for sc in r.get("scripts", []):
                su = urllib.parse.urljoin(u, sc)
                if urllib.parse.urlparse(su).netloc == host and su not in seen:
                    seen.add(su)
                    c, _, _, jb = fetch(su)
                    for m in re.findall(r"[\"']((?:/|\./)?[\w\-/]+\.html)[\"']", jb):
                        t = norm(urllib.parse.urljoin(base, m)); refs[t].add(su); queue.append(t)
        print(f"  crawled {len(pages)} pages ...")

    ok = {u: r for u, r in pages.items() if r["status"] == 200 and not r.get("redirected")}
    if len(ok) < 15: sadd(MED, "few_pages", f"{len(ok)} pages found")

    # policy pages
    alltext = " ".join(" ".join(r.get("link_text", {}).values()).lower() + " " + " ".join(r.get("links", [])).lower() for r in ok.values())
    for key, code in (("privacy", "no_privacy"), ("about", "no_about"), ("contact", "no_contact")):
        if key not in alltext: sadd(HIGH if key == "privacy" else MED, code)

    # duplicates
    bt = defaultdict(list)
    bh = defaultdict(list)
    for u, r in ok.items():
        if r["title"]: bt[r["title"].lower()].append(u)
        if r["hash"]: bh[r["hash"]].append(u)
    for t, us in bt.items():
        if len(us) > 1: sadd(HIGH, "duplicate_title", f"{len(us)}x '{t[:70]}': " + " | ".join(us[:4]))
    for h, us in bh.items():
        if len(us) > 1: sadd(HIGH, "duplicate_content", f"{len(us)} identical pages: " + " | ".join(us[:4]))
    items = [(u, r["shingles"]) for u, r in ok.items() if len(r["shingles"]) > 20]
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            A, B = items[i][1], items[j][1]
            if A and B and len(A & B) / len(A | B) > 0.8 and ok[items[i][0]]["hash"] != ok[items[j][0]]["hash"]:
                sadd(MED, "duplicate_content", f"{round(100*len(A&B)/len(A|B))}% similar: {items[i][0]} | {items[j][0]}")

    broken = [u for u, r in pages.items() if r["status"] != 200]
    if broken: sadd(MED, "broken_internal", f"{len(broken)} failing: " + " | ".join(broken[:5]))

    # collect
    issues = defaultdict(list)
    for s, c, d in site: issues[(s, c)].append(("(site)", d))
    for u, r in pages.items():
        for s, c, d in r["issues"]: issues[(s, c)].append((u, d))
    order = {HIGH: 0, MED: 1, LOW: 2}
    rows = sorted(issues.items(), key=lambda kv: (order[kv[0][0]], -len(kv[1])))

    md = [f"# Site audit for {base}", "", f"Pages checked: {len(pages)} ({len(ok)} loaded OK)",
          f"Words per page: median {sorted(r['words'] for r in ok.values())[len(ok)//2] if ok else 0}", ""]
    c = Counter(s for (s, _), _ in rows)
    md.append(f"**{c[HIGH]} high, {c[MED]} medium, {c[LOW]} low** kinds of problems.\n")
    md.append("## Fix in this order\n")
    for (s, code), lst in rows:
        md.append(f"### [{s}] {code} ({len(lst)})")
        md.append(f"**Fix:** {FIX.get(code, '')}\n")
        cap = 60 if code == "http_error" else 8
        for u, d in lst[:cap]:
            src = sorted(refs.get(u, []))[:2] if code == "http_error" else []
            md.append(f"- {u} {('- ' + d) if d else ''}" + (f"  <- linked from {', '.join(src)}" if src else ""))
        if len(lst) > cap: md.append(f"- ... and {len(lst) - cap} more (see report.json)")
        md.append("")
    md.append("## All pages\n\n| words | title | url |\n|---|---|---|")
    for u, r in sorted(ok.items(), key=lambda kv: kv[1]["words"]):
        md.append(f"| {r['words']} | {r['title'][:60].replace('|','/')} | {u} |")
    open(a.out + ".md", "w", encoding="utf-8").write("\n".join(md))
    json.dump({f"{s}:{c}": l for (s, c), l in rows}, open(a.out + ".json", "w"), indent=1)
    print("\n".join(md[:60]))
    print(f"\nSaved {a.out}.md and {a.out}.json")


if __name__ == "__main__":
    main()
