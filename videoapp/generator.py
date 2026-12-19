import asyncio
import base64
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
import threading
import wave
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from config import AppError, Settings

UA = "DocumentaryMaker/1.1 (https://code-avs.pages.dev; educational video)"
RATE = 48000
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
GENERATOR_VERSION = "2026-12-19-cinematic-v4b-visualmap"
FFMPEG_TIMEOUT = 420  # seconds; no single ffmpeg step may hang the whole run

# ---- narration-match settings (all optional; defaults are safe) -------------------------------
FIDELITY_PASSES = os.environ.get("FIDELITY_PASSES", "1") != "0"   # 0 = old single-pass source order
FLOOR_HIGH = 28        # a clip must score this to win the first (strict) pass: about two concrete narration terms
FLOOR_OK = 14          # second pass: at least one concrete narration noun/verb/place matched
PH_TRUST_QUERY = os.environ.get("PH_TRUST_QUERY", "0") == "1"      # 1 = top-3 hits of a "...philippines" query count as Philippine
TTS_WORKERS = max(1, int(os.environ.get("TTS_WORKERS", "2")))        # simultaneous voice requests (the free service throttles above ~2)
TTS_ATTEMPTS = max(1, int(os.environ.get("TTS_ATTEMPTS", "8")))      # tries per scene before giving up
TTS_BACKOFF = float(os.environ.get("TTS_BACKOFF", "4"))              # first pause in seconds; doubles up to 60
TTS_PAUSE = float(os.environ.get("TTS_PAUSE", "0.4"))                # gap between voice requests
DUP_BITS = int(os.environ.get("DUP_BITS", "8"))        # a new picture this close (of 64 bits) to ANY earlier one is the same picture
NEAR_BITS = int(os.environ.get("NEAR_BITS", "14"))     # ...and this close to one of the last few scenes looks too alike next to it
NEAR_SCENES = 4
_TTS_GATE = [0.0]                                                    # when throttled, EVERY voice thread waits until this time
GENERATIVE = {"cloudflare"}  # sources that always "succeed"; they are tried only after real footage failed the floors

STOP = set("""a an and are as at be because been but by can could do does for from had has have he her here his how i if in into
is it its may more most much no not of often on or our out she should so some such than that the their them then there these they
this those through to too very was we were what when where which while who why will with without would you your also only just
many make makes made even like need needs still yet one two way ways really simple real story""".split())

ABSTRACT = set("""
century centuries decade decades era period age ages history historical moment moments time times
year years month months week weeks day days hour hours minute minutes
past future present nowadays today yesterday tomorrow often always never sometimes usually rarely
really very truly actually basically essentially simply merely quite rather almost nearly
however therefore moreover furthermore nevertheless nonetheless instead otherwise thus hence accordingly
thing things something anything everything nothing someone anyone everyone somebody nobody
way ways part parts kind kinds sort sorts type types lot lots bit bits
people person persons group groups member members
need needs want wants get gets got give gives gave take takes took
know knows knew think thinks thought believe believes feel feels felt say says said tell tells told
come comes came go goes went see sees saw look looks looked
good bad great small large big little huge tiny
much many more most less least few several some any all every each both either neither
very quite rather too also only even still yet already always never often sometimes
first second third last next previous following
name called known also because since while when might must shall
region regions area areas place places location locations
""".split())

VISUAL_BOOST = set("""
river sea ocean lake bay coast beach shore island waterfall mountain hill valley forest jungle tree trees
cave rock sand desert field farm garden rice corn coconut palm banana mango
cattle cow cows carabao goat sheep pig chicken birds fish
herd herding farmer farmers fisher fishermen boat boats ship canoe net outrigger
market street road highway town city village barangay house home school church plaza bridge building
jeepney tricycle motorcycle bicycle car bus train truck
rain storm cloud clouds sky sun sunlight sunset sunrise dusk dawn night stars moon wind fire flood
dance dancing music sing singing song festival food cook cooking meal eat bread fruit vegetable
elephant tiger lion monkey bird dog cat snake crocodile turtle whale shark dolphin
child children baby woman women man men mother father grandmother grandfather family
flag uniform soldier police doctor nurse teacher student worker
volcano earthquake typhoon flood flooded flooding paddies paddy harvest plow plough
excavator contractors capitol ballot gavel banknotes pesos coins receipts
clinic pharmacy classroom uniforms luggage airport departure
""".split())

# More things a camera can film (hands, money, shelter, harbour, kitchen, paperwork, devices ...) so they outrank vague words.
VISUAL_BOOST |= set("""hands hand fingers faces crowd queue envelope envelopes calculator wallet bag sack sacks basket baskets bucket
umbrella raincoat slippers roof roofs shack shacks hut huts stilt dock pier port harbor harbour wharf lighthouse sugarcane cane mill
plantation terraces terrace kitchen pot pan stove charcoal firewood grill lechon vegetables tomatoes onions ledger document documents
paper papers desk podium microphone microphones camera cameras screen laptop phone smartphone television radio billboard signboard
lamp streetlight wires pole poles backpack notebook blackboard chalkboard barefoot wheelchair stretcher ambulance medicine pills mask
ballot box table counter bench chair cathedral fort ruins statue monument shoreline mangrove salt spices cargo anchor sail sails net nets""".split())

# Words that sound important but cannot be filmed; they must never drive a picture search.
ABSTRACT |= set("""importance significance concept idea ideas reason reasons result results effect effects impact situation
condition conditions level levels process system systems policy policies issue issues problem problems challenge challenges
question questions answer answers attention example examples fact facts truth reality life lives world society community
nature meaning purpose role roles cause causes consequence consequences factor factors aspect aspects approach angle
perspective view views opinion argument arguments debate topic topics subject subjects""".split())

# Joiners and contractions that used to leak into queries as "words".
STOP |= set("""after before during between among upon per via against within across along toward towards once although though
unless until whether either neither another other others itself themselves himself herself ourselves yourself myself
let lets""".split())


@dataclass
class Scene:
    index: int
    text: str
    audio: Path | None = None
    frames: int = 0
    media: Path | None = None
    kind: str = "still"
    source: str = "card"
    credit: str = ""
    concept: str = "nation"
    extra: list = field(default_factory=list)
    abroad: str = ""      # a scene about another country (Vietnam...) in a Philippine story
    spoken: str = ""      # what the voice says when it differs from the caption text
    hold: float = 0.0     # extra seconds to stay on the last picture
    visual_terms: list = field(default_factory=list)  # concrete words from this scene's narration
    variant: int = 0                                  # 0 = first showing of this picture; 1, 2 ... = shown again with another framing
    phrases: list = field(default_factory=list)       # filmable phrases from the narration, best first
    specificity: float = 0.0                          # how picture-specific the scene is (used to place AI clips)
    note: str = ""                                    # why this picture was chosen (written to <video>.visuals.txt)
    role: str = ""                                    # "intro", "mid" or "outro" = the presenter is on screen for this scene
    agent_queries: list = field(default_factory=list) # extra stock queries suggested by the visual agent
    agent_prompt: str = ""                            # a better picture prompt suggested by the visual agent
    fade_in: float = 0.0                              # seconds of fade up from black at the start (dip transition)
    fade_out: float = 0.0                             # seconds of fade down to black at the end (dip transition)
    map_queries: list = field(default_factory=list)   # v4b: searches chosen by hand in the job's "visual_map"
    map_prompt: str = ""                              # v4b: picture prompt chosen by hand in the job's "visual_map"
    map_avoid: list = field(default_factory=list)     # v4b: words that must NOT appear in a picture's tags


# ---------------------------------------------------------------- cinematic settings (all optional) ------------------
GRADE = os.environ.get("GRADE", "cinema").strip().lower()          # cinema | warm | cool | documentary | none  (one grade for the whole video)
FILM_GRAIN = float(os.environ.get("FILM_GRAIN", "2"))               # 0 = none ... 6 = heavy; a gentle moving grain
VIGNETTE = os.environ.get("VIGNETTE", "1") != "0"
PARALLAX = os.environ.get("PARALLAX", "1") != "0"                   # soft-focus falloff + slight depth drift on stills
PARALLAX_DEPTH = float(os.environ.get("PARALLAX_DEPTH", "0.012"))   # how much slower the background drifts (fraction of zoom)
HANDHELD = float(os.environ.get("HANDHELD", "1.0"))                 # 0 = locked off, 1 = subtle breathing, 2 = more
MOTION_ENERGY = os.environ.get("MOTION_ENERGY", "1") != "0"         # calm words move slowly, tense words move more
BREATHS = os.environ.get("BREATHS", "1") != "0"                     # a short pause after sentences, longer before a presenter
DIP_TRANSITIONS = os.environ.get("DIP_TRANSITIONS", "1") != "0"     # dip through black around the presenter and at the ends
AESTHETIC = os.environ.get("AESTHETIC", "1") != "0"                 # reject blurry, dark, flat or cluttered stock pictures
AESTHETIC_MIN = float(os.environ.get("AESTHETIC_MIN", "0.30"))
AMBIENCE = os.environ.get("AMBIENCE", "1") != "0"                   # very quiet room tone under the voice, so silences are not dead
PRESENTER_NAME = os.environ.get("PRESENTER_NAME", "Glenn Junsay Pansensoy").strip()
LOWER_THIRD = os.environ.get("LOWER_THIRD", "1") != "0"             # name card when the presenter first appears


# Moves are chosen from what the narration is about (a horizon pans, a face pushes in, hope rises, loss sinks), then
# scaled by how tense or calm the words are.
_MOVE_RX = [
    ("pan_right", re.compile(r"\b(sea|ocean|river|coast|shore|horizon|island|islands|mountain|mountains|valley|field|fields|landscape|reef|beach|road|journey|travel\w*|sail\w*)\b", re.I)),
    ("rise_push", re.compile(r"\b(hope|dawn|sunrise|morning|begin\w*|dream\w*|future|rise|rising|new)\b", re.I)),
    ("tilt_down", re.compile(r"\b(fall|fell|loss|lost|death|died|grave|bones|burial|collapse\w*|sink\w*|debt|poverty|hunger)\b", re.I)),
    ("push", re.compile(r"\b(face|faces|hand|hands|eyes|mother|child|children|girl|boy|whisper\w*|secret|decid\w*|choice|chose|fear\w*)\b", re.I)),
    ("tilt_up", re.compile(r"\b(tower|sky|tree|trees|sail|sails|smoke|palm|palms|mast|temple|church)\b", re.I)),
    ("pull", re.compile(r"\b(alone|empty|vast|silence|quiet|gone|end|ended|remember\w*|forever)\b", re.I)),
]
_HIGH_RX = re.compile(r"\b(storm|typhoon|raid\w*|attack\w*|war|fight\w*|battle|violence|killed|danger\w*|chase\w*|race|crash\w*|rush\w*|fear\w*|threat\w*|wreck\w*|flee|fled|harass\w*|strike|angry|urgent)\b", re.I)
_LOW_RX = re.compile(r"\b(quiet|calm|gentle|peace\w*|slow\w*|morning|rest|sleep\w*|silence|still|soft\w*|remember\w*|memory|home|family|dawn|sunset)\b", re.I)


def scene_energy(text: str) -> float:
    """0.7 for calm narration, 1.0 for ordinary, up to 1.4 for tense narration: scales how far the camera travels."""
    if not MOTION_ENERGY:
        return 1.0
    hi, lo = len(_HIGH_RX.findall(text)), len(_LOW_RX.findall(text))
    return max(0.7, min(1.4, 1.0 + 0.18 * hi - 0.15 * lo))


def pick_move(s) -> str:
    """A motivated camera move for this scene; ties and repeats are broken by scene number so neighbours differ."""
    low = s.text
    hits = [name for name, rx in _MOVE_RX if rx.search(low)]
    pool = hits or list(MOVES)
    return pool[(s.index + 2 * s.variant) % len(pool)] if len(pool) > 1 else pool[0]


# ---------------------------------------------------------------- presenter (your photo: intro, middle, outro) --
PRESENTER_ON = os.environ.get("PRESENTER_SCENES", "1") != "0"
MID_MIN_WORDS = int(os.environ.get("MID_MIN_WORDS", "350"))      # shorter scripts get no mid-video appearance
# How many times the presenter clip appears in total: the opening, the closing, and (this number - 2) interjections in between.
PRESENTER_APPEARANCES = int(os.environ.get("PRESENTER_APPEARANCES", "5"))
AUTO_BRIDGES = [
    "Let me pause here for a moment, because this part of the story deserves a closer look.",
    "A quick word before we go on. The details you are about to hear are what make this story real.",
    "We are well into the story now, and I want you to notice how the pieces fit together.",
    "Before we continue, here is something worth remembering from everything we have covered so far.",
]
SMILE = float(os.environ.get("SMILE", "5"))                      # how far the mouth corners lift, in photo pixels (0 = off)
MOUTH_XY = tuple(int(v) for v in os.environ.get("MOUTH_XY", "797,254").split(","))   # mouth line in the ORIGINAL photo
MOUTH_LEVELS = 6
MID_TEXT = ("I hope you enjoy this video so far. Stay with me, because there is more to come.")
# How people say it: the spelling the voice gets. Captions keep the real spelling.
PRONOUNCE = {"Junsay": "Hoonsaai"}
for _pair in filter(None, os.environ.get("NAME_SAY", "").split(";")):
    if "=" in _pair:
        _a, _b = _pair.split("=", 1)
        PRONOUNCE[_a.strip()] = _b.strip()


def pronounce(text: str) -> str:
    for word, say in PRONOUNCE.items():
        text = re.sub(rf"\b{re.escape(word)}\b", say, text, flags=re.I)
    return text


def presenter_path():
    p = os.environ.get("PRESENTER", "").strip()
    if p:
        return Path(p) if Path(p).is_file() else None
    for base in (Path(__file__).resolve().parent, Path.cwd(), Path.cwd() / "scripts", Path(__file__).resolve().parent.parent / "scripts"):
        for ext in ("jpg", "jpeg", "png", "webp"):
            q = base / f"presenter.{ext}"
            if q.is_file():
                return q
    return None


def audio_envelopes(mp3_path, fps=25):
    """Return per-frame normalized volume (0.0..1.0) from an audio file via ffmpeg PCM."""
    import struct
    pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(mp3_path), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"])
    samples_per_frame = max(1, 16000 // fps)
    total_samples = len(pcm) // 2
    n_frames = max(1, math.ceil(total_samples / samples_per_frame))
    vals = struct.unpack(f"<{total_samples}h", pcm[: total_samples * 2])
    raw = []
    for f in range(n_frames):
        chunk = vals[f * samples_per_frame:(f + 1) * samples_per_frame]
        if not chunk:
            raw.append(0.0)
        else:
            rms = math.sqrt(sum(v * v for v in chunk) / len(chunk)) / 32768.0
            raw.append(min(1.0, rms * 6.0))
    smooth = []
    for i in range(len(raw)):
        win = raw[max(0, i - 1):min(len(raw), i + 2)]
        smooth.append(sum(win) / len(win))
    return smooth


def mouth_level(v: float) -> int:
    if v < 0.07:
        return 0
    return max(1, min(MOUTH_LEVELS - 1, int(v * MOUTH_LEVELS * 0.9)))


def smile_face(im: Image.Image, amt: float) -> Image.Image:
    """Lift both mouth corners by up to `amt` pixels (a gentle warp of the area around the mouth)."""
    if amt <= 0:
        return im
    mx, my = MOUTH_XY
    hw, y0, y1 = 70, my - 34, my + 34
    cols, rows = 10, 6
    xs = [round(mx - hw + 2 * hw * i / cols) for i in range(cols + 1)]
    ys = [round(y0 + (y1 - y0) * j / rows) for j in range(rows + 1)]

    def d(x, y):
        return amt * math.sin(math.pi * abs(x - mx) / hw) * math.sin(math.pi * (y - y0) / (y1 - y0))

    data = []
    for j in range(rows):
        for i in range(cols):
            xa, xb, ya, yb = xs[i], xs[i + 1], ys[j], ys[j + 1]
            data.append(((xa - xs[0], ya - ys[0], xb - xs[0], yb - ys[0]),
                         (xa - xs[0], ya - ys[0] + d(xa, ya), xa - xs[0], yb - ys[0] + d(xa, yb),
                          xb - xs[0], yb - ys[0] + d(xb, yb), xb - xs[0], ya - ys[0] + d(xb, ya))))
    box = (xs[0], ys[0], xs[-1], ys[-1])
    region = im.crop(box)
    out = im.copy()
    out.paste(region.transform(region.size, Image.MESH, data, Image.BICUBIC), (box[0], box[1]))
    return out


def jaw_open(im: Image.Image, shift: int) -> Image.Image:
    """Drop the jaw by `shift` pixels: stretch the lip line, move the chin down, show a dark mouth opening."""
    if shift <= 0:
        return im
    mx, my = MOUTH_XY
    x0, x1, y0, y1 = mx - 84, mx + 84, my - 4, my + 92
    w = x1 - x0
    out = im.copy()
    band = im.crop((x0, y0, x1, my + 2)).resize((w, 6 + shift), Image.BICUBIC)
    low = im.crop((x0, my + 2, x1, y1))
    region = Image.new("RGB", (w, (y1 - y0) + shift))
    region.paste(band, (0, 0))
    region.paste(low, (0, 6 + shift))
    mask = Image.new("L", region.size, 0)
    ImageDraw.Draw(mask).rectangle([16, 3, w - 16, region.size[1] - 14], fill=255)
    out.paste(region, (x0, y0), mask.filter(ImageFilter.GaussianBlur(9)))
    hole = Image.new("RGBA", im.size, (0, 0, 0, 0))
    hd = ImageDraw.Draw(hole)
    cy, ry = my + 3 + shift * 0.45, max(1.2, shift * 0.42)
    hd.ellipse([mx - 19, cy - ry, mx + 19, cy + ry], fill=(58, 24, 28, 235))
    if shift >= 4:                                                  # a hint of upper teeth makes it read as a mouth
        hd.rounded_rectangle([mx - 14, cy - ry + 0.5, mx + 14, cy - ry + max(1.5, ry * 0.5)], radius=1, fill=(214, 204, 194, 215))
    soft = hole.filter(ImageFilter.GaussianBlur(0.9))
    out.paste(soft, (0, 0), soft)
    return out


SITE_URL = os.environ.get("SITE_URL", "https://poetic-codes.vercel.app").strip()
YT_HANDLE = os.environ.get("YT_HANDLE", "@PoeticBytes").strip()
MOUTH_ANIM = os.environ.get("MOUTH_ANIM", "0") != "0"        # 1 = the photo's mouth follows the voice (only used when there is no video clip)


def find_clip(prefixes):
    """Find a clip by name, ignoring capitals and tolerating names such as presenter-typing.mp4.MP4."""
    here = Path(__file__).resolve().parent
    for base in (here, here.parent, Path.cwd(), Path.cwd() / "scripts"):
        try:
            files = sorted(base.iterdir())
        except OSError:
            continue
        for f in files:
            low = f.name.lower()
            if f.is_file() and any(low.startswith(p) for p in prefixes) and any(x in low for x in (".mp4", ".mov", ".webm", ".m4v")):
                return f
    return None


_CLIP_OK: dict = {}


def _clip_readable(p):
    key = str(p)
    if key not in _CLIP_OK:
        try:
            r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_type",
                                "-of", "csv=p=0", key], capture_output=True, text=True, timeout=60)
            _CLIP_OK[key] = r.returncode == 0 and "video" in r.stdout
        except Exception:
            _CLIP_OK[key] = False
        if not _CLIP_OK[key]:
            print(f"WARNING: the presenter clip {Path(key).name} cannot be read (probably an incomplete upload); it is skipped.", flush=True)
    return _CLIP_OK[key]


