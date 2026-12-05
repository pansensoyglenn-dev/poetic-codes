"""Core engine: script -> narration -> moving pictures -> captioned H.264/AAC MP4."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import random
import re
import shutil
import subprocess
import tempfile
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageOps

from config import AppError, Settings

UA = "DocumentaryMaker/1.0 (educational video; contact via site)"
RATE = 48000
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
STOP = set("""a an and are as at be because been but by can could do does for from had has have he her here his how i if in into
is it its may more most much no not of often on or our out she should so some such than that the their them then there these they
this those through to too very was we were what when where which while who why will with without would you your also only just
many make makes made even like need needs still yet one two way ways really simple real story""".split())


@dataclass
class Scene:
    index: int
    text: str
    audio: Path | None = None
    frames: int = 0
    media: Path | None = None
    kind: str = "still"       # still | video
    source: str = "card"
    credit: str = ""


# ---------------------------------------------------------------- helpers
def retry(what: str, fn, cfg: Settings, log):
    """Run fn with exponential backoff. 4xx errors other than 408/429 are not retried."""
    for attempt in range(1, cfg.retries + 1):
        try:
            return fn()
        except Exception as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            fatal = status is not None and 400 <= status < 500 and status not in (408, 429)
            if fatal or attempt == cfg.retries:
                raise
            delay = cfg.backoff * 2 ** (attempt - 1) + random.random() * 0.3
            log(f"{what}: attempt {attempt} failed ({_short(e)}); retrying in {delay:.0f}s")
            time.sleep(delay)


def _short(e) -> str:
    # never echo request URLs: some services carry the key in the query string
    r = getattr(e, "response", None)
    if r is not None:
        return f"HTTP {r.status_code}"
    return type(e).__name__ if isinstance(e, requests.RequestException) else str(e)[:200]


def run(cmd: list, what: str) -> str:
    p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace")
    if p.returncode:
        raise AppError(f"{what} failed.", "ffmpeg said: " + p.stderr.strip()[-600:])
    return p.stdout


def duration_of(path) -> float:
    try:
        out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], "Reading media")
        return float(out.strip())
    except (AppError, ValueError):
        return 0.0


def get(url, **kw):
    kw.setdefault("timeout", 60)
    kw.setdefault("headers", {"User-Agent": UA})
    r = requests.get(url, **kw)
    r.raise_for_status()
    return r


def download(url: str, out: Path, max_mb: int = 120) -> Path:
    with get(url, stream=True, timeout=120) as r:
        size = 0
        with open(out, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                size += len(chunk)
                if size > max_mb * 1_000_000:
                    raise RuntimeError("file too large")
                f.write(chunk)
    if size < 3000:
        raise RuntimeError("download is empty")
    return out


# ---------------------------------------------------------------- script
def html_to_text(raw: str) -> str:
    if not re.search(r"<[a-zA-Z/!][^>]*>", raw):
        return raw
    soup = BeautifulSoup(raw, "html.parser")
    for t in soup(["script", "style", "nav", "header", "footer", "aside", "sup", "form", "button"]):
        t.decompose()
    blocks = soup.find_all(["h1", "h2", "h3", "p", "li", "blockquote"])
    texts = [b.get_text(" ", strip=True) for b in blocks if not b.find_parent(["p", "li", "blockquote"])]
    return "\n".join(texts) if texts else soup.get_text(" ")


def load_script(path: str | Path) -> dict:
    p = Path(path)
    if not p.is_file():
        raise AppError(f"Input file not found: {p}")
    raw = p.read_text(encoding="utf-8", errors="replace")
    if p.suffix.lower() == ".json":
        try:
            job = json.loads(raw)
        except json.JSONDecodeError as e:
            raise AppError(f"{p.name} is not valid JSON (line {e.lineno}).", "Check for a missing comma or quote.")
        if not isinstance(job, dict):
            raise AppError(f"{p.name} must contain one job object.")
    else:
        title = p.stem.replace("-", " ").replace("_", " ").title()
        m = re.search(r"<(?:title|h1)[^>]*>(.*?)</(?:title|h1)>", raw, re.S | re.I)
        if m:
            title = BeautifulSoup(m.group(1), "html.parser").get_text(" ", strip=True) or title
        job = {"title": title, "body": raw}
    title = str(job.get("title") or "").strip()
    body = html_to_text(str(job.get("body") or "")).strip()
    if not title:
        raise AppError("The script has no title.")
    if len(body.split()) < 8:
        raise AppError("The script is empty or too short.", "Provide at least a few sentences in the body.")
    loc = job.get("location")
    place = (loc.get("name") if isinstance(loc, dict) else loc) or ""
    return {"title": title, "body": body, "intro": str(job.get("intro") or "").strip(), "place": str(place).strip()}


def split_scenes(job: dict, cfg: Settings) -> list[Scene]:
    intro = job.get("intro") or (f"Hello everyone and I wish you all a very good day. Hi, my name is {cfg.narrator} "
                                 f"and I welcome you to another interesting story: {job['title']}")
    text = intro.rstrip(". ") + ".\n" + job["body"]
    count = len(text.split())
    if count > cfg.max_words:
        raise AppError(f"The script has {count} words; the limit is {cfg.max_words}.",
                       "Raise MAX_WORDS (or --max-words), or shorten the article. Nothing was cut silently.")
    scenes, buf = [], []

    def flush():
        if buf:
            scenes.append(" ".join(buf))
            buf.clear()

    for para in filter(None, (re.sub(r"\s+", " ", x).strip() for x in text.split("\n"))):
        for sent in re.split(r"(?<=[.!?…])[\"”’)]*\s+(?=\S)", para):
            words = sent.split()
            while len(words) > cfg.words_per_scene * 2:      # very long sentence: break at a comma if possible
                window = words[: cfg.words_per_scene + 8]
                cut = next((i + 1 for i in range(len(window) - 1, 7, -1) if window[i].endswith((",", ";", ":", "—"))),
                           cfg.words_per_scene)
                flush()
                scenes.append(" ".join(words[:cut]))
                words = words[cut:]
            if buf and len(buf) + len(words) > cfg.words_per_scene:
                flush()
            buf.extend(words)
        flush()
    return [Scene(i, t) for i, t in enumerate(scenes)]


def keywords(text: str, n: int = 3) -> str:
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", text) if w.lower() not in STOP]
    seen = list(dict.fromkeys(w.lower() for w in words))
    return " ".join(sorted(seen, key=len, reverse=True)[:n]) or "countryside"


# ---------------------------------------------------------------- narration
def synth(scene: Scene, cfg: Settings, tmp: Path, log) -> None:
    wav = tmp / f"a{scene.index:04d}.wav"
    if cfg.tts == "silent":
        secs = max(1.2, len(scene.text.split()) / 2.6)
        run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=mono", "-t", f"{secs:.3f}",
             "-c:a", "pcm_s16le", wav], "Making silence")
    elif cfg.tts == "espeak":
        raw = tmp / f"a{scene.index:04d}.es.wav"
        run(["espeak-ng", "-s", "155", "-w", raw, "--", scene.text], "Narration (espeak)")
        run(["ffmpeg", "-y", "-v", "error", "-i", raw, "-ar", RATE, "-ac", "1", "-c:a", "pcm_s16le", wav], "Converting voice")
    else:
        mp3 = tmp / f"a{scene.index:04d}.mp3"

        def speak():
            import edge_tts
            mp3.unlink(missing_ok=True)

            async def go():
                await asyncio.wait_for(edge_tts.Communicate(scene.text, cfg.voice, rate=cfg.rate).save(str(mp3)), 90)
            asyncio.run(go())
            if not mp3.is_file() or mp3.stat().st_size < 500:
                raise RuntimeError("the voice service returned no audio")

        try:
            retry("Narration", speak, cfg, log)
        except Exception as e:
            raise AppError(f"Narration failed on scene {scene.index + 1}: {_short(e)}",
                           "Check the voice name and connection, or use --tts espeak for a robotic offline voice.")
        run(["ffmpeg", "-y", "-v", "error", "-i", mp3, "-ar", RATE, "-ac", "1", "-c:a", "pcm_s16le", wav], "Converting voice")
    secs = duration_of(wav) + 0.35                      # short breath between scenes
    scene.frames = max(int(math.ceil(secs * cfg.fps)), cfg.fps)
    exact = tmp / f"a{scene.index:04d}.fit.wav"          # exactly as long as the pictures: no drift
    samples = round(scene.frames * RATE / cfg.fps)
    run(["ffmpeg", "-y", "-v", "error", "-i", wav, "-af", f"apad=whole_len={samples},atrim=end_sample={samples}",
         "-c:a", "pcm_s16le", exact], "Timing voice")
    scene.audio = exact


# ---------------------------------------------------------------- moving pictures
class Library:
    def __init__(self, cfg: Settings, tmp: Path, log, place: str):
        self.cfg, self.tmp, self.log, self.place = cfg, tmp, log, place or cfg.place
        self.used: set[str] = set()
        self.off: set[str] = set()
        self.fails: dict[str, int] = {}
        root = Path(cfg.footage_dir)
        self.local = sorted(p for p in root.rglob("*") if p.suffix.lower() in VIDEO_EXT | IMAGE_EXT) if root.is_dir() else []

    def prompt(self, s: Scene) -> str:
        return (f"Documentary scene in {self.place} with {self.cfg.people} people, showing: {s.text[:600]} "
                "Natural light, realistic, respectful, everyday clothing, no text, no captions, no logos.")

    def _out(self, s: Scene, ext: str) -> Path:
        return self.tmp / f"m{s.index:04d}{ext}"

    def _take(self, s, path, kind, source, credit):
        if kind == "video" and duration_of(path) < 1:
            raise RuntimeError("not a playable video")
        if kind == "still":
            with Image.open(path) as im:
                im.verify()
        s.media, s.kind, s.source, s.credit = path, kind, source, credit
        return True

    def local_(self, s):
        # a file named like "007.mp4" is for scene 7; other files are used once each, matched by name words
        words = set(keywords(s.text, 8).split())
        free = [p for p in self.local if str(p) not in self.used]
        pick = next((p for p in free if re.fullmatch(rf"0*{s.index + 1}", p.stem)), None)
        if not pick:
            pick = next((p for p in free if words & set(re.split(r"[\W_]+", p.stem.lower()))), None)
        if not pick:
            return False
        self.used.add(str(pick))
        return self._take(s, pick, "video" if pick.suffix.lower() in VIDEO_EXT else "still", "local", "")

    def pexels(self, s):
        c = self.cfg
        if not c.pexels_key:
            return False
        w, h = c.size
        data = get(f"{c.pexels_base}/videos/search", headers={"Authorization": c.pexels_key, "User-Agent": UA},
                   params={"query": f"{keywords(s.text, 2)} {self.place.replace('the ', '')}", "per_page": 15,
                           "orientation": "landscape" if w >= h else "portrait"}).json()
        for v in data.get("videos", []):
            key = f"pexels{v.get('id')}"
            files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("width")]
            if key in self.used or not files or v.get("duration", 0) < 3:
                continue
            best = min(files, key=lambda f: abs(f["width"] - w))
            path = download(best["link"], self._out(s, ".mp4"))
            self.used.add(key)
            return self._take(s, path, "video", "pexels", f"Video by {v.get('user', {}).get('name', 'unknown')} on Pexels {v.get('url', '')}")
        return False

    def pixabay(self, s):
        c = self.cfg
        if not c.pixabay_key:
            return False
        data = get("https://pixabay.com/api/videos/", params={"key": c.pixabay_key, "q": f"{keywords(s.text, 2)}"[:100],
                                                              "per_page": 15, "safesearch": "true"}).json()
        for v in data.get("hits", []):
            key = f"pixabay{v.get('id')}"
            f = v.get("videos", {}).get("medium") or {}
            if key in self.used or not f.get("url"):
                continue
            path = download(f["url"], self._out(s, ".mp4"))
            self.used.add(key)
            return self._take(s, path, "video", "pixabay", f"Video by {v.get('user', 'unknown')} on Pixabay {v.get('pageURL', '')}")
        return False

    def cloudflare(self, s):
        c = self.cfg
        if not (c.cf_account and c.cf_token):
            return False
        r = requests.post(f"https://api.cloudflare.com/client/v4/accounts/{c.cf_account}/ai/run/@cf/black-forest-labs/flux-1-schnell",
                          headers={"Authorization": f"Bearer {c.cf_token}"},
                          json={"prompt": self.prompt(s)[:2000], "steps": 6}, timeout=120)
        r.raise_for_status()
        out = self._out(s, ".jpg")
        out.write_bytes(base64.b64decode(r.json()["result"]["image"]))
        return self._take(s, out, "still", "cloudflare", "AI-generated image (FLUX on Cloudflare)")

    def pexels_photo(self, s):
        c = self.cfg
        if not c.pexels_key:
            return False
        data = get(f"{c.pexels_base}/v1/search", headers={"Authorization": c.pexels_key, "User-Agent": UA},
                   params={"query": f"{keywords(s.text, 2)} {self.place.replace('the ', '')}", "per_page": 15}).json()
        for p in data.get("photos", []):
            key = f"photo{p.get('id')}"
            if key not in self.used:
                path = download(p["src"]["large2x"], self._out(s, ".jpg"))
                self.used.add(key)
                return self._take(s, path, "still", "pexels_photo", f"Photo by {p.get('photographer')} on Pexels {p.get('url', '')}")
        return False

    def commons(self, s):
        data = get("https://commons.wikimedia.org/w/api.php", params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 15,
            "gsrsearch": f"filetype:bitmap {keywords(s.text, 1)} {self.place.replace('the ', '')}",
            "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": 1920}).json()
        for page in data.get("query", {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            lic = meta.get("LicenseShortName", {}).get("value", "")
            low = lic.lower()
            # only licences that allow commercial use and editing
            if not (low.startswith(("cc0", "public domain", "cc by")) and "nc" not in low and "nd" not in low):
                continue
            title = page.get("title", "")
            if title in self.used or info.get("width", 0) < 900 or not info.get("thumburl"):
                continue
            path = download(info["thumburl"], self._out(s, ".jpg"))
            self.used.add(title)
            who = BeautifulSoup(meta.get("Artist", {}).get("value", "unknown"), "html.parser").get_text(" ", strip=True)
            return self._take(s, path, "still", "commons", f"{who[:80]} ({lic}) via Wikimedia Commons {info.get('descriptionurl', '')}")
        return False

    def card(self, s):
        w, h = self.cfg.size
        seed = hashlib.sha256(s.text.encode()).digest()
        top, bottom = (20 + seed[0] % 30, 40 + seed[1] % 40, 50 + seed[2] % 40), (8, 10, 16)
        im = Image.new("RGB", (w, h))
        d = ImageDraw.Draw(im)
        for y in range(h):
            t = y / h
            d.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
        for i in range(14):
            x, y, r = seed[i] / 255 * w, seed[i + 14] / 255 * h, 20 + seed[(i * 3) % 32] % 90
            d.ellipse([x - r, y - r, x + r, y + r], outline=tuple(min(255, c + 35) for c in top), width=3)
        out = self._out(s, ".png")
        im.save(out)
        return self._take(s, out, "still", "card", "")

    def agnes_clips(self, scenes: list[Scene]) -> dict[int, Path]:
        """Text-to-video for evenly spread scenes, one request at a time, within a total time budget."""
        c = self.cfg
        if not c.agnes_ready:
            return {}
        # do not spend a request on a scene that has its own numbered footage
        own = {p.stem.lstrip("0") for p in self.local} if "local" in c.sources else set()
        open_ = [s for s in scenes if str(s.index + 1) not in own]
        n = min(c.agnes_clips, len(open_))
        chosen = [open_[int(i * len(open_) / n)] for i in range(n)]
        end, last, fails, made = time.time() + c.agnes_budget, 0.0, 0, {}
        head = {"Authorization": f"Bearer {c.agnes_key}"}
        for s in chosen:
            if time.time() >= end or fails >= 3:
                break
            try:
                wait = last + c.agnes_gap - time.time() if last else 0
                if wait > 0:
                    if time.time() + wait >= end:
                        break
                    time.sleep(wait)
                w, h = c.size

                def submit():
                    r = requests.post(f"{c.agnes_base}/v1/videos", headers=head, timeout=60, json={
                        "model": c.agnes_model, "prompt": self.prompt(s), "mode": "text", "seconds": "5",
                        "size": "720P", "aspect_ratio": "16:9" if w >= h else "9:16", "n": 1})
                    r.raise_for_status()
                    return r.json()

                last = time.time()
                # only a rate-limit refusal is resubmitted; anything else could create a second paid task
                try:
                    data = submit()
                except requests.HTTPError as e:
                    if e.response.status_code != 429 or time.time() + c.agnes_gap >= end:
                        raise
                    time.sleep(c.agnes_gap)
                    last = time.time()
                    data = submit()
                vid = data.get("video_id")
                if not vid:
                    raise RuntimeError("no video_id in the reply")
                stop = min(end, time.time() + c.agnes_clip_timeout)
                url = None
                while time.time() < stop and not url:
                    time.sleep(c.agnes_poll)
                    try:
                        body = get(f"{c.agnes_base}/agnesapi", headers=head, timeout=30,
                                   params={"video_id": vid, "model_name": c.agnes_model}).json()
                    except requests.HTTPError as e:
                        if e.response.status_code in (401, 402, 403):
                            raise
                        continue
                    except (requests.RequestException, ValueError):
                        continue
                    if body.get("status") == "failed":
                        raise RuntimeError(f"generation failed: {str(body.get('error'))[:200]}")
                    if body.get("status") == "completed":
                        url = body.get("url") or (body.get("metadata") or {}).get("url")
                        if not url:
                            raise RuntimeError("finished without a video link")
                if not url:
                    raise RuntimeError("timed out")
                path = retry("Agnes download", lambda: download(url, self.tmp / f"g{s.index:04d}.mp4"), c, self.log)
                if duration_of(path) < 1:
                    raise RuntimeError("clip is not playable")
                made[s.index], fails = path, 0
                self.log(f"Agnes clip {len(made)}/{n} ready (scene {s.index + 1})")
            except Exception as e:
                fails += 1
                self.log(f"Agnes failed on scene {s.index + 1}: {_short(e)}")
                if getattr(getattr(e, "response", None), "status_code", 0) in (401, 402, 403):
                    self.log("Agnes is off: check the AGNES_API_KEY secret and your Agnes account")
                    break
        return made

    def fetch(self, s: Scene) -> None:
        for name in self.cfg.sources:
            if name == "agnes" or name in self.off:
                continue
            method = getattr(self, "local_" if name == "local" else name)
            try:
                if retry(name, lambda: method(s), self.cfg, self.log):
                    self.fails[name] = 0
                    return
            except Exception as e:
                self.fails[name] = self.fails.get(name, 0) + 1
                self.log(f"{name} failed on scene {s.index + 1}: {_short(e)}")
                status = getattr(getattr(e, "response", None), "status_code", 0)
                if status in (401, 402, 403) or self.fails[name] >= 3:
                    self.off.add(name)
                    self.log(f"{name} is switched off for the rest of this video")
        self.card(s)


# ---------------------------------------------------------------- rendering
def ass_time(t: float) -> str:
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def caption_chunks(text: str, secs: float, per: int) -> list[tuple[float, float, str]]:
    words = text.split()
    n = max(1, math.ceil(len(words) / per))
    size = math.ceil(len(words) / n)
    chunks = [" ".join(words[i:i + size]) for i in range(0, len(words), size)]
    total = sum(len(c) for c in chunks)
    out, t = [], 0.0
    for c in chunks:
        d = secs * len(c) / total
        out.append((t, t + d, c))
        t += d
    return out


def write_ass(s: Scene, cfg: Settings, path: Path) -> Path:
    w, h = cfg.size
    base = min(w, h)
    fs, small = int(base * 0.047), int(base * 0.024)
    bar = max(0, int((h - w / 2.39) / 2)) if cfg.letterbox and w > h else 0
    margin = int(h * 0.16) if h > w else bar + int(h * (0.025 if bar else 0.065))   # captions sit above the bar
    secs = s.frames / cfg.fps
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 0", "",
             "[V4+ Styles]",
             "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV",
             f"Style: Cap,DejaVu Sans,{fs},&H00FFFFFF,&H00101010,&H80000000,-1,1,{max(2, fs // 14)},1,2,{w // 12},{w // 12},{margin}",
             f"Style: Tag,DejaVu Sans,{small},&H30FFFFFF,&H40101010,&H80000000,0,1,2,0,7,{w // 40},{w // 40},{int(h * (0.13 if cfg.letterbox and w > h else 0.025))}",
             "", "[Events]", "Format: Layer,Start,End,Style,Text"]
    clean = lambda t: t.replace("\\", "/").replace("{", "(").replace("}", ")")
    if cfg.captions:
        for a, b, text in caption_chunks(s.text, secs, 7 if h > w else 12):
            lines.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Cap,{clean(text)}")
    tag = {"agnes": "AI-generated scene", "cloudflare": "AI-generated image", "pexels": "Illustrative footage",
           "pixabay": "Illustrative footage", "pexels_photo": "Illustrative photo", "commons": "Illustrative photo"}.get(s.source)
    if cfg.labels and tag:
        lines.append(f"Dialogue: 0,{ass_time(0)},{ass_time(secs)},Tag,{tag}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def look(cfg: Settings) -> str:
    w, h = cfg.size
    f = ["eq=contrast=1.05:saturation=1.06", "vignette=PI/5.5"]
    if cfg.grain:
        f.append(f"noise=c0s={cfg.grain}:c0f=t")
    if cfg.letterbox and w > h:
        bar = max(0, int((h - w / 2.39) / 2))
        if bar:
            f.append(f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")
    return ",".join(f)


MOVES = ("push", "pan_right", "pull", "tilt_up", "pan_left", "rise_push", "tilt_down")


def camera_frame(im: Image.Image, size, move: str, p: float) -> Image.Image:
    """One frame of an eased virtual camera move, with sub-pixel precision (no zoompan jitter)."""
    w, h = size
    e = 0.5 - 0.5 * math.cos(math.pi * p)
    zoom, cx, cy = 1.14, 0.5, 0.5
    if move == "push":
        zoom = 1.02 + 0.16 * e
    elif move == "pull":
        zoom = 1.18 - 0.16 * e
    elif move == "pan_right":
        cx = 0.15 + 0.7 * e
    elif move == "pan_left":
        cx = 0.85 - 0.7 * e
    elif move == "tilt_up":
        cy = 0.85 - 0.7 * e
    elif move == "tilt_down":
        cy = 0.15 + 0.7 * e
    else:
        zoom, cx, cy = 1.04 + 0.15 * e, 0.4 + 0.2 * e, 0.65 - 0.3 * e
    scale = max(w / im.width, h / im.height) * zoom
    cw, ch = w / scale, h / scale
    x = (im.width - cw) * cx + math.sin(p * 9.1) * 0.0012 * im.width   # gentle hand-held drift
    y = (im.height - ch) * cy + math.sin(p * 7.3 + 1) * 0.0012 * im.height
    x, y = min(max(x, 0), im.width - cw), min(max(y, 0), im.height - ch)
    return im.transform(size, Image.AFFINE, (cw / w, 0, x, 0, ch / h, y), resample=Image.BICUBIC)


def render_scene(s: Scene, cfg: Settings, tmp: Path, prev_tail: Path | None) -> tuple[Path, Path]:
    """Render one silent segment. Returns (segment, last clean frame for the next dissolve)."""
    w, h = cfg.size
    secs = s.frames / cfg.fps
    out, tail = tmp / f"s{s.index:04d}.mp4", tmp / f"t{s.index:04d}.png"
    ass = write_ass(s, cfg, tmp / f"c{s.index:04d}.ass")
    cover = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
    frames_in = None
    if s.kind == "video":
        clip = duration_of(s.media)
        slow = min(max(secs / clip, 1.0), 1.4)                  # slow a short clip a little, then loop
        inputs = ["-stream_loop", "-1", "-i", s.media]
        chain = f"[0:v]setpts={slow:.4f}*PTS,fps={cfg.fps},{cover}"
    else:
        with Image.open(s.media) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGB")
        k = min(1.0, 2.0 * max(w / im.width, h / im.height))
        if k < 1:
            im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        move = MOVES[s.index % len(MOVES)]
        frames_in = (camera_frame(im, (w, h), move, i / max(s.frames - 1, 1)) for i in range(s.frames))
        inputs = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", cfg.fps, "-i", "pipe:0"]
        chain = "[0:v]setsar=1"
    chain += f",{look(cfg)}"
    if prev_tail and cfg.dissolve > 0:
        d = min(cfg.dissolve, secs / 2)
        inputs += ["-loop", "1", "-framerate", cfg.fps, "-t", f"{d:.3f}", "-i", prev_tail]
        chain += f"[base];[1:v]format=rgba,fade=t=out:st=0:d={d:.3f}:alpha=1[old];[base][old]overlay=eof_action=pass"
    # the .ass path is inside our temp folder, so it contains no characters that need filter escaping
    chain += f",ass={ass.as_posix()},format=yuv420p[v]"
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", chain, "-map", "[v]", "-an", "-frames:v", s.frames,
           "-r", cfg.fps, "-c:v", "libx264", "-preset", cfg.preset, *rate_args(cfg), "-pix_fmt", "yuv420p", out]
    if frames_in is None:
        run(cmd, f"Rendering scene {s.index + 1}")
        t = (secs / min(max(secs / duration_of(s.media), 1.0), 1.4)) % duration_of(s.media)
        run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0, t - 0.1):.3f}", "-i", s.media, "-frames:v", "1",
             "-vf", f"{cover},{look(cfg)}", tail], "Saving transition frame")
        if not tail.is_file():
            run(["ffmpeg", "-y", "-v", "error", "-i", s.media, "-frames:v", "1", "-vf", cover, tail], "Saving transition frame")
    else:
        errlog = tmp / "ffmpeg.log"
        last = None
        with open(errlog, "wb") as err:
            p = subprocess.Popen([str(c) for c in cmd], stdin=subprocess.PIPE, stderr=err)
            try:
                for last in frames_in:
                    p.stdin.write(last.tobytes())
                p.stdin.close()
            except BrokenPipeError:
                pass
            except BaseException:
                p.kill()
                raise
            finally:
                p.wait()
        if p.returncode:
            raise AppError(f"Rendering scene {s.index + 1} failed.", errlog.read_text(errors="replace")[-600:])
        last.save(tail)
    return out, tail


def rate_args(cfg: Settings) -> list:
    return ["-b:v", f"{cfg._kbps}k", "-maxrate", f"{int(cfg._kbps * 1.3)}k", "-bufsize", f"{cfg._kbps * 2}k"] \
        if getattr(cfg, "_kbps", 0) else ["-crf", cfg.crf]


def assemble(segments, scenes, cfg: Settings, tmp: Path, out: Path):
    listing = tmp / "video.txt"
    listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in segments))
    voice = tmp / "voice.wav"
    with wave.open(str(voice), "wb") as dst:
        dst.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        for s in scenes:
            with wave.open(str(s.audio), "rb") as src:
                dst.writeframes(src.readframes(src.getnframes()))
    total = sum(s.frames for s in scenes) / cfg.fps
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", listing, "-i", voice]
    if cfg.music:
        cmd += ["-stream_loop", "-1", "-i", cfg.music, "-filter_complex",
                f"[2:a]volume=0.10,afade=t=out:st={max(0, total - 3):.2f}:d=3[m];[1:a][m]amix=inputs=2:duration=first:normalize=0,"
                "loudnorm=I=-16:TP=-1.5[a]", "-map", "0:v", "-map", "[a]"]
    else:
        cmd += ["-map", "0:v", "-map", "1:a", "-af", "anull" if cfg.tts == "silent" else "loudnorm=I=-16:TP=-1.5"]
    part = out.with_suffix(".part.mp4")
    run(cmd + ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", RATE, "-ac", "2", "-t", f"{total:.3f}",
               "-movflags", "+faststart", part], "Joining the video")
    part.replace(out)


def verify(path: Path, cfg: Settings, expected: float) -> dict:
    info = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path], "Checking video"))
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    secs = float(info["format"]["duration"])
    if not v or not a or v["codec_name"] != "h264" or a["codec_name"] != "aac" or v["pix_fmt"] != "yuv420p" \
            or (v["width"], v["height"]) != cfg.size or abs(secs - expected) > 1.0:
        raise AppError("The finished file did not pass the playback check.")
    return {"seconds": secs, "mb": path.stat().st_size / 1e6, "width": v["width"], "height": v["height"]}


def generate(source: str | Path, cfg: Settings, progress=lambda stage, done, total: None, log=print) -> dict:
    notes = cfg.validate()
    job = load_script(source)
    scenes = split_scenes(job, cfg)
    for n in notes:
        log(n)
    slug = re.sub(r"[^a-z0-9]+", "-", job["title"].lower()).strip("-")[:70] or "video"
    out_dir = Path(cfg.out_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise AppError(f"Cannot create the output folder {out_dir}: {e.strerror}")
    out = out_dir / f"{slug}.mp4"
    with tempfile.TemporaryDirectory(prefix="docvideo_") as t:   # removed even when something fails
        tmp = Path(t)
        for i, s in enumerate(scenes):
            synth(s, cfg, tmp, log)
            progress("Narration", i + 1, len(scenes))
        total = sum(s.frames for s in scenes) / cfg.fps
        cfg._kbps = max(120, int(cfg.max_mb * 8000 * 0.95 / total - 128)) if cfg.max_mb else 0
        if cfg._kbps and cfg._kbps < 900:
            log(f"MAX_MB={cfg.max_mb:g} allows only {cfg._kbps} kbps for {total / 60:.0f} minutes; pictures will look soft")
        lib = Library(cfg, tmp, log, job["place"])
        with ThreadPoolExecutor(max_workers=1) as pool:       # AI clips are slow, so they run alongside
            ai = pool.submit(lib.agnes_clips, scenes)
            for i, s in enumerate(scenes):
                lib.fetch(s)
                progress("Footage and pictures", i + 1, len(scenes))
            if cfg.agnes_ready:
                log("Waiting for AI video clips")
            for index, path in ai.result().items():
                s = scenes[index]
                if s.source != "local":                       # your own footage always wins
                    s.media, s.kind, s.source, s.credit = path, "video", "agnes", f"AI-generated video ({cfg.agnes_model})"
        segments, tail = [], None
        for i, s in enumerate(scenes):
            try:
                seg, tail = render_scene(s, cfg, tmp, tail)
            except (AppError, OSError) as e:
                if s.source == "card":
                    raise
                log(f"Scene {i + 1}: {s.source} file could not be rendered; using a title card ({str(e)[:120]})")
                lib.card(s)
                seg, tail = render_scene(s, cfg, tmp, tail)
            segments.append(seg)
            progress("Rendering", i + 1, len(scenes))
        assemble(segments, scenes, cfg, tmp, out)
        srt, t0 = [], 0.0
        for s in scenes:
            secs = s.frames / cfg.fps
            for a, b, text in caption_chunks(s.text, secs, 12):
                stamp = lambda x: ass_time(x).rjust(11, "0").replace(".", ",") + "0"
                srt.append(f"{len(srt) + 1}\n{stamp(t0 + a)} --> {stamp(t0 + b)}\n{text}\n")
            t0 += secs
        out.with_suffix(".srt").write_text("\n".join(srt), encoding="utf-8")
    report = verify(out, cfg, total)
    counts = {}
    for s in scenes:
        counts[s.source] = counts.get(s.source, 0) + 1
    credits = list(dict.fromkeys(s.credit for s in scenes if s.credit))
    out.with_suffix(".credits.txt").write_text(f"{job['title']}\n\nPictures and footage:\n" + "\n".join(credits) + "\n", encoding="utf-8")
    report.update(path=str(out), scenes=len(scenes), sources=counts,
                  moving=sum(s.kind == "video" for s in scenes))
    return report
