import json
import os
import random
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

STATE_FILE = Path(os.environ.get("STATE_FILE", "scripts/distributed_state.json"))
MAX_EXTERNAL_POSTS_PER_RUN = int(os.environ.get("MAX_EXTERNAL_POSTS_PER_RUN", "1"))
MAX_SHORTS_PER_RUN = int(os.environ.get("MAX_SHORTS_PER_RUN", "1"))
SHORT_SOURCE_MP4 = os.environ.get("SHORT_SOURCE_MP4", "shorts_source.mp4").strip()
SHORT_START_SEC = float(os.environ.get("SHORT_START_SEC", "60.0"))
SHORT_DURATION_SEC = float(os.environ.get("SHORT_DURATION_SEC", "45.0"))

FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "").strip()
FB_PAGE_TOKEN = os.environ.get("FB_PAGE_TOKEN", "").strip()

TOPIC_CONFIG = [
    {
        "key": "ai_philosophy",
        "label": "Philosophy & AI",
        "env_playlist": "PL_AI_PHILOSOPHY_ID",
        "default_playlist": "PL_AI_PHILOSOPHY_ID",
        "pattern": re.compile(
            r"\b(philosophy|philosophical|ethics|stoicism|existentialism|epistemology|consciousness|ai|artificial intelligence|machine learning|llm|prompt|automation|agent|autonomy)\b",
            re.I,
        ),
        "hashtags": "#Philosophy #ArtificialIntelligence #AI #DeepThinking #PoeticCodes",
        "lead_ins": [
            "Where timeless human questions meet modern AI and automation:",
            "A philosophical look at how technology and human judgment collide:",
            "Ideas worth sitting with as AI reshapes how we think and build:",
        ],
    },
    {
        "key": "python",
        "label": "Python & Coding",
        "env_playlist": "PL_PYTHON_ID",
        "default_playlist": "PL_PYTHON_ID",
        "pattern": re.compile(
            r"\b(python|loop|control flow|coding|tutorial|function|list|dict|code|pytest|big o|algorithm|debugging)\b",
            re.I,
        ),
        "hashtags": "#Python #Coding #Programming #LearnToCode #PoeticBytes",
        "lead_ins": [
            "Most developers overlook this detail until it breaks real code:",
            "A clean mental model for writing clearer, more reliable Python:",
            "If you're leveling up your Python fundamentals, start with this:",
        ],
    },
    {
        "key": "ph_history",
        "label": "Philippine History & Culture",
        "env_playlist": "PL_PH_HISTORY_ID",
        "default_playlist": "PL_PH_HISTORY_ID",
        "pattern": re.compile(
            r"\b(philippine|filipino|zamboanga|iloilo|subanen|west philippine|colonizer|ilonggo|negros|basnig|ginamos|kansi|pancit molo|satti|heritage|history)\b",
            re.I,
        ),
        "hashtags": "#PhilippineHistory #FilipinoCulture #Heritage #Mindanao #PoeticCodes",
        "lead_ins": [
            "A slice of Philippine history and everyday culture that deserves a closer look:",
            "How local traditions, places, and memory shape who we are today:",
            "Stories from our islands and communities you rarely hear in passing:",
        ],
    },
    {
        "key": "economy",
        "label": "Economy & Essays",
        "env_playlist": "PL_ECONOMY_ESSAYS_ID",
        "default_playlist": "PL_ECONOMY_ESSAYS_ID",
        "pattern": re.compile(
            r"\b(economy|gdp|china|medieval|materialism|geopolitics|curry|trade|market|inflation|supply)\b",
            re.I,
        ),
        "hashtags": "#Economics #Essays #Geopolitics #BigIdeas #PoeticCodes",
        "lead_ins": [
            "Look past the headlines and examine the real incentives underneath:",
            "Why this shift in global economics and ideas matters more than it seems:",
            "Connecting historical patterns to the economic forces shaping right now:",
        ],
    },
    {
        "key": "farming",
        "label": "Gardening & Farming",
        "env_playlist": "PL_FARMING_ID",
        "default_playlist": "PL_FARMING_ID",
        "pattern": re.compile(
            r"\b(garden|weeding|sitaw|string beans|corn|planting|farm|harvest|crop|soil|rain)\b",
            re.I,
        ),
        "hashtags": "#Gardening #Farming #GrowYourOwn #Agriculture #PoeticCodes",
        "lead_ins": [
            "Practical field notes from working the soil and tending crops:",
            "What happens in the garden when weather, timing, and care collide:",
            "Simple, hands-on lessons from growing food step by step:",
        ],
    },
]

