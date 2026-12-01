import asyncio
import os
import subprocess
import edge_tts

SCENES = [
    {
        "id": "scene_01",
        "media_base": "assets/scene_01",
        "speech": "Tiba-tiba na naman ako.",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-4Hz",
        "rate": "-5%",
        "image_prompt": (
            "A middle-aged Filipino congressman in a formal barong or suit, sitting inside "
            "a luxury car showroom or beside a brand new expensive SUV, smiling greedily while "
            "holding a thick envelope of cash, modern car dealership background, cinematic lighting, "
            "photorealistic, highly detailed face and hands"
        ),
    },
    {
        "id": "scene_02",
        "media_base": "assets/scene_02",
        "speech": "Ganito ang politika sa ating bansa, puro pera!",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-8Hz",
        "rate": "-3%",
        "image_prompt": (
            "A Filipino mayor in his 50s wearing a formal polo barong, sitting behind a large "
            "wooden desk in a municipal hall office, casually putting a thick stack of 1000-peso bills "
            "into a drawer while looking at the camera, Philippine flag and mayor's nameplate on the desk, "
            "realistic photography, dramatic side lighting"
        ),
    },
    {
        "id": "scene_03",
        "media_base": "assets/scene_03",
        "speech": "Bahala ang mamamayan ang magutom, basta kami ay busog na busog!",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-2Hz",
        "rate": "+0%",
        "image_prompt": (
            "A Filipino vice mayor in a formal shirt, leaning back in an office chair with a satisfied "
            "expression, holding a thick envelope of cash, municipal office interior with windows showing "
            "Philippine town, photorealistic, natural lighting, detailed facial expression of arrogance"
        ),
    },
    {
        "id": "scene_04",
        "media_base": "assets/scene_04",
        "speech": "Ang bait talaga ni Congressman!",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "+2Hz",
        "rate": "+5%",
        "image_prompt": (
            "A middle-aged Filipino man, president of the Association of Barangay Captains, wearing a "
            "formal polo, smiling widely while counting cash on a table, simple office or barangay hall "
            "setting, warm indoor lighting, photorealistic, highly detailed"
        ),
    },
    {
        "id": "scene_05",
        "media_base": "assets/scene_05",
        "speech": "Bahala na ang engineer kung paano pagkasyahin ang natirang 10 million!",
        "voice": "fil-PH-AngeloNeural",
        "pitch": "-3Hz",
        "rate": "+2%",
        "image_prompt": (
            "A Filipino barangay captain in casual formal attire, standing near a dusty construction site "
            "or simple barangay hall, putting money into his pocket while looking dismissive, rural "
            "Philippine barangay background, late afternoon light, realistic photography"
        ),
    },
    {
        "id": "scene_06",
        "media_base": "assets/scene_06",
        "speech": "",  # Silent action shot (or add a line if desired)
        "silence_duration": 3.5,
        "voice": "fil-PH-AngeloNeural",
        "pitch": "+0Hz",
        "rate": "+0%",
        "image_prompt": (
            "A Filipino contractor in a polo shirt and hard hat, standing at a construction site, "
            "secretly pocketing a thick wad of cash while looking around cautiously, small unfinished "
            "canal or tiny irrigation ditch visible behind him, rural Philippine setting, dusty and "
            "unfinished, photorealistic, documentary style"
        ),
    },
    {
        "id": "scene_07",
        "media_base": "assets/scene_07",
        "speech": "",  # Silent establishing shot (or add narration)
        "silence_duration": 4.0,
        "voice": "fil-PH-AngeloNeural",
        "pitch": "+0Hz",
        "rate": "+0%",
        "image_prompt": (
            "A very small, poorly built concrete canal only a few feet wide in a dry Philippine rural "
            "field, almost useless for irrigation, with a faded government project sign that says "
            "'Irrigation Project – 100 Million Pesos', empty and abandoned looking, harsh midday "
            "sunlight, photorealistic, sad and ironic atmosphere"
        ),
    },
]

BUILD_DIR = "build"
FINAL_OUTPUT = "final_video.mp4"


def resolve_media_path(media_base: str) -> str:
    for ext in (".mp4", ".mov", ".jpg", ".jpeg", ".png", ".webp"):
        candidate = f"{media_base}{ext}"
        if os.path.exists(candidate):
            return candidate
    raise FileNotFoundError(
        f"Missing media for '{media_base}'. Upload {media_base}.jpg or {media_base}.mp4."
    )


async def generate_audio(scene: dict, audio_path: str) -> float:
    speech = scene.get("speech", "").strip()
    if not speech:
        duration = float(scene.get("silence_duration", 3.5))
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=44100:cl=stereo",
                "-t",
                str(duration),
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                audio_path,
            ],
            check=True,
        )
        return duration

    raw_mp3 = audio_path.replace(".m4a", ".mp3")
    communicate = edge_tts.Communicate(
        speech,
        scene["voice"],
        rate=scene.get("rate", "+0%"),
        pitch=scene.get("pitch", "+0Hz"),
    )
    await communicate.save(raw_mp3)

    # Pad 0.4s silence at the end of speech for natural pacing and convert to uniform AAC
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

    result = subprocess.run(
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
    return float(result.stdout.strip())


def create_srt(text: str, duration: float, srt_path: str) -> None:
    if not text.strip():
        with open(srt_path, "w", encoding="utf-8") as f:
            f.write("")
        return

    end_sec = max(duration - 0.15, 1.5)
    hours = int(end_sec // 3600)
    minutes = int((end_sec % 3600) // 60)
    seconds = int(end_sec % 60)
    millis = int((end_sec - int(end_sec)) * 1000)

    srt_content = (
        f"1\n"
        f"00:00:00,000 --> {hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}\n"
        f"{text}\n"
    )
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write(srt_content)


def render_scene_clip(
    media_path: str, audio_path: str, srt_path: str, speech: str, out_mp4: str
) -> None:
    is_video = media_path.lower().endswith((".mp4", ".mov", ".webm"))

    sub_filter = ""
    if speech.strip():
        sub_filter = (
            f",subtitles={srt_path}:force_style='"
            f"Fontsize=22,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
            f"BorderStyle=1,Outline=2,Alignment=2,MarginV=32'"
        )

    if is_video:
        vf = (
            f"scale=1280:720:force_original_aspect_ratio=decrease,"
            f"pad=1280:720:(ow-iw)/2:(oh-ih)/2,fps=30"
            f"{sub_filter},format=yuv420p"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-stream_loop",
            "-1",
            "-i",
            media_path,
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
        ]
    else:
        vf = (
            f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
            f"zoompan=z='min(zoom+0.0007,1.08)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1280x720:fps=30"
            f"{sub_filter},format=yuv420p"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            media_path,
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
        ]

    subprocess.run(cmd, check=True)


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
    rendered_clips = []

    for scene in SCENES:
        sid = scene["id"]
        media_path = resolve_media_path(scene["media_base"])
        audio_path = os.path.join(BUILD_DIR, f"{sid}.m4a")
        srt_path = os.path.join(BUILD_DIR, f"{sid}.srt")
        clip_path = os.path.join(BUILD_DIR, f"{sid}.mp4")

        duration = await generate_audio(scene, audio_path)
        create_srt(scene["speech"], duration, srt_path)
        render_scene_clip(media_path, audio_path, srt_path, scene["speech"], clip_path)
        rendered_clips.append(clip_path)
        print(f"Rendered {sid} ({duration:.2f}s)")

    concat_scenes(rendered_clips, FINAL_OUTPUT)
    print(f"All scenes merged into {FINAL_OUTPUT}")


if __name__ == "__main__":
    asyncio.run(main())
