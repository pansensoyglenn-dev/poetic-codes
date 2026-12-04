import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import textwrap
import time
from pathlib import Path
from bs4 import BeautifulSoup
import edge_tts
from PIL import Image, ImageDraw, ImageFont

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

WIDTH = 1280
HEIGHT = 720
DEFAULT_VOICE = "en-US-AndrewNeural"
IMAGE_MODELS = ["gemini-nano-banana-2.1", "gemini-3.1-flash-lite-image"]
TEXT_MODEL = "gemini-3.5-flash"
FREE_TIER_PAUSE = 7
INTRO = (
    "Hello everyone and I wish you all a very good day. "
    "Hi, my name is Glenn and I welcome you to another interesting {topic}."
)
CODE_LINES = 16
CODE_COLS = 80

DEFAULT_NICHE = "phone-friendly Python projects"
DEFAULT_AUDIENCE = "complete beginners without a laptop"
DEFAULT_TITLE = "Your Phone Can Run Python. Let Me Prove It"

YPP_FACTS = (
    "Ad revenue requires 1,000 subscribers plus 4,000 public watch hours in 12 months or "
    "10 million Shorts views in 90 days. For new applicants from February 1, 2027 it is "
    "8,000 watch hours in 365 days or 20 million Shorts views in 90 days. "
    "Meeting thresholds does not guarantee approval."
)

PLAN_STEPS = [
    ("01_niche_discovery", [], "Research YouTube and identify 5 profitable niches suitable for a brand-new channel with zero budget. Evaluate audience demand, competition levels, evergreen potential, trending opportunities, and available free content resources. Compare their growth potential and monetization options, then recommend the strongest niche. Explain exactly why it offers a realistic opportunity for a beginner entering YouTube today."),
    ("02_channel_setup", [], "Build a complete YouTube channel identity for {niche}. Suggest 10 memorable channel names, write an optimized About section, define the ideal audience, and establish a recognizable branding style. Recommend channel keywords, banner messaging, profile design, and homepage sections. Make every element consistent with the niche and appealing to viewers discovering the channel for the first time."),
    ("03_competitor_analysis", [2], "Investigate 10 successful YouTube competitors in {niche}. Examine their best-performing videos, traffic opportunities, thumbnail styles, titles, publishing frequency, and audience reactions. Identify overlooked topics, weaknesses, and underserved viewer interests. Use these findings to create a competitive positioning strategy that gives my new channel a distinct identity instead of simply copying established creators."),
    ("04_video_ideas", [3], "Generate 30 compelling video topics for my YouTube channel in {niche}. Prioritize proven audience interest, rising trends, unanswered questions, and subjects with strong storytelling potential. Avoid generic or repetitive suggestions. For each idea, provide an attention-grabbing title, the central video angle, and a brief explanation of why the intended audience would find it worth watching."),
    ("05_script", [4], "Write a complete YouTube script about {video_topic} for {audience}. Begin with this exact greeting: \"{greeting}\" Follow it immediately with a compelling opening that creates curiosity. Organize the main points logically, include relevant examples and storytelling, and maintain natural conversational language. Add substantial, interesting information, curiosity loops and smooth transitions where appropriate, then finish with a memorable conclusion and a relevant call to action."),
    ("06_production", [5], "Transform my previously created YouTube script into a practical production blueprint. Divide it into scenes and specify the voiceover, visual direction, stock footage, screen recordings, text overlays, background music, and editing techniques needed. Match every visual to the spoken content. Recommend suitable free resources and tools so I can produce a polished video without hiring editors or purchasing software."),
    ("07_thumbnails", [5], "Develop 5 original thumbnail concepts for {video_title} after studying successful thumbnails in {niche}. Specify the main subject, facial expression if applicable, background, composition, visual contrast, and text placement. Make each concept instantly understandable at small sizes, create curiosity, and communicate the video's actual promise without using misleading clickbait."),
    ("08_search_optimization", [5, 6], "Optimize my video by analyzing the search intent behind {video_topic}. Create 3 title variations, an engaging description, natural keyword placements, relevant tags, timestamps, and a pinned comment. Explain which title best matches viewer intent and recommend practical improvements to strengthen discoverability, clicks, and viewer satisfaction."),
    ("09_roadmap_25_days", [4, 5], "Design a realistic 25-day execution plan for growing my YouTube channel from zero toward monetization without spending money. Assign daily priorities for creating, publishing, promoting, and improving videos. Include measurable targets for views, subscribers, and watch time, weekly performance reviews, and adjustments based on analytics. Account for YouTube's current eligibility requirements without promising guaranteed monetization."),
]

PLAN_RULES = (
    "You have no live web access. Never invent statistics, subscriber counts, view counts, "
    "search volumes or observations of videos or thumbnails. Label judgments as estimates "
    "and list what I must verify myself. Assume a solo creator with zero budget who works "
    "from a phone and iPad. Answer in concise Markdown."
)

