import re
from pathlib import Path

LIB = re.compile(r"[ \t]*<script[^>]*googlesyndication\.com[^>]*>\s*</script>[ \t]*\n?", re.S)
CSS = re.compile(r"^.*(?:adsbygoogle\[data-ad-status|adsense-collapse-unfilled).*\n?", re.M)
META = re.compile(r"[ \t]*<meta[^>]*google-adsense-account[^>]*>[ \t]*\n?", re.I)
UNIT = re.compile(
    r"[ \t]*<ins[^>]*adsbygoogle[^>]*>\s*</ins>\s*"
    r"(?:<script>\s*\(adsbygoogle\s*=\s*window\.adsbygoogle\s*\|\|\s*\[\]\)\.push\(\{\}\);?\s*</script>)?[ \t]*\n?",
    re.S,
)
WRAP = re.compile(
    r"[ \t]*<div[^>]*class=\"[^\"]*(?:ad-slot|ad-container)[^\"]*\"[^>]*>\s*"
    r"(?:<div[^>]*class=\"ad-label\"[^>]*>.*?</div>\s*)?</div>[ \t]*\n?",
    re.S,
)

changed = []
left = []

for f in Path(".").rglob("*.html"):
    if ".git" in f.parts or "node_modules" in f.parts:
        continue
    text = f.read_text(encoding="utf-8", errors="ignore")
    new = UNIT.sub("", text)
    new = WRAP.sub("", new)
    new = LIB.sub("", new)
    new = META.sub("", new)
    new = CSS.sub("", new)
    if new != text:
        f.write_text(new, encoding="utf-8")
        changed.append(f)
    if re.search(r"adsbygoogle|googlesyndication", new):
        left.append(f)

ads = Path("ads.txt")
if ads.exists():
    kept = [l for l in ads.read_text().splitlines() if "google.com" not in l or "pub-" not in l]
    ads.write_text("\n".join(kept) + ("\n" if kept else ""))

print(f"AdSense removed from {len(changed)} file(s)")
for f in changed:
    print("  fixed:", f)
if left:
    print("Still contains adsbygoogle/googlesyndication, check by hand:")
    for f in left:
        print("  ", f)
