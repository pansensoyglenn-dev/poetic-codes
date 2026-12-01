import asyncio
import os
import subprocess
import textwrap
import edge_tts
from PIL import Image, ImageDraw, ImageFont

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

SCENES = [
    {
        "id": "scene_01",
        "title": "Scene 1: Congressman",
        "speech": "Tiba-tiba na naman ako.",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-4Hz",
        "rate": "-5%",
        "bg_top": (18, 24, 38),
        "bg_bottom": (48, 34, 18),
        "accent": (212, 175, 55),
        "image": "assets/scene_01.png",
        "prompt": (
            "Middle-aged Filipino congressman in formal barong or suit, luxury car showroom "
            "or expensive SUV, holding thick envelope of cash, cinematic lighting"
        ),
    },
    {
        "id": "scene_02",
        "title": "Scene 2: Mayor",
        "speech": "Ganito ang politika sa ating bansa, puro pera!",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-8Hz",
        "rate": "-3%",
        "bg_top": (22, 26, 34),
        "bg_bottom": (56, 22, 22),
        "accent": (220, 95, 75),
        "image": "assets/scene_02.png",
        "prompt": (
            "Filipino mayor in his 50s in formal polo barong at wooden desk in municipal hall, "
            "putting stack of 1000-peso bills into drawer, dramatic side lighting"
        ),
    },
    {
        "id": "scene_03",
        "title": "Scene 3: Vice Mayor",
        "speech": "Bahala ang mamamayan ang magutom, basta kami ay busog na busog!",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-2Hz",
        "rate": "+0%",
        "bg_top": (20, 30, 42),
        "bg_bottom": (64, 42, 20),
        "accent": (230, 165, 60),
        "image": "assets/scene_03.png",
        "prompt": (
            "Filipino vice mayor in formal shirt leaning back in office chair, holding thick "
            "envelope of cash, municipal office windows overlooking Philippine town"
        ),
    },
    {
        "id": "scene_04",
        "title": "Scene 4: ABC President",
        "speech": "Ang bait talaga ni Congressman!",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "+2Hz",
        "rate": "+5%",
        "bg_top": (36, 28, 20),
        "bg_bottom": (68, 50, 28),
        "accent": (240, 190, 80),
        "image": "assets/scene_04.png",
        "prompt": (
            "Middle-aged Filipino man, president of Association of Barangay Captains, in formal "
            "polo counting cash on table, warm indoor lighting"
        ),
    },
    {
        "id": "scene_05",
        "title": "Scene 5: Barangay Captain",
        "speech": "Bahala na ang engineer kung paano pagkasyahin ang natirang 10 million!",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-3Hz",
        "rate": "+2%",
        "bg_top": (45, 30, 20),
        "bg_bottom": (85, 52, 26),
        "accent": (235, 130, 65),
        "image": "assets/scene_05.png",
        "prompt": (
            "Filipino barangay captain in casual formal attire near dusty site or barangay hall, "
            "pocketing money, rural Philippine late afternoon light"
        ),
    },
    {
        "id": "scene_06",
        "title": "Scene 6: Contractor",
        "speech": "Tahimik lang tayo para tuloy ang proyekto.",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-5Hz",
        "rate": "+0%",
        "bg_top": (28, 32, 28),
        "bg_bottom": (62, 54, 34),
        "accent": (180, 190, 95),
        "image": "assets/scene_06.png",
        "prompt": (
            "Filipino contractor in polo shirt and hard hat at construction site, pocketing "
            "wad of cash beside unfinished irrigation canal, documentary style"
        ),
    },
    {
        "id": "scene_07",
        "title": "Scene 7: Irrigation Project – 100 Million Pesos",
        "speech": "Irrigation Project – 100 Million Pesos.",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-6Hz",
        "rate": "-8%",
        "bg_top": (58, 46, 28),
        "bg_bottom": (96, 74, 42),
        "accent": (225, 185, 110),
        "image": "assets/scene_07.png",
        "prompt": (
            "Small poorly built concrete canal in dry Philippine rural field with faded sign "
            "'Irrigation Project - 100 Million Pesos', harsh midday sunlight"
        ),
    },
]

