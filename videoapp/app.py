#!/usr/bin/env python3
"""Command-line app. Examples:
  python videoapp/app.py check
  python videoapp/app.py make video-jobs/my-essay.json
  python videoapp/app.py make --match province --resolution vertical
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from pathlib import Path

from config import PRESETS, SOURCES, AppError, Settings


class Progress:
    """A progress bar with `rich` when installed; plain lines otherwise (and in CI logs)."""

    def __init__(self):
        self.bar, self.tasks, self.shown = None, {}, {}
        if sys.stdout.isatty():
            try:
                from rich.progress import BarColumn, Progress as Rich, TextColumn, TimeElapsedColumn
                self.bar = Rich(TextColumn("{task.description:22}"), BarColumn(), TextColumn("{task.completed}/{task.total}"),
                                TimeElapsedColumn())
            except ImportError:
                pass

    def __enter__(self):
        if self.bar:
            self.bar.start()
        return self

    def __exit__(self, *exc):
        if self.bar:
            self.bar.stop()

    def update(self, stage, done, total):
        if self.bar:
            if stage not in self.tasks:
                self.tasks[stage] = self.bar.add_task(stage, total=total)
            self.bar.update(self.tasks[stage], completed=done)
            return
        step = done * 10 // total
        if step != self.shown.get(stage):
            self.shown[stage] = step
            print(f"[{stage}] {'#' * step}{'.' * (10 - step)} {done}/{total}", flush=True)

    def log(self, message):
        if self.bar:
            self.bar.console.print(message, markup=False)
        else:
            print("  " + message, flush=True)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="app.py", description="Turn an article into a documentary-style MP4.")
    sub = p.add_subparsers(dest="command", required=True)
    for name, text in (("make", "make a video"), ("check", "check tools, keys and settings")):
        c = sub.add_parser(name, help=text)
        if name == "make":
            c.add_argument("input", nargs="?", help="job .json, .html, .md or .txt file")
            c.add_argument("--match", help="use the video-jobs/*.json file whose name contains this word")
        c.add_argument("--resolution", help=f"{', '.join(PRESETS)} or WIDTHxHEIGHT")
        c.add_argument("--fps", type=int)
        c.add_argument("--tts", choices=["edge", "espeak", "silent"])
        c.add_argument("--voice")
        c.add_argument("--place", help="where the story happens (a place saved in the job wins)")
        c.add_argument("--sources", help=f"order of picture sources: {','.join(SOURCES)}")
        c.add_argument("--ai-clips", type=int, help="most Agnes clips per video")
        c.add_argument("--max-words", type=int)
        c.add_argument("--max-mb", type=float, help="target file size; 0 = best quality")
        c.add_argument("--music")
        c.add_argument("--letterbox", action="store_true", help="cinema bars on landscape video")
        c.add_argument("--no-captions", action="store_true")
        c.add_argument("--out")
        c.add_argument("--debug", action="store_true")
    return p


def settings_from(args) -> Settings:
    cfg = Settings.from_env()
    for flag, attr in (("resolution", "resolution"), ("fps", "fps"), ("tts", "tts"), ("voice", "voice"), ("place", "place"),
                       ("ai_clips", "agnes_clips"), ("max_words", "max_words"), ("max_mb", "max_mb"), ("music", "music"),
                       ("out", "out_dir")):
        value = getattr(args, flag)
        if value is not None and value != "":
            setattr(cfg, attr, value)
    if args.sources:
        cfg.sources = tuple(s.strip() for s in args.sources.split(",") if s.strip())
    cfg.letterbox = args.letterbox
    cfg.captions = not args.no_captions
    return cfg


def find_job(args) -> str:
    if args.input:
        return args.input
    if args.match:
        found = sorted(p for p in Path("video-jobs").glob("*.json") if args.match.lower() in p.name.lower())
        if len(found) == 1:
            return str(found[0])
        raise AppError(f"{len(found)} job files contain {args.match!r}." + "".join(f"\n  {p.name}" for p in found[:10]),
                       "Use a word that appears in exactly one file name.")
    raise AppError("No input given.", "Pass a file, or --match WORD to pick a file in video-jobs.")


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = settings_from(args)
        if args.command == "check":
            for note in cfg.validate():
                print("note:", note)
            w, h = cfg.size
            print(f"Ready: {w}x{h} at {cfg.fps} fps, voice engine {cfg.tts}, AI clips {'on' if cfg.agnes_ready else 'off'}")
            return 0
        source = find_job(args)
        from generator import generate
        start = time.time()
        with Progress() as ui:
            r = generate(source, cfg, progress=ui.update, log=ui.log)
        summary = (f"Done in {(time.time() - start) / 60:.1f} min: {r['path']}\n"
                   f"{r['width']}x{r['height']}, {r['seconds'] / 60:.1f} min, {r['mb']:.1f} MB, H.264 + AAC\n"
                   f"{r['moving']} of {r['scenes']} scenes use moving video; sources: "
                   + ", ".join(f"{k} {v}" for k, v in sorted(r["sources"].items())))
        print(summary)
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                f.write("```\n" + summary + "\n```\n")
        return 0
    except KeyboardInterrupt:
        print("Stopped.")
        return 130
    except Exception as e:
        if isinstance(e, ImportError):
            e = AppError(f"A Python package is missing: {e.name}.", "Run: pip install -r videoapp/requirements.txt")
        known = isinstance(e, AppError)
        message = str(e) if known else f"Unexpected problem: {type(e).__name__}"
        hint = e.hint if known else "Run again with --debug to see the details."
        print(f"\nERROR: {message}\n{hint}", file=sys.stderr)
        if os.getenv("GITHUB_ACTIONS"):
            print("::error title=Video not made::" + message.replace("%", "%25").replace("\n", " "))
        if args.debug:
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
