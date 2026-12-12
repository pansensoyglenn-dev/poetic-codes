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
TARGETS_FILE = Path(os.environ.get("TARGETS_FILE", "scripts/targets.json"))
DEFAULT_POSTS_PER_RUN = int(os.environ.get("MAX_EXTERNAL_POSTS_PER_RUN", "1"))
# Shorts are OFF by default: every Short is cut from ONE source file, so it only
# makes sense when that file really matches the videos. Set to 1 to enable.
MAX_SHORTS_PER_RUN = int(os.environ.get("MAX_SHORTS_PER_RUN", "0"))
SHORT_SOURCE_MP4 = os.environ.get("SHORT_SOURCE_MP4", "shorts_source.mp4").strip()
SHORT_START_SEC = float(os.environ.get("SHORT_START_SEC", "60.0"))
SHORT_DURATION_SEC = float(os.environ.get("SHORT_DURATION_SEC", "45.0"))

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


def load_json_secret_map(env_name: str) -> dict:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception as e:
        print(f"Warning: failed to parse {env_name}: {e}", flush=True)
        return {}


FB_SECRETS_MAP = load_json_secret_map("FB_TARGETS_JSON")
YT_SECRETS_MAP = load_json_secret_map("YT_TARGETS_JSON")


def build_youtube_client_from_json_str(raw_json: str, persist_path: Path | None = None):
    if not raw_json or not raw_json.strip():
        raise ValueError("Empty YouTube OAuth token JSON.")
    info = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
    creds = Credentials.from_authorized_user_info(info, SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        if persist_path:
            persist_path.write_text(creds.to_json(), encoding="utf-8")
    return build("youtube", "v3", credentials=creds)


def get_primary_youtube():
    token_path = os.environ.get("TOKEN_PATH", "").strip()
    if token_path and Path(token_path).exists() and Path(token_path).stat().st_size > 0:
        p = Path(token_path)
        return build_youtube_client_from_json_str(p.read_text(encoding="utf-8"), p)
    raw_env = os.environ.get("YOUTUBE_TOKEN_JSON", "").strip()
    if raw_env:
        return build_youtube_client_from_json_str(raw_env)
    raise FileNotFoundError("Primary YouTube credentials not found.")


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("playlists_assigned", {})
                data.setdefault("fb_posted", {})
                data.setdefault("fb_by_target", {})
                data.setdefault("yt_playlist_by_target", {})
                data.setdefault("shorts_created", {})
                return data
        except Exception:
            pass
    return {
        "playlists_assigned": {},
        "fb_posted": {},
        "fb_by_target": {},
        "yt_playlist_by_target": {},
        "shorts_created": {},
    }


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def load_targets() -> dict:
    if TARGETS_FILE.exists():
        try:
            data = json.loads(TARGETS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("facebook_targets", [])
                data.setdefault("youtube_playlist_targets", [])
                return data
        except Exception:
            pass

    fb_targets = []
    if os.environ.get("FB_PAGE_ID", "").strip() and os.environ.get("FB_PAGE_TOKEN", "").strip():
        fb_targets.append(
            {
                "target_id": "fb_default",
                "label": "Default Facebook Page",
                "page_id_env": "FB_PAGE_ID",
                "token_env": "FB_PAGE_TOKEN",
                "posts_per_run": DEFAULT_POSTS_PER_RUN,
                "enabled": True,
            }
        )
    return {
        "facebook_targets": fb_targets,
        "youtube_playlist_targets": [
            {
                "target_id": "yt_owner_playlists",
                "label": "Primary Channel Playlists",
                "token_env": "YOUTUBE_TOKEN_JSON",
                "posts_per_run": 10,
                "enabled": True,
            }
        ],
    }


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
    return keep_public_videos(yt, videos)


def keep_public_videos(yt, videos: list[dict]) -> list[dict]:
    """Drop private/unlisted/deleted videos and our own Shorts."""
    kept = []
    for v in videos:
        t = v["title"].strip().lower()
        if t in ("private video", "deleted video") or t.endswith("#shorts"):
            continue
        kept.append(v)

    public_ids = None
    try:
        public_ids = set()
        for i in range(0, len(kept), 50):
            chunk = kept[i : i + 50]
            res = (
                yt.videos()
                .list(part="status", id=",".join(v["video_id"] for v in chunk))
                .execute()
            )
            for it in res.get("items") or []:
                if (it.get("status") or {}).get("privacyStatus") == "public":
                    public_ids.add(it["id"])
    except Exception as e:
        print(f"Warning: could not check privacy status ({e}); keeping all.", flush=True)
        public_ids = None
    if public_ids is not None:
        kept = [v for v in kept if v["video_id"] in public_ids]
    return kept


def detect_topic(title: str, description: str) -> dict | None:
    best, best_score = None, 0
    for topic in TOPIC_CONFIG:  # earlier topic wins a tie
        score = 3 * len(topic["pattern"].findall(title)) + len(
            topic["pattern"].findall(description[:600])
        )
        if score > best_score:
            best, best_score = topic, score
    return best


def classify_playlist(title: str, description: str) -> str | None:
    topic = detect_topic(title, description)
    if not topic:
        return None
    playlist_id = os.environ.get(topic["env_playlist"], topic["default_playlist"]).strip()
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
        and not ln.strip().startswith(("http", "#", "📖", "🏠", "▶", "💬", "Written"))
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


def post_to_facebook_target(page_id: str, page_token: str, video: dict) -> str:
    resp = requests.post(
        f"https://graph.facebook.com/v24.0/{page_id}/feed",
        data={
            "message": build_fb_hook(video),
            "link": video["url"],
            "access_token": page_token,
        },
        timeout=60,
    )
    if not resp.ok:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
    return str(resp.json().get("id", "posted"))


def resolve_fb_creds(target: dict) -> tuple[str, str]:
    target_id = target.get("target_id", "").strip()
    secret_entry = FB_SECRETS_MAP.get(target_id)
    if isinstance(secret_entry, dict):
        page_id = str(secret_entry.get("page_id", "")).strip()
        page_token = str(secret_entry.get("token", "")).strip()
        if page_id and page_token:
            return page_id, page_token

    page_id = os.environ.get(target.get("page_id_env", "FB_PAGE_ID"), "").strip()
    page_token = os.environ.get(target.get("token_env", "FB_PAGE_TOKEN"), "").strip()
    return page_id, page_token


def distribute_to_facebook_targets(videos: list[dict], targets: list[dict], state: dict) -> None:
    fb_by_target = state.setdefault("fb_by_target", {})
    for target in targets:
        if not target.get("enabled", True):
            continue
        target_id = target.get("target_id", "").strip()
        label = target.get("label", target_id)
        page_id, page_token = resolve_fb_creds(target)
        if not target_id or not page_id or not page_token:
            continue

        limit = int(target.get("posts_per_run", DEFAULT_POSTS_PER_RUN))
        sent_map = fb_by_target.setdefault(target_id, {})
        candidates = [v for v in videos if v["video_id"] not in sent_map]
        random.shuffle(candidates)

        posted = 0
        for v in candidates:
            if posted >= limit:
                break
            vid = v["video_id"]
            try:
                post_id = post_to_facebook_target(page_id, page_token, v)
                stamp = datetime.now(timezone.utc).isoformat()
                sent_map[vid] = {"post_id": post_id, "at": stamp}
                state["fb_posted"][vid] = {"post_id": post_id, "target_id": target_id, "at": stamp}
                posted += 1
                print(f"[{label}] Shared random video: {v['title'][:55]}", flush=True)
                time.sleep(2.5)
            except Exception as e:
                print(f"[{label}] Facebook post failed ({vid}): {e}", flush=True)


def resolve_yt_target_client(primary_yt, target: dict):
    target_id = target.get("target_id", "").strip()
    secret_entry = YT_SECRETS_MAP.get(target_id)
    if isinstance(secret_entry, dict):
        token_payload = secret_entry.get("token_json") or secret_entry.get("credentials") or secret_entry
        raw_str = json.dumps(token_payload) if isinstance(token_payload, dict) else str(token_payload).strip()
        if raw_str:
            return build_youtube_client_from_json_str(raw_str), str(secret_entry.get("playlist_id", "")).strip()

    token_env = target.get("token_env", "YOUTUBE_TOKEN_JSON")
    raw_token = os.environ.get(token_env, "").strip()
    fixed_pl_id = os.environ.get(target.get("playlist_id_env", ""), "").strip()
    if token_env == "YOUTUBE_TOKEN_JSON" and not raw_token:
        return primary_yt, fixed_pl_id
    return build_youtube_client_from_json_str(raw_token), fixed_pl_id


def distribute_to_youtube_playlist_targets(
    primary_yt, videos: list[dict], targets: list[dict], state: dict
) -> None:
    yt_by_target = state.setdefault("yt_playlist_by_target", {})
    for target in targets:
        if not target.get("enabled", True):
            continue
        target_id = target.get("target_id", "").strip()
        label = target.get("label", target_id)
        if not target_id:
            continue

        try:
            yt_client, fixed_pl_id = resolve_yt_target_client(primary_yt, target)
        except Exception as e:
            print(f"[{label}] YouTube client init failed: {e}", flush=True)
            continue

        limit = int(target.get("posts_per_run", 1))
        sent_map = yt_by_target.setdefault(target_id, {})
        candidates = [v for v in videos if v["video_id"] not in sent_map]
        random.shuffle(candidates)

        added = 0
        for v in candidates:
            if added >= limit:
                break
            vid = v["video_id"]
            pl_id = fixed_pl_id or classify_playlist(v["title"], v["description"])
            if not pl_id:
                continue
            try:
                assign_to_playlist(yt_client, vid, pl_id)
                sent_map[vid] = {"playlist_id": pl_id, "at": datetime.now(timezone.utc).isoformat()}
                if target_id == "yt_owner_playlists":
                    state["playlists_assigned"][vid] = pl_id
                added += 1
                print(f"[{label}] Added '{v['title'][:45]}' -> {pl_id}", flush=True)
                time.sleep(0.5)
            except Exception as e:
                print(f"[{label}] Playlist add skipped ({vid}): {e}", flush=True)


def probe_duration(path: str) -> float | None:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        return float(out)
    except Exception:
        return None


def make_vertical_short(
    local_mp4: str, out_mp4: str, start_sec: float = 60.0, duration: float = 45.0
) -> str:
    Path(out_mp4).parent.mkdir(parents=True, exist_ok=True)
    total = probe_duration(local_mp4)
    if total is None or total < 5:
        raise RuntimeError("source video is missing or too short")
    duration = min(duration, total)
    if start_sec + duration > total:  # slide the window back inside the video
        start_sec = max(0.0, total - duration)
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
    if not Path(out_mp4).exists() or Path(out_mp4).stat().st_size < 50_000:
        raise RuntimeError("ffmpeg produced an empty Short")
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
        print(f"Shorts skipped: source file '{SHORT_SOURCE_MP4}' not found.", flush=True)
        return

    made = {x.get("short_id") for x in state["shorts_created"].values()}
    candidates = [
        v for v in videos
        if v["video_id"] not in state["shorts_created"] and v["video_id"] not in made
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
    yt = get_primary_youtube()
    state = load_state()
    targets = load_targets()
    videos = fetch_all_channel_videos(yt)
    print(f"Found {len(videos)} total videos on channel.", flush=True)

    stages = [
        ("playlists", lambda: distribute_to_youtube_playlist_targets(
            yt, videos, targets.get("youtube_playlist_targets", []), state)),
        ("facebook", lambda: distribute_to_facebook_targets(
            videos, targets.get("facebook_targets", []), state)),
        ("shorts", lambda: process_shorts_for_run(yt, videos, state)),
    ]
    for name, stage in stages:
        try:
            stage()
        except Exception as e:
            print(f"Stage '{name}' failed: {e}", flush=True)
        save_state(state)  # keep progress even if a later stage crashes


if __name__ == "__main__":
    run()