VIDEO_EXTS = {".mp4", ".mov", ".webm"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg"}
MAX_SPEEDUP = 4.0

PALETTES = [
    {"bg_top": (18, 24, 38), "bg_bottom": (48, 34, 18), "accent": (212, 175, 55)},
    {"bg_top": (20, 32, 44), "bg_bottom": (32, 54, 68), "accent": (95, 185, 220)},
    {"bg_top": (28, 32, 28), "bg_bottom": (62, 54, 34), "accent": (180, 190, 95)},
    {"bg_top": (36, 26, 32), "bg_bottom": (68, 38, 44), "accent": (225, 140, 110)},
]


def run_cmd(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=True)


def clean_text(text: str) -> str:
    text = re.sub(r"\[\d+\]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def split_into_chunks(paragraphs: list[str], max_chars: int = 520) -> list[str]:
    """Group paragraphs into ~25-35 second narration chunks without cutting mid-sentence."""
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for para in paragraphs:
        if len(para) > max_chars:
            sentences = re.split(r"(?<=[.!?])\s+", para)
            for sent in sentences:
                if current and current_len + len(sent) > max_chars:
                    chunks.append(" ".join(current))
                    current = [sent]
                    current_len = len(sent)
                else:
                    current.append(sent)
                    current_len += len(sent) + 1
        else:
            if current and current_len + len(para) > max_chars:
                chunks.append(" ".join(current))
                current = [para]
                current_len = len(para)
            else:
                current.append(para)
                current_len += len(para) + 1

    if current:
        chunks.append(" ".join(current))
    return chunks


def paginate_code(code: str) -> list[str]:
    """Wrap long lines and split a code block into card-sized pages, keeping indentation."""
    lines: list[str] = []
    for line in code.expandtabs(4).strip("\n").split("\n"):
        line = line.rstrip()
        while len(line) > CODE_COLS:
            lines.append(line[:CODE_COLS])
            line = "    " + line[CODE_COLS:]
        lines.append(line)
    return ["\n".join(lines[i : i + CODE_LINES]) for i in range(0, len(lines), CODE_LINES)]


def parse_html_to_scenes(
    html_path: Path, voice: str, rate: str, pitch: str, max_chars: int, topic: str = ""
) -> list[dict]:
    html = html_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup.find_all(["sup", "script", "style", "nav", "footer"]):
        tag.decompose()

    h1 = soup.find("h1")
    current_title = (
        clean_text(h1.get_text())
        if h1
        else html_path.stem.replace("-", " ").replace("_", " ").title()
    )
    if h1:
        h1.decompose()

    page_title = current_title
    blocks: list[tuple[str, str, str]] = []
    buffer: list[str] = []

    def flush() -> None:
        for chunk in split_into_chunks(buffer, max_chars=max_chars):
            blocks.append((current_title, "text", chunk))
        buffer.clear()

    root = soup.body if soup.body else soup
    for el in root.find_all(["h2", "h3", "p", "ul", "ol", "pre", "blockquote"], recursive=True):
        if el.name != "pre" and el.find_parent("li"):
            continue

        if el.name == "h2":
            flush()
            current_title = clean_text(el.get_text())
        elif el.name == "h3":
            sub = clean_text(el.get_text())
            if sub:
                buffer.append(f"{sub}.")
        elif el.name == "p":
            txt = clean_text(el.get_text())
            if txt:
                buffer.append(txt)
        elif el.name == "blockquote":
            if not el.find("p"):
                txt = clean_text(el.get_text())
                if txt:
                    buffer.append(txt)
        elif el.name == "pre":
            marker = " ".join([el.get("id", ""), *el.get("class", [])]).lower()
            code = el.get_text()
            if "output" in marker or not code.strip():
                continue
            flush()
            for page in paginate_code(code):
                blocks.append((current_title, "code", page))
        elif el.name in ("ul", "ol"):
            items = []
            for idx, li in enumerate(el.find_all("li", recursive=False), start=1):
                parts = [t.strip() for t in li.find_all(string=True) if not t.find_parent("pre")]
                item_txt = clean_text(" ".join(parts))
                if item_txt:
                    prefix = f"{idx}. " if el.name == "ol" else ""
                    items.append(f"{prefix}{item_txt}")
            if items:
                buffer.append(" ".join(items))
    flush()

    if not blocks:
        return []

    blocks.insert(0, (page_title, "intro", INTRO.format(topic=topic or f"lesson on {page_title}")))

    totals: dict[str, int] = {}
    for title, kind, _ in blocks:
        if kind != "intro":
            totals[title] = totals.get(title, 0) + 1

    scenes: list[dict] = []
    seen: dict[str, int] = {}
    section_order: list[str] = []
    for num, (title, kind, content) in enumerate(blocks, start=1):
        if title not in section_order:
            section_order.append(title)
        palette = PALETTES[section_order.index(title) % len(PALETTES)]
        display_title = title
        if kind != "intro":
            seen[title] = seen.get(title, 0) + 1
            if totals[title] > 1:
                display_title = f"{title} ({seen[title]}/{totals[title]})"
        sid = f"scene_{num:03d}"
        scenes.append(
            {
                "id": sid,
                "kind": kind,
                "title": display_title,
                "section": title,
                "speech": "Let's take a close look at the code on your screen." if kind == "code" else content,
                "code": content if kind == "code" else "",
                "voice": voice,
                "rate": rate,
                "pitch": pitch,
                "image": str(html_path.parent / "assets" / html_path.stem / f"{sid}.png"),
                "bg_top": palette["bg_top"],
                "bg_bottom": palette["bg_bottom"],
                "accent": palette["accent"],
            }
        )

    return scenes


def rewrite_narration(scene: dict, client, cache_dir: Path) -> None:
    """Replace page text with a richer spoken script. Results are cached and hand-editable."""
    if scene["kind"] == "intro":
        return
    source = scene["code"] or scene["speech"]
    key = hashlib.sha256(f"{scene['kind']}|{scene['section']}|{source}".encode("utf-8")).hexdigest()[:16]
    cache_file = next(iter(sorted(cache_dir.glob(f"*{key}.txt"))), cache_dir / f"{scene['id']}_{key}.txt")
    if cache_file.exists():
        scene["speech"] = clean_text(cache_file.read_text(encoding="utf-8")) or scene["speech"]
        return
    if client is None:
        return

    if scene["kind"] == "code":
        task = (
            "Explain this code line by line in plain spoken English for a beginner. "
            "Describe what it does; do not read symbols aloud. Under 150 words."
        )
    else:
        task = (
            "Rewrite this as engaging spoken narration for a tutorial video. Add substantial, "
            "accurate, interesting insight that sparks curiosity; do not just read the page. "
            "Keep every key point, use first person, and stay under 130 words."
        )
    request = (
        f"{task} Do not greet the audience. Return only the narration, no markdown.\n"
        f"Section: {scene['section']}\n\n{source}"
    )
    text = ask_gemini(client, request, scene["id"])
    text = clean_text(text.replace("*", "").replace("`", ""))
    if text:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(text, encoding="utf-8")
        scene["speech"] = text


def scene_fingerprint(scene: dict) -> str:
    data = dict(scene)
    if os.path.exists(scene["image"]):
        data["image_hash"] = hashlib.sha256(Path(scene["image"]).read_bytes()).hexdigest()
    if scene.get("media"):
        data["media_hash"] = hashlib.sha256(Path(scene["media"]).read_bytes()).hexdigest()
    data["render_version"] = 3
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def load_font(size: int, bold: bool = False):
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def create_fallback_card(scene: dict, img_path: str) -> None:
    bg_top = tuple(scene["bg_top"])
    bg_bottom = tuple(scene["bg_bottom"])
    accent = tuple(scene["accent"])

    img = Image.new("RGB", (WIDTH, HEIGHT), bg_top)
    draw = ImageDraw.Draw(img)

    r1, g1, b1 = bg_top
    r2, g2, b2 = bg_bottom
    for y in range(HEIGHT):
        t = y / max(HEIGHT - 1, 1)
        row_color = (
            int(r1 + (r2 - r1) * t),
            int(g1 + (g2 - g1) * t),
            int(b1 + (b2 - b1) * t),
        )
        draw.line([(0, y), (WIDTH, y)], fill=row_color)

    draw.rectangle([48, 48, WIDTH - 48, HEIGHT - 115], outline=accent, width=3)
    draw.rectangle([48, 48, WIDTH - 48, 108], fill=accent)

    title_font = load_font(26, bold=True)
    body_font = load_font(30, bold=False)

    header = textwrap.shorten(scene["title"], width=58, placeholder="...")
    draw.text((72, 63), header, fill=(15, 18, 24), font=title_font)

    excerpt = textwrap.shorten(scene["speech"], width=260, placeholder="...")
    wrapped = "\n".join(textwrap.wrap(excerpt, width=52))
    draw.multiline_text(
        (80, 175),
        wrapped,
        fill=(245, 247, 250),
        font=body_font,
        spacing=14,
    )
    img.save(img_path, format="PNG")


def create_code_card(scene: dict, img_path: str) -> None:
    accent = tuple(scene["accent"])
    img = Image.new("RGB", (WIDTH, HEIGHT), (11, 18, 28))
    draw = ImageDraw.Draw(img)
    draw.rectangle([32, 24, WIDTH - 32, 76], fill=accent)
    header = textwrap.shorten(scene["title"], width=70, placeholder="...")
    draw.text((52, 35), header, fill=(11, 18, 28), font=load_font(25, bold=True))

    mono_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "C:/Windows/Fonts/consola.ttf",
    ]
    mono = next((p for p in mono_paths if os.path.exists(p)), None)
    size = 24
    while True:
        font = ImageFont.truetype(mono, size) if mono else ImageFont.load_default(size)
        widest = max(font.getlength(line) for line in scene["code"].split("\n"))
        if widest <= WIDTH - 112 or size <= 14:
            break
        size -= 1
    y = 100
    for line in scene["code"].split("\n"):
        draw.text((56, y), line, fill=(232, 238, 245), font=font)
        y += 28
    img.save(img_path, format="PNG")


def fit_to_canvas(src_path: str, dst_path: str) -> None:
    with Image.open(src_path) as im:
        rgb = im.convert("RGB")
        src_w, src_h = rgb.size
        target_ratio = WIDTH / HEIGHT
        src_ratio = src_w / src_h

        if src_ratio > target_ratio:
            new_h = HEIGHT
            new_w = int(round(new_h * src_ratio))
        else:
            new_w = WIDTH
            new_h = int(round(new_w / src_ratio))

        resized = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
        left = (new_w - WIDTH) // 2
        top = (new_h - HEIGHT) // 2
        cropped = resized.crop((left, top, left + WIDTH, top + HEIGHT))
        cropped.save(dst_path, format="PNG")


def build_visual_prompt(scene: dict, client) -> str:
    fallback = (
        f"Editorial documentary illustration representing '{scene['section']}': "
        f"{textwrap.shorten(scene['speech'], width=180, placeholder='...')}, "
        f"cinematic lighting, no text overlay"
    )
    if client is None:
        return fallback
    try:
        res = client.models.generate_content(
            model=TEXT_MODEL,
            contents=(
                "Write a single concrete 1-sentence image generation prompt (under 35 words, no text/words in image) "
                f"illustrating this documentary narration segment titled '{scene['section']}': {scene['speech']}"
            ),
        )
        prompt = (res.text or "").strip()
        return prompt if prompt else fallback
    except Exception as exc:
        print(f"  [WARN] Image prompt failed for {scene['id']}: {exc}")
        return fallback


def generate_via_gemini(prompt: str, img_path: str, client) -> bool:
    config_kwargs = {"response_modalities": ["IMAGE"]}
    if hasattr(types, "ImageConfig"):
        config_kwargs["image_config"] = types.ImageConfig(aspect_ratio="16:9")

    for model_name in IMAGE_MODELS:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=f"Generate a 16:9 documentary scene illustration without text: {prompt}",
                config=types.GenerateContentConfig(**config_kwargs),
            )
            for candidate in getattr(response, "candidates", []) or []:
                content = getattr(candidate, "content", None)
                for part in getattr(content, "parts", []) or []:
                    inline = getattr(part, "inline_data", None)
                    if inline and getattr(inline, "data", None):
                        raw_gen = img_path + ".raw.png"
                        with open(raw_gen, "wb") as f:
                            f.write(inline.data)
                        fit_to_canvas(raw_gen, img_path)
                        if os.path.exists(raw_gen):
                            os.remove(raw_gen)
                        return True
        except Exception as exc:
            print(f"[WARN] {model_name} failed for {os.path.basename(img_path)}: {exc}")
    return False


