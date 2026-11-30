import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]

STATE_FILE = Path("distributed_state.json")
MAX_EXTERNAL_POSTS_PER_RUN = int(os.environ.get("MAX_EXTERNAL_POSTS_PER_RUN", "3"))
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "").strip()
FB_PAGE_TOKEN = os.environ.get("FB_PAGE_TOKEN", "").strip()

# Map keyword rules to your YouTube Playlist IDs (create these 4 playlists in YouTube Studio first)
PLAYLIST_RULES = [
    ("PL_PYTHON_ID", re.compile(r"\b(python|loop|control flow|coding|tutorial|function|list|dict|code)\b", re.I)),
    ("PL_PH_HISTORY_ID", re.compile(r"\b(philippine|filipino|zamboanga|iloilo|subanen|west philippine|colonizer|ilonggo)\b", re.I)),
    ("PL_ECONOMY_ESSAYS_ID", re.compile(r"\b(economy|gdp|china|ai|medieval|philosophy|materialism|geopolitics|autonomy)\b", re.I)),
    ("PL_FARMING_ID", re.compile(r"\b(garden|weeding|sitaw|corn|planting|farm|harvest|crop)\b", re.I)),
]


def get_youtube(token_json: str = "token.json"):
    creds = Credentials.from_authorized_user_file(token_json, SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        Path(token_json).write_text(creds.to_json(), encoding="utf-8")
    return build("youtube", "v3", credentials=creds)


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"playlists_assigned": {}, "fb_posted": {}, "shorts_created": {}}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def fetch_all_channel_videos(yt) -> list[dict]:
    """Fetches every uploaded video on the authenticated channel via the uploads playlist."""
    ch = yt.channels().list(part="contentDetails", mine=True).execute()
    items = ch.get("items") or []
    if not items:
        return []
    uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

    videos, page_token = [], None
    while True:
        res = yt.playlistItems().list(
            part="snippet,contentDetails",
            playlistId=uploads_id,
            maxResults=50,
            pageToken=page_token,
        ).execute()
        for it in res.get("items") or []:
            sn = it.get("snippet") or {}
            vid = (it.get("contentDetails") or {}).get("videoId")
            if vid:
                videos.append({
                    "video_id": vid,
                    "title": sn.get("title", ""),
                    "description": sn.get("description", ""),
                    "published_at": sn.get("publishedAt", ""),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                })
        page_token = res.get("nextPageToken")
        if not page_token:
            break
    return videos


def classify_playlist(title: str, description: str) -> str | None:
    haystack = f"{title} {description[:400]}"
    for playlist_id, pattern in PLAYLIST_RULES:
        if playlist_id.startswith("PL_") and not playlist_id.endswith("_ID") and pattern.search(haystack):
            return playlist_id
    return None


def assign_to_playlist(yt, video_id: str, playlist_id: str) -> None:
    yt.playlistItems().insert(
        part="snippet",
        body={
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            }
        },
    ).execute()


def build_fb_hook(video: dict) -> str:
    """Extracts the opening 2 sentences from the YouTube description so every FB post is unique."""
    lines = [
        ln.strip()
        for ln in video["description"].splitlines()
        if ln.strip() and not ln.strip().startswith(("http", "#", "📖", "🏠", "▶", "💬", "Written"))
    ]
    hook = " ".join(lines[:2])[:420]
    if not hook:
        hook = video["title"]
    return f"{hook}\n\nWatch the full breakdown:\n{video['url']}"


def post_to_facebook_page(video: dict) -> str:
    resp = requests.post(
        f"https://graph.facebook.com/v24.0/{FB_PAGE_ID}/feed",
        data={
            "message": build_fb_hook(video),
            "link": video["url"],
            "access_token": FB_PAGE_TOKEN,
        },
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json().get("id", "posted")


def make_vertical_short(local_mp4: str, out_mp4: str, start_sec: float = 60.0, duration: float = 45.0) -> str:
    """Converts a 45-second slice of any local horizontal MP4 into a 1080x1920 Short."""
    vf = (
        "split[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=24:4,eq=brightness=-0.15[b];"
        "[fg]scale=1080:-2[f];"
        "[b][f]overlay=(W-w)/2:(H-h)/2,format=yuv420p"
    )
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-ss", f"{start_sec:.2f}",
            "-t", f"{duration:.2f}",
            "-i", local_mp4,
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            out_mp4,
        ],
        check=True,
        capture_output=True,
    )
    return out_mp4


def upload_short(yt, short_mp4: str, source_video: dict) -> str:
    title = f"{source_video['title'][:75]} #Shorts"
    desc = (
        f"Watch the full video here: {source_video['url']}\n\n"
        f"{source_video['description'][:1500]}"
    )
    media = MediaFileUpload(short_mp4, chunksize=2 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(
        part="snippet,status",
        body={
            "snippet": {"title": title[:100], "description": desc[:5000], "categoryId": "27"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
        },
        media_body=media,
    )
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def run():
    yt = get_youtube()
    state = load_state()
    videos = fetch_all_channel_videos(yt)
    print(f"Found {len(videos)} total videos on channel.", flush=True)

    # 1. Organize ALL existing + new videos into topic playlists (50 general quota units per add)
    for v in videos:
        vid = v["video_id"]
        if vid in state["playlists_assigned"]:
            continue
        pl_id = classify_playlist(v["title"], v["description"])
        if pl_id:
            try:
                assign_to_playlist(yt, vid, pl_id)
                state["playlists_assigned"][vid] = pl_id
                print(f"Added '{v['title'][:50]}' to playlist {pl_id}", flush=True)
            except Exception as e:
                print(f"Playlist skip ({vid}): {e}", flush=True)

    # 2. Drip-distribute unshared videos to Facebook Page (newest first, capped per run)
    posted_this_run = 0
    if FB_PAGE_ID and FB_PAGE_TOKEN:
        for v in videos:
            if posted_this_run >= MAX_EXTERNAL_POSTS_PER_RUN:
                break
            vid = v["video_id"]
            if vid in state["fb_posted"]:
                continue
            try:
                post_id = post_to_facebook_page(v)
                state["fb_posted"][vid] = {
                    "post_id": post_id,
                    "at": datetime.now(timezone.utc).isoformat(),
                }
                posted_this_run += 1
                print(f"Shared to Facebook Page: {v['title'][:60]}", flush=True)
                time.sleep(5)
            except Exception as e:
                print(f"Facebook post failed ({vid}): {e}", flush=True)

    save_state(state)


if __name__ == "__main__":
    run()