def presenter_clip_path():
    q = _presenter_clip_raw()
    return q if q is not None and _clip_readable(q) else None


def _presenter_clip_raw():
    """presenter-intro.mp4 (or intro.mp4): a short clip of him that plays whenever he is on screen."""
    p = os.environ.get("INTRO_VIDEO", "").strip()
    if p and Path(p).is_file():
        return Path(p)
    return find_clip(("presenter-intro", "intro.", "intro-"))


def presenter_ready() -> bool:
    return presenter_path() is not None or presenter_clip_path() is not None


_CLIP_CACHE: dict = {}


def clip_loop(tmp: Path) -> Path:
    """The clip played forward and then backward, so that it repeats without a jump (cached per run)."""
    src = presenter_clip_path()
    key = (str(src), str(tmp))
    if key in _CLIP_CACHE:
        return _CLIP_CACHE[key]
    out = tmp / "presenter_loop.mp4"
    if not out.is_file():      # several render workers may ask at once: build under a private name, then rename (atomic)
        part = tmp / f"presenter_loop.{os.getpid()}.{threading.get_ident()}.{random.randrange(10**9)}.part.mp4"
        run(["ffmpeg", "-y", "-v", "error", "-i", src, "-filter_complex",
             "[0:v]setsar=1,split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-an",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", part], "Preparing the presenter clip", timeout=180)
        os.replace(part, out)
    _CLIP_CACHE[key] = out
    return out


def clip_content_box(path: Path, tmp: Path):
    """Black bars around a portrait clip inside a 16:9 frame: find the real picture (x, y, w, h)."""
    try:
        fr = tmp / "presenter_first.png"
        run(["ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", path, "-frames:v", "1", fr], "Reading the presenter clip", timeout=60)
        im = Image.open(fr).convert("L")
        cols = [x for x in range(im.width) if im.crop((x, 0, x + 1, im.height)).getextrema()[1] > 28]
        rows = [y for y in range(im.height) if im.crop((0, y, im.width, y + 1)).getextrema()[1] > 28]
        if cols and rows:
            return cols[0], rows[0], (cols[-1] + 1 - cols[0]) // 2 * 2, (rows[-1] + 1 - rows[0]) // 2 * 2
    except (AppError, OSError):
        pass
    return None


def clip_chain(cfg, tmp: Path) -> str:
    """Filter chain: a dimmed, blurred copy of the clip fills the frame; the sharp clip sits in the middle."""
    w, h = cfg.size
    box = clip_content_box(presenter_clip_path(), tmp)
    crop = f"crop={box[2]}:{box[3]}:{box[0]}:{box[1]}," if box else ""
    fgh = int(h * 0.94) // 2 * 2
    return (f"[0:v]setsar=1,fps={cfg.fps},{crop}split[a][b];"
            f"[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=24:3,eq=brightness=-0.28[bg];"
            f"[b]scale=-2:{fgh}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")



_PRES_FRAMES: dict = {}


def presenter_frames(size) -> list:
    """Six full frames (mouth closed ... wide open), smiling, composed for this video size. Cached per process."""
    if size in _PRES_FRAMES:
        return _PRES_FRAMES[size]
    w, h = size
    with Image.open(presenter_path()) as raw:
        photo = ImageOps.exif_transpose(raw).convert("RGB")
    smiling = smile_face(photo, SMILE)
    if abs(photo.width / photo.height - w / h) < 0.05:
        bg = None
    else:
        bg = ImageOps.fit(photo, (w // 4, h // 4), Image.LANCZOS).filter(ImageFilter.GaussianBlur(6)).resize((w, h), Image.BICUBIC)
        bg = Image.blend(bg, Image.new("RGB", (w, h), (8, 12, 20)), 0.6)
    frames = []
    for lv in range(MOUTH_LEVELS):
        face = jaw_open(smiling, int(round(lv * 1.5)))
        if bg is None:
            frames.append(face.resize((w, h), Image.LANCZOS))
        else:
            k = (w * 0.94) / face.width
            fg = face.resize((round(face.width * k), round(face.height * k)), Image.LANCZOS)
            canvas = bg.copy()
            m = Image.new("L", fg.size, 0)
            ImageDraw.Draw(m).rounded_rectangle([0, 0, fg.width - 1, fg.height - 1], radius=28, fill=255)
            canvas.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2), m)
            frames.append(canvas)
    _PRES_FRAMES[size] = frames
    return frames


def presenter_stream(s, cfg):
    """One frame per video frame: the mouth follows the loudness of this scene's narration."""
    frames = presenter_frames(cfg.size)
    try:
        env = audio_envelopes(s.audio, cfg.fps)
    except Exception:
        env = []
    for i in range(s.frames):
        yield frames[mouth_level(env[i]) if (MOUTH_ANIM and i < len(env)) else 0]


# ---------------------------------------------------------------- helpers
def retry(what: str, fn, cfg: Settings, log):
    for attempt in range(1, cfg.retries + 1):
        try:
            return fn()
        except ImportError:
            raise
        except Exception as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            fatal = status is not None and 400 <= status < 500 and status not in (408, 429)
            if fatal or attempt == cfg.retries:
                raise
            delay = cfg.backoff * 2 ** (attempt - 1) + random.random() * 0.3
            log(f"{what}: attempt {attempt} failed ({_short(e)}); retrying in {delay:.0f}s")
            time.sleep(delay)


def _short(e) -> str:
    r = getattr(e, "response", None)
    if r is not None:
        return f"HTTP {r.status_code}"
    # error texts can contain a full web address, so hide anything after "?" (API keys travel there)
    text = re.sub(r"\?[^\s'\")]+", "?...", str(e))
    return text[:200] or type(e).__name__


def run(cmd: list, what: str, timeout: float = FFMPEG_TIMEOUT) -> str:
    try:
        p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise AppError(f"{what} took more than {timeout:.0f} seconds and was stopped.")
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
        size, stop = 0, time.time() + 180
        with open(out, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                size += len(chunk)
                if time.time() > stop:
                    raise RuntimeError("download too slow")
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
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise AppError(f"Cannot read {p}: {e.strerror}")
    if p.suffix.lower() == ".json":
        try:
            job = json.loads(raw)
        except json.JSONDecodeError as e:
            raise AppError(f"{p.name} is not valid JSON (line {e.lineno}).", "Check for a missing comma or quote.")
        if not isinstance(job, dict):
            raise AppError(f"{p.name} must contain one job object.")
    else:
        title = p.stem.replace("-", " ").replace("_", " ").title()
        body = raw
        m = (re.search(r"<(h1)\b[^>]*>(.*?)</\1\s*>", raw, re.S | re.I)
             or re.search(r"<(title)\b[^>]*>(.*?)</\1\s*>", raw, re.S | re.I))
        if m:
            title = BeautifulSoup(m.group(2), "html.parser").get_text(" ", strip=True) or title
        # the title is announced in the greeting, so do not read the heading or <title> again
        body = re.sub(r"<title\b[^>]*>.*?</title\s*>", " ", body, flags=re.S | re.I)
        if m and m.group(1).lower() == "h1":
            body = body.replace(m.group(0), " ", 1)
        job = {"title": title, "body": body}
    title = str(job.get("title") or "").strip()
    body = html_to_text(str(job.get("body") or "")).strip()
    if not title:
        raise AppError("The script has no title.")
    if len(body.split()) < 8:
        raise AppError("The script is empty or too short.", "Provide at least a few sentences in the body.")
    loc = job.get("location")
    place = (loc.get("name") if isinstance(loc, dict) else loc) or ""
    return {"title": title, "body": body, "intro": str(job.get("intro") or "").strip(),
            "outro": (False if job.get("outro") is False else str(job.get("outro") or "").strip()), "place": str(place).strip(),
            "era": str(job.get("era") or "").strip(), "era_query": str(job.get("era_query") or "").strip(),
            "interjections": job.get("interjections"), "presenter_appearances": job.get("presenter_appearances"),
            "midpoint": (False if job.get("midpoint") is False else job.get("midpoint")),
            "visual_map": job.get("visual_map") if isinstance(job.get("visual_map"), list) else [],
            "world": bool(job.get("world"))}


def plan_interjections(job: dict, texts: list) -> dict:
    """Choose where the presenter steps in during the story, and what he says.

    The job may carry "interjections": a list of {"before": "text where the next part begins", "text": "what he says"}
    (or plain strings). Without a list, PRESENTER_APPEARANCES decides how many there are (appearances minus the
    opening and the closing), spread evenly through the story."""
    words = [len(t.split()) for t in texts]
    total = sum(words[1:]) or 1
    lo, hi = 1, len(texts) - 1                      # never right after the intro, never right before the ending
    wanted = job.get("interjections")
    items = []
    if isinstance(wanted, list) and wanted:
        for w in wanted:
            if isinstance(w, str):
                items.append({"text": w})
            elif isinstance(w, dict) and str(w.get("text") or "").strip():
                items.append(w)
    else:
        n = max(0, int(job.get("presenter_appearances") or PRESENTER_APPEARANCES) - 2)
        legacy = str(job.get("midpoint") or "").strip()
        for k in range(n):
            items.append({"text": legacy if (legacy and k == (n - 1) // 2) else ""})
    if not items:
        return {}
    plan, used = {}, set()
    n = len(items)
    for k, it in enumerate(items):
        at = None
        key = re.sub(r"\s+", " ", str(it.get("before") or "")).strip().lower()
        if key:
            for i in range(lo, hi):
                tx = re.sub(r"\s+", " ", texts[i]).lower()
                if tx.startswith(key) or key in tx[: max(80, len(key) + 20)]:
                    at = i
                    break
        if at is None:                              # evenly spaced by words: 1/(n+1), 2/(n+1), ...
            goal, run_ = total * (k + 1) / (n + 1), 0
            for i in range(lo, hi):
                run_ += words[i]
                if run_ >= goal:
                    at = i + 1
                    break
        if at is None:
            continue
        at = min(max(at, lo + 1), hi)
        while at in used and at < hi:
            at += 1
        if at in used or at <= lo - 1 or at >= len(texts):
            continue
        used.add(at)
        say = str(it.get("text") or "").strip()
        if not say:
            first = re.split(r"(?<=[.!?])\s+", texts[at].strip())[0].split()
            teaser = (" Coming up: " + " ".join(first[:24]).rstrip(",;:") + ("..." if len(first) > 24 else "")) if first else ""
            say = AUTO_BRIDGES[k % len(AUTO_BRIDGES)] + teaser
        plan[at] = say
    return plan


def split_scenes(job: dict, cfg: Settings) -> list[Scene]:
    intro = job.get("intro") or (f"Hello everyone and I wish you all a very good day. Hi, my name is {cfg.narrator} "
                                 f"and I welcome you to another interesting story: {job['title']}")
    intro = intro.rstrip()
    if not intro.rstrip("\"'”’)\u2026").endswith((".", "!", "?", "\u2026")):
        intro += "."
    text = intro + "\n" + job["body"]
    count = len(text.split())
    if count > cfg.max_words:
        raise AppError(f"The script has {count} words; the limit is {cfg.max_words}.",
                       "Raise MAX_WORDS (or --max-words), or shorten the article. Nothing was cut silently.")

    scenes, buf = [], []
    target = cfg.words_per_scene

    def flush():
        if buf:
            scenes.append(" ".join(buf))
            buf.clear()

    for para in filter(None, (re.sub(r"\s+", " ", x).strip() for x in text.split("\n"))):
        for sent in re.split(r"(?<=[.!?\u2026])[\"”’)]*\s+(?=\S)", para):
            words = sent.split()
            while len(words) > target * 2:
                window = words[: target + 10]
                cut = next(
                    (i + 1 for i in range(len(window) - 1, 8, -1)
                     if window[i].endswith((",", ";", ":", "\u2014", "\u2013"))),
                    target
                )
                flush()
                scenes.append(" ".join(words[:cut]))
                words = words[cut:]

            if buf and len(buf) + len(words) > target + 6:
                flush()
            buf.extend(words)

        if buf and len(buf) >= target // 2:
            flush()

    flush()
    on = PRESENTER_ON and presenter_ready()
    texts = list(scenes)
    inserts = {}                                    # scene index -> text the presenter says just before that scene
    if on and job.get("midpoint") is not False and len(texts) >= 6 and len(text.split()) >= MID_MIN_WORDS:
        inserts = plan_interjections(job, texts)
    out = []
    for i, t in enumerate(texts):
        if i in inserts:
            out.append(Scene(len(out), inserts[i], role="mid"))
        out.append(Scene(len(out), t, role="intro" if (i == 0 and on) else ""))
    out.extend(closing_scenes(job, cfg, len(out)))
    for sc in out:
        if sc.role:
            sc.kind, sc.source = "presenter", "presenter"
    pace_scenes(out)
    plan_transitions(out)
    return out


def pace_scenes(scenes: list) -> None:
    """Give the story room to breathe: a short pause after a sentence ends, a longer one after a question or a heavy line,
    and a beat before the presenter steps in. (The voice track is padded with silence, so the picture simply stays a little longer.)"""
    if not BREATHS:
        return
    for i, sc in enumerate(scenes):
        if sc.role or sc.hold:
            continue
        t = sc.text.rstrip("\"'\u201d\u2019) ")
        hold = 0.25
        if t.endswith(("?", "!", "\u2026")):
            hold = 0.6
        elif not t.endswith("."):
            hold = 0.0                                  # the sentence continues in the next scene: no pause
        elif len(t.split()) < 12:
            hold = 0.45                                 # a short, punchy line lands better with a beat after it
        if _HIGH_RX.search(t) and hold:
            hold += 0.15
        if i + 1 < len(scenes) and scenes[i + 1].role in ("mid", "outro"):
            hold += 0.4
        sc.hold = round(min(hold, 1.2), 2)


def plan_transitions(scenes: list) -> None:
    """Dissolves stay the default between pictures. Dips through black mark the bigger moments: the start, the end,
    and every step into or out of the presenter, so the presenter feels like part of the film instead of a cut-in."""
    if not DIP_TRANSITIONS or not scenes:
        return
    scenes[0].fade_in = max(scenes[0].fade_in, 0.8)
    scenes[-1].fade_out = max(scenes[-1].fade_out, 1.6)
    for i in range(1, len(scenes)):
        a, b = scenes[i - 1], scenes[i]
        if bool(a.role) != bool(b.role):
            a.fade_out = max(a.fade_out, 0.45)
            b.fade_in = max(b.fade_in, 0.45)


SIGN_OFF = ("This has been Glenn Junsay Pansensoy. For more stories and lessons, visit Poetic Codes at "
            "poetic-codes.vercel.app, and subscribe to my YouTube channel, @PoeticBytes. "
            "Both links are in the description below. Until next time, take care, and keep learning.")


def closing_scenes(job: dict, cfg: Settings, start: int) -> list[Scene]:
    """A closing narration, then the sign-off that points viewers to both websites."""
    title = job["title"].strip().rstrip(".!?")
    outro = job.get("outro")
    if outro is False:
        return []
    body = str(outro or "").strip() or (
        f"And so our story, {title}, comes to its quiet close. "
        "Every place, every name and every hard-won change we have remembered today is a thread "
        "in a much larger tapestry, and by watching, you have helped keep that thread alive. "
        "Carry it with you. Share it with someone who has not heard it yet, and ask what it still has to teach us. "
        "Thank you for spending this time with me.")
    on = PRESENTER_ON and presenter_ready()
    scenes = [Scene(start, body, role="outro" if on else "")]
    sign = Scene(start + 1, SIGN_OFF, hold=3.0, role="outro" if on else "")
    sign.spoken = (SIGN_OFF.replace("poetic-codes.vercel.app", "poetic codes dot vercel dot app")
                   .replace("@PoeticBytes", "Poetic Bytes"))
    scenes.append(sign)
    return scenes


def keywords(text: str, n: int = 6) -> str:
    """Extract the most visually useful words from a scene's narration."""
    raw = re.findall(r"[A-Za-z][A-Za-z'-]{2,}", text)
    words = [w for w in raw
             if w.lower() not in STOP and w.lower() not in ABSTRACT]

    seen, seen_lower = [], set()
    for w in words:
        low = w.lower()
        if low not in seen_lower:
            seen.append(w)
            seen_lower.add(low)

    if not seen:
        return "documentary landscape"

    def rank(w: str) -> tuple:
        low = w.lower()
        visual = 3 if low in VISUAL_BOOST else 0
        proper = 2 if w[0].isupper() else 0
        position = max(0, 8 - seen.index(w))
        return (visual + proper + position // 3, -seen.index(w))

    winners = set(w for w, _ in sorted(((w, rank(w)) for w in seen), key=lambda x: x[1], reverse=True)[:n])
    ordered = [w for w in seen if w in winners]
    return " ".join(ordered)


def _legacy_scene_visual_terms(text: str, limit: int = 5) -> list[str]:
    """Old single-word extractor, kept only as a fallback when no phrase is found."""
    weak = {"signed", "new", "old", "said", "says", "told", "called", "known",
            "began", "ended", "made", "took", "gave", "came", "went", "still",
            "already", "almost", "nearly", "quite", "rather", "really",
            "placing", "marked", "waiting", "waited", "outside", "under", "while"}
    concept_must = set()
    for _name, _rx, _qs, must, _pic in CONCEPTS:
        concept_must |= must

    kw = keywords(text, n=limit + 6)
    candidates = []
    for t in kw.split():
        low = t.lower()
        if len(t) <= 2 or low in ABSTRACT or low in weak:
            continue
        priority = 0
        if low in concept_must:
            priority = 2
        elif low in VISUAL_BOOST:
            priority = 1
        candidates.append((priority, t))

    candidates.sort(key=lambda x: -x[0])
    terms = []
    seen = set()
    for _, t in candidates:
        low = t.lower()
        if low in seen:
            continue
        seen.add(low)
        terms.append(t)
        if len(terms) >= limit:
            break
    return terms

# ---------------------------------------------------------------- narration grounding
# Words that carry no picture even though they are not in STOP/ABSTRACT (moved here from scene_visual_terms).
WEAK_WORDS = set("""signed new old said says told called known began ended made took gave came went still already almost
nearly quite rather really placing marked waiting waited outside under while became become becomes remain remained
remains seemed seems appear appeared""".split())

# Verbs a camera can actually film. They get extra weight because "counting", "harvesting", "wading" are what make a
# picture match a sentence instead of just matching its topic.
ACTION_WORDS = set("""counting count counted harvest harvesting harvested planting planted plowing plough ploughing fishing fished
sailing rowing paddling walking walked marching marched voting voted praying prayed cooking cooked selling sold buying bought
building built repairing repaired digging dug carrying carried queueing queuing crossing wading waded flooded flooding burning
burned dancing danced singing sang studying teaching taught writing signing speaking shouting gathering gathered working worked
driving drove riding rode loading unloading drying weaving sewing washing cleaning sweeping picking pulling pushing lifting
cutting chopping grilling frying boiling stirring serving eating drinking sleeping waiting lining crowding crowded raining
pouring dripping falling collapsing sinking drowning swimming running ran jumping playing reading typing scrolling
paying paid borrowing borrowed lending lent weighing sorting packing arriving departing boarding hauling casting netting
pushing pushed push pulling pulled pull hauling mending fixing welding hammering sawing painting stacking shopping bargaining begging protesting chanting kneeling""".split())

DETS = {"the", "a", "an", "their", "his", "her", "its", "our", "this", "that", "these", "those", "some", "every", "each", "many"}
PREPS = {"in", "on", "at", "of", "with", "along", "across", "near", "by", "from", "into", "through", "under", "over",
         "beside", "behind", "around", "for", "inside", "outside", "beneath", "above", "toward", "towards", "onto", "upon"}
COPULAS = {"was", "were", "is", "are", "been", "being", "became"}   # "the road was flooded" -> "road flooded"
# the Philippines itself is already enforced by the geography filter, so it must never dominate a query or a score
GENERIC_PLACE = {"philippines", "philippine", "filipino", "filipinos", "filipina", "pilipinas", "pinoy", "people", "story"}
# faces we must not search for or generate; portraits are rejected in Library.score
OFFICIAL_BLOCK = {"portrait", "headshot", "mugshot", "selfie", "duterte", "marcos", "aquino", "arroyo", "estrada", "robredo",
                  "glenn", "pansensoy", "junsay"}
# two helper dictionaries for the relaxed pass: "close" visual matches when the exact words have no footage
NEAR = {
    "ballot": "voting election", "ballots": "voting election", "voter": "voting election", "voters": "voting election",
    "election": "voting election", "banknotes": "money cash", "banknote": "money cash", "pesos": "money coins", "peso": "money coins",
    "coins": "money coins", "budget": "calculator money", "taxes": "receipts calculator", "bribe": "cash envelope", "flooded": "flood street",
    "flood": "flood street rain", "typhoon": "storm heavy rain", "storm": "heavy rain", "harvest": "rice field farmer",
    "harvesting": "rice field farmer", "rice": "rice field", "paddy": "rice field", "boat": "fishing boat", "boats": "fishing boat",
    "outrigger": "fishing boat", "fisherman": "fisherman boat", "fishermen": "fisherman boat", "coast": "beach fishing boat",
    "senate": "parliament meeting", "congress": "parliament meeting", "hearing": "conference hall", "court": "courthouse",
    "judge": "gavel courthouse", "hospital": "hospital patient", "clinic": "doctor clinic", "classroom": "students classroom",
    "school": "school children", "students": "students classroom", "uniforms": "students uniform", "jeepney": "jeepney street",
    "tricycle": "tricycle street", "market": "market vendor", "vendor": "street vendor", "church": "church interior",
    "protest": "crowd march", "rally": "crowd march", "factory": "factory workers", "construction": "construction workers",
    "road": "road repair", "bridge": "bridge construction", "airport": "airport departure", "smartphone": "using smartphone",
    "slum": "shanty houses", "poverty": "poor neighborhood", "debt": "calculator receipts", "loan": "calculator receipts",
    "sugarcane": "sugarcane field", "cane": "sugarcane field", "plantation": "sugarcane field", "harbor": "fishing port",
    "port": "harbor ships", "ship": "harbor ships", "ruins": "old stone church", "colonial": "old stone church",
}

_STEMS: dict = {}
_IRREGULAR = {"men": "man", "women": "woman", "children": "child", "people": "person", "fishermen": "fisherman",
              "sold": "sell", "bought": "buy", "built": "build", "dug": "dig", "ran": "run", "drove": "drive", "rode": "ride",
              "went": "go", "paid": "pay", "taught": "teach", "lent": "lend", "sang": "sing", "waded": "wade"}


def stem(word: str) -> str:
    """A tiny stemmer so 'boats' matches 'boat' and 'flooded' matches 'flood' (tags and narration use different forms)."""
    w = word.lower().strip("'’-")
    hit = _STEMS.get(w)
    if hit is not None:
        return hit
    base = _IRREGULAR.get(w)
    if base is None:
        base = w
        if len(w) > 5 and w.endswith("ies"):
            base = w[:-3] + "y"
        elif len(w) > 5 and w.endswith("ing"):
            base = w[:-3]
            if len(base) > 2 and base[-1] == base[-2] and base[-1] not in "lsz":
                base = base[:-1]
        elif len(w) > 4 and w.endswith("ed"):
            base = w[:-2]
            if len(base) > 2 and base[-1] == base[-2] and base[-1] not in "lsz":
                base = base[:-1]
        elif len(w) > 4 and w.endswith("es") and (w[-3] in "sxz" or w[-4:-2] in ("ch", "sh")):
            base = w[:-2]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            base = w[:-1]
    if len(base) > 3 and base.endswith("e"):
        base = base[:-1]
    _STEMS[w] = base
    return base


_CACHE: dict = {}


def _concept_must() -> set:
    if "must" not in _CACHE:
        allw = set()
        for _name, _rx, _qs, must, _pic in CONCEPTS:
            allw |= must
        _CACHE["must"] = allw
    return _CACHE["must"]


def _action_stems() -> set:
    if "act" not in _CACHE:
        _CACHE["act"] = {stem(w) for w in ACTION_WORDS}
    return _CACHE["act"]


def _known_place(low: str) -> bool:
    return low in PH_WORDS or low in FOREIGN_WORDS or any(low in v[1] or low in v[2] for v in COUNTRIES.values())


def word_weight(low: str) -> float:
    """How much a single narration word is worth as a picture clue.
    unknown word 1 | concept word +1 | visual object 3 | filmable action +2.5 | named Philippine place 5 | 'philippines' itself 1"""
    w = 1.0
    if low in VISUAL_BOOST:
        w = 3.0
    if low in _concept_must():
        w += 1.0
    if low in ACTION_WORDS or stem(low) in _action_stems():
        w += 2.5
    if low in PH_WORDS:
        w = max(w, 1.0 if low in GENERIC_PLACE else 5.0)
    elif _known_place(low):
        w = max(w, 3.5)
    return w


def _bridge_ok(seg: list) -> bool:
    """'push their outrigger' is only a phrase if 'push' is a filmable action; 'boats on the coast' (a preposition) always is."""
    prev, joiners = None, []
    for _d, low, c in seg:
        if c:
            if prev is not None and joiners and not any(j in PREPS or j in COPULAS for j in joiners):
                if not (prev in ACTION_WORDS or stem(prev) in _action_stems()):
                    return False
            prev, joiners = low, []
        else:
            joiners.append(low)
    return True


def search_form(phrase: str) -> str:
    """'students in white uniforms' -> 'students white uniforms' (stock libraries like bare nouns)."""
    return " ".join(w for w in phrase.split() if w.lower() not in DETS and w.lower() not in PREPS and w.lower() not in COPULAS)


_TOKEN = re.compile(r"[A-Za-z][A-Za-z'’-]*|[,;:()—–]")
_MULT = {1: 0.75, 2: 1.25, 3: 1.45}


def visual_phrases(text: str, limit: int = 6, with_scores: bool = False) -> list:
    """Pull short, filmable noun/verb phrases straight out of the narration.

    'outrigger boats on the coast', 'hands counting pesos', 'students in white uniforms', 'flooded provincial road'.
    How it works (no NLP library needed):
      1. split into sentences, then tokens; commas/colons/dashes end a phrase;
      2. a run of content words (not STOP / ABSTRACT / WEAK, not a person's name) is searched for phrases;
      3. one 'in/on/of/with/...' (+ optional 'the') may bridge two words, so 'boats on the coast' stays together;
      4. every 1-3 word window of the run is scored: sum of word_weight() x a length bonus (2-3 words is the sweet spot);
         it must end on a concrete word, so 'market fills' or 'push their' can never be a phrase;
      5. phrases whose words are all contained in a stronger phrase are dropped.
    """
    cands: dict = {}
    sents = [x for x in re.split(r"(?<=[.!?…])\s+", text) if x.strip()]
    for si, sent in enumerate(sents):
        toks = _TOKEN.findall(sent)
        runs: list = []
        run: list = []
        pend: list = []

        def end():
            if any(c for _d, _l, c in run):
                runs.append(list(run))
            run.clear()
            pend.clear()

        for i, t in enumerate(toks):
            low = t.lower().replace("’", "'")
            if len(t) == 1 and not t.isalpha():
                end()
                continue
            if low in DETS or low in PREPS or low in COPULAS:
                if run and len(pend) < 2:
                    pend.append(low)
                continue
            ok = (len(low) > 2 and "'" not in low and low not in STOP and low not in ABSTRACT
                  and low not in WEAK_WORDS and low not in OFFICIAL_BLOCK and low not in OFFICIAL_WORDS)
            if ok and t[0].isupper() and i > 0 and not _known_place(low):
                ok = False                      # a person's or organisation's name cannot be searched as a picture
            if not ok:
                end()
                continue
            if run and pend:
                run.extend((p, p, False) for p in pend)
            pend.clear()
            disp = t if (t[0].isupper() and i > 0) else t.lower()
            run.append((disp, low, True))
        end()

        for r in runs:
            cidx = [k for k, (_d, _l, c) in enumerate(r) if c]
            for a in range(len(cidx)):
                for n in (1, 2, 3):
                    if a + n > len(cidx):
                        break
                    seg = r[cidx[a]: cidx[a + n - 1] + 1]
                    lows = [l for _d, l, c in seg if c]
                    sts = [stem(l) for l in lows]
                    if len(set(sts)) < len(sts):
                        continue                         # "ballot ... ballot box" -> keep just "ballot box"
                    if not _bridge_ok(seg):
                        continue
                    ws = [word_weight(l) for l in lows]
                    inner_joiner = any(not c for _d, _l, c in seg)
                    # a phrase must END on a concrete word; it may START on a modifier only as "adjective + noun"
                    adjective_noun = n == 2 and not inner_joiner and ws[0] < 2.0 and ws[1] >= 3.0
                    if n == 1:
                        if ws[0] < 3.0:
                            continue                     # a single vague word is not a picture
                    elif ws[-1] < 2.0 or not (ws[0] >= 2.0 or adjective_noun):
                        continue
                    score = sum(ws) * _MULT[n] + (0.6 if si == 0 else 0.0)
                    disp = " ".join(d for d, _l, _c in seg)
                    key = " ".join(sts)
                    old = cands.get(key)
                    if old is None:
                        cands[key] = [score, disp, lows]
                    else:
                        old[0] = max(old[0], score) + 0.5      # said twice: it matters

    ordered = sorted(cands.values(), key=lambda x: -x[0])
    kept: list = []
    for score, disp, lows in ordered:
        st = {stem(l) for l in lows}
        if any(st <= {stem(l) for l in k[2]} for k in kept):
            continue
        kept.append([score, disp, lows])
        if len(kept) >= limit:
            break
    return [(k[1], round(k[0], 2)) if with_scores else k[1] for k in kept]


def scene_visual_terms(text: str, limit: int = 5, phrases: list | None = None) -> list[str]:
    """Single concrete words for the scene, taken from its best phrases (kept for local_ and old callers)."""
    phrases = phrases if phrases is not None else visual_phrases(text, 6)
    scored: dict = {}
    for rank, p in enumerate(phrases):
        disc = 1.0 / (1.0 + 0.15 * rank)
        for w in search_form(p).split():
            low = w.lower()
            if low in GENERIC_PLACE:
                continue
            wt = word_weight(low) * disc
            if low not in scored or wt > scored[low][0]:
                scored[low] = (wt, w)
    terms = [w for _wt, w in sorted(scored.values(), key=lambda x: -x[0])][:limit]
    return terms          # no filmable phrase (an abstract sentence): the concept alone picks the picture


# ---------------------------------------------------------------- what to show
def _c(name, triggers, queries, must, picture):
    return (name, re.compile(r"\b(?:" + triggers + r")\b", re.I), queries.split("|"), set(must.split()), picture)


CONCEPTS = [
    _c("transport", r"tricycles?|jeepneys?|commut\w*|traffic|buses|bus|motorcycles?|transport\w*|fare",
       "tricycle|jeepney|rickshaw|street traffic asia", "tricycle jeepney rickshaw traffic commute motorcycle bus",
       "tricycles and jeepneys on a wet provincial street"),
    _c("vendor", r"vendors?|markets?|tomatoes|onions|sachets?|stalls?|sari-sari|sells?|selling|prices?",
       "street market vendor|vegetable market asia|market stall", "market vendor stall vegetables bazaar",
       "a street vendor arranging vegetables at a small roadside stall"),
    _c("farm", r"farms?|farmers?|rice|paddy|harvest\w*|crops?|agricultur\w*|tenants?|landowners?|coconuts?|copra|carabaos?",
       "rice field farmer|rice harvest|coconut farm", "rice farm farmer harvest paddy field agriculture coconut",
       "farmers working in a green rice field"),
    _c("fishing", r"fish\w*|boats?|coast\w*|seas?", "fisherman boat|fishing village", "fisherman fishing boat fish",
       "fishermen and small outrigger boats on a calm coast"),
    _c("vote", r"vot\w+|elect\w+|ballots?|campaigns?|candidates?|polls?",
       "ballot box voting|election vote|voting hand", "vote voting ballot election elections",
       "a hand placing a ballot into a ballot box"),
    _c("lawmaking", r"senat\w+|congress\w*|impeach\w*|legislat\w+|hearings?|committees?|parliament|lawmakers?",
       "parliament meeting|conference hall officials|government building", "parliament congress senate government assembly meeting conference",
       "an empty legislative session hall with rows of desks and microphones"),
    _c("power", r"politic\w+|dynast\w+|governors?|mayors?|officials?|president\w*|elites?|clans?|famil(?:y|ies) controll\w+|power\w*",
       "government building|officials meeting|politician speech podium", "government politics politician podium speech capitol parliament meeting officials",
       "a provincial capitol building with flags in front"),
    _c("justice", r"courts?|judges?|justice|lawsuits?|filings?|trials?|legal|laws?|accountab\w+|prosecut\w+|ombudsman",
       "courthouse justice|judge gavel|law books", "court courthouse justice law judge gavel lawyer",
       "a judge's gavel resting beside law books"),
    _c("money", r"money|cash|pesos?|budgets?|funds?|brib\w+|corrupt\w+|taxes|tax|ayuda|assistance|salar\w+|wages?|earnings?",
       "counting money|cash banknotes hands|philippine peso", "money cash banknote banknotes peso currency counting",
       "hands counting worn banknotes on a wooden table"),
    _c("debt", r"debts?|loans?|borrow\w*|owes?|lenders?|bills?|expenses?",
       "paying bills|counting coins|calculator receipts", "bills coins calculator receipt debt money finance",
       "a table with coins, receipts and a small calculator"),
    _c("construction", r"roads?|bridges?|contractors?|construction|infrastructure|projects?|flood control|buildings?",
       "road construction|construction workers|bridge construction", "construction road bridge workers building excavator",
       "workers repairing a provincial road with heavy equipment"),
    _c("poverty", r"poverty|poor\w*|hungry|hunger|slums?|struggl\w+|surviv\w+|inequality",
       "slum poverty|poor neighborhood asia|shanty houses", "slum poverty poor shanty homeless hunger",
       "a crowded low-income neighborhood of tin-roofed houses"),
    _c("food", r"food|meals?|eat\w*|table|kitchen|cook\w*",
       "cooking rice kitchen|family meal asia|simple food", "food meal rice cooking kitchen eating",
       "a pot of rice cooking in a simple home kitchen"),
    _c("health", r"medicines?|hospitals?|sick\w*|illness|doctors?|clinics?|health\w*|nurses?",
       "hospital patient|pharmacy medicine|clinic doctor", "hospital medicine pharmacy doctor clinic patient health nurse",
       "a modest public clinic waiting area"),
    _c("electricity", r"electric\w*|power bills?|blackouts?|brownouts?",
       "power lines|electric post wires|light bulb night", "electricity power wires lines bulb electric",
       "tangled electric wires on posts above a street at dusk"),
    _c("education", r"students?|schools?|teachers?|classrooms?|educat\w+|universit\w+|graduat\w+",
       "students classroom asia|school children|students uniform", "student students school classroom education teacher pupils",
       "students in white uniforms walking to school"),
    _c("work", r"workers?|jobs?|employ\w+|labou?r\w*|factor(?:y|ies)|gates?|shifts?",
       "factory workers|construction worker asia|workers going to work", "worker workers factory labor job industry",
       "workers waiting outside a factory gate in the morning"),
    _c("migration", r"ofws?|abroad|overseas|migra\w+|remittances?|airports?",
       "airport departure|airplane passengers|suitcase travel", "airport departure airplane passenger luggage travel",
       "travellers with luggage at an airport departure hall"),
    _c("media", r"social media|facebook|posts?|news\w*|televis\w+|radio|journalis\w+|media|disinformation|propaganda|screens?",
       "using smartphone|watching television news|press conference microphones", "smartphone phone television news press journalist microphone media",
       "a person reading news on a smartphone"),
    _c("protest", r"protests?|rall(?:y|ies)|marche?s?|demonstrat\w+|activis\w+|reforms?|movements?",
       "protest march|crowd demonstration", "protest demonstration rally march crowd activist",
       "a peaceful crowd marching with blank placards"),
    _c("fear", r"fear\w*|violence|threat\w*|guns?|killings?|police|soldiers?|intimidat\w+|silence",
       "police patrol|dark alley night|worried person", "police patrol night dark worried fear soldier",
       "a dim empty street at night lit by a single lamp"),
    _c("disaster", r"typhoons?|floods?|storms?|disasters?|earthquakes?|calamit\w+|rains?",
       "flood street|typhoon storm|heavy rain", "flood typhoon storm rain disaster",
       "heavy rain flooding a village street"),
    _c("faith", r"church\w*|pray\w*|faith|god|priests?|mosques?|religio\w+",
       "church interior|people praying|candles church", "church pray prayer praying candle mosque religion",
       "candles burning inside a quiet church"),
    _c("heritage", r"colonial|spanish|conquest|ancient|ruins?|fort(?:ress)?|cathedral|heritage|pre-?colonial|kingdoms?|empire|sultanate",
       "old stone church philippines|spanish colonial church|ancient ruins stone", "church old stone ruins fort cathedral heritage colonial historic ancient",
       "an old stone church with weathered walls"),
    _c("sugar", r"sugar\w*|cane|plantation|haciend\w+|mills?",
       "sugarcane field|sugar cane harvest|sugar mill", "sugar sugarcane cane field plantation harvest mill",
       "sugarcane stalks swaying in a field at golden hour"),
    _c("trade", r"trade\w*|trading|traders?|ports?|harbou?rs?|ships?|cargo|merchants?|barter|salt|spices?|exports?|imports?",
       "harbor ships cargo|fishing port|market goods trade", "port harbor ship ships cargo trade boat dock merchant",
       "cargo boats moored at a small harbor"),
    _c("home", r"mothers?|fathers?|child\w*|famil(?:y|ies)|homes?|houses?|households?|parents?|sons?|daughters?",
       "asian family home|mother child asia|village house", "family mother child children home house parents",
       "a mother and child outside a modest wooden house"),
    _c("city", r"manila|cit(?:y|ies)|urban|capital|streets?|towns?",
       "manila|philippines city|asian city street", "manila city street urban skyline philippines",
       "a busy Philippine city street seen from above"),
    _c("village", r"villages?|barangays?|provinces?|provincial|rural|countryside|mountains?|islands?",
       "philippines village|rural asia village|philippines landscape", "village rural countryside province philippines island landscape",
       "a quiet rural village among coconut palms"),
    _c("nation", r"philippines|filipinos?|nation\w*|countr(?:y|ies)|society|people|democracy|history|future",
       "philippines flag|philippines people|crowd walking asia", "philippines flag filipino crowd people manila",
       "a Philippine flag moving in the wind above a town"),
]
BY_NAME = {c[0]: c for c in CONCEPTS}
DEFAULT_ROTATION = ("nation", "village", "city", "vendor")
PH_WORDS = set("""philippines philippine filipino filipinos filipina pilipinas pinoy manila quezon makati taguig pasig
cebu cebuano davao iloilo bacolod negros panay cagayan zamboanga sibugay dipolog pagadian palawan luzon visayas
mindanao baguio tarlac pampanga bulacan cavite laguna batangas rizal pangasinan ilocos vigan bicol albay legazpi
leyte samar tacloban bohol siquijor dumaguete boracay aklan siargao surigao butuan cotabato marawi iligan mindoro
marinduque romblon masbate catanduanes ifugao banaue benguet bukidnon camiguin batanes jeepney jeepneys""".split())
FOREIGN_WORDS = set("""africa african kenya nigeria ghana uganda tanzania ethiopia egypt morocco senegal europe european
england britain london france paris germany berlin italy rome spain madrid poland russia ukraine greece turkey usa
america american canada mexico brazil peru colombia india indian pakistan bangladesh nepal china chinese japan japanese
korea korean thailand bangkok vietnam hanoi cambodia laos myanmar indonesia bali jakarta malaysia singapore dubai
arab australia""".split())
OFFICIAL_WORDS = set("""president senator mayor governor congressman congresswoman secretary representative portrait
duterte marcos aquino arroyo estrada robredo""".split())
NOT_PICTURES = set("""map maps logo seal chart diagram flagmap coat poster stamp signature screenshot locator""".split())
REJECT_TAGS = {"animation", "animated", "3d", "render", "cartoon", "greenscreen", "chroma", "christmas", "intro",
               "template", "particles", "abstract", "europe", "usa", "america", "london", "paris", "snow", "winter"}

# Money on screen is Philippine money: pesos and centavo coins, never dollars, euros or other currencies (PESO_ONLY=0 turns this off)
PESO_ONLY = os.environ.get("PESO_ONLY", "1") != "0"

# ---- historical mode: a job with "era" (or ERA=...) is a story set in the past, so modern pictures are refused ----
ERA_BAD = set("""car cars truck trucks bus buses jeepney tricycle motorcycle motorbike phone smartphone iphone laptop computer
    city skyline building buildings traffic concrete plastic mall airport airplane aircraft aeroplane helicopter electric neon
    supermarket modern urban office cctv drone highway tourist tourists resort hotel restaurant cafe screen television tv
    solar turbine factory skyscraper bridge asphalt""".split())
ERA_GOOD = set("""philippines philippine filipino visayan visayas pre-colonial precolonial boxer codex balangay butuan agusan
    manunggul historic historical antique ancient traditional museum manuscript engraving painting illustration artifact artefact
    sketch lithograph print archaeological heritage replica indigenous barangay datu babaylan junk ming porcelain""".split())
ERA_TOPICS = [   # narration word -> searches that find real period art, artifacts and traditional crafts on Wikimedia Commons
    (r"\b(salt|brine|saltmaker\w*)\b", ["salt making traditional boiling seawater clay pot", "traditional salt production historic"]),
    (r"\b(ship|ships|junk|wreck\w*|sail\w*|boat|boats|vessel|reef|fleet|ports?)\b", ["balangay boat Philippines", "Chinese junk ship painting historic", "traditional wooden outrigger boat sailing"]),
    (r"\b(porcelain|ceramics?|jars?|pottery|pots?)\b", ["Chinese porcelain trade ceramics Philippines museum", "Ming dynasty porcelain export"]),
    (r"\b(gold|jewelry|ornaments?|brass)\b", ["Philippine gold artifacts Butuan", "Golden Tara Agusan"]),
    (r"\b(datus?|barangay|chiefs?|timawa|alipin|nobles?|aristocra\w*)\b", ["Boxer Codex Visayan", "Boxer Codex Philippines illustration"]),
    (r"\b(babaylan|healers?|rituals?|spirits?|sacred|ancestors?|burial|bones|shrines?)\b", ["babaylan Philippines", "Manunggul jar burial", "Philippine burial jar"]),
    (r"\b(iron|mines?|ore|smiths?|forge)\b", ["traditional blacksmith forge Philippines", "kampilan sword Philippines"]),
    (r"\b(warriors?|raiders?|spears?|swords?|mangayaw|battle|weapons?)\b", ["kampilan sword Philippines", "Visayan warriors Boxer Codex"]),
    (r"\b(rice|roots?|cloth|weaving|woven|loom|cotton|beeswax|betel)\b", ["traditional weaving loom Philippines", "Ifugao rice terraces"]),
    (r"\b(mangrove\w*|rivers?|jungle|uplands?|mountains?|forest)\b", ["mangrove forest river", "Philippine rainforest river"]),
    (r"\b(market|merchants?|traders?|trading|warehouses?|bargain\w*|goods)\b", ["Boxer Codex", "historic trading port painting Southeast Asia"]),
    (r"\b(women|woman|daughter|mother)\b", ["Boxer Codex Visayan woman", "traditional Philippine woman weaving"]),
]
MONEY_RX = re.compile(r"\b(money|cash|pesos?|centavos?|coins?|banknotes?|bills?|change|savings?|wages?|salary|salaries|income|payday|credit|"
                      r"debt|utang|price|prices|afford\w*|budget|remittances?|loan|loans|paid|pay|buy|buying|sell|selling|cost|costs)\b", re.I)
MONEY_HARD_RX = re.compile(r"\b(money|cash|pesos?|centavos?|coins?|banknotes?|bills|change|savings?|wages?|salary|income|payday|remittances?)\b", re.I)
FOREIGN_CURRENCY = {"dollar", "dollars", "usd", "euro", "euros", "eur", "yen", "yuan", "pound", "pounds", "sterling", "rupee", "rupees",
                    "baht", "ringgit", "rupiah", "won", "bitcoin", "crypto", "cryptocurrency", "btc", "forex", "stocks", "stock", "trading"}


def is_money(text: str) -> bool:
    return PESO_ONLY and bool(MONEY_HARD_RX.search(text or ""))


# ------------------------------------------------------------------ PyTorch: does the picture really show the words? ----
# With CLIP_MATCH=1 (and torch + transformers installed) every stock photo or clip is compared with the scene's sentence by a
# CLIP model; pictures that do not look like the words are skipped. Without PyTorch nothing changes. CLIP_MIN is the lowest
# similarity accepted (typical good matches are 0.24-0.32, poor ones below 0.20); every score is printed so it can be tuned.
CLIP_MATCH = os.environ.get("CLIP_MATCH", "0") == "1"
CLIP_MIN = float(os.environ.get("CLIP_MIN", "0.20"))
CLIP_MODEL = os.environ.get("CLIP_MODEL", "openai/clip-vit-base-patch32")
_CLIP: dict = {}


def clip_score(path, kind: str, text: str, tmp: Path):
    """Cosine similarity between the picture (a video is judged by its middle frame) and the text; None if PyTorch is unavailable."""
    if not CLIP_MATCH:
        return None
    try:
        if "m" not in _CLIP:
            import torch
            from transformers import CLIPModel, CLIPProcessor
            torch.set_num_threads(max(1, os.cpu_count() or 2))
            _CLIP["torch"] = torch
            _CLIP["m"] = CLIPModel.from_pretrained(CLIP_MODEL).eval()
            _CLIP["p"] = CLIPProcessor.from_pretrained(CLIP_MODEL)
        torch = _CLIP["torch"]
        src = Path(path)
        if kind == "video":
            frame = Path(tmp) / f"clipframe_{os.getpid()}_{threading.get_ident()}.jpg"
            mid = max(0.0, duration_of(src) / 2)
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{mid:.2f}", "-i", str(src), "-frames:v", "1", str(frame)],
                           check=True, capture_output=True)
            src = frame
        with Image.open(src) as im:
            img = im.convert("RGB")
        inputs = _CLIP["p"](text=[text], images=img, return_tensors="pt", padding=True, truncation=True, max_length=77)
        with torch.no_grad():
            out = _CLIP["m"](**inputs)
        a, b = out.image_embeds, out.text_embeds
        sim = float((a / a.norm(dim=-1, keepdim=True) * (b / b.norm(dim=-1, keepdim=True))).sum())
        if kind == "video":
            src.unlink(missing_ok=True)
        return sim
    except Exception as e:                      # fail open: a broken PyTorch must never stop the video
        if not _CLIP.get("warned"):
            print(f"WARNING: CLIP matching is off ({str(e)[:160]})", flush=True)
            _CLIP["warned"] = True
        _CLIP["m"] = None
        return None


# ------------------------------------------------------------ optional AI visual agent (off unless AGENT_ENABLED=1) -------------
# An OpenAI-compatible chat model reads each scene's narration once and suggests 2-3 stock-footage searches and one picture prompt.
# Works with any provider that speaks the OpenAI chat format (set AGENT_BASE_URL and AGENT_MODEL). The key is only read from the
# environment (AGENT_API_KEY) and is never printed. Any failure is ignored and the scene simply uses the normal searches.
AGENT_ENABLED = os.environ.get("AGENT_ENABLED", "0") == "1"
AGENT_API_KEY = os.environ.get("AGENT_API_KEY", "").strip()
AGENT_BASE = os.environ.get("AGENT_BASE_URL", "https://api.openai.com/v1").rstrip("/")
AGENT_MODEL = os.environ.get("AGENT_MODEL", "gpt-4o-mini").strip()
AGENT_BATCH = max(1, int(os.environ.get("AGENT_BATCH", "8")))


def run_visual_agent(scenes, place: str, log) -> None:
    if not (AGENT_ENABLED and AGENT_API_KEY):
        return
    todo = [s for s in scenes if not s.role]
    done = 0
    for i in range(0, len(todo), AGENT_BATCH):
        batch = todo[i:i + AGENT_BATCH]
        listing = "\n".join(f"{n + 1}. {s.text[:400]}" for n, s in enumerate(batch))
        sys_msg = ("You choose pictures for a documentary. For each numbered narration passage return 2 or 3 SHORT stock-footage "
                   "search queries (2-4 plain words each, things a camera can film, no abstract words) and one image prompt of one "
                   f"sentence. The story is set in {place or 'the Philippines'}. Money shown must be Philippine pesos. "
                   "No famous people, no text in pictures. Reply with JSON only: "
                   '[{"n":1,"queries":["..",".."],"prompt":".."}, ...]')
        try:
            r = requests.post(f"{AGENT_BASE}/chat/completions", timeout=60,
                              headers={"Authorization": f"Bearer {AGENT_API_KEY}", "Content-Type": "application/json"},
                              json={"model": AGENT_MODEL, "temperature": 0.3,
                                    "messages": [{"role": "system", "content": sys_msg}, {"role": "user", "content": listing}]})
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"]
            m = re.search(r"\[.*\]", text, re.S)
            for item in json.loads(m.group(0)):
                s = batch[int(item["n"]) - 1]
                s.agent_queries = [str(q).strip()[:60] for q in item.get("queries", []) if str(q).strip()][:3]
                s.agent_prompt = str(item.get("prompt", "")).strip()[:300]
                done += 1
        except Exception as e:
            log(f"Visual agent skipped a batch ({type(e).__name__})")
    log(f"Visual agent helped with {done} of {len(todo)} scenes")


COUNTRIES = {
    "vietnam": ("Vietnam", {"vietnam", "vietnamese", "hanoi", "saigon"},
                {"vietnam", "vietnamese", "hanoi", "saigon", "halong", "danang", "hue", "mekong"}),
    "indonesia": ("Indonesia", {"indonesia", "indonesian", "jakarta", "suharto", "sulawesi", "java"},
                  {"indonesia", "indonesian", "jakarta", "java", "javanese", "sulawesi", "bali", "sumatra",
                   "surabaya", "bandung", "borneo"}),
    "malaysia": ("Malaysia", {"malaysia", "malaysian", "kuala", "penang"},
                 {"malaysia", "malaysian", "kuala", "lumpur", "penang", "johor", "selangor", "malacca"}),
    "thailand": ("Thailand", {"thailand", "thai", "bangkok"}, {"thailand", "thai", "bangkok", "phuket", "chiang"}),
    "singapore": ("Singapore", {"singapore"}, {"singapore"}),
    "china": ("China", {"china", "chinese", "beijing", "shanghai"}, {"china", "chinese", "beijing", "shanghai"}),
    "japan": ("Japan", {"japan", "japanese", "tokyo"}, {"japan", "japanese", "tokyo", "osaka", "kyoto"}),
    "korea": ("Korea", {"korea", "korean", "seoul"}, {"korea", "korean", "seoul"}),
}


def abroad_of(text: str, before: str = "") -> str:
    words = re.findall(r"[a-z]+", text.lower())
    if any(w in PH_WORDS for w in words):
        return ""
    named = {key: sum(w in said for w in words) for key, (_n, said, _t) in COUNTRIES.items()}
    named = {k: n for k, n in named.items() if n}
    if len(named) == 1:
        key, n = next(iter(named.items()))
        if n >= 2 or any(w in COUNTRIES[key][1] for w in words[:8]):
            return key
    return before


def tag_words(*parts) -> set[str]:
    return set(w for w in re.split(r"[\W_\d]+", _meta_blob(*parts)) if w)


def match_score(tags: set[str], must: set[str], place: set[str] = frozenset()) -> int:
    if tags & REJECT_TAGS:
        return 0
    hits = len(tags & must)
    return hits * 10 + (6 if tags & place else 0) if hits else 0


def is_philippine_story(place: str) -> bool:
    words = tag_words(place)
    return not words or bool(words & PH_WORDS)


def local_score(tags: set[str], must: set[str]) -> int:
    if not tags & PH_WORDS or tags & FOREIGN_WORDS or tags & REJECT_TAGS:
        return 0
    hits = len(tags & (must - PH_WORDS - {"people", "crowd"}))
    if not hits and must & PH_WORDS:
        hits = 1
    return hits * 10 + 1 if hits else 0


def abroad_score(tags: set[str], must: set[str], country: str) -> int:
    own = COUNTRIES[country][2]
    if not tags & own or tags & PH_WORDS or tags & REJECT_TAGS:
        return 0
    if tags & (FOREIGN_WORDS - own):
        return 0
    hits = len(tags & (must - {"people", "crowd"})) or 1
    return hits * 10 + 1


def free_license(name: str) -> bool:
    words = re.sub(r"[-_]+", " ", name.lower()).split()
    text = " ".join(words)
    allowed = text.startswith(("cc0", "cc 0", "public domain", "cc by")) or words[:1] == ["pd"]
    return allowed and not {"nc", "nd", "noncommercial", "noderivs", "noderivatives"} & set(words)


def local_file_for(stem: str, index: int) -> bool:
    return bool(re.fullmatch(rf"(?:scene|clip)?[_\-\s]?0*{index + 1}", stem, re.I))


def plan_visuals(scenes: list) -> None:
    recent: list[str] = []
    last = ""
    for s in scenes:
        if s.role:
            s.concept = last or DEFAULT_ROTATION[s.index % len(DEFAULT_ROTATION)]
            continue
        found = []
        half = s.text[: max(40, len(s.text) // 2)]
        for order, (name, rx, *_rest) in enumerate(CONCEPTS):
            hits = len(rx.findall(s.text))
            if hits:
                early = 1 if rx.search(half) else 0
                weight = hits * (1 if name in ("nation", "city", "village", "home", "power") else 2) + early
                found.append((-weight, order, name))
        ranked = sorted(found)
        names = [n for _, _, n in ranked]
        pick = names[0] if names else ""
        if pick and pick in recent[-2:]:
            # The concept now only labels the scene; the narration phrases choose the picture. So repeat the best concept
            # unless a different one is almost as strong (60%+), instead of forcing a weaker, less accurate concept.
            top = -ranked[0][0]
            alt = next((n for w, _o, n in ranked[1:] if n not in recent[-2:] and -w >= 0.6 * top), "")
            pick = alt or pick
        if not pick:
            pick = last or DEFAULT_ROTATION[s.index % len(DEFAULT_ROTATION)]
        s.concept = pick
        s.abroad = abroad_of(s.text, scenes[s.index - 1].abroad if s.index else "")
        s.extra = [n for n in names if n != pick][:2]
        scored = visual_phrases(s.text, 6, with_scores=True)
        s.phrases = [p for p, _sc in scored]
        s.specificity = sum(sc for _p, sc in scored[:2])
        s.visual_terms = scene_visual_terms(s.text, limit=6, phrases=s.phrases)
        recent.append(pick)
        last = pick


def apply_visual_map(scenes: list, vmap: list, log=print) -> None:
    """v4b: a job may carry "visual_map": [{"match": "regex", "queries": ["dry riverbed", ...], "prompt": "one sentence",
    "avoid": ["soldier", ...]}, ...]. For every scene whose narration matches, those hand-picked searches are tried FIRST
    (up to 4, from the first matching entries), and they also count as the words the picture must match."""
    if not vmap:
        return
    rules = []
    for item in vmap:
        try:
            rx = re.compile(str(item.get("match") or ""), re.I)
        except (re.error, AttributeError):
            continue
        qs = [str(q).strip() for q in (item.get("queries") or []) if str(q).strip()]
        if qs or item.get("prompt"):
            rules.append((rx, qs, str(item.get("prompt") or "").strip(), [str(a).lower() for a in (item.get("avoid") or [])]))
    hit = 0
    for sc in scenes:
        if sc.role:
            continue
        qs, prompt, avoid = [], "", []
        for rx, q, pr, av in rules:
            if rx.search(sc.text):
                qs += [x for x in q if x not in qs]
                prompt = prompt or pr
                avoid += [a for a in av if a not in avoid]
        if qs or prompt:
            sc.map_queries, sc.map_prompt, sc.map_avoid = qs[:4], prompt, avoid
            hit += 1
    log(f"Visual map: {hit} of {sum(1 for x in scenes if not x.role)} scenes have hand-picked searches")


# ---------------------------------------------------------------- narration
def synth(scene: Scene, cfg: Settings, tmp: Path, log) -> None:
    wav = tmp / f"a{scene.index:04d}.wav"
    say = pronounce(scene.spoken or scene.text)
    if cfg.tts == "silent":
        secs = max(1.2, len(say.split()) / 2.6)
        run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=mono", "-t", f"{secs:.3f}",
             "-c:a", "pcm_s16le", wav], "Making silence")
    elif cfg.tts == "espeak":
        raw = tmp / f"a{scene.index:04d}.es.wav"
        run(["espeak-ng", "-s", "155", "-w", raw, "--", say], "Narration (espeak)")
        run(["ffmpeg", "-y", "-v", "error", "-i", raw, "-ar", RATE, "-ac", "1", "-c:a", "pcm_s16le", wav], "Converting voice")
    else:
        mp3 = tmp / f"a{scene.index:04d}.mp3"

        def speak():
            import edge_tts
            wait = _TTS_GATE[0] - time.time()
            if wait > 0:
                time.sleep(wait)
            time.sleep(TTS_PAUSE + random.random() * 0.2)
            mp3.unlink(missing_ok=True)

            async def go():
                await asyncio.wait_for(edge_tts.Communicate(say, cfg.voice, rate=cfg.rate).save(str(mp3)), 90)
            asyncio.run(go())
            if not mp3.is_file() or mp3.stat().st_size < 500:
                raise RuntimeError("the voice service returned no audio")

        failure = None
        for attempt in range(1, TTS_ATTEMPTS + 1):
            try:
                speak()
                failure = None
                break
            except ImportError:
                raise
            except Exception as e:
                failure = e
                delay = min(60.0, TTS_BACKOFF * 2 ** (attempt - 1)) + random.random()
                _TTS_GATE[0] = max(_TTS_GATE[0], time.time() + delay)   # the service is throttling us: all voices pause together
                if attempt < TTS_ATTEMPTS:
                    log(f"Narration: scene {scene.index + 1} try {attempt}/{TTS_ATTEMPTS} failed ({_short(e)[:60]}); all voices pause {delay:.0f}s")
        if failure is not None:
            raise AppError(f"Narration failed on scene {scene.index + 1}: {_short(failure)}",
                           "The free voice service kept refusing. Run again later, or lower TTS_WORKERS to 1, or use --tts espeak.")
        run(["ffmpeg", "-y", "-v", "error", "-i", mp3, "-ar", RATE, "-ac", "1", "-c:a", "pcm_s16le", wav], "Converting voice")
    secs = duration_of(wav) + 0.35 + scene.hold
    scene.frames = max(int(math.ceil(secs * cfg.fps)), cfg.fps)
    exact = tmp / f"a{scene.index:04d}.fit.wav"
    samples = round(scene.frames * RATE / cfg.fps)
    run(["ffmpeg", "-y", "-v", "error", "-i", wav, "-af", f"apad=whole_len={samples},atrim=end_sample={samples}",
         "-c:a", "pcm_s16le", exact], "Timing voice")
    scene.audio = exact


# ---------------------------------------------------------------- moving pictures
def _meta_blob(*parts) -> str:
    chunks = []
    for p in parts:
        if not p:
            continue
        if isinstance(p, (list, tuple)):
            chunks.append(" ".join(str(x) for x in p))
        else:
            chunks.append(str(p))
    return " ".join(chunks).lower()


# ---------------------------------------------------------------- repeat protection
def picture_hash(path: Path, kind: str, tmp: Path) -> int | None:
    """A 64-bit 'difference hash': two files that LOOK alike (re-uploads, same shoot, other size) differ by only a few bits."""
    try:
        src = path
        if kind == "video":
            dur = duration_of(path)
            frame = tmp / f"fp_{path.stem}.jpg"
            run(["ffmpeg", "-y", "-v", "error", "-ss", f"{min(1.5, dur / 2):.2f}", "-i", path, "-frames:v", "1",
                 "-vf", "scale=96:-2", frame], "Fingerprint", timeout=60)
            src = frame
        with Image.open(src) as im:
            im.draft("L", (200, 200))
            px = list(ImageOps.exif_transpose(im).convert("L").resize((9, 8), Image.LANCZOS).getdata())
        bits = 0
        for r in range(8):
            for c in range(8):
                bits = (bits << 1) | (px[r * 9 + c] > px[r * 9 + c + 1])
        return bits
    except Exception:
        return None


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def aesthetic(path: Path, kind: str, tmp: Path) -> float | None:
    """A cheap 0..1 'does this look like a good shot' score from the picture alone (no model needed):
    sharpness, exposure, contrast, and clutter (too many edges everywhere = a busy snapshot, not a composed shot)."""
    try:
        src = Path(path)
        if kind == "video":
            frame = Path(tmp) / f"aes_{os.getpid()}_{threading.get_ident()}.jpg"
            mid = max(0.0, duration_of(src) / 2)
            run(["ffmpeg", "-y", "-v", "error", "-ss", f"{mid:.2f}", "-i", src, "-frames:v", "1", "-vf", "scale=320:-2", frame],
                "Judging a clip", timeout=60)
            src = frame
        with Image.open(src) as im:
            im.draft("L", (400, 400))
            g = ImageOps.exif_transpose(im).convert("L")
        if kind == "video":
            Path(src).unlink(missing_ok=True)
        ar = g.width / max(1, g.height)
        g = g.resize((200, max(1, round(200 / ar))), Image.LANCZOS)
        px = list(g.getdata())
        n = len(px)
        mean = sum(px) / n
        sd = math.sqrt(sum((v - mean) ** 2 for v in px) / n)
        edges = list(g.filter(ImageFilter.FIND_EDGES).getdata())
        em = sum(edges) / n
        busy = sum(1 for v in edges if v > 40) / n
        sharp = min(1.0, em / 12.0)
        expo = max(0.0, 1.0 - abs(mean - 118) / 118)
        contrast = min(1.0, sd / 55.0)
        score = 0.40 * sharp + 0.25 * expo + 0.25 * contrast + 0.10 * (1.0 if ar >= 1.2 else 0.6)
        return max(0.0, min(1.0, score - max(0.0, busy - 0.30)))
    except Exception:
        return None


def focus_of(im: Image.Image) -> tuple[float, float]:
    """Where the subject probably is: the centre of edge energy, kept near the middle so nothing is cut off badly."""
    try:
        g = im.convert("L").resize((64, 36), Image.BILINEAR)
        e = list(g.filter(ImageFilter.FIND_EDGES).getdata())
        tot = sum(e)
        if tot < 200:
            return 0.5, 0.5
        cx = sum((i % 64) * v for i, v in enumerate(e)) / tot / 63
        cy = sum((i // 64) * v for i, v in enumerate(e)) / tot / 35
        return 0.5 + max(-0.18, min(0.18, (cx - 0.5) * 0.7)), 0.5 + max(-0.12, min(0.12, (cy - 0.5) * 0.7))
    except Exception:
        return 0.5, 0.5


# Six different framings, used when a picture has to be shown again: (how far right, how far down) the 72% window sits.
VARIANT_CROPS = [(0.0, 0.0), (1.0, 1.0), (0.5, 0.0), (1.0, 0.0), (0.0, 1.0), (0.5, 1.0)]
VARIANT_SIZE = 0.72
VARIANT_SIZES = (0.78, 0.60, 0.70, 0.54, 0.66, 0.58)   # each showing of the same picture is a different shot size: wide, tight, detail ...


CF_GAP = float(os.environ.get("CF_GAP", "4"))       # seconds between AI picture requests (the free Cloudflare plan limits the rate)
CF_LOCK = threading.Lock()
PB_LOCK = threading.Lock()
_pb_last = [0.0]


def pixabay_get(params: dict) -> dict:
    """Pixabay allows about 100 requests a minute, so keep a gap between requests and wait when it says 429."""
    for attempt in range(1, 4):
        with PB_LOCK:
            wait = 0.8 - (time.time() - _pb_last[0])
            if wait > 0:
                time.sleep(wait)
            r = requests.get("https://pixabay.com/api/videos/", params=params, headers={"User-Agent": UA}, timeout=60)
            _pb_last[0] = time.time()
        if r.status_code != 429 or attempt == 3:
            break
        time.sleep(30 * attempt)
    r.raise_for_status()
    return r.json()


class Library:
    _cf_last = 0.0

    def __init__(self, cfg: Settings, tmp: Path, log, place: str, seed: str = "", era: str = "", era_query: str = "", world: bool = False):
        self.cfg, self.tmp, self.log, self.place = cfg, tmp, log, place or cfg.place
        self.seed = int(hashlib.sha256(seed.encode()).hexdigest()[:8], 16) if seed else 0
        self.era = (era or os.environ.get("ERA", "")).strip()
        self.era_query = (era_query or os.environ.get("ERA_QUERY", "")).strip() or re.split(r"[,;]", self.era)[0].strip()
        self.era_qs: set = set()
        self.world = world                          # v4b: a story that is not about the Philippines (no Philippine place tags or filters)
        self.ph_only = is_philippine_story(self.place) and not self.era and not world
        if self.era:
            log(f"Historical mode: pictures must show {self.era}; modern stock footage is off.")
        self.used: set[str] = set()
        self.off: set[str] = set()
        self.fails: dict[str, int] = {}
        self.misses: dict[str, int] = {}
        self.searches: dict[tuple, object] = {}
        self.pool: dict[str, list] = {}
        self.recent: list = []
        self.cur: Scene | None = None
        self._ground: dict = {}
        self.fps: list = []                       # (scene index, picture hash) of every picture used so far
        self.uses: dict[str, int] = {}            # how many scenes show each file
        self.last_shown: dict[str, int] = {}      # the last scene that showed each file
        self.floor, self.relaxed = 1, False
        root = Path(cfg.footage_dir)
        self.local = sorted(p for p in root.rglob("*") if p.suffix.lower() in VIDEO_EXT | IMAGE_EXT) if root.is_dir() else []

    def ph(self, s) -> bool:
        return self.ph_only and not (s is not None and s.abroad)

    def pkey(self, name: str, s: Scene) -> str:
        return f"{name}@{s.abroad}" if self.ph_only and s.abroad else name

    def prompt(self, s: Scene, motion: bool = False) -> str:
        """Image/video prompt built from the scene's own phrases: action + object + setting + light, short and literal."""
        place = self.place or ("" if self.world else "the Philippines")
        if self.ph_only and s.abroad:
            place = COUNTRIES[s.abroad][0]
        if self.ph(s):
            place = "the Philippines, Southeast Asia, with tropical Philippine houses, plants and streets"
        phrases = list(getattr(s, "phrases", None) or visual_phrases(s.text, 4))
        safe = [p for p in phrases
                if not ({w.lower() for w in search_form(p).split()} & (OFFICIAL_WORDS | OFFICIAL_BLOCK | REJECT_TAGS))]
        low = s.text.lower()
        light = ("overcast wet light, glistening surfaces" if re.search(r"\b(rain|storm|typhoon|flood\w*|monsoon)\b", low) else
                 "dim night light with a few lamps" if re.search(r"\b(night|midnight|dark|evening)\b", low) else
                 "soft golden dawn light" if re.search(r"\b(dawn|sunrise|morning)\b", low) else
                 "warm dusk light" if re.search(r"\b(dusk|sunset)\b", low) else "natural daylight")
        crowd = "a crowded, busy scene" if re.search(r"\b(crowd\w*|busy|rush|queue|line)\b", low) else ""
        shot = ("wide establishing shot", "medium shot", "close-up detail shot", "low-angle shot")[s.index % 4]
        ap = getattr(s, "map_prompt", "") or getattr(s, "agent_prompt", "")
        if ap and not ({w.lower() for w in re.findall(r"[A-Za-z]+", ap)} & (OFFICIAL_WORDS | OFFICIAL_BLOCK | REJECT_TAGS)):
            subject, safe = ap.rstrip("."), [ap, ap]
        elif safe:
            subject = safe[0] + (f"; also {safe[1]}" if len(safe) > 1 else "")
        else:
            subject = BY_NAME[s.concept][4]
        feel = f" Scene feel: {BY_NAME[s.concept][4]}." if safe and len(safe) < 2 else ""
        people = "local" if (self.ph_only and s.abroad) else ("" if self.world else self.cfg.people)
        kind = ("Cinematic documentary footage, shot on a 35mm lens" if motion
                else "Cinematic documentary photograph, shot on a 35mm lens, shallow depth of field")
        move = " Subtle natural camera movement, realistic motion." if motion else ""
        if self.era:
            moment = re.sub(r"\s+", " ", s.text).strip()[:240]
            return (f"Historical illustration in the style of a detailed museum oil painting with warm natural light, {shot}. Setting: {self.era}. "
                    f"Illustrate this moment of the story: \"{moment}\" Key visual: {subject}. Lighting: {light}. {crowd} People wear only period clothing of that time and place: "
                    "woven cloth, bark cloth, gold ornaments; houses of bamboo and nipa palm; wooden plank boats with woven sails. "
                    "No modern objects at all: no electricity, plastic, metal cans, cars, phones, concrete buildings or modern clothing. "
                    "No famous or recognizable persons, no text, no captions, no logos.").replace("  ", " ")
        if is_money(s.text):
            feel += (" Any money shown is Philippine pesos only: Philippine peso coins (1, 5, 10 and 20 peso) and Philippine peso banknotes "
                     "(Bangko Sentral ng Pilipinas), no dollars, no euros, no foreign currency.")
        where = f" in {place}" if place else ""
        return (f"{kind}, {shot}{where}. Subject: {subject}.{feel} {crowd} Lighting: {light}.{move} "
                f"Ordinary anonymous {people} people where people appear, no famous or recognizable persons. "
                "Candid and imperfect like real photography: natural skin and materials, true-to-life colour, soft film grain, "
                "composed on the rule of thirds with a clear foreground, subject and background. "
                "Not CGI, not an illustration, not over-saturated, no text, no captions, no logos.").replace("  ", " ")

    def era_queries(self, s: Scene) -> list[tuple[str, str]]:
        out = []
        for rx, qs in ERA_TOPICS:
            if re.search(rx, s.text, re.I):
                turn = (s.index + self.seed) % len(qs)
                for q in (qs[turn:] + qs[:turn])[:2]:
                    out.append((q, s.concept))
                    self.era_qs.add(q)
            if len(out) >= 4:
                break
        for p in (getattr(s, "phrases", None) or [])[:2]:
            q = f"{search_form(p)} {self.era_query}".strip()
            out.append((q, s.concept))
        if self.relaxed or not out:
            for q in ("Boxer Codex", f"{self.era_query} painting", f"{self.era_query} museum artifact"):
                out.append((q, s.concept))
                self.era_qs.add(q)
        return list(dict.fromkeys(out))[:8]

    def queries(self, s: Scene) -> list[tuple[str, str]]:
        """Search queries that are literally the narration's own phrases (3-6 per scene, best first).

        1    the strongest phrase, locked to the story's place            "harvest rice mekong vietnam"
        2    the best OTHER phrase by concrete-noun content               "flooded road philippines"
        3    a named place + the best concrete noun                       "zamboanga boats"
        4    the strongest phrase with no place tag (stock sites rarely tag provinces)
        5    its noun core (actions removed): "hands pesos"
        6    one concept query as the last resort (the old behaviour)
        Relaxed pass only: a 3rd phrase, near-synonyms (NEAR), a 2nd concept, then generic place shots.
        """
        if self.era:
            return self.era_queries(s)
        phrases = list(getattr(s, "phrases", None) or visual_phrases(s.text, 5))
        if self.ph(s):
            place_tag = "philippines"
        elif self.ph_only and s.abroad:
            place_tag = COUNTRIES[s.abroad][0]
        else:
            place_tag = "" if self.world else re.sub(r"^the\s+", "", self.place.strip(), flags=re.I)
        place_words = tag_words(place_tag) | (PH_WORDS if self.ph(s) else set())
        skip = set(GENERIC_PLACE)
        if self.ph_only and s.abroad:
            skip |= COUNTRIES[s.abroad][1] | COUNTRIES[s.abroad][2]      # the country is added once, as the place tag

        def tidy(p: str) -> str:
            return " ".join(w for w in search_form(p).split() if w.lower() not in skip)

        def is_action(w: str) -> bool:
            return w.lower() in ACTION_WORDS or stem(w) in _action_stems()

        def noun_score(p: str) -> float:
            return sum(word_weight(w.lower()) for w in p.split() if not is_action(w))

        def core(p: str) -> str:
            return " ".join(w for w in p.split() if not is_action(w) and word_weight(w.lower()) >= 2.0)

        cleaned = [c for c in (tidy(p) for p in phrases) if c]
        named = [w for w in re.findall(r"[A-Za-z]+", s.text) if w.lower() in PH_WORDS and w.lower() not in GENERIC_PLACE]

        def tagged(q: str) -> str:
            return q if set(q.lower().split()) & place_words else f"{q} {place_tag}".strip()

        out: list[tuple[str, str]] = []
        rest: list[str] = []
        if cleaned:
            out.append((tagged(cleaned[0]), s.concept))
            rest = sorted(cleaned[1:], key=lambda p: -noun_score(p))
            if rest:
                out.append((tagged(rest[0]), s.concept))
            named_l = {n.lower() for n in named}
            nouns = [w for p in cleaned for w in p.split() if not is_action(w) and w.lower() not in named_l]
            if named and nouns:
                out.append((f"{named[0]} {max(nouns, key=lambda w: word_weight(w.lower()))}", s.concept))
            if len(cleaned[0].split()) >= 2:
                out.append((cleaned[0], s.concept))
            c = core(cleaned[0])
            if c and c != cleaned[0]:
                out.append((tagged(c), s.concept))
            if self.relaxed and len(rest) > 1:
                out.append((tagged(rest[1]), s.concept))

        names = [s.concept, *s.extra[:1]] if self.relaxed else [s.concept]
        for name in names:
            qs = BY_NAME[name][2]
            turn = (s.index + self.seed) % len(qs)
            ordered = qs[turn:] + qs[:turn]
            if self.ph(s):
                q = " ".join(w for w in ordered[0].split() if w not in ("asia", "asian", "philippines", "philippine"))
                out.append((f"{q} philippines".strip(), name))
            else:
                plain = [" ".join(w for w in q.split() if w not in ("philippines", "philippine", "manila", "asia", "asian"))
                         for q in ordered[:2]]
                plain = [q for q in plain if q] or ["street"]
                out.append((f"{plain[0]} {place_tag}".strip(), name))
                if self.relaxed:
                    out += [(q, name) for q in plain]

        if self.relaxed:
            # a CLOSE visual match: same kind of picture, different words (ballots -> voting, banknotes -> money ...)
            for c in cleaned[:3]:
                for w in c.split():
                    alt = NEAR.get(w.lower())
                    if alt:
                        out.append((tagged(alt), s.concept))
            if self.ph(s):
                backups = [("philippines village", "village"), ("manila street", "city"), ("philippines market", "vendor"),
                           ("philippines province", "village")]
                turn = (s.index + self.seed) % len(backups)
                out += (backups[turn:] + backups[:turn])[:2]
        if getattr(s, "map_queries", None):
            out = [(q, s.concept) for q in s.map_queries] + out
        if getattr(s, "agent_queries", None):
            out = [(f"{q} {place_tag}".strip() if not (set(q.lower().split()) & place_words) else q, s.concept) for q in s.agent_queries] + out
        if is_money(s.text):
            fixed = []
            for q, c in out:
                if MONEY_HARD_RX.search(q) and "peso" not in q.lower():
                    q = re.sub(r"\b(money|cash|coins?|banknotes?|bills|change)\b", r"philippine peso \1", q, count=1, flags=re.I)
                fixed.append((q, c))
            out = [("philippine peso coins banknotes", "money"), ("philippine pesos hands counting money", "money")] + fixed
        out = list(dict.fromkeys((q, c) for q, c in out if q.strip()))
        return out[: (10 if self.relaxed else 6)]

    def _grounding(self, s: Scene):
        """Per-scene lookup tables for score(): phrase stems (weighted by rank) and single-term stems (weighted by picture value)."""
        g = self._ground.get(s.index)
        if g is None:
            plist = []
            skip = set(GENERIC_PLACE)
            if self.ph_only and s.abroad:
                skip |= COUNTRIES[s.abroad][1] | COUNTRIES[s.abroad][2]     # the geography filter already checked the country
            for i, p in enumerate(getattr(s, "phrases", None) or []):
                ws = [w.lower() for w in search_form(p).split() if w.lower() not in skip]
                st = [stem(w) for w in ws]
                if st:
                    plist.append((st, 1.0 - 0.12 * i))
            terms = {}
            for t in getattr(s, "visual_terms", None) or []:
                low = t.lower()
                if low not in skip:
                    terms[stem(low)] = word_weight(low)
            for qi, q in enumerate(getattr(s, "map_queries", None) or []):       # hand-picked searches are what the picture must show
                ws = [w.lower() for w in q.split()]
                if len(ws) >= 2:
                    plist.insert(0, ([stem(w) for w in ws], 1.0 - 0.05 * qi))
                for w in ws:
                    if len(w) > 2 and w not in STOP:
                        terms[stem(w)] = max(terms.get(stem(w), 0), max(3.0, word_weight(w)))
            g = self._ground[s.index] = (plist[:9], terms)
        return g

    def score(self, tags: set[str], concept: str, rank: int | None = None, via: str = "") -> int:
        """Narration fidelity first, concept second.

        fidelity = whole-phrase hit 36*w+6n  |  2+ words of a phrase 13*hits*w  |  single narration word 8+2*word_weight
                   (w = 1.0 for the best phrase, falling 0.12 per rank)
        concept  = 4 per concept tag (max 16)                  <- a broad concept can never beat 2 concrete narration terms
        bonus    = +2 Philippine tag, +2..6 if the site itself ranked it in its top 3
        Geography stays strict (Philippine story = PH tag required, no foreign tag; abroad scene = that country only).
        Returns 0 for maps, logos, charts, illustrations, official portraits, animations and foreign footage.
        """
        cur = self.cur
        if self.era:
            if tags & (ERA_BAD | NOT_PICTURES | OFFICIAL_BLOCK | {"animation", "animated", "3d", "render", "cartoon", "greenscreen",
                                                                   "chroma", "template", "particles", "abstract"}):
                return 0
        elif tags & REJECT_TAGS or tags & NOT_PICTURES or tags & OFFICIAL_BLOCK:
            return 0
        if cur is not None and getattr(cur, "map_avoid", None) and tags & set(cur.map_avoid):
            return 0                       # the job's visual_map said this kind of picture must not be used here
        if PESO_ONLY and not self.era and tags & FOREIGN_CURRENCY:
            return 0                       # dollars, euros, crypto charts ... are never Philippine money
        if PH_TRUST_QUERY and rank is not None and rank < 3 and PH_WORDS & set(via.lower().split()):
            tags = tags | {"philippines"}
        geo = 0
        if self.era:
            geo = 3 if tags & ERA_GOOD else 0
        elif self.ph_only and cur is not None and cur.abroad:
            own = COUNTRIES[cur.abroad][2]
            if not tags & own or tags & PH_WORDS or tags & (FOREIGN_WORDS - own):
                return 0
        elif self.ph_only:
            if not tags & PH_WORDS or tags & FOREIGN_WORDS:
                return 0
            geo = 2
        else:
            geo = 4 if tags & (tag_words(self.place) - {"the", "rural"}) else 0

        fid, counted = 0.0, set()
        if cur is not None:
            tstem = {stem(t) for t in tags}
            plist, terms = self._grounding(cur)
            for st, w in plist:
                got = [x for x in st if x in tstem]
                if len(st) >= 2 and len(got) == len(st):
                    fid += 36 * w + 6 * len(st)
                elif len(got) >= 2:
                    fid += 13 * len(got) * w
                else:
                    continue
                counted.update(got)
            for st, wt in terms.items():
                if st in tstem and st not in counted:
                    fid += 8 + 2 * wt

        conc = min(len(tags & BY_NAME[concept][3]), 4) * 4
        if self.era and fid <= 0 and via in self.era_qs and rank is not None and rank < 6 and tags & ERA_GOOD:
            fid = FLOOR_OK                 # a period picture found by a topic search (balangay, Boxer Codex ...) is a fair match
        if fid <= 0:
            return (min(conc, 10) + min(geo, 2)) if conc else 0   # concept-only: always below FLOOR_OK, so only the relaxed pass accepts it
        bonus = 2 * (3 - rank) if rank is not None and rank < 3 else 0
        return int(fid + conc + geo + bonus)

    def search(self, key: tuple, fn):
        if key not in self.searches:
            self.searches[key] = fn()
        return self.searches[key]

    def _out(self, s: Scene, ext: str) -> Path:
        return self.tmp / f"m{s.index:04d}{ext}"

    def _take(self, s, path, kind, source, credit):
        if kind == "video" and duration_of(path) < 1:
            raise RuntimeError("not a playable video")
        if kind == "still":
            with Image.open(path) as im:
                im.load()
        if CLIP_MATCH and source not in ("card", "cloudflare", "local") and _CLIP.get("m", 1) is not None:
            said = ", ".join(getattr(s, "phrases", None) or [])[:200] or s.text[:200]
            sim = clip_score(path, kind, "a photo of " + said, self.tmp)
            if sim is not None:
                self.log(f"scene {s.index + 1}: picture match {sim:.3f} ({source})")
                if sim < CLIP_MIN:
                    raise RuntimeError(f"picture does not look like the words (CLIP {sim:.3f} < {CLIP_MIN})")
        if AESTHETIC and source in ("pexels", "pixabay", "pexels_photo", "commons") and not self.era:
            aes = aesthetic(Path(path), kind, self.tmp)
            if aes is not None:
                s.note = f"look={aes:.2f}"
                if aes < AESTHETIC_MIN:
                    raise RuntimeError(f"picture is blurry, dark, flat or cluttered (look {aes:.2f} < {AESTHETIC_MIN})")
        if source != "card":
            fp = picture_hash(Path(path), kind, self.tmp)
            if fp is not None and source not in ("cloudflare", "local"):
                for idx, other in self.fps:
                    d = hamming(fp, other)
                    if d <= DUP_BITS or (d <= NEAR_BITS and s.index - idx <= NEAR_SCENES and s.index > idx):
                        raise RuntimeError(f"too like the picture in scene {idx + 1} ({d} bits apart)")
            if fp is not None:
                self.fps.append((s.index, fp))
        self.uses[str(path)] = 1
        self.last_shown[str(path)] = s.index
        s.variant = 0
        s.media, s.kind, s.source, s.credit = path, kind, source, credit
        return True

    def local_(self, s):
        free = [p for p in self.local if str(p) not in self.used]
        if not free:
            return False

        pick = next((p for p in free if local_file_for(p.stem, s.index)), None)
        if pick:
            self.used.add(str(pick))
            return self._take(s, pick,
                              "video" if pick.suffix.lower() in VIDEO_EXT else "still",
                              "local", "")

        terms = getattr(s, "visual_terms", None) or scene_visual_terms(s.text, 6)
        scene_words = set(t.lower() for t in terms) or set(keywords(s.text, 8).lower().split())
        if not scene_words:
            return False

        best, best_score = None, 0
        for p in free:
            name_words = set(re.split(r"[\W_]+", p.stem.lower()))
            folder_words: set[str] = set()
            root = Path(self.cfg.footage_dir)
            for parent in list(p.parents)[:2]:
                if parent == root:
                    break
                folder_words |= set(re.split(r"[\W_]+", parent.name.lower()))
            nstem = {stem(w) for w in (name_words | folder_words) if w}
            plist, _tdict = self._grounding(s)
            overlap = sum(1 for st in {stem(w) for w in scene_words} if st in nstem)
            phrase_hit = any(len(st) >= 2 and all(x in nstem for x in st) for st, _w in plist)
            score = overlap * 12 + (30 if phrase_hit else 0) + (4 if p.suffix.lower() in VIDEO_EXT else 0)
            if score > best_score:
                best, best_score = p, score

        if best is None or best_score < 10:
            return False

        self.used.add(str(best))
        s.note = f"local file score={best_score}"
        return self._take(s, best,
                          "video" if best.suffix.lower() in VIDEO_EXT else "still",
                          "local", "")

    def _first_good(self, s, source, kind, ext, ranked):
        ranked = [r for r in ranked if r[0] >= self.floor]      # below the pass's floor = not a faithful picture
        ranked.sort(key=lambda x: -x[0])
        if ranked:
            near = [r for r in ranked if r[0] >= ranked[0][0] - 5]
            k = (self.seed + s.index) % len(near)
            ranked = near[k:] + near[:k] + ranked[len(near):]
        for score, key, url, credit in ranked[:5]:
            try:
                if source == "commons":
                    time.sleep(0.5)
                path = download(url, self._out(s, ext), max_mb=90)
                self.used.add(key)
                taken = self._take(s, path, kind, source, credit)
                s.note = f"{source} score={score} floor={self.floor}{' relaxed' if self.relaxed else ''}"
                return taken
            except Exception as e:
                self.used.add(key)
                self.log(f"{source} candidate skipped: {_short(e)}")
        return False

    def pexels(self, s):
        c = self.cfg
        if not c.pexels_key:
            return False
        w, h = c.size
        shape = "landscape" if w >= h else "portrait"
        for query, concept in self.queries(s):
            data = self.search(("pexels", query), lambda: get(
                f"{c.pexels_base}/videos/search", headers={"Authorization": c.pexels_key, "User-Agent": UA},
                params={"query": query, "per_page": 30, "orientation": shape}).json())
            ranked = []
            for rank, v in enumerate(data.get("videos", [])):
                key = f"pexels{v.get('id')}"
                files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("width")]
                if key in self.used or not files or v.get("duration", 0) < 3:
                    continue
                slug = str(v.get("url", "")).rstrip("/").rsplit("/", 1)[-1]
                score = self.score(tag_words(slug, v.get("tags") or ""), concept, rank=rank, via=query)
                if not score:
                    continue
                best = min(files, key=lambda f: (f["width"] < w, abs(f["width"] - w)))
                ranked.append((score, key, best["link"],
                               f"Video by {v.get('user', {}).get('name', 'unknown')} on Pexels {v.get('url', '')}"))
            if self._first_good(s, "pexels", "video", ".mp4", ranked):
                return True
        return False

    def pixabay(self, s):
        c = self.cfg
        if not c.pixabay_key:
            return False
        w, _h = c.size
        for query, concept in self.queries(s):
            data = self.search(("pixabay", query), lambda: pixabay_get({
                "key": c.pixabay_key, "q": query[:100], "per_page": 50, "safesearch": "true",
                "video_type": "film"}))
            ranked = []
            for rank, v in enumerate(data.get("hits", [])):
                key = f"pixabay{v.get('id')}"
                files = [f for f in (v.get("videos") or {}).values() if f.get("url") and f.get("width")]
                if key in self.used or not files or v.get("duration", 0) < 3:
                    continue
                slug = str(v.get("pageURL", "")).rstrip("/").rsplit("/", 1)[-1]      # the page address repeats the title words
                score = self.score(tag_words(v.get("tags", ""), slug), concept, rank=rank, via=query)
                if not score:
                    continue
                best = min(files, key=lambda f: (f["width"] < w, abs(f["width"] - w)))
                ranked.append((score, key, best["url"],
                               f"Video by {v.get('user', 'unknown')} on Pixabay {v.get('pageURL', '')}"))
            if self._first_good(s, "pixabay", "video", ".mp4", ranked):
                return True
        return False

    def cloudflare(self, s):
        c = self.cfg
        if not (c.cf_account and c.cf_token):
            return False
        url = f"https://api.cloudflare.com/client/v4/accounts/{c.cf_account}/ai/run/@cf/black-forest-labs/flux-1-schnell"
        body = {"prompt": self.prompt(s)[:2000], "steps": 6}
        for attempt in range(1, 4):
            with CF_LOCK:                                     # one picture request at a time, with a gap, so the free limit is not hit
                wait = CF_GAP - (time.time() - Library._cf_last)
                if wait > 0:
                    time.sleep(wait)
                r = requests.post(url, headers={"Authorization": f"Bearer {c.cf_token}"}, json=body, timeout=120)
                Library._cf_last = time.time()
            if r.status_code != 429:
                break
            if attempt == 3:                                  # refused after waiting 20s and 40s: the daily free limit is used up
                self.off.add("cloudflare")
                self.log("cloudflare: the free daily limit for AI pictures looks used up, so AI pictures are off for this video. "
                         "It resets about 8:00 in the morning (Philippine time); run again then.")
                return False
            pause = 20 * attempt
            self.log(f"cloudflare is busy (HTTP 429); waiting {pause}s before trying scene {s.index + 1} again")
            time.sleep(pause)
        r.raise_for_status()
        out = self._out(s, ".jpg")
        out.write_bytes(base64.b64decode(r.json()["result"]["image"]))
        s.note = "FLUX image built from the narration phrases"
        return self._take(s, out, "still", "cloudflare", "AI-generated image (FLUX on Cloudflare)")

    def pexels_photo(self, s):
        c = self.cfg
        if not c.pexels_key:
            return False
        for query, concept in self.queries(s):
            data = self.search(("photo", query), lambda: get(
                f"{c.pexels_base}/v1/search", headers={"Authorization": c.pexels_key, "User-Agent": UA},
                params={"query": query, "per_page": 30}).json())
            ranked = []
            for rank, p in enumerate(data.get("photos", [])):
                key = f"photo{p.get('id')}"
                if key in self.used:
                    continue
                score = self.score(tag_words(p.get("alt", ""), str(p.get("url", "")).rstrip("/").rsplit("/", 1)[-1]), concept,
                                   rank=rank, via=query)
                src = p.get("src") or {}
                link = src.get("large2x") or src.get("original") or src.get("large")
                if score and link:
                    ranked.append((score, key, link,
                                   f"Photo by {p.get('photographer')} on Pexels {p.get('url', '')}"))
            if self._first_good(s, "pexels_photo", "still", ".jpg", ranked):
                return True
        return False

    def commons(self, s):
        for query, concept in self.queries(s):
            data = self.search(("commons", query), lambda: get("https://commons.wikimedia.org/w/api.php", params={
                "action": "query", "format": "json", "generator": "search",
                "gsrnamespace": 6, "gsrlimit": 30, "gsrsearch": f"filetype:bitmap {query}",
                "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": 1920}).json())
            ranked = []
            for page in data.get("query", {}).get("pages", {}).values():
                info = (page.get("imageinfo") or [{}])[0]
                meta = info.get("extmetadata", {})
                lic = meta.get("LicenseShortName", {}).get("value", "")
                if not free_license(lic):
                    continue
                title = page.get("title", "")
                if title in self.used or info.get("width", 0) < 900 or not info.get("thumburl"):
                    continue
                words = BeautifulSoup(meta.get("ImageDescription", {}).get("value", ""), "html.parser").get_text(" ", strip=True)
                tags = tag_words(title.removeprefix("File:").rsplit(".", 1)[0],
                                 meta.get("Categories", {}).get("value", "").replace("|", " "), words[:300])
                if tags & (OFFICIAL_WORDS | NOT_PICTURES):
                    continue
                score = self.score(tags, concept, rank=max(0, int(page.get("index", 99)) - 1), via=query)
                if not score:
                    continue
                who = BeautifulSoup(meta.get("Artist", {}).get("value", "unknown"), "html.parser").get_text(" ", strip=True)
                ranked.append((score, title, info["thumburl"],
                               f"{who[:80]} ({lic}) via Wikimedia Commons {info.get('descriptionurl', '')}"))
            if self._first_good(s, "commons", "still", ".jpg", ranked):
                return True
        return False

    def reuse(self, s):
        """Last resort before a card: show a picture we already have again, but pick the one that fits the words best,
        has been shown the fewest times and was shown the longest ago. render_scene then frames it differently."""
        mine = {stem(t.lower()) for t in (s.visual_terms or [])}
        opts = []
        for name in [s.concept, *s.extra]:
            opts += self.pool.get(self.pkey(name, s), [])
        def gap(m):
            return s.index - self.last_shown.get(str(m[0]), -99)
        usable = [m for m in opts if gap(m) >= 6] or [m for m in opts if gap(m) >= 3]
        if not usable and self.era:                   # a period story: show any period picture again rather than a blank card
            every = [m for lst in self.pool.values() for m in lst]
            opts = every
            usable = [m for m in every if gap(m) >= 6] or [m for m in every if gap(m) >= 3] or [m for m in every if gap(m) >= 1]
        if not usable:
            return False
        def value(m):
            ov = len(mine & m[4]) if len(m) > 4 else 0
            return ov * 3 + min(gap(m), 40) / 8 - self.uses.get(str(m[0]), 1) * 2.5
        best = max(usable, key=value)
        key = str(best[0])
        s.media, s.kind, s.source, s.credit = best[:4]
        s.variant = self.uses.get(key, 1)
        self.uses[key] = s.variant + 1
        self.last_shown[key] = s.index
        s.note = f"shown again (#{s.variant + 1}) with a new framing"
        return True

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
            d.ellipse([x - r, y - r, x + r, y + r],
                      outline=tuple(min(255, c + 35) for c in top), width=3)
        out = self._out(s, ".png")
        im.save(out)
        s.note = "card: nothing faithful was found"
        return self._take(s, out, "still", "card", "")

    def agnes_clips(self, scenes: list[Scene], cancel: threading.Event | None = None) -> dict[int, Path]:
        c = self.cfg
        if not c.agnes_ready:
            return {}
        own = self.local if "local" in c.sources else []
        open_ = [s for s in scenes if not s.role and not any(local_file_for(p.stem, s.index) for p in own)]
        n = min(c.agnes_clips, len(open_))
        if n == 0:
            return {}
        # Spend the AI clips where stock footage is least likely to match: the most specific scenes, kept apart.
        ranked = sorted(open_, key=lambda x: (-getattr(x, "specificity", 0.0), x.index))
        gap = max(2, len(open_) // (2 * n))
        chosen = []
        for sc in ranked:
            if all(abs(sc.index - c.index) >= gap for c in chosen):
                chosen.append(sc)
            if len(chosen) == n:
                break
        for sc in ranked:
            if len(chosen) == n:
                break
            if sc not in chosen:
                chosen.append(sc)
        chosen.sort(key=lambda x: x.index)
        end, last, fails, made = time.time() + c.agnes_budget, 0.0, 0, {}
        head = {"Authorization": f"Bearer {c.agnes_key}"}
        cancel = cancel or threading.Event()

        def pause(seconds):
            if cancel.wait(seconds):
                raise InterruptedError("stopped")
        for s in chosen:
            if cancel.is_set() or time.time() >= end or fails >= 3:
                break
            try:
                wait = last + c.agnes_gap - time.time() if last else 0
                if wait > 0:
                    if time.time() + wait >= end:
                        break
                    pause(wait)
                w, h = c.size

                def submit():
                    r = requests.post(f"{c.agnes_base}/v1/videos", headers=head, timeout=60, json={
                        "model": c.agnes_model, "prompt": self.prompt(s, motion=True), "mode": "text",
                        "seconds": "5", "size": "720P",
                        "aspect_ratio": "16:9" if w >= h else "9:16", "n": 1})
                    r.raise_for_status()
                    return r.json()

                last = time.time()
                try:
                    data = submit()
                except requests.HTTPError as e:
                    if e.response.status_code != 429 or time.time() + c.agnes_gap >= end:
                        raise
                    pause(c.agnes_gap)
                    last = time.time()
                    data = submit()
                vid = data.get("video_id")
                if not vid:
                    raise RuntimeError("no video_id in the reply")
                stop = min(end, time.time() + c.agnes_clip_timeout)
                url = None
                while time.time() < stop and not url:
                    pause(c.agnes_poll)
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
                path = retry("Agnes download",
                             lambda: download(url, self.tmp / f"g{s.index:04d}.mp4"), c, self.log)
                if duration_of(path) < 1:
                    raise RuntimeError("clip is not playable")
                made[s.index], fails = path, 0
                self.log(f"Agnes clip {len(made)}/{n} ready (scene {s.index + 1})")
            except InterruptedError:
                break
            except Exception as e:
                fails += 1
                self.log(f"Agnes failed on scene {s.index + 1}: {_short(e)}")
                if getattr(getattr(e, "response", None), "status_code", 0) in (401, 402, 403):
                    self.log("Agnes is off: check the AGNES_API_KEY secret and your Agnes account")
                    break
        return made

    def _try(self, s, names, floor: int, relaxed: bool) -> bool:
        """One pass over some sources with a minimum score. Returns True when a picture was taken."""
        self.floor, self.relaxed = floor, relaxed
        for name in names:
            if name in ("agnes", "card") or name in self.off:
                continue
            method = getattr(self, "local_" if name == "local" else name)
            try:
                found = retry(name, lambda: method(s), self.cfg, self.log)
                if floor < FLOOR_OK or not FIDELITY_PASSES:
                    self.misses[name] = 0 if found else self.misses.get(name, 0) + 1
                    if self.misses[name] == 25 and name != "local":
                        self.log(f"{name}: nothing suitable for the last 25 tries")
                if found:
                    self.fails[name] = 0
                    stems = frozenset(stem(t.lower()) for t in (s.visual_terms or []))
                    self.pool.setdefault(self.pkey(s.concept, s), []).append((s.media, s.kind, s.source, s.credit, stems))
                    self.recent.append(s.media)
                    return True
            except Exception as e:
                self.fails[name] = self.fails.get(name, 0) + 1
                self.log(f"{name} failed on scene {s.index + 1}: {_short(e)}")
                status = getattr(getattr(e, "response", None), "status_code", 0)
                if status in (401, 402, 403) or self.fails[name] >= (8 if status == 429 else 3):
                    self.off.add(name)
                    self.log(f"{name} is switched off for the rest of this video"
                             + (" (the free daily limit may be used up; try again tomorrow)" if status == 429 else ""))
        return False

    def fetch(self, s: Scene) -> None:
        """Narration-first: real footage that matches the words, then AI made from the words, then a close match, then generic."""
        self.cur = s
        order = list(self.cfg.sources)
        if self.era and os.environ.get("ERA_STOCK", "0") != "1":
            order = [n for n in order if n in ("commons", "cloudflare", "local")]
        if self.ph_only and "commons" in order and "cloudflare" in order:
            order.remove("commons")
            order.insert(order.index("cloudflare"), "commons")
        if not FIDELITY_PASSES:
            passes = [(order, 1, False)]
        else:
            stock = [n for n in order if n not in GENERATIVE]
            gen = [n for n in order if n in GENERATIVE]
            passes = [(stock, FLOOR_HIGH, False), (stock, FLOOR_OK, False), (gen, 0, False), (stock, 1, True)]
        for names, floor, relaxed in passes:
            if names and self._try(s, names, floor, relaxed):
                return
        self.floor, self.relaxed = 1, True
        if not self.reuse(s):
            self.card(s)
        self.recent.append(s.media)


def ass_time(t: float) -> str:
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def srt_time(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def caption_chunks(text: str, secs: float, per: int) -> list[tuple[float, float, str]]:
    words = text.split()
    if not words:
        return []
    n = max(1, math.ceil(len(words) / per))
    size = max(1, math.ceil(len(words) / n))
    chunks = [" ".join(words[i:i + size]) for i in range(0, len(words), size)]
    total = sum(len(c) for c in chunks) or 1
    out, t = [], 0.0
    for c in chunks:
        d = secs * len(c) / total
        out.append((t, t + d, c))
        t += d
    return out


def write_ass(s: Scene, cfg: Settings, path: Path) -> Path:
    """Captions: smaller and calmer than before, inside the title-safe area, each line fading in and out;
    plus a name card when the presenter first appears."""
    w, h = cfg.size
    base = min(w, h)
    fs, small = int(base * 0.044), int(base * 0.022)
    bar = max(0, int((h - w / 2.39) / 2)) if cfg.letterbox and w > h else 0
    safe_v = int(h * 0.075)                                   # title-safe: 7.5% up from the bottom
    margin = int(h * 0.16) if h > w else bar + safe_v
    side = max(w // 9, int(w * 0.08))
    secs = s.frames / cfg.fps
    lower = int(base * 0.036)
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 0", "",
             "[V4+ Styles]",
             "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV",
             f"Style: Cap,DejaVu Sans,{fs},&H00F8F8F8,&H00101010,&H96000000,-1,1,{max(2, fs // 15)},{max(1, fs // 22)},2,{side},{side},{margin}",
             f"Style: Tag,DejaVu Sans,{small},&H75FFFFFF,&H90101010,&H80000000,0,1,2,0,7,{w // 40},{w // 40},{int(h * (0.13 if cfg.letterbox and w > h else 0.025))}",
             f"Style: Lower,DejaVu Sans,{lower},&H00FFFFFF,&H00101010,&H96000000,-1,1,2,1,1,{w // 18},{w // 18},{bar + int(h * 0.13)}",
             "", "[Events]", "Format: Layer,Start,End,Style,Text"]
    clean = lambda t: t.replace("\\", "/").replace("{", "(").replace("}", ")")
    if cfg.captions:
        chunks = caption_chunks(s.text, secs, 7 if h > w else 11)
        for n, (a, b, text) in enumerate(chunks):
            out_fade = 180 if n == len(chunks) - 1 else 0          # lines cut cleanly into each other; the last one fades away
            lines.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Cap,{{\\fad(120,{out_fade})}}{clean(text)}")
    if LOWER_THIRD and s.role == "intro" and secs > 5.5 and PRESENTER_NAME:
        a, b = 1.6, min(secs - 0.5, 6.4)
        sub = f"{{\\fs{int(lower * 0.62)}\\b0\\c&HC8C8C8&}}Poetic Codes  \u00b7  {YT_HANDLE}"
        lines.append(f"Dialogue: 1,{ass_time(a)},{ass_time(b)},Lower,{{\\fad(350,350)}}{clean(PRESENTER_NAME)}\\N{sub}")
    tag = {"agnes": "AI-generated scene", "cloudflare": "AI-generated image",
           "pexels": "Illustrative footage", "pixabay": "Illustrative footage",
           "pexels_photo": "Illustrative photo", "commons": "Illustrative photo"}.get(s.source)
    if cfg.labels and tag:
        lines.append(f"Dialogue: 0,{ass_time(0)},{ass_time(secs)},Tag,{tag}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


_GRADES = {
    # one grade for the whole film: a soft S-curve (lifted blacks, gentle highlight roll-off) and split toning
    "cinema": ("curves=all='0/0.02 0.20/0.16 0.50/0.50 0.80/0.86 1/0.98',"
               "colorbalance=rs=-0.04:bs=0.05:rm=0.01:bm=-0.01:rh=0.05:gh=0.01:bh=-0.05,eq=contrast=1.03:saturation=1.06"),
    "warm": ("curves=all='0/0.02 0.20/0.17 0.50/0.52 0.80/0.86 1/0.98',"
             "colorbalance=rs=0.02:bs=-0.03:rm=0.04:bm=-0.04:rh=0.06:bh=-0.06,eq=contrast=1.03:saturation=1.05"),
    "cool": ("curves=all='0/0.02 0.20/0.16 0.50/0.50 0.80/0.85 1/0.98',"
             "colorbalance=rs=-0.05:bs=0.06:rm=-0.02:bm=0.03:rh=0.02:bh=0.01,eq=contrast=1.03:saturation=0.98"),
    "documentary": "eq=contrast=1.05:saturation=1.06",
    "none": "",
}


def look(cfg: Settings) -> str:
    """The film's look, applied identically to every scene (pictures, clips and presenter): grade, vignette, grain, letterbox."""
    w, h = cfg.size
    f = []
    grade = _GRADES.get(GRADE, _GRADES["cinema"])
    if grade:
        f.append(grade)
    if VIGNETTE:
        f.append("vignette=PI/5.5")
    grain = max(FILM_GRAIN, float(min(getattr(cfg, "grain", 0) or 0, 3)))
    if grain > 0:
        f.append(f"noise=c0s={min(grain, 8):g}:c0f=t+u")
    if cfg.letterbox and w > h:
        bar = max(0, int((h - w / 2.39) / 2))
        if bar:
            f.append(f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,"
                     f"drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")
    return ",".join(f) if f else "null"


MOVES = ("push", "pan_right", "pull", "tilt_up", "pan_left", "rise_push", "tilt_down")


def _smooth(p: float) -> float:
    """Smootherstep: starts and ends the move very gently, like a real operator easing in and out."""
    p = max(0.0, min(1.0, p))
    return p * p * p * (p * (p * 6 - 15) + 10)


def camera_frame(im: Image.Image, size, move: str, p: float, focus=(0.5, 0.5), amp: float = 1.0,
                 secs: float = 8.0, seed: float = 0.0, zoom_mul: float = 1.0) -> Image.Image:
    """One frame of a camera move over a still. `focus` is where the subject is, `amp` how far the camera travels
    (calm narration 0.7, tense 1.4), and a slow two-wave breathing is added when HANDHELD > 0."""
    w, h = size
    e = _smooth(p)
    fx, fy = focus
    zoom, cx, cy = 1.10, fx, fy
    d = 0.12 * amp
    span = 0.60 * amp
    if move == "push":
        zoom = 1.03 + d * e
    elif move == "pull":
        zoom = 1.03 + d * (1 - e)
    elif move == "pan_right":
        zoom, cx = 1.12, fx + (e - 0.5) * span
    elif move == "pan_left":
        zoom, cx = 1.12, fx - (e - 0.5) * span
    elif move == "tilt_up":
        zoom, cy = 1.12, fy - (e - 0.5) * span
    elif move == "tilt_down":
        zoom, cy = 1.12, fy + (e - 0.5) * span
    else:                                              # rise_push: lift and move in together
        zoom, cx, cy = 1.04 + 0.5 * d * e + 0.04, fx, fy + 0.5 * span * (0.5 - e) * 0.6
    zoom *= zoom_mul
    scale = max(w / im.width, h / im.height) * zoom
    cw, ch = w / scale, h / scale
    t = p * secs
    sway_x = sway_y = 0.0
    if HANDHELD > 0:
        k = HANDHELD * 0.0016
        sway_x = k * (math.sin(2 * math.pi * 0.31 * t + seed) + 0.5 * math.sin(2 * math.pi * 0.83 * t + seed * 1.7)) * im.width
        sway_y = k * (math.sin(2 * math.pi * 0.27 * t + seed * 2.3) + 0.5 * math.sin(2 * math.pi * 0.71 * t + seed * 0.6)) * im.height
    x = (im.width - cw) * min(max(cx, 0.0), 1.0) + sway_x
    y = (im.height - ch) * min(max(cy, 0.0), 1.0) + sway_y
    x, y = min(max(x, 0), im.width - cw), min(max(y, 0), im.height - ch)
    return im.transform(size, Image.AFFINE, (cw / w, 0, x, 0, ch / h, y), resample=Image.BILINEAR)


_FOCUS_MASKS: dict = {}


def _focus_mask(size) -> Image.Image:
    """A soft oval: white in the middle (the subject stays sharp), black at the edges (they fall softly out of focus)."""
    if size not in _FOCUS_MASKS:
        w, h = size
        small = Image.new("L", (64, 36), 0)
        ImageDraw.Draw(small).ellipse([9, 4, 55, 32], fill=255)
        _FOCUS_MASKS[size] = small.filter(ImageFilter.GaussianBlur(5)).resize((w, h), Image.BICUBIC)
    return _FOCUS_MASKS[size]


def prepare_still(s: Scene, cfg: Settings) -> dict:
    """Everything needed to draw any frame of a still scene (shared by the scene render and its transition frame)."""
    im = load_still(s, cfg)
    if s.variant:
        fx, fy = VARIANT_CROPS[(s.variant - 1) % len(VARIANT_CROPS)]
        size = VARIANT_SIZES[(s.variant - 1) % len(VARIANT_SIZES)]
        cw, ch = round(im.width * size), round(im.height * size)
        left, top = round((im.width - cw) * fx), round((im.height - ch) * fy)
        im = im.crop((left, top, left + cw, top + ch))
    seed = (int(hashlib.sha256(s.text.encode()).hexdigest()[:6], 16) % 628) / 100.0
    bg = None
    if PARALLAX:
        bg = _dim(im.filter(ImageFilter.GaussianBlur(max(1.6, im.width / 700))), 0.95)
    return {"im": im, "bg": bg, "move": pick_move(s), "focus": focus_of(im), "amp": scene_energy(s.text),
            "secs": s.frames / cfg.fps, "seed": seed, "size": cfg.size}


def _dim(im: Image.Image, k: float) -> Image.Image:
    return im.point(lambda v: int(v * k))


def still_frame(prep: dict, p: float) -> Image.Image:
    fg = camera_frame(prep["im"], prep["size"], prep["move"], p, prep["focus"], prep["amp"], prep["secs"], prep["seed"])
    if prep["bg"] is None:
        return fg
    bg = camera_frame(prep["bg"], prep["size"], prep["move"], p, prep["focus"], prep["amp"] * (1 - 3 * PARALLAX_DEPTH),
                      prep["secs"], prep["seed"], zoom_mul=1 - PARALLAX_DEPTH)
    return Image.composite(fg, bg, _focus_mask(prep["size"]))


def cover_filter(cfg: Settings) -> str:
    w, h = cfg.size
    return f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"


def load_still(s: Scene, cfg: Settings) -> Image.Image:
    w, h = cfg.size
    with Image.open(s.media) as raw:
        raw.draft("RGB", (w * 2, h * 2))
        im = ImageOps.exif_transpose(raw).convert("RGB")
    k = min(1.0, 1.35 * max(w / im.width, h / im.height))
    if k < 1:
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    return im


def make_tail(s: Scene, cfg: Settings, tmp: Path) -> Path | None:
    tail = tmp / f"t{s.index:04d}.png"
    try:
        if s.role and presenter_clip_path():
            run(["ffmpeg", "-y", "-v", "error", "-i", clip_loop(tmp), "-filter_complex", clip_chain(cfg, tmp) + "[v]",
                 "-map", "[v]", "-frames:v", "1", tail], "Saving transition frame", timeout=90)
        elif s.role:
            presenter_frames(cfg.size)[0].save(tail)
        elif s.kind == "video":
            clip = duration_of(s.media)
            secs = s.frames / cfg.fps
            t = (secs / min(max(secs / clip, 1.0), 1.4)) % clip
            for at in (max(0, t - 0.15), 0):
                run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.3f}", "-i", s.media, "-frames:v", "1",
                     "-vf", f"{cover_filter(cfg)},{look(cfg)}", tail], "Saving transition frame", timeout=90)
                if tail.is_file():
                    break
        else:
            still_frame(prepare_still(s, cfg), 1.0).save(tail)
    except (AppError, OSError, ZeroDivisionError):
        return None
    return tail if tail.is_file() else None


def render_scene(s: Scene, cfg: Settings, tmp: Path, prev_tail: Path | None) -> Path:
    w, h = cfg.size
    secs = s.frames / cfg.fps
    out = tmp / f"s{s.index:04d}.mp4"
    ass = write_ass(s, cfg, tmp / f"c{s.index:04d}.ass")
    frames_in = None
    if s.role and presenter_clip_path():
        inputs = ["-stream_loop", "-1", "-t", f"{secs + 1:.2f}", "-i", clip_loop(tmp)]
        chain = clip_chain(cfg, tmp)
    elif s.role:
        frames_in = presenter_stream(s, cfg)
        inputs = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", cfg.fps, "-i", "pipe:0"]
        chain = "[0:v]setsar=1"
    elif s.kind == "video":
        clip = duration_of(s.media)
        if clip <= 0:
            raise AppError(f"Scene {s.index + 1}: the clip cannot be read.")
        slow = min(max(secs / clip, 1.0), 1.4)
        inputs = ["-stream_loop", "-1", "-t", f"{secs * 1.5 + 2:.2f}", "-i", s.media] if clip >= secs else \
                 ["-stream_loop", str(int(secs / clip) + 1), "-i", s.media]
        reframe = ""
        if s.variant:
            fx, fy = VARIANT_CROPS[(s.variant - 1) % len(VARIANT_CROPS)]
            vs = VARIANT_SIZES[(s.variant - 1) % len(VARIANT_SIZES)]
            reframe = (f"crop=trunc(iw*{vs}/2)*2:trunc(ih*{vs}/2)*2:(iw-ow)*{fx}:(ih-oh)*{fy},")
        chain = f"[0:v]setpts={slow:.4f}*(PTS-STARTPTS),fps={cfg.fps},{reframe}{cover_filter(cfg)}"
    else:
        prep = prepare_still(s, cfg)
        frames_in = (still_frame(prep, i / max(s.frames - 1, 1)) for i in range(s.frames))
        inputs = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", cfg.fps, "-i", "pipe:0"]
        chain = "[0:v]setsar=1"
    chain += f",{look(cfg)}"
    if prev_tail and cfg.dissolve > 0 and not s.fade_in:
        d = min(cfg.dissolve, secs / 2)
        inputs += ["-loop", "1", "-framerate", cfg.fps, "-t", f"{d:.3f}", "-i", prev_tail]
        chain += f"[base];[1:v]format=rgba,fade=t=out:st=0:d={d:.3f}:alpha=1[old];[base][old]overlay=eof_action=pass"
    ass_escaped = ass.as_posix().replace("\\", "/").replace(":", r"\:").replace("'", r"\'")
    chain += f",ass='{ass_escaped}'"
    if s.fade_in:
        chain += f",fade=t=in:st=0:d={s.fade_in:.2f}"
    if s.fade_out:
        chain += f",fade=t=out:st={max(0.0, secs - s.fade_out):.2f}:d={s.fade_out:.2f}"
    chain += ",format=yuv420p[v]"
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", chain,
           "-map", "[v]", "-an", "-frames:v", s.frames, "-r", cfg.fps,
           "-c:v", "libx264", "-preset", cfg.preset, "-threads", "2", *rate_args(cfg),
           "-pix_fmt", "yuv420p", out]
    if frames_in is None:
        run(cmd, f"Rendering scene {s.index + 1}")
        return out
    errlog = tmp / f"ffmpeg{s.index:04d}.log"
    with open(errlog, "wb") as err:
        p = subprocess.Popen([str(c) for c in cmd], stdin=subprocess.PIPE, stderr=err)
        watchdog = threading.Timer(FFMPEG_TIMEOUT, p.kill)
        watchdog.start()
        try:
            for frame in frames_in:
                p.stdin.write(frame.tobytes())
            p.stdin.close()
        except OSError:
            pass
        except BaseException:
            p.kill()
            raise
        finally:
            p.wait()
            watchdog.cancel()
    if p.returncode:
        raise AppError(f"Rendering scene {s.index + 1} failed.", errlog.read_text(errors="replace")[-600:])
    return out


def render_all(scenes: list, cfg: Settings, tmp: Path, lib, progress, log) -> list[Path]:
    raw = os.getenv("RENDER_WORKERS", "").strip()
    if raw and not raw.isdigit():
        raise AppError(f"RENDER_WORKERS must be a whole number, but it is {raw!r}.")
    workers = int(raw or 0) or max(1, min(4, os.cpu_count() or 1))
    with ThreadPoolExecutor(max_workers=workers) as threads:
        tails = list(threads.map(lambda s: make_tail(s, cfg, tmp), scenes))
    log(f"Rendering {len(scenes)} scenes, {workers} at a time")
    segments: list = [None] * len(scenes)
    start, done, failed = time.time(), 0, []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        jobs = {pool.submit(render_scene, s, cfg, tmp, tails[s.index - 1] if s.index else None): s for s in scenes}
        for job in as_completed(jobs):
            s = jobs[job]
            try:
                segments[s.index] = job.result()
            except Exception as e:
                failed.append((s, e))
            done += 1
            progress("Rendering", done, len(scenes))
            if done % 5 == 0 or done == len(scenes):
                left = (time.time() - start) / done * (len(scenes) - done)
                log(f"rendered {done}/{len(scenes)} scenes, about {left / 60:.0f} min left")
    redo = set()
    for s, e in failed:
        log(f"Scene {s.index + 1}: {s.source} file could not be rendered; using a title card ({str(e)[:120]})")
        lib.card(s)
        tails[s.index] = make_tail(s, cfg, tmp)
        redo.add(s.index)
        if s.index + 1 < len(scenes):
            redo.add(s.index + 1)
    for i in sorted(redo):
        prev = tails[i - 1] if i else None
        try:
            segments[i] = render_scene(scenes[i], cfg, tmp, prev)
        except (AppError, OSError):
            if scenes[i].source == "card":
                raise
            lib.card(scenes[i])
            segments[i] = render_scene(scenes[i], cfg, tmp, prev)
    return segments


def rate_args(cfg: Settings) -> list:
    return ["-b:v", f"{cfg._kbps}k",
            "-maxrate", f"{int(cfg._kbps * 1.3)}k",
            "-bufsize", f"{cfg._kbps * 2}k"] \
        if getattr(cfg, "_kbps", 0) else ["-crf", cfg.crf, "-maxrate", "5M", "-bufsize", "10M"]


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
    amb = AMBIENCE and cfg.tts != "silent"
    if amb:                                    # very quiet filtered brown noise: a "room tone" so silences between words are not dead
        cmd += ["-f", "lavfi", "-t", f"{total:.2f}", "-i", f"anoisesrc=color=brown:r={RATE}:a=0.5,lowpass=f=320,volume=0.035"]
    loud = "loudnorm=I=-16:TP=-1.5"
    if cfg.music:
        mi = 3 if amb else 2
        cmd += ["-stream_loop", "-1", "-i", cfg.music]
        # the music sits low and ducks under the voice (sidechain), then everything is levelled together
        graph = (f"[1:a]asplit=2[v1][v2];[{mi}:a]volume=0.16,afade=t=out:st={max(0, total - 3):.2f}:d=3[m];"
                 "[m][v2]sidechaincompress=threshold=0.03:ratio=9:attack=25:release=450[duck];")
        graph += (f"[v1][duck][2:a]amix=inputs=3:duration=first:normalize=0,{loud}[a]" if amb
                  else f"[v1][duck]amix=inputs=2:duration=first:normalize=0,{loud}[a]")
        cmd += ["-filter_complex", graph, "-map", "0:v", "-map", "[a]"]
    elif amb:
        cmd += ["-filter_complex", f"[1:a][2:a]amix=inputs=2:duration=first:normalize=0,{loud}[a]", "-map", "0:v", "-map", "[a]"]
    else:
        cmd += ["-map", "0:v", "-map", "1:a",
                "-af", "anull" if cfg.tts == "silent" else loud]
    part = out.with_suffix(".part.mp4")
    run(cmd + ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
               "-ar", RATE, "-ac", "2", "-t", f"{total:.3f}",
               "-movflags", "+faststart", part], "Joining the video", timeout=3600)
    part.replace(out)


def verify(path: Path, cfg: Settings, expected: float) -> dict:
    info = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                           "-of", "json", path], "Checking video"))
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    secs = float(info["format"]["duration"])
    if not v or not a or v["codec_name"] != "h264" or a["codec_name"] != "aac" \
            or v["pix_fmt"] != "yuv420p" or (v["width"], v["height"]) != cfg.size \
            or abs(secs - expected) > 1.0:
        raise AppError("The finished file did not pass the playback check.")
    if cfg.max_mb and path.stat().st_size > cfg.max_mb * 1_000_000 * 1.02:
        raise AppError(f"The finished file is {path.stat().st_size / 1e6:.1f} MB; "
                       f"MAX_MB is {cfg.max_mb:g}. Lower the bitrate budget.")
    return {"seconds": secs, "mb": path.stat().st_size / 1e6,
            "width": v["width"], "height": v["height"]}


def voice_check(cfg: Settings, log) -> None:
    """Before 146 scenes are queued: ask the free voice service for ONE short sentence, with a hard 40 second limit.
    If it does not answer (the service often refuses GitHub's computers), switch to the offline voice (espeak) and say so,
    instead of sitting silent. VOICE_FALLBACK=0 turns the switch off."""
    if cfg.tts != "edge":
        return
    box = {}

    def probe():
        try:
            import edge_tts

            async def go():
                out = Path(tempfile.gettempdir()) / f"voicecheck_{os.getpid()}.mp3"
                await asyncio.wait_for(edge_tts.Communicate("Hello.", cfg.voice, rate=cfg.rate).save(str(out)), 35)
                box["ok"] = out.is_file() and out.stat().st_size > 500
                out.unlink(missing_ok=True)
            asyncio.run(go())
        except BaseException as e:
            box["err"] = _short(e) if str(e) else type(e).__name__

    t = threading.Thread(target=probe, daemon=True)
    t.start()
    t.join(40)
    if box.get("ok"):
        log("Voice check: the voice service answered.")
        return
    why = box.get("err") or "no answer within 40 seconds"
    if os.environ.get("VOICE_FALLBACK", "1") != "0" and shutil.which("espeak-ng"):
        log(f"Voice check FAILED ({why}). The free voice service is not answering, so the offline voice (espeak) is used for this video.")
        cfg.tts = "espeak"
    else:
        log(f"Voice check FAILED ({why}). The run will keep trying, but may be very slow.")


def generate(source: str | Path, cfg: Settings,
             progress=lambda stage, done, total: None, log=print) -> dict:
    notes = cfg.validate()
    job_info = load_script(source)
    scenes = split_scenes(job_info, cfg)
    for n in notes:
        log(n)
    slug = re.sub(r"[^a-z0-9]+", "-", job_info["title"].lower()).strip("-")[:70] or "video"
    out_dir = Path(cfg.out_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise AppError(f"Cannot create the output folder {out_dir}: {e.strerror}")
    out = out_dir / f"{slug}.mp4"
    plan_visuals(scenes)
    if job_info.get("world"):
        globals()["PESO_ONLY"] = False                                  # not a Philippine story: money pictures are not forced to pesos
    apply_visual_map(scenes, job_info.get("visual_map") or [], log)
    log(f"generator {GENERATOR_VERSION}: {len(scenes)} scenes")
    voice_check(cfg, log)
    with tempfile.TemporaryDirectory(prefix="docvideo_") as t:
        tmp = Path(t)
        voices = TTS_WORKERS if cfg.tts == "edge" else 2
        with ThreadPoolExecutor(max_workers=voices) as pool:
            jobs = [pool.submit(synth, s, cfg, tmp, log) for s in scenes]
            try:
                for n, job in enumerate(as_completed(jobs), 1):
                    job.result()
                    progress("Narration", n, len(scenes))
                    if n == 1 or n % 10 == 0 or n == len(scenes):
                        print(f"Narration: {n}/{len(scenes)} scenes done", flush=True)
            except BaseException:
                pool.shutdown(cancel_futures=True)
                raise
        total = sum(s.frames for s in scenes) / cfg.fps
        log(f"Narration is {total / 60:.1f} minutes long")
        cfg._kbps = max(120, int(cfg.max_mb * 8000 * 0.95 / total - 128)) if cfg.max_mb else 0
        if cfg._kbps and cfg._kbps < 900:
            log(f"MAX_MB={cfg.max_mb:g} allows only {cfg._kbps} kbps for "
                f"{total / 60:.0f} minutes; pictures will look soft")
        lib = Library(cfg, tmp, log, job_info["place"], job_info["title"], job_info.get("era", ""), job_info.get("era_query", ""), job_info.get("world", False))
        run_visual_agent(scenes, job_info["place"], log)
        cancel = threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            ai = pool.submit(lib.agnes_clips, scenes, cancel)
            try:
                for i, s in enumerate(scenes):
                    if not s.role:
                        lib.fetch(s)
                    progress("Footage and pictures", i + 1, len(scenes))
                    if i == 0 or (i + 1) % 10 == 0 or i + 1 == len(scenes):
                        print(f"Footage: {i + 1}/{len(scenes)} scenes", flush=True)
                if cfg.agnes_ready:
                    log("Waiting for AI video clips")
                src_rank = {name: i for i, name in enumerate(cfg.sources)}
                agnes_rank = src_rank.get("agnes", 999)
                for index, path in ai.result().items():
                    s = scenes[index]
                    if s.source != "local" and agnes_rank < src_rank.get(s.source, 999):
                        s.media, s.kind, s.source = path, "video", "agnes"
                        s.credit = f"AI-generated video ({cfg.agnes_model})"
            except BaseException:
                cancel.set()
                raise
        segments = render_all(scenes, cfg, tmp, lib, progress, log)
        log("Joining the scenes and mixing the sound")
        assemble(segments, scenes, cfg, tmp, out)
        srt, t0 = [], 0.0
        for s in scenes:
            secs = s.frames / cfg.fps
            for a, b, text in caption_chunks(s.text, secs, 12):
                srt.append(f"{len(srt) + 1}\n"
                           f"{srt_time(t0 + a)} --> {srt_time(t0 + b)}\n{text}\n")
            t0 += secs
        out.with_suffix(".srt").write_text("\n".join(srt), encoding="utf-8")
    report = verify(out, cfg, total)
    counts = {}
    for s in scenes:
        counts[s.source] = counts.get(s.source, 0) + 1
    credits = list(dict.fromkeys(s.credit for s in scenes if s.credit))
    unique = len({str(s.media) for s in scenes})
    log(f"Pictures: {len(scenes)} scenes, {unique} different files, {len(scenes) - unique} shown again with a new framing")
    out.with_suffix(".visuals.txt").write_text(
        f"{len(scenes)} scenes, {unique} different files, {len(scenes) - unique} shown again\n"
        "scene | source     | why this picture                  | narration phrases\n" +
        "\n".join(f"{s.index + 1:>5} | {s.source:<10} | {(s.note or '-'):<33} | {'; '.join(s.phrases[:3]) or '-'}" for s in scenes) + "\n",
        encoding="utf-8")
    out.with_suffix(".credits.txt").write_text(
        f"{job_info['title']}\n\nPictures and footage:\n" + "\n".join(credits) + "\n",
        encoding="utf-8")
    report.update(path=str(out), scenes=len(scenes), sources=counts,
                  moving=sum(s.kind == "video" for s in scenes))
    return report