GENERAL_HASHTAGS = "#PoeticBytes #PoeticCodes #Storytelling #Learning"
GENERAL_LEAD_INS = [
    "Worth a watch if you enjoy thoughtful deep dives and practical insights:",
    "Here's a fresh look at a topic worth slowing down for:",
]


def get_youtube(token_json: str | None = None):
    resolved_path = (
        token_json
        or os.environ.get("TOKEN_PATH", "").strip()
        or ("/tmp/token.json" if Path("/tmp/token.json").exists() else "token.json")
    )
    path_obj = Path(resolved_path)
    if not path_obj.exists():
        raise FileNotFoundError(f"YouTube token file not found at '{resolved_path}'")
    if path_obj.stat().st_size == 0:
        raise ValueError(
            f"YouTube token file '{resolved_path}' is empty; check YOUTUBE_TOKEN_JSON secret."
        )

    creds = Credentials.from_authorized_user_file(str(path_obj), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        path_obj.write_text(creds.to_json(), encoding="utf-8")
    return build("youtube", "v3", credentials=creds)


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("playlists_assigned", {})
                data.setdefault("fb_posted", {})
                data.setdefault("shorts_created", {})
                return data
        except Exception:
            pass
    return {"playlists_assigned": {}, "fb_posted": {}, "shorts_created": {}}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def fetch_all_channel_videos(yt) -> list[dict]:
    ch = yt.channels().list(part="contentDetails", mine=True).execute()
    items = ch.get("items") or []
    if not items:
        return []
    uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

    videos, page_token = [], None
    while True:
        res = (
            yt.playlistItems()
            .list(
                part="snippet,contentDetails",
                playlistId=uploads_id,
                maxResults=50,
                pageToken=page_token,
            )
            .execute()
        )
        for it in res.get("items") or []:
            sn = it.get("snippet") or {}
            vid = (it.get("contentDetails") or {}).get("videoId")
            if vid:
                videos.append(
                    {
                        "video_id": vid,
                        "title": sn.get("title", ""),
                        "description": sn.get("description", ""),
                        "published_at": sn.get("publishedAt", ""),
                        "url": f"https://www.youtube.com/watch?v={vid}",
                    }
                )
        page_token = res.get("nextPageToken")
        if not page_token:
            break
    return videos


def detect_topic(title: str, description: str) -> dict | None:
    haystack = f"{title} {description[:600]}"
    for topic in TOPIC_CONFIG:
        if topic["pattern"].search(haystack):
            return topic
    return None


def classify_playlist(title: str, description: str) -> str | None:
    topic = detect_topic(title, description)
    if not topic:
        return None
    playlist_id = os.environ.get(
        topic["env_playlist"], topic["default_playlist"]
    ).strip()
    if playlist_id and not playlist_id.startswith("PL_"):
        return playlist_id
    if (
        playlist_id.startswith("PL_")
        and len(playlist_id) > 10
        and not playlist_id.endswith("_ID")
    ):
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
    title = video.get("title", "").strip()
    description = video.get("description", "")
    topic = detect_topic(title, description)

    lines = [
        ln.strip()
        for ln in description.splitlines()
        if ln.strip()
        and not ln.strip().startswith(
            ("http", "#", "📖", "🏠", "▶", "💬", "Written")
        )
    ]
    summary = re.sub(r"\s+", " ", " ".join(lines[:2])).strip()
    if len(summary) > 260:
        summary = summary[:257].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."

    if topic:
        opener = random.choice(topic["lead_ins"])
        hashtags = topic["hashtags"]
    else:
        opener = random.choice(GENERAL_LEAD_INS)
        hashtags = GENERAL_HASHTAGS

    parts = [opener]
    if title:
        parts.append(title)
    if summary and summary.lower() not in title.lower():
        parts.append(summary)
    parts.append(f"Watch here: {video['url']}")
    parts.append(hashtags)

    return "\n\n".join(parts)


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
    return str(resp.json().get("id", "posted"))


def make_vertical_short(
    local_mp4: str, out_mp4: str, start_sec: float = 60.0, duration: float = 45.0
) -> str:
    Path(out_mp4).parent.mkdir(parents=True, exist_ok=True)
    vf = (
        "split[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=24:4,eq=brightness=-0.15[b];"
        "[fg]scale=1080:-2[f];"
        "[b][f]overlay=(W-w)/2:(H-h)/2,format=yuv420p"
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start_sec:.2f}",
            "-t",
            f"{duration:.2f}",
            "-i",
            local_mp4,
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "24",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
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
            "snippet": {
                "title": title[:100],
                "description": desc[:5000],
                "categoryId": "27",
            },
            "status": {
                "privacyStatus": "public",
                "selfDeclaredMadeForKids": False,
            },
        },
        media_body=media,
    )
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def process_shorts_for_run(yt, videos: list[dict], state: dict) -> None:
    if MAX_SHORTS_PER_RUN <= 0:
        return

    source_path = Path(SHORT_SOURCE_MP4)
    if not source_path.exists() or source_path.stat().st_size == 0:
        print(
            f"Shorts skipped: source file '{SHORT_SOURCE_MP4}' not found.",
            flush=True,
        )
        return

    candidates = [
        v for v in videos if v["video_id"] not in state["shorts_created"]
    ]
    random.shuffle(candidates)

    created_this_run = 0
    for idx, v in enumerate(candidates):
        if created_this_run >= MAX_SHORTS_PER_RUN:
            break
        vid = v["video_id"]
        out_mp4 = f"/tmp/short_{vid}.mp4"
        start_at = SHORT_START_SEC + (idx * 15.0)
        try:
            make_vertical_short(
                str(source_path),
                out_mp4,
                start_sec=start_at,
                duration=SHORT_DURATION_SEC,
            )
            short_id = upload_short(yt, out_mp4, v)
            state["shorts_created"][vid] = {
                "short_id": short_id,
                "start_sec": start_at,
                "duration_sec": SHORT_DURATION_SEC,
                "at": datetime.now(timezone.utc).isoformat(),
            }
            created_this_run += 1
            print(
                f"Uploaded Short ({short_id}) for '{v['title'][:50]}' from {start_at:.0f}s",
                flush=True,
            )
            time.sleep(3)
        except Exception as e:
            print(f"Short creation/upload failed ({vid}): {e}", flush=True)
        finally:
            Path(out_mp4).unlink(missing_ok=True)


