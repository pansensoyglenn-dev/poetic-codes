"""Settings, validation and user-facing errors. Keys come only from the environment (or a local .env file)."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path


class AppError(Exception):
    """A problem the user can fix. `hint` says how."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


PRESETS = {"landscape": (1920, 1080), "landscape720": (1280, 720), "vertical": (1080, 1920), "vertical720": (720, 1280)}
# Free video tools that can be plugged in (see generator.py). Each stays inert until <NAME>_CMD or <NAME>_URL is set.
EXTERNAL = ("wan2gp", "opensora", "hunyuan", "ltx2", "remotion", "hyperframes")
SOURCES = ("local", "agnes", "pexels", "pixabay", "cloudflare", "pexels_photo", "commons", "card") + EXTERNAL
AGNES_FREE_MODEL = "agnes-video-2.5-flash"  # free "for a limited time"; list price is $0.025 per second


def load_dotenv(path: str | Path = ".env") -> None:
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


def _num(name: str, default, kind=int):
    raw = _env(name, str(default))
    try:
        return kind(raw)
    except ValueError:
        raise AppError(f"{name} must be a number, but it is {raw!r}.", f"Remove {name} or set it to {default}.")


@dataclass
class Settings:
    resolution: str = "landscape"
    fps: int = 30
    voice: str = "en-US-AndrewNeural"
    rate: str = "+0%"
    tts: str = "edge"                 # edge | espeak | silent (silent is for testing)
    narrator: str = "Glenn"
    place: str = "the Philippines"
    people: str = "Filipino"
    sources: tuple = SOURCES
    captions: bool = True
    labels: bool = True               # on-screen note for AI and stock pictures
    letterbox: bool = False
    grain: int = 6                    # 0 = off
    dissolve: float = 0.6             # seconds
    words_per_scene: int = 18
    max_words: int = 10000
    crf: int = 22
    preset: str = "veryfast"
    max_mb: float = 0.0               # 0 = quality-based size
    music: str = ""
    footage_dir: str = "footage"
    out_dir: str = "out"
    pexels_key: str = field(default="", repr=False)
    pixabay_key: str = field(default="", repr=False)
    cf_account: str = field(default="", repr=False)
    cf_token: str = field(default="", repr=False)
    agnes_key: str = field(default="", repr=False)
    agnes_model: str = AGNES_FREE_MODEL
    agnes_allow_paid: bool = False
    agnes_base: str = "https://apihub.agnes-ai.com"
    agnes_clips: int = 12
    agnes_budget: float = 1800.0
    agnes_clip_timeout: float = 420.0
    agnes_gap: float = 65.0
    agnes_poll: float = 6.0
    pexels_base: str = "https://api.pexels.com"
    retries: int = 3
    backoff: float = 2.0

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        d = cls()
        return cls(
            resolution=_env("VIDEO_RESOLUTION", d.resolution), fps=_num("VIDEO_FPS", d.fps),
            voice=_env("TTS_VOICE", d.voice), rate=_env("TTS_RATE", d.rate), tts=_env("TTS_ENGINE", d.tts),
            narrator=_env("NARRATOR", d.narrator), place=_env("PLACE", d.place), people=_env("PEOPLE", d.people),
            max_words=_num("MAX_WORDS", d.max_words), max_mb=_num("MAX_MB", d.max_mb, float),
            music=_env("MUSIC_FILE"), footage_dir=_env("FOOTAGE_DIR", d.footage_dir), out_dir=_env("OUT_DIR", d.out_dir),
            pexels_key=_env("PEXELS_API_KEY"), pixabay_key=_env("PIXABAY_API_KEY"),
            cf_account=_env("CLOUDFLARE_ACCOUNT_ID"), cf_token=_env("CLOUDFLARE_API_TOKEN"),
            agnes_key=_env("AGNES_API_KEY"), agnes_model=_env("AGNES_MODEL", AGNES_FREE_MODEL),
            agnes_allow_paid=_env("AGNES_ALLOW_PAID") == "1", agnes_base=_env("AGNES_BASE", d.agnes_base).rstrip("/"),
            agnes_clips=_num("AGNES_MAX_CLIPS", d.agnes_clips),
            agnes_budget=_num("AGNES_BUDGET_SECONDS", d.agnes_budget, float),
            agnes_clip_timeout=_num("AGNES_CLIP_TIMEOUT", d.agnes_clip_timeout, float),
            agnes_gap=_num("AGNES_GAP_SECONDS", d.agnes_gap, float),
            agnes_poll=_num("AGNES_POLL_SECONDS", d.agnes_poll, float),
            pexels_base=_env("PEXELS_BASE", d.pexels_base).rstrip("/"),
        )

    @property
    def size(self) -> tuple[int, int]:
        if self.resolution in PRESETS:
            return PRESETS[self.resolution]
        try:
            w, h = (int(x) for x in self.resolution.lower().split("x"))
        except ValueError:
            raise AppError(f"Unknown resolution {self.resolution!r}.",
                           f"Use one of {', '.join(PRESETS)} or WIDTHxHEIGHT such as 1920x1080.")
        return w, h

    def validate(self) -> list[str]:
        """Raise AppError for blocking problems; return warnings for the rest."""
        w, h = self.size
        if w % 2 or h % 2 or min(w, h) < 240 or max(w, h) > 3840:
            raise AppError(f"Resolution {w}x{h} is not usable.", "Use even numbers between 240 and 3840.")
        if not 0.4 <= w / h <= 2.5:
            raise AppError(f"Aspect ratio of {w}x{h} is not supported.", "Use something between 9:16 and 21:9.")
        if not 12 <= self.fps <= 60:
            raise AppError(f"Frame rate {self.fps} is out of range.", "Use 24, 25 or 30.")
        if self.tts not in ("edge", "espeak", "silent"):
            raise AppError(f"Unknown voice engine {self.tts!r}.", "Use edge, espeak or silent.")
        for tool in ("ffmpeg", "ffprobe") + (("espeak-ng",) if self.tts == "espeak" else ()):
            if not shutil.which(tool):
                raise AppError(f"{tool} is not installed.", "On Ubuntu: sudo apt-get install -y ffmpeg espeak-ng")
        if self.tts == "edge":
            try:
                import edge_tts  # noqa: F401
            except ImportError:
                raise AppError("The edge-tts package is missing.", "Run: pip install edge-tts")
        unknown = [s for s in self.sources if s not in SOURCES]
        if unknown:
            raise AppError(f"Unknown picture source: {', '.join(unknown)}.", f"Choose from: {', '.join(SOURCES)}.")
        if self.music and not Path(self.music).is_file():
            raise AppError(f"Music file not found: {self.music}")
        notes = []
        if "pexels" in self.sources and not self.pexels_key:
            notes.append("No PEXELS_API_KEY: Pexels footage is off. A free key gives real moving footage.")
        if "agnes" in self.sources:
            if not self.agnes_key:
                notes.append("No AGNES_API_KEY: AI video clips are off.")
            elif self.agnes_model != AGNES_FREE_MODEL and not self.agnes_allow_paid:
                notes.append(f"Agnes model {self.agnes_model!r} may be billed, so it is off (AGNES_ALLOW_PAID=1 allows it).")
        for name in EXTERNAL:
            if name in self.sources:
                up = name.upper()
                if os.getenv(f"{up}_CMD", "").strip() or os.getenv(f"{up}_URL", "").strip():
                    notes.append(f"{name}: connected, used when stock footage does not match (up to {os.getenv(up + '_MAX_CLIPS', '6')} clips).")
        return notes

    @property
    def agnes_ready(self) -> bool:
        return bool("agnes" in self.sources and self.agnes_key and self.agnes_clips > 0
                    and (self.agnes_model == AGNES_FREE_MODEL or self.agnes_allow_paid))
