import asyncio
import os
import subprocess
import edge_tts

SPEECH_TEXT = os.getenv("SPEECH_TEXT", "Tiba-tiba na naman ako.").strip()
VOICE = os.getenv("TTS_VOICE", "fil-PH-AngeloNeural").strip()
INPUT_MEDIA = os.getenv("INPUT_MEDIA", "").strip()

BUILD_DIR = "build"
AUDIO_FILE = os.path.join(BUILD_DIR, "voice.m4a")
SUBTITLE_FILE = os.path.join(BUILD_DIR, "captions.srt")
OUTPUT_FILE = "final_video.mp4"


async def generate_audio(text: str, voice: str, output_path: str) -> float:
    if not text:
        duration = 3.5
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
                output_path,
            ],
            check=True,
        )
        return duration

    raw_mp3 = output_path.replace(".m4a", ".mp3")
    communicate = edge_tts.Communicate(text, voice, rate="-5%", pitch="-2Hz")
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
            output_path,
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
            output_path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(probe.stdout.strip())


def create_srt(text: str, duration: float, srt_path: str) -> None:
    if not text:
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


def render_video(media_path: str, audio_path: str, srt_path: str, has_text: bool, out_mp4: str) -> None:
    is_video = media_path.lower().endswith((".mp4", ".mov", ".webm", ".mkv"))

    sub_filter = ""
    if has_text:
        sub_filter = (
            f",subtitles={srt_path}:force_style='"
            f"Fontsize=24,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
            f"BorderStyle=1,Outline=2,Alignment=2,MarginV=35'"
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
            f"zoompan=z='min(zoom+0.0008,1.08)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1280x720:fps=30"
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


async def main() -> None:
    if not INPUT_MEDIA or not os.path.exists(INPUT_MEDIA):
        raise FileNotFoundError(
            f"Input media '{INPUT_MEDIA}' not found. Enter a valid path in input_media (e.g., clips/your_video.mp4)."
        )

    os.makedirs(BUILD_DIR, exist_ok=True)
    duration = await generate_audio(SPEECH_TEXT, VOICE, AUDIO_FILE)
    create_srt(SPEECH_TEXT, duration, SUBTITLE_FILE)
    render_video(INPUT_MEDIA, AUDIO_FILE, SUBTITLE_FILE, bool(SPEECH_TEXT), OUTPUT_FILE)
    print(f"Successfully rendered {OUTPUT_FILE} ({duration:.2f}s) from {INPUT_MEDIA}")


if __name__ == "__main__":
    asyncio.run(main())