def create_scene_image(scene: dict, img_path: str, client=None) -> None:
    """Use your own image if present, AI art only when a client is passed, else a free card."""
    local_img = scene.get("image")
    if local_img and os.path.exists(local_img):
        fit_to_canvas(local_img, img_path)
        return

    if scene["kind"] == "code":
        create_code_card(scene, img_path)
        return

    if client is not None and types is not None:
        prompt = build_visual_prompt(scene, client)
        if generate_via_gemini(prompt, img_path, client):
            return

    create_fallback_card(scene, img_path)


async def generate_audio(scene: dict, audio_path: str, sem: asyncio.Semaphore) -> float:
    async with sem:
        raw_mp3 = audio_path.replace(".m4a", ".mp3")
        communicate = edge_tts.Communicate(
            scene["speech"],
            scene["voice"],
            rate=scene["rate"],
            pitch=scene["pitch"],
        )
        for attempt in range(3):
            try:
                await communicate.save(raw_mp3)
                break
            except Exception as exc:
                if attempt == 2:
                    raise
                print(f"  [WARN] Voice request failed, retrying: {exc}")
                await asyncio.sleep(3 * (attempt + 1))
                communicate = edge_tts.Communicate(
                    scene["speech"], scene["voice"], rate=scene["rate"], pitch=scene["pitch"]
                )

        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-i",
                raw_mp3,
                "-af",
                "apad=pad_dur=0.45",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                audio_path,
            ]
        )
        if os.path.exists(raw_mp3):
            os.remove(raw_mp3)

    probe = run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            audio_path,
        ]
    )
    return float(probe.stdout.strip())


