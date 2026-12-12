"""Share new YouTube uploads from the channel's public RSS feed.

Standard library only (the workflow installs no packages).

For every video not yet recorded in data/syndicated_videos.json it can:
  1. post the video link to a Facebook Page  (needs FB_PAGE_ID + FB_ACCESS_TOKEN)
  2. publish an article page on the site     (only if SYNDICATE_TO_SITE=1; see below)

The first run only RECORDS the videos already on the channel, so nothing old is posted.
A video is recorded only after every enabled step worked, so a failed one is retried
on the next run. Shorts (title ending in #Shorts) are skipped.

Environment:
  YT_CHANNEL_ID       channel ID starting with UC (not the @handle)       required
  FB_PAGE_ID, FB_ACCESS_TOKEN   Facebook Page ID and Page token           optional
  SYNDICATE_TO_SITE   "1" to also create a site article                   default off
  WORKER_API_URL, PC_ADMIN_KEY  the Worker address and portal password    for site posts
  SYNDICATE_CATEGORY  Worker section, e.g. ai, programming, music-video   default "ai"
  SYNDICATE_MIN_WORDS minimum description words for a site article        default 120
  SYNDICATE_MAX_PER_RUN  limit per run                                    default 3
  STATE_FILE          default data/syndicated_videos.json
  DRY_RUN             "1" to print what would happen
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

CHANNEL_ID = os.environ.get("YT_CHANNEL_ID", "").strip()
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "").strip()
FB_TOKEN = os.environ.get("FB_ACCESS_TOKEN", "").strip()
TO_SITE = os.environ.get("SYNDICATE_TO_SITE", "").strip() == "1"
WORKER = os.environ.get("WORKER_API_URL", "").strip().rstrip("/")
ADMIN_KEY = os.environ.get("PC_ADMIN_KEY", "").strip()
CATEGORY = os.environ.get("SYNDICATE_CATEGORY", "ai").strip() or "ai"
MIN_WORDS = int(os.environ.get("SYNDICATE_MIN_WORDS", "120"))
MAX_PER_RUN = int(os.environ.get("SYNDICATE_MAX_PER_RUN", "3"))
STATE_FILE = Path(os.environ.get("STATE_FILE", "data/syndicated_videos.json"))
DRY = os.environ.get("DRY_RUN", "").strip() == "1"

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}


def http(url, data=None, headers=None, method=None, timeout=60):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def fetch_feed():
    url = "https://www.youtube.com/feeds/videos.xml?channel_id=" + urllib.parse.quote(CHANNEL_ID)
    last = None
    for attempt in range(3):
        status, body = http(url, headers={"User-Agent": "Mozilla/5.0 (syndicator)"}, timeout=30)
        if status == 200:
            break
        last = status
        time.sleep(3 * (attempt + 1))
    else:
        raise RuntimeError(f"YouTube feed returned HTTP {last}")
    root = ET.fromstring(body)
    videos = []
    for e in root.findall("atom:entry", NS):
        desc = e.find("media:group/media:description", NS)
        videos.append({
            "id": e.find("yt:videoId", NS).text,
            "title": (e.find("atom:title", NS).text or "").strip(),
            "published": (e.find("atom:published", NS).text or "")[:10],
            "description": ((desc.text if desc is not None else "") or "").strip(),
        })
    return videos


def load_state():
    if STATE_FILE.exists():
        try:
            d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return None  # None = first run


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def watch_url(v):
    return f"https://www.youtube.com/watch?v={v['id']}"


def clean_description(text):
    """Drop link-only/hashtag-only lines and chapter timestamps for use as prose."""
    lines = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith(("http", "#")) or re.match(r"^\d{1,2}:\d{2}", s):
            continue
        lines.append(s)
    return lines


def post_facebook(v):
    summary = " ".join(clean_description(v["description"])[:2])
    if len(summary) > 260:
        summary = summary[:257].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
    message = "\n\n".join(p for p in (v["title"], summary, f"Watch here: {watch_url(v)}") if p)
    data = urllib.parse.urlencode({
        "message": message, "link": watch_url(v), "access_token": FB_TOKEN,
    }).encode()
    status, body = http(f"https://graph.facebook.com/v24.0/{FB_PAGE_ID}/feed", data=data, method="POST")
    if status != 200:
        raise RuntimeError(f"Facebook HTTP {status}: {body[:250].decode('utf-8', 'replace')}")
    return json.loads(body).get("id", "posted")


def site_body(v):
    paras = clean_description(v["description"])
    out = [
        f'<p><iframe width="560" height="315" src="https://www.youtube.com/embed/{v["id"]}" '
        f'title="{html.escape(v["title"])}" frameborder="0" allowfullscreen '
        f'style="max-width:100%"></iframe></p>'
    ]
    out += [f"<p>{html.escape(p)}</p>" for p in paras]
    out.append(f'<p><a href="{watch_url(v)}">Watch on YouTube</a></p>')
    return "\n".join(out)


def post_site(v):
    words = len(" ".join(clean_description(v["description"])).split())
    if words < MIN_WORDS:
        return f"skipped (description only {words} words; thin pages hurt AdSense)"
    payload = {
        "title": v["title"], "category": CATEGORY, "date": v["published"],
        "contentType": "html", "body": site_body(v),
        "summary": " ".join(clean_description(v["description"])[:2])[:300],
        "tags": [], "videoUrl": watch_url(v),
    }
    status, body = http(
        WORKER + "/api/articles", data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {ADMIN_KEY}"},
    )
    if status not in (200, 201):
        raise RuntimeError(f"Worker HTTP {status}: {body[:250].decode('utf-8', 'replace')}")
    return "published"


def main():
    if not re.fullmatch(r"UC[\w-]{22}", CHANNEL_ID):
        print("YT_CHANNEL_ID must be the channel ID that starts with UC (not the @handle).")
        return 1
    if TO_SITE and not (WORKER and ADMIN_KEY):
        print("SYNDICATE_TO_SITE=1 needs WORKER_API_URL and PC_ADMIN_KEY.")
        return 1

    videos = [v for v in fetch_feed() if not v["title"].lower().endswith("#shorts")]
    print(f"Feed has {len(videos)} video(s).")
    state = load_state()
    if state is None:
        save_state({v["id"]: {"title": v["title"], "first_run": True} for v in videos})
        print(f"First run: recorded {len(videos)} existing video(s), posted nothing.")
        return 0

    todo = [v for v in reversed(videos) if v["id"] not in state][:MAX_PER_RUN]  # oldest first
    if not todo:
        print("No new videos.")
        return 0
    if not (FB_PAGE_ID and FB_TOKEN) and not TO_SITE:
        print("Facebook is not set up and site posting is off; recording videos without sharing.")

    failures = 0
    for v in todo:
        rec = {"title": v["title"], "at": datetime.now(timezone.utc).isoformat()}
        ok = True
        if FB_PAGE_ID and FB_TOKEN:
            try:
                rec["facebook"] = "dry run" if DRY else post_facebook(v)
            except Exception as e:
                print(f"Facebook failed for '{v['title'][:50]}': {e}")
                ok = False
        if TO_SITE and ok:
            try:
                rec["site"] = "dry run" if DRY else post_site(v)
            except Exception as e:
                print(f"Site post failed for '{v['title'][:50]}': {e}")
                ok = False
        if ok:
            print(f"Done: {v['title'][:60]} -> {rec}")
            if not DRY:
                state[v["id"]] = rec
                save_state(state)
        else:
            failures += 1  # not recorded, so it is retried next run
        time.sleep(2)
    return 1 if failures == len(todo) else 0


if __name__ == "__main__":
    sys.exit(main())