BUILD_DIR = "build"
FINAL_OUTPUT = "final_video.mp4"
WIDTH = 1280
HEIGHT = 720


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
    img = Image.new("RGB", (WIDTH, HEIGHT), scene["bg_top"])
    draw = ImageDraw.Draw(img)

    r1, g1, b1 = scene["bg_top"]
    r2, g2, b2 = scene["bg_bottom"]
    for y in range(HEIGHT):
        t = y / max(HEIGHT - 1, 1)
        row_color = (
            int(r1 + (r2 - r1) * t),
            int(g1 + (g2 - g1) * t),
            int(b1 + (b2 - b1) * t),
        )
        draw.line([(0, y), (WIDTH, y)], fill=row_color)

    accent = scene["accent"]
    draw.rectangle([48, 48, WIDTH - 48, HEIGHT - 48], outline=accent, width=3)
    draw.rectangle([48, 48, WIDTH - 48, 108], fill=accent)

    title_font = load_font(28, bold=True)
    quote_font = load_font(38, bold=True)
    desc_font = load_font(22, bold=False)

    draw.text((72, 62), scene["title"], fill=(15, 18, 24), font=title_font)

    wrapped_quote = "\n".join(textwrap.wrap(f'"{scene["speech"]}"', width=44))
    draw.multiline_text(
        (80, 175),
        wrapped_quote,
        fill=(255, 255, 255),
        font=quote_font,
        spacing=14,
    )

    draw.line([(80, 380), (WIDTH - 80, 380)], fill=accent, width=2)

    wrapped_prompt = "\n".join(textwrap.wrap(scene["prompt"], width=78))
    draw.multiline_text(
        (80, 415),
        wrapped_prompt,
        fill=(215, 220, 228),
        font=desc_font,
        spacing=10,
    )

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


def create_scene_image(scene: dict, img_path: str, client=None) -> None:
    # 1. Use local pre-made image if available
    local_img = scene.get("image")
    if local_img and os.path.exists(local_img):
        fit_to_canvas(local_img, img_path)
        return

    # 2. Generate via Gemini image model if configured
    if client is not None and types is not None and os.getenv("GEMINI_API_KEY"):
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash-image",
                contents=f"Generate a 16:9 widescreen scene illustration: {scene['prompt']}",
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                ),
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
                        return
        except Exception as exc:
            print(f"[WARN] Image generation failed for {scene['id']}: {exc}")

    # 3. Fallback to styled text card
    create_fallback_card(scene, img_path)


async def generate_audio(scene: dict, audio_path: str) -> float:
    raw_mp3 = audio_path.replace(".m4a", ".mp3")
    communicate = edge_tts.Communicate(
        scene["speech"],
        scene["voice"],
        rate=scene.get("rate", "+0%"),
        pitch=scene.get("pitch", "+0Hz"),
    )
    await communicate.save(raw_mp3)

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            raw_mp3,
            "-af",
            "apad=pad_dur=0.4",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            audio_path,
        ],
        check=True,
    )

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            audio_path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(probe.stdout.strip())


def create_srt(text: str, duration: float, srt_path: str) -> None:
    end_sec = max(duration - 0.15, 1.5)
    hours = int(end_sec // 3600)
    minutes = int((end_sec % 3600) // 60)
    seconds = int(end_sec % 60)
    millis = int((end_sec - int(end_sec)) * 1000)

    wrapped_lines = "\n".join(textwrap.wrap(text, width=48))
    srt_content = (
        f"1\n"
        f"00:00:00,000 --> {hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}\n"
        f"{wrapped_lines}\n"
    )
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write(srt_content)


def render_scene_clip(
    img_path: str, audio_path: str, srt_path: str, duration: float, out_mp4: str
) -> None:
    frames = max(int(duration * 30) + 30, 90)
    safe_srt = srt_path.replace("\\", "/").replace(":", "\\:")
    vf = (
        f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
        f"zoompan=z='min(zoom+0.0005,1.08)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1280x720:fps=30,"
        f"subtitles='{safe_srt}':force_style='"
        f"Fontsize=22,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
        f"BorderStyle=1,Outline=2,Alignment=2,MarginV=32',"
        f"format=yuv420p"
    )
    subprocess.run(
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
            "medium",
            "-crf",
            "20",
            "-c:a",
            "copy",
            "-shortest",
            out_mp4,
        ],
        check=True,
    )


def concat_scenes(clip_paths: list[str], final_output: str) -> None:
    list_file = os.path.join(BUILD_DIR, "concat_list.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for path in clip_paths:
            abs_path = os.path.abspath(path).replace("'", "'\\''")
            f.write(f"file '{abs_path}'\n")

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            list_file,
            "-c",
            "copy",
            final_output,
        ],
        check=True,
    )


async def main() -> None:
    os.makedirs(BUILD_DIR, exist_ok=True)
    client = None
    if genai is not None and os.getenv("GEMINI_API_KEY"):
        client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

    rendered_clips = []

    for scene in SCENES:
        sid = scene["id"]
        img_path = os.path.join(BUILD_DIR, f"{sid}.png")
        audio_path = os.path.join(BUILD_DIR, f"{sid}.m4a")
        srt_path = os.path.join(BUILD_DIR, f"{sid}.srt")
        clip_path = os.path.join(BUILD_DIR, f"{sid}.mp4")

        create_scene_image(scene, img_path, client=client)
        duration = await generate_audio(scene, audio_path)
        create_srt(scene["speech"], duration, srt_path)
        render_scene_clip(img_path, audio_path, srt_path, duration, clip_path)
        rendered_clips.append(clip_path)
        print(f"Rendered {sid} ({duration:.2f}s)")

    concat_scenes(rendered_clips, FINAL_OUTPUT)
    print(f"Successfully created {FINAL_OUTPUT}")


if __name__ == "__main__":
    asyncio.run(main())