def format_srt_time(sec: float) -> str:
    sec = max(sec, 0.0)
    hours = int(sec // 3600)
    minutes = int((sec % 3600) // 60)
    seconds = int(sec % 60)
    millis = int(round((sec - int(sec)) * 1000))
    if millis == 1000:
        millis = 0
        seconds += 1
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def create_srt(text: str, duration: float, srt_path: str) -> None:
    """Split a scene's speech into timed sentence-level captions."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    if not sentences:
        sentences = [text]

    total_chars = sum(len(s) for s in sentences)
    usable_dur = max(duration - 0.35, 1.0)
    cursor = 0.0
    blocks = []

    for idx, sent in enumerate(sentences, start=1):
        share = (len(sent) / max(total_chars, 1)) * usable_dur
        start = cursor
        end = cursor + max(share, 0.8)
        cursor = end
        wrapped = "\n".join(textwrap.wrap(sent, width=64))
        blocks.append(f"{idx}\n{format_srt_time(start)} --> {format_srt_time(end)}\n{wrapped}\n")

    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(blocks))


def render_scene_clip(
    img_path: str, audio_path: str, srt_path: str, duration: float, out_mp4: str, preset: str,
    zoom: bool = True,
) -> None:
    frames = max(int(duration * 30) + 30, 90)
    safe_srt = srt_path.replace("\\", "/").replace(":", "\\:")
    motion = (
        f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
        f"zoompan=z='min(zoom+0.0004,1.08)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1280x720:fps=30,"
        if zoom
        else "fps=30,"
    )
    vf = (
        f"{motion}"
        f"subtitles='{safe_srt}':force_style='"
        f"Fontsize=14,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
        f"BorderStyle=1,Outline=2,Alignment=2,MarginV=12',"
        f"format=yuv420p"
    )
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            img_path,
            "-i",
            audio_path,
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            "20",
            "-c:a",
            "copy",
            "-shortest",
            out_mp4,
        ]
    )


def find_media(scene: dict) -> str:
    """Return your recording or screenshot for this scene, preferring video."""
    base = Path(scene["image"])
    files = [f for f in base.parent.glob(f"{base.stem}.*") if f.suffix.lower() in VIDEO_EXTS | IMAGE_EXTS]
    files.sort(key=lambda f: (f.suffix.lower() not in VIDEO_EXTS, f.name))
    return str(files[0]) if files else ""


def probe_duration(path: str) -> float:
    probe = run_cmd(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
         "default=noprint_wrappers=1:nokey=1", path]
    )
    return float(probe.stdout.strip())


def media_size(path: str, work_png: str) -> tuple[int, int]:
    """Read the upright size of a recording or screenshot from its first frame."""
    run_cmd(["ffmpeg", "-y", "-i", path, "-frames:v", "1", work_png])
    with Image.open(work_png) as im:
        size = im.size
    os.remove(work_png)
    return size


def encode_phone_clip(
    inputs: list[str], graph: str, audio_path: str, srt_path: str, duration: float, out_mp4: str,
    preset: str,
) -> None:
    safe_srt = srt_path.replace("\\", "/").replace(":", "\\:")
    audio_index = inputs.count("-i")
    graph += (
        f",subtitles='{safe_srt}':force_style='Fontsize=14,PrimaryColour=&H00FFFFFF,"
        f"OutlineColour=&H00000000,BorderStyle=1,Outline=2,Alignment=2,MarginV=12',"
        f"setsar=1,format=yuv420p[v]"
    )
    run_cmd(
        ["ffmpeg", "-y", *inputs, "-i", audio_path, "-filter_complex", graph,
         "-map", "[v]", "-map", f"{audio_index}:a", "-t", f"{duration:.3f}", "-r", "30",
         "-c:v", "libx264", "-preset", preset, "-crf", "20", "-c:a", "copy", out_mp4]
    )


def render_media_clip(
    scene: dict, media: str, img_path: str, audio_path: str, srt_path: str, duration: float,
    out_mp4: str, preset: str,
) -> None:
    """Show your own screen recording or screenshot inside a phone frame."""
    src_w, src_h = media_size(media, img_path + ".first.png")
    portrait = src_h > src_w
    max_w, max_h = (420, 540) if portrait else (1080, 520)
    scale = min(max_w / src_w, max_h / src_h)
    w, h = int(src_w * scale) // 2 * 2, int(src_h * scale) // 2 * 2
    x = 360 - w // 2 if portrait else (WIDTH - w) // 2
    y = 40 + (540 - h) // 2

    bg = Image.new("RGB", (WIDTH, HEIGHT), tuple(scene["bg_top"]))
    draw = ImageDraw.Draw(bg)
    accent = tuple(scene["accent"])
    draw.rounded_rectangle([x - 16, y - 28, x + w + 16, y + h + 22], radius=34,
                           fill=(8, 10, 14), outline=accent, width=3)
    draw.ellipse([x + w // 2 - 5, y - 19, x + w // 2 + 5, y - 9], fill=(60, 66, 76))
    if portrait:
        title = "\n".join(textwrap.wrap(scene["title"], width=22))
        draw.multiline_text((650, 200), title, fill=(245, 247, 250),
                            font=load_font(42, bold=True), spacing=18)
        draw.rectangle([650, 170, 770, 178], fill=accent)
    bg.save(img_path, format="PNG")

    if Path(media).suffix.lower() in VIDEO_EXTS:
        length = probe_duration(media)
        speed = min(max(length / duration, 1.0), MAX_SPEEDUP)
        if length / speed > duration + 0.5:
            print(f"  [WARN] {os.path.basename(media)} is too long; its ending is cut off")
        source = ["-i", media]
        prep = f"setpts=(PTS-STARTPTS)/{speed:.4f},fps=30,tpad=stop_mode=clone:stop_duration={duration:.3f},"
    else:
        source = ["-loop", "1", "-i", media]
        prep = "fps=30,"
    graph = f"[1:v]{prep}scale={w}:{h}[screen];[0:v][screen]overlay={x}:{y}"
    encode_phone_clip(["-loop", "1", "-framerate", "30", "-i", img_path, *source], graph,
                      audio_path, srt_path, duration, out_mp4, preset)


def draw_phone_editor(scene: dict, typed: str, font) -> Image.Image:
    """Draw a generic landscape phone with a code editor. It is not a copy of any real app."""
    accent = tuple(scene["accent"])
    img = Image.new("RGB", (WIDTH, HEIGHT), tuple(scene["bg_top"]))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([50, 18, 1230, 602], radius=44, fill=(8, 10, 14), outline=accent, width=3)
    draw.ellipse([68, 304, 82, 318], fill=(60, 66, 76))
    draw.rectangle([100, 36, 1200, 584], fill=(11, 18, 28))
    draw.rectangle([100, 36, 1200, 86], fill=(27, 38, 54))
    header = textwrap.shorten(scene["title"], width=64, placeholder="...")
    draw.text((122, 49), header, fill=(245, 247, 250), font=load_font(21, bold=True))
    draw.ellipse([1136, 520, 1184, 568], fill=accent)
    draw.polygon([(1154, 532), (1154, 556), (1174, 544)], fill=(11, 18, 28))
    lines = typed.split("\n")
    for i, line in enumerate(lines):
        y = 102 + i * 29
        draw.text((116, y), f"{i + 1:>2}", fill=(100, 116, 140), font=font)
        draw.text((166, y), line, fill=(232, 238, 245), font=font)
    cursor_x = 166 + font.getlength(lines[-1])
    cursor_y = 102 + (len(lines) - 1) * 29
    draw.rectangle([cursor_x + 2, cursor_y, cursor_x + 5, cursor_y + 23], fill=accent)
    return img


def render_typing_clip(
    scene: dict, work_dir: Path, audio_path: str, srt_path: str, duration: float, out_mp4: str,
    preset: str,
) -> None:
    """Animate the code being typed on a drawn phone."""
    code = scene["code"]
    mono_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "C:/Windows/Fonts/consola.ttf",
    ]
    mono = next((m for m in mono_paths if os.path.exists(m)), None)
    size = 23
    while True:
        font = ImageFont.truetype(mono, size) if mono else ImageFont.load_default(size)
        if max(font.getlength(line) for line in code.split("\n")) <= 950 or size <= 12:
            break
        size -= 1

    typing_time = max(min(duration * 0.7, len(code) / 14), 1.0)
    steps = max(min(len(code), int(typing_time * 12)), 1)
    frames_dir = work_dir / f"{scene['id']}_typing"
    frames_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for step in range(1, steps + 1):
        frame = frames_dir / f"{step:04d}.png"
        draw_phone_editor(scene, code[: round(len(code) * step / steps)], font).save(frame)
        entries.append(f"file '{frame.name}'\nduration {typing_time / steps:.4f}\n")
    entries.append(f"file '{steps:04d}.png'\n")
    list_file = frames_dir / "frames.txt"
    list_file.write_text("".join(entries), encoding="utf-8")

    graph = f"[0:v]fps=30,tpad=stop_mode=clone:stop_duration={duration:.3f}"
    encode_phone_clip(["-f", "concat", "-safe", "0", "-i", str(list_file)], graph,
                      audio_path, srt_path, duration, out_mp4, preset)
    for f in frames_dir.iterdir():
        f.unlink()
    frames_dir.rmdir()


def render_visuals(
    scene: dict, build_dir: Path, img_path: str, audio_path: str, srt_path: str, duration: float,
    clip_path: str, args: argparse.Namespace, client,
) -> None:
    media = scene.get("media", "")
    if media:
        is_video = Path(media).suffix.lower() in VIDEO_EXTS
        width, height = media_size(media, img_path + ".first.png")
        if is_video or height > width:
            render_media_clip(scene, media, img_path, audio_path, srt_path, duration, clip_path, args.preset)
            return
        fit_to_canvas(media, img_path)
    elif scene["kind"] == "code" and not args.no_phone:
        render_typing_clip(scene, build_dir, audio_path, srt_path, duration, clip_path, args.preset)
        return
    else:
        create_scene_image(scene, img_path, client=client if args.ai_images else None)
    render_scene_clip(img_path, audio_path, srt_path, duration, clip_path, args.preset,
                      zoom=scene["kind"] != "code")


def write_shot_list(scenes: list[dict], build_dir: Path) -> None:
    """List which scenes still lack your own recording."""
    lines = []
    for scene in scenes:
        status = f"uses {scene['media']}" if scene["media"] else (
            f"no recording (add {Path(scene['image']).with_suffix('.mp4')})"
        )
        lines.append(f"{scene['id']} | {scene['title']} | {status}")
    (build_dir / "shotlist.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(f"  [SHOT] {line}" for line in lines))


def concat_scenes(clip_paths: list[str], build_dir: Path, final_output: Path) -> None:
    final_output.parent.mkdir(parents=True, exist_ok=True)
    list_file = build_dir / "concat_list.txt"
    with open(list_file, "w", encoding="utf-8") as f:
        for path in clip_paths:
            abs_path = os.path.abspath(path).replace("'", "'\\''")
            f.write(f"file '{abs_path}'\n")

    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(final_output),
        ]
    )


async def process_html_file(html_path: Path, args: argparse.Namespace, client) -> None:
    slug = html_path.stem
    build_dir = Path(args.build_dir) / slug
    build_dir.mkdir(parents=True, exist_ok=True)
    final_output = Path(args.output_dir) / f"{slug}.mp4"

    scenes = parse_html_to_scenes(
        html_path,
        voice=args.voice,
        rate=args.rate,
        pitch=args.pitch,
        max_chars=args.max_chars,
        topic=args.topic,
    )
    if not scenes:
        print(f"[WARN] No readable content found in {html_path}")
        return

    if not args.no_rewrite:
        if client is None:
            print("[WARN] No Gemini client: uncached scenes use page text, code gets no explanation.")
        for scene in scenes:
            rewrite_narration(scene, client, Path(args.narration_dir) / slug)

    (build_dir / "scenes.json").write_text(
        json.dumps(scenes, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    for scene in scenes:
        scene["media"] = find_media(scene)
        scene["phone"] = not args.no_phone
    write_shot_list(scenes, build_dir)

    manifest_path = build_dir / "manifest.json"
    manifest = {}
    if manifest_path.exists() and not args.force:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    sem = asyncio.Semaphore(args.tts_concurrency)
    rendered_clips: list[str] = []

    print(f"\n=== Processing {html_path.name} ({len(scenes)} scenes) ===")
    for scene in scenes:
        sid = scene["id"]
        fp = scene_fingerprint(scene)
        img_path = str(build_dir / f"{sid}.png")
        audio_path = str(build_dir / f"{sid}.m4a")
        srt_path = str(build_dir / f"{sid}.srt")
        clip_path = str(build_dir / f"{sid}.mp4")

        cached = manifest.get(sid)
        if (
            not args.force
            and cached
            and cached.get("fingerprint") == fp
            and os.path.exists(clip_path)
            and os.path.exists(audio_path)
        ):
            print(f"  [SKIP] {sid} - {scene['title']}")
            rendered_clips.append(clip_path)
            continue

        duration = await generate_audio(scene, audio_path, sem)
        create_srt(scene["speech"], duration, srt_path)
        render_visuals(scene, build_dir, img_path, audio_path, srt_path, duration, clip_path, args, client)

        manifest[sid] = {"fingerprint": fp, "duration": duration}
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        rendered_clips.append(clip_path)
        print(f"  [DONE] {sid} ({duration:.2f}s) - {scene['title']}")

    concat_scenes(rendered_clips, build_dir, final_output)
    print(f"Created video: {final_output}")


def ask_gemini(client, contents: str, label: str) -> str:
    """Send one text request, waiting and retrying on free-tier rate limits."""
    for attempt in range(4):
        try:
            time.sleep(FREE_TIER_PAUSE)
            res = client.models.generate_content(model=TEXT_MODEL, contents=contents)
            return (res.text or "").strip()
        except Exception as exc:
            if attempt == 3 or "429" not in str(exc):
                print(f"  [WARN] Gemini request failed for {label}: {exc}")
                break
            print(f"  [WAIT] Rate limit reached, pausing before retrying {label}")
            time.sleep(30 * (attempt + 1))
    return ""


def parse_steps(spec: str) -> list[int]:
    """Turn '1-9' or '5,7,8' into a sorted list of step numbers."""
    chosen: set[int] = set()
    for part in spec.split(","):
        first, _, last = part.strip().partition("-")
        chosen.update(range(int(first), int(last or first) + 1))
    if not chosen or min(chosen) < 1 or max(chosen) > len(PLAN_STEPS):
        raise ValueError(f"Steps must be between 1 and {len(PLAN_STEPS)}")
    return sorted(chosen)


def run_plan(args: argparse.Namespace, client) -> None:
    """Generate the 9-step channel plan as editable Markdown files."""
    if client is None:
        raise SystemExit("The plan needs google-genai installed and GEMINI_API_KEY set.")
    try:
        steps = parse_steps(args.steps)
    except ValueError as exc:
        raise SystemExit(f"Invalid --steps value '{args.steps}': {exc}")

    niche = args.niche or DEFAULT_NICHE
    slug = re.sub(r"[^a-z0-9]+", "-", niche.lower()).strip("-")
    out_dir = Path(args.plan_dir) / slug
    out_dir.mkdir(parents=True, exist_ok=True)

    fallback_topic = args.video_title or (
        DEFAULT_TITLE if niche == DEFAULT_NICHE else "the strongest idea in my video idea list"
    )
    title = fallback_topic
    video_topic = args.video_topic or title
    values = {
        "niche": niche,
        "audience": args.audience,
        "video_title": title,
        "video_topic": video_topic,
        "greeting": INTRO.format(topic=args.topic or f"lesson about {niche}"),
    }

    for num in steps:
        name, needs, template = PLAN_STEPS[num - 1]
        out_file = out_dir / f"{name}.md"
        if out_file.exists() and not args.force:
            print(f"  [SKIP] {out_file} already exists")
            continue
        context = ""
        for dep in needs:
            dep_file = out_dir / f"{PLAN_STEPS[dep - 1][0]}.md"
            if dep_file.exists():
                context += f"\n\n--- Earlier step {dep} ---\n{dep_file.read_text(encoding='utf-8')}"
            elif num == 6:
                raise SystemExit("Step 6 needs the script. Run step 5 first.")
        facts = f"\nEligibility facts: {YPP_FACTS}" if num in (1, 9) else ""
        request = f"{PLAN_RULES}{facts}\nMy niche: {niche}\n\n{template.format(**values)}{context}"
        text = ask_gemini(client, request, name)
        if not text:
            raise SystemExit(f"Stopped at step {num}. Run again to continue from here.")
        note = "> AI draft without live research. Verify facts and numbers before relying on them.\n\n"
        out_file.write_text(note + text + "\n", encoding="utf-8")
        print(f"  [DONE] {out_file}")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Plan a YouTube channel and convert HTML articles into narrated videos.")
    parser.add_argument("input", nargs="?", help="Path to an .html file or a folder containing .html files")
    parser.add_argument("--output-dir", default="output", help="Folder for final MP4 videos")
    parser.add_argument("--build-dir", default="build", help="Folder for intermediate scene files")
    parser.add_argument("--narration-dir", default="narration", help="Folder for editable narration scripts")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help="edge-tts neural voice")
    parser.add_argument("--rate", default="+0%", help="Speech rate (e.g. -5%, +5%)")
    parser.add_argument("--pitch", default="+0Hz", help="Speech pitch (e.g. -2Hz, +2Hz)")
    parser.add_argument("--max-chars", type=int, default=520, help="Max characters per visual scene")
    parser.add_argument("--preset", default="medium", help="FFmpeg x264 preset (fast, medium, slow)")
    parser.add_argument("--tts-concurrency", type=int, default=3, help="Parallel TTS tasks")
    parser.add_argument("--topic", default="", help="Words that finish 'another interesting ...'")
    parser.add_argument("--no-rewrite", action="store_true", help="Skip the Gemini narration rewrite")
    parser.add_argument("--ai-images", action="store_true", help="Generate Gemini images (paid)")
    parser.add_argument("--no-phone", action="store_true", help="Use flat code cards, not the phone")
    parser.add_argument("--force", action="store_true", help="Rebuild all scenes from scratch")
    parser.add_argument("--plan", action="store_true", help="Generate the 9-step YouTube plan")
    parser.add_argument("--steps", default="1-9", help="Plan steps to run, e.g. 1-9 or 5,7,8")
    parser.add_argument("--niche", default="", help=f"Channel niche (default: {DEFAULT_NICHE})")
    parser.add_argument("--audience", default=DEFAULT_AUDIENCE, help="Audience for the script")
    parser.add_argument("--video-title", default="", help="Title of the video being planned")
    parser.add_argument("--video-topic", default="", help="Topic, if different from the title")
    parser.add_argument("--plan-dir", default="plan", help="Folder for plan files")
    args = parser.parse_args()
    if not args.plan and not args.input:
        parser.error("give an HTML file or folder, or use --plan")

    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    client = genai.Client(api_key=api_key) if (genai is not None and api_key) else None

    if args.plan:
        run_plan(args, client)
        if not args.input:
            return

    target = Path(args.input)
    html_files = sorted(target.glob("*.html")) if target.is_dir() else [target]

    for html_file in html_files:
        await process_html_file(html_file, args, client)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except subprocess.CalledProcessError as exc:
        details = "\n".join((exc.stderr or "").strip().splitlines()[-8:])
        raise SystemExit(f"{exc.cmd[0]} failed:\n{details}")