def run():
    yt = get_youtube()
    state = load_state()
    videos = fetch_all_channel_videos(yt)
    print(f"Found {len(videos)} total videos on channel.", flush=True)

    shuffled_videos = videos.copy()
    random.shuffle(shuffled_videos)

    for v in shuffled_videos:
        vid = v["video_id"]
        if vid in state["playlists_assigned"]:
            continue
        pl_id = classify_playlist(v["title"], v["description"])
        if pl_id:
            try:
                assign_to_playlist(yt, vid, pl_id)
                state["playlists_assigned"][vid] = pl_id
                print(
                    f"Added '{v['title'][:50]}' to playlist {pl_id}", flush=True
                )
                time.sleep(0.5)
            except Exception as e:
                print(f"Playlist skip ({vid}): {e}", flush=True)

    posted_this_run = 0
    if FB_PAGE_ID and FB_PAGE_TOKEN:
        unposted_candidates = [
            v for v in videos if v["video_id"] not in state["fb_posted"]
        ]
        random.shuffle(unposted_candidates)
        for v in unposted_candidates:
            if posted_this_run >= MAX_EXTERNAL_POSTS_PER_RUN:
                break
            vid = v["video_id"]
            try:
                post_id = post_to_facebook_page(v)
                state["fb_posted"][vid] = {
                    "post_id": post_id,
                    "at": datetime.now(timezone.utc).isoformat(),
                }
                posted_this_run += 1
                print(
                    f"Shared random video to Facebook Page: {v['title'][:60]}",
                    flush=True,
                )
                time.sleep(5)
            except Exception as e:
                print(f"Facebook post failed ({vid}): {e}", flush=True)

    process_shorts_for_run(yt, videos, state)
    save_state(state)


if __name__ == "__main__":
    run()
