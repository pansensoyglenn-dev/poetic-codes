SCRIPT_VERSION = "2026-12-31-tutorial-v34-output-after-explaining"
import asyncio
import base64
import html as htmllib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup, Tag
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pygments import lex
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.token import Token

W, H, FPS = 1280, 720, 25
VOICE = os.environ.get("TTS_VOICE", "").strip() or "en-US-AndrewNeural"
VOICE_FALLBACKS = ["en-US-ChristopherNeural", "en-PH-JamesNeural"]
RATE = os.environ.get("TTS_RATE", "+0%")
MAX_WORDS = int(os.environ.get("MAX_WORDS", "2500"))
PAGE_LINES = int(os.environ.get("PAGE_LINES", "16"))
SLIDE_WORDS = int(os.environ.get("SLIDE_WORDS", "55"))
TYPE_CPS = float(os.environ.get("TYPE_CPS", "28"))
TYPE_FPS = int(os.environ.get("TYPE_FPS", "10"))
FULL_LINES = int(os.environ.get("FULL_LINES", "60"))
SPLIT_MINUTES = float(os.environ.get("SPLIT_MINUTES", "12"))
SPLIT_MODE = os.environ.get("SPLIT", "auto")
LAPTOP_WORDS = int(os.environ.get("LAPTOP_WORDS", "26"))
EXPLAIN_CODE = os.environ.get("EXPLAIN_CODE", "0") == "1"
CF_ACCOUNT = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
CF_TOKEN = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
LLM_MODEL = os.environ.get("LLM_MODEL", "@cf/meta/llama-3.1-8b-instruct")
BRAND = os.environ.get("BRAND", "Poetic Bytes")
SITE_URL = os.environ.get("SITE_URL", "https://poetic-codes.vercel.app").strip()
YT_HANDLE = os.environ.get("YT_HANDLE", "@PoeticBytes").strip()
YT_URL = os.environ.get("YT_URL", "https://www.youtube.com/" + YT_HANDLE).strip()
MID_MIN = int(os.environ.get("MID_MIN_SCENES", "14"))
OUT_DIR = Path(os.environ.get("OUT_DIR", "out"))
TTS_FAKE = os.environ.get("TTS_FAKE") == "1"
SHOW_OUTPUT = os.environ.get("SHOW_OUTPUT", "1") != "0"
NARRATE_CODE = os.environ.get("NARRATE_CODE", "1") != "0"     # explain each example while it is typed, then run it
RUN_STEPWISE = os.environ.get("RUN_STEPWISE", "1") != "0"     # run the code one example at a time while it is typed
RUN_PAUSE = float(os.environ.get("RUN_PAUSE", "1.8"))
RUN_MAX_STAGES = int(os.environ.get("RUN_MAX_STAGES", "6"))
OUT_LINES = int(os.environ.get("OUT_LINES", "9"))
RUN_TIMEOUT = float(os.environ.get("RUN_TIMEOUT", "8"))
MIN_CODE_BLOCKS = int(os.environ.get("MIN_CODE_BLOCKS", "0"))
WEB_W, WEB_H = int(os.environ.get("WEB_W", "1000")), int(os.environ.get("WEB_H", "620"))
UA = "tutorial-video-bot/1.0 (+https://poetic-bytes.vercel.app)"

BG1, BG2 = (11, 18, 28), (17, 32, 52)
PANEL, CODE_BG = (15, 28, 47), (10, 26, 36)
BLUE, BLUE_DEEP, BLUE_LT = (75, 139, 190), (48, 105, 152), (120, 185, 230)
GOLD, TEXT, MUTED = (255, 217, 102), (226, 232, 240), (139, 163, 191)
PADX = 90
CINEMA = os.environ.get("CINEMA", "1") != "0"
CINEMA_ZOOM = float(os.environ.get("CINEMA_ZOOM", "0.07"))
CINEMA_UP = int(os.environ.get("CINEMA_UP", "2"))
CINEMA_FADE = float(os.environ.get("CINEMA_FADE", "0.4"))
CINEMA_VIGNETTE = os.environ.get("CINEMA_VIGNETTE", "1") != "0"
WRITE_LEADS = ["Let's write the code for {}.", "Now let's type out {}.", "Time to code {}.", "Let's build {} step by step."]
LOOK_LEADS = ["Let's look at the {}.", "Here is the {}.", "Now the {}."]
NEXT_LEADS = ["Now the next part.", "Let's continue.", "And now, the rest of the code."]

SKIP_TAGS = {"script", "style", "button", "svg", "i", "nav", "form", "input", "textarea", "select", "iframe",
             "noscript", "canvas", "audio", "video", "footer", "header"}
SKIP_CLASS = re.compile(r"(^|\s)(tags|desc-meta|code-header|code-actions|section-label|hero|nav-bar|toc|ad-slot|"
                        r"quiz|runner|output|output-panel|console|breadcrumb|ad-container|ad-label|faq-toggle|line-notes)(\s|$)")
INTRO_SECTIONS = {"intro", "introduction", "why"}   # page sections the video jumps over
SKIP_SECTION = re.compile(r"quiz|knowledge|question|comment|share|newsletter|subscribe|related|footer|follow|social|connect|\btoc\b|table of contents", re.I)
EMOJI = re.compile("[\U00010000-\U0010ffff\u2300-\u23ff\u2600-\u27bf\u2b00-\u2bff\u2190-\u21ff\ufe0f\u200d]")


def log(*a):
    print(*a, flush=True)


def run(cmd):
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {(p.stderr or b'').decode('utf-8', 'replace')[-800:]}")
    return p


def screen_clean(t):
    t = EMOJI.sub("", t or "")
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s+([,.;:!?)\]])", r"\1", t)
    return re.sub(r"([(\[])\s+", r"\1", t)


def speak_clean(t):
    t = screen_clean(t)
    t = re.sub(r"\bJunsay\b", "Hoonsaai", t, flags=re.I)
    t = t.replace("&", " and ").replace("\u2192", " to ").replace("\u2014", ", ").replace("\u2013", ", ")
    t = t.replace("\u00b7", ", ").replace("`", "").replace("()", "")
    t = re.sub(r"__(\w+?)__", r"dunder \1", t)
    t = re.sub(r"\.py\b", " dot py", t)
    t = re.sub(r"(?<=\w)_(?=\w)", " ", t)
    t = re.sub(r"@(\w+)", r"at \1", t)
    t = re.sub(r"(?<![\w/])/(\w+)", r"slash \1", t)
    t = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"\s+([,.;:!?])", r"\1", t)


def el_text(el):
    return screen_clean(el.get_text(""))


def split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", text)
    return [p.strip() for p in parts if p.strip()]


def chunk_text(text, limit):
    out, cur, n = [], [], 0
    for s in split_sentences(text):
        w = len(s.split())
        if cur and n + w > limit:
            out.append(" ".join(cur))
            cur, n = [], 0
        cur.append(s)
        n += w
    if cur:
        out.append(" ".join(cur))
    return out


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:60] or "tutorial"


def get_page(src):
    if re.match(r"https?://", src):
        r = requests.get(src, headers={"User-Agent": UA}, timeout=60)
        r.raise_for_status()
        return r.text, src
    if not Path(src).is_file():
        raise SystemExit(f"'{src}' is not a page link or a file. The page box needs the lesson's link, "
                         "for example https://poetic-bytes.vercel.app/python-basics.html (not its title).")
    return Path(src).read_text(encoding="utf-8", errors="replace"), ""


class Builder:
    def __init__(self, limit=None):
        self.limit = limit or MAX_WORDS
        self.scenes = []
        self.heading = ""
        self.spoken = ""
        self.label = ""
        self.words = 0
        self.cur = None
        self.walk_mode = False   # v27: page marked data-walkthrough, each code block is explained by the paragraph under it
        self.note = ""
        self.skip = set()

    def room(self, speech):
        return self.words + len(speech.split()) <= self.limit

    def add(self, **sc):
        sp = sc.get("speech", "")
        if sp:
            if not self.room(sp):
                return False
            self.words += len(sp.split())
        self.scenes.append(sc)
        return True

    def lead(self, body_speech):
        if self.heading and self.heading != self.spoken:
            self.spoken = self.heading
            return speak_clean(self.heading) + ". " + body_speech
        return body_speech


    def paragraph(self, text):
        text = screen_clean(text)
        if re.match(r"(?i)this is the written version", text):
            return
        if len(text.split()) < 3 or text[:1] in "\u2014\u2013-":
            return
        if self.cur and self.cur["heading"] == self.heading:
            for chunk in chunk_text(text, LAPTOP_WORDS):
                self.add(kind="laptop_text", heading=self.heading, body=chunk, code=self.cur,
                         speech=speak_clean(chunk))
            return
        for chunk in chunk_text(text, SLIDE_WORDS):
            self.add(kind="text", heading=self.heading, body=chunk, speech=self.lead(speak_clean(chunk)))

    def bullets(self, items):
        items = [screen_clean(i) for i in items if len(screen_clean(i).split()) >= 2]
        if self.cur and self.cur["heading"] == self.heading:
            for it in items:
                for chunk in chunk_text(it, LAPTOP_WORDS):
                    self.add(kind="laptop_text", heading=self.heading, body=chunk, code=self.cur,
                             speech=speak_clean(chunk))
            return
        group, n = [], 0
        for it in items + [None]:
            w = len(it.split()) if it else 0
            if group and (it is None or n + w > SLIDE_WORDS + 15):
                speech = ". ".join(speak_clean(g).rstrip(".") for g in group) + "."
                self.add(kind="text", heading=self.heading, items=group, speech=self.lead(speech))
                group, n = [], 0
            if it:
                group.append(it)
                n += w

    def code(self, code, is_full=False, lang="python"):
        code = textwrap.dedent(code.expandtabs(4)).strip("\n")
        code = "\n".join(l.rstrip() for l in code.split("\n"))
        if not code.strip():
            return
        if is_full:
            self.add(kind="text", heading=self.heading or "Full source code",
                     body="The complete source code is on the page. You can copy it, or run it in your browser.",
                     speech=self.lead("The complete source code is on the page. You can copy it, or run it right in your browser."))
            return
        pages = page_code(code.split("\n"))
        label, self.label = self.label, ""
        name = label or re.sub(r"^\d+(\.\d+)*\.?\s*", "", screen_clean(self.heading))
        fname = file_name(name, lang)
        self.spoken = self.heading
        out = run_snippet(code, lang) if (SHOW_OUTPUT and lang in ("python", "javascript", "js")) else []
        if NARRATE_CODE and lang == "python":
            all_lines = code.split("\n")
            chunks = chunk_code(all_lines)
            ws, prev_out, first = 0, [], True
            for ci, (a, b) in enumerate(chunks):
                end = b
                while end > a and not all_lines[end - 1].strip():
                    end -= 1
                if end - ws > PAGE_LINES:
                    ws = a
                lines = all_lines[ws:end]
                pre = sum(len(x) + 1 for x in all_lines[ws:a])
                cum = run_snippet("\n".join(all_lines[:end])) if (SHOW_OUTPUT and out) else []
                new_out = cum[len(prev_out):] if cum[:len(prev_out)] == prev_out else cum
                prev_out = cum
                say = narrate_chunk(all_lines[a:end], new_out)
                if self.note and first:
                    sp_ = speak_output(new_out)
                    tail = ("Run it, and the terminal shows " + (sp_[0] if len(sp_) == 1 else sp_[0] + ", and then " + sp_[1]) + ".") if sp_ else ""
                    say = (self.note + " " + tail).strip()
                    self.note = ""
                if first:
                    lead = LOOK_LEADS[len(self.scenes) % len(LOOK_LEADS)].format(speak_clean(label)) if label else (write_lead(name, len(self.scenes)) if name else "Let's write this code.")
                    say = lead + " " + say
                else:
                    say = say or NEXT_LEADS[len(self.scenes) % len(NEXT_LEADS)]
                cap = (comment_intro(all_lines[a]) if all_lines[a].lstrip().startswith("#") else "") or say
                self.add(kind="code", heading=self.heading, name=name, fname=fname, lang=lang, lines=lines, start=ws + 1,
                         full=all_lines, pre=pre, cap=cap, part=(ci + 1, len(chunks)), speech=say,
                         chapter=(name if first and not label else ""), out=cum)
                first = False
            lines, start = all_lines[ws:], ws + 1
            self.cur = {"heading": self.heading, "lines": lines, "start": start, "fname": fname, "lang": lang, "out": out}
            return
        for k, (lines, start) in enumerate(pages):
            if k == 0:
                if label:
                    speech = LOOK_LEADS[len(self.scenes) % len(LOOK_LEADS)].format(speak_clean(label))
                else:
                    speech = write_lead(name, len(self.scenes)) if name else "Let's write this code."
            else:
                speech = NEXT_LEADS[len(self.scenes) % len(NEXT_LEADS)]
            last_page = k == len(pages) - 1
            if out and last_page:
                speech += " Run it, and the terminal shows the output."
            self.add(kind="code", heading=self.heading, name=name, fname=fname, lang=lang, lines=lines, start=start, full=code.split("\n"),
                     part=(k + 1, len(pages)), speech=speech, chapter=(name if k == 0 and not label else ""),
                     out=(out if last_page else []))
        lines, start = pages[-1]
        self.cur = {"heading": self.heading, "lines": lines, "start": start, "fname": fname, "lang": lang, "out": out}
        if EXPLAIN_CODE:
            extra = explain_code(code, name)
            for chunk in chunk_text(extra, LAPTOP_WORDS) if extra else []:
                self.add(kind="laptop_text", heading=self.heading, body=chunk, code=self.cur, speech=chunk)

    def table(self, rows):
        rows = [[screen_clean(c) for c in r] for r in rows if any(screen_clean(c) for c in r)]
        if len(rows) < 2:
            return
        head, body = rows[0], rows[1:]
        for k in range(0, len(body), 6):
            part = body[k:k + 6]
            sp = ". ".join(", ".join(speak_clean(c) for c in r if c) for r in part) + "."
            intro = "Here is a quick reference. " if k == 0 else ""
            self.add(kind="table", heading=self.heading, head=head, rows=part, speech=self.lead(intro + sp))


    def walk(self, node, first_h2):
        for ch in node.children:
            if not isinstance(ch, Tag):
                continue
            name = ch.name
            cls = " ".join(ch.get("class") or [])
            if name in SKIP_TAGS or SKIP_CLASS.search(cls):
                continue
            if name in ("h2", "h3", "h4"):
                if name != "h4" and ch is not first_h2:
                    self.heading = el_text(ch)
                continue
            if name == "blockquote" and not ch.find(["p", "pre", "ul", "ol", "table"]):
                self.paragraph(ch.get_text(""))
                continue
            if name in ("div", "span") and not ch.find(["p", "pre", "ul", "ol", "table", "h2", "h3", "h4", "div"]):
                nxt = ch.find_next_sibling()
                txt = screen_clean(ch.get_text(""))
                if nxt is not None and nxt.find("pre") is not None and 2 <= len(txt) <= 80:
                    self.label = txt
                    continue
            if name in ("div", "span") and not ch.find(["p", "pre", "ul", "ol", "table", "h2", "h3", "h4", "div", "section"]):
                self.paragraph(ch.get_text(""))
                continue
            if name == "p":
                if id(ch) in self.skip:
                    continue
                self.paragraph(ch.get_text(""))
            elif name in ("ul", "ol"):
                self.bullets([li.get_text("") for li in ch.find_all("li", recursive=False)])
            elif name == "pre":
                full = ch.get("id") == "fullSourcePre" or len(ch.get_text("").strip().splitlines()) > FULL_LINES
                if self.walk_mode and not full:
                    nx = ch.find_next_sibling()
                    if nx is not None and nx.name == "p":
                        self.note = speak_clean(nx.get_text(""))
                        self.skip.add(id(nx))
                self.code(ch.get_text(""), is_full=full, lang=detect_lang(ch))
            elif name == "table":
                self.table([[c.get_text("") for c in tr.find_all(["th", "td"])] for tr in ch.find_all("tr")])
            else:
                self.walk(ch, first_h2)


EXT = {"python": ".py", "javascript": ".js", "js": ".js", "typescript": ".ts", "html": ".html", "css": ".css",
       "bash": ".sh", "shell": ".sh", "sh": ".sh", "sql": ".sql", "json": ".json", "java": ".java", "c": ".c",
       "cpp": ".cpp", "csharp": ".cs", "php": ".php", "go": ".go", "rust": ".rs", "yaml": ".yml", "text": ".txt"}


LANG_LABEL = {"python": "Python", "javascript": "JavaScript", "js": "JavaScript", "typescript": "TypeScript", "html": "HTML",
              "css": "CSS", "sql": "SQL", "json": "JSON", "bash": "Bash", "shell": "Shell", "sh": "Shell", "java": "Java",
              "c": "C", "cpp": "C++", "csharp": "C#", "php": "PHP", "go": "Go", "rust": "Rust", "yaml": "YAML", "text": "Text"}


def detect_lang(pre):
    for el in [pre] + list(pre.find_all("code")) + [pre.parent]:
        for c in (el.get("class") or []) if hasattr(el, "get") else []:
            m = re.match(r"(?:language|lang)-(\w+)", c)
            if m:
                return m.group(1).lower()
    box = pre.find_parent(class_="code-container")
    if box is not None:
        hdr = box.select_one(".code-header span")
        if hdr is not None:
            word = screen_clean(hdr.get_text("")).lower()
            if word in EXT:
                return word
    return "python"


def file_name(name, lang="python"):
    base = re.sub(r"[^a-z0-9]+", "_", re.sub(r"\(.*?\)", "", (name or "").lower())).strip("_")
    base = re.sub(r"^(the|a|an)_", "", base)
    if len(base) > 22:
        base = base[:22].rsplit("_", 1)[0] if "_" in base[:22] else base[:22]
    return (base.rstrip("_") or "example") + EXT.get(lang, ".txt")


def write_lead(name, n):
    spoken = speak_clean(name)
    m = re.match(r"(?i)^(build|create|make|write|code|type|run|fix|add|print|read|save|test|install)\s+((?:a|an|the|your|my|our)\b.*)$", spoken)
    if m:
        verb = m.group(1).lower()
        rest = m.group(2)
        tail = " step by step" if verb in ("build", "create", "make", "write", "code", "type") else ""
        return f"Let's {verb} {rest[0].lower()}{rest[1:].rstrip(' .!?')}{tail}."
    return WRITE_LEADS[n % len(WRITE_LEADS)].format(spoken)


def page_code(lines):
    pages, cur, start, n = [], [], 1, 0
    for ln in lines:
        cur.append(ln)
        n += 1
        if len(cur) > PAGE_LINES:
            cut = max((i for i, x in enumerate(cur[:-1]) if not x.strip()), default=-1)
            if cut >= PAGE_LINES // 2:
                pages.append((cur[:cut], start))
                start += cut + 1
                cur = cur[cut + 1:]
            else:
                pages.append((cur[:-1], start))
                start += len(cur) - 1
                cur = cur[-1:]
    if any(x.strip() for x in cur):
        pages.append((cur, start))
    return pages or [(lines, 1)]


_RUN_CACHE = {}


INPUT_PRELUDE = '''
import builtins as _b, sys as _s, itertools as _it
_nums = _it.cycle(["10", "5", "3", "7", "2"])
def _answer(p):
    import re as _re
    q = str(p).lower()
    if any(k in q for k in ("password", "passcode", "secret", "pin ")): return "secret123"
    if "email" in q: return "alice@example.com"
    if _re.search(r"\\b(saving for|want to buy|item|product)\\b", q) and not _re.search(r"how (much|many)|price|cost|quantity", q): return "school bag"
    if _re.search(r"\\bcost\\b", q): return "1500"
    if _re.search(r"how much\\b.*\\bsav", q): return "40"
    if _re.search(r"how (much|many)", q): return next(_nums)
    if "name" in q: return "Alice"
    if _re.search(r"\\b(age|old)\\b", q) or "year" in q: return "25"
    if any(k in q for k in ("city", "country", "where", "address")): return "Manila"
    if "colo" in q: return "blue"
    if any(k in q for k in ("y/n", "(y", "yes", "continue", "again", "sure", "confirm")): return "y"
    if any(k in q for k in ("quit", "exit", "stop", "done", "finish")): return "done"
    if "operat" in q or "+" in q: return "+"
    if any(k in q for k in ("file", "path")): return "notes.txt"
    if any(k in q for k in ("choice", "option", "menu", "select")): return "1"
    if _re.search(r"\\b(numbers?|num|price|score|amount|quantity|value|values|first|second|third|count|total|height|weight|temperature|celsius|x|y|a|b|integer|float|decimal)\\b", q): return next(_nums)
    if "enter" in q or "type" in q: return "Hello"
    return "Alice"
def _input(prompt=""):
    a = _answer(prompt)
    print(f"{prompt}{a}")
    return a
_b.input = _input
try:
    import getpass as _g
    def _gp(prompt="Password: ", stream=None):
        print(prompt)
        return "secret123"
    _g.getpass = _gp
except Exception:
    pass
'''


def run_snippet(code, lang="python"):
    js = lang in ("javascript", "js")
    if code in _RUN_CACHE:
        return _RUN_CACHE[code]
    out = []
    d = tempfile.mkdtemp(prefix="snip_")
    try:
        name = "main.js" if js else "main.py"
        needs_input = not js and bool(re.search(r"\binput\s*\(|getpass", code))
        Path(d, name).write_text((INPUT_PRELUDE if needs_input else "") + code + "\n", encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
               "HOME": d, "LANG": "C.UTF-8"}
        p = subprocess.run(["node" if js else sys.executable, name], cwd=d, env=env, input=b"", capture_output=True, timeout=RUN_TIMEOUT)
        if p.returncode != 0:
            miss = re.search(r"No module named '([\w.]+)'", p.stderr.decode("utf-8", "replace"))
            if miss:
                log(f"::warning title=Missing package::'{miss.group(1)}' is not installed, so that step shows no output. "
                    f"Add: pip install {miss.group(1).split('.')[0]}")
        if p.returncode == 0:
            text = p.stdout.decode("utf-8", "replace").replace("\r", "").rstrip("\n")
            for ln in text.split("\n"):
                ln = ln.replace("\t", "    ")
                while len(ln) > 92:
                    out.append(ln[:92])
                    ln = "  " + ln[92:]
                out.append(ln)
            if len(out) > OUT_LINES:
                out = out[:OUT_LINES - 1] + ["..."]
    except Exception:
        out = []
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if not any(x.strip() for x in out):
        out = []
    _RUN_CACHE[code] = out
    return out


# ------------------------------------------------ explaining the code, one example at a time ----------------------------------
import ast as _ast

NUM_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def _say_names(names, limit=4):
    names = [speak_clean(str(n)) for n in names if str(n)]
    if not names:
        return ""
    more = len(names) > limit
    names = names[:limit]
    if len(names) == 1:
        s = names[0]
    else:
        s = ", ".join(names[:-1]) + (", " if more else " and ") + names[-1]
    return s + (" and more" if more else "")


def _plural(n, one, many=None):
    return f"{NUM_WORDS.get(n, n)} {one if n == 1 else (many or one + 's')}"


def _short(node):
    try:
        return speak_clean(_ast.unparse(node))[:40]
    except Exception:
        return "a value"


def describe_expr(n):
    """A short spoken description of an expression."""
    A = _ast
    if isinstance(n, A.Dict):
        return "an empty dictionary" if not n.keys else "a dictionary"
    if isinstance(n, A.List):
        return "an empty list" if not n.elts else "a list"
    if isinstance(n, A.Tuple):
        return "a tuple"
    if isinstance(n, A.Set):
        return "a set"
    if isinstance(n, A.Constant):
        v = n.value
        if isinstance(v, str):
            return f"the text {speak_clean(v)[:30]}"
        if isinstance(v, bool) or v is None:
            return str(v)
        return f"the number {v}"
    if isinstance(n, A.Name):
        return f"the value of {speak_clean(n.id)}"
    if isinstance(n, (A.ListComp, A.DictComp, A.SetComp, A.GeneratorExp)):
        kind = {"ListComp": "list", "DictComp": "dictionary", "SetComp": "set", "GeneratorExp": "generator"}[type(n).__name__]
        return f"a {kind} built by a comprehension, which loops and builds it in a single line"
    if isinstance(n, A.Subscript):
        return f"the item of {_short(n.value)} at that position or key"
    if isinstance(n, A.JoinedStr):
        return "a formatted text, with the values filled in"
    if isinstance(n, A.BinOp):
        return "the result of that calculation"
    if isinstance(n, A.Compare):
        return "the result of that comparison, true or false"
    if isinstance(n, A.Call):
        f = n.func
        name = f.attr if isinstance(f, A.Attribute) else (f.id if isinstance(f, A.Name) else "")
        kws = [k.arg for k in n.keywords if k.arg]
        base = {
            "dict": "a new dictionary made with the dict function", "zip": "the items of the lists paired up, one from each",
            "fromkeys": "a dictionary where every key starts with the same value", "list": "a new list", "set": "a set of the unique items",
            "tuple": "a tuple", "len": "the number of items", "sorted": "the items in sorted order", "range": "a range of numbers",
            "get": "the value for that key, or a safe default when the key is missing", "keys": "all the keys", "values": "all the values",
            "items": "every key and value pair", "pop": "the removed value", "update": "the dictionary with the new keys merged in",
            "copy": "a separate copy", "setdefault": "the value, adding the key only when it is missing",
            "enumerate": "each item with a counter", "int": "a whole number", "str": "the value as text", "float": "a decimal number",
            "sum": "the total", "max": "the largest value", "min": "the smallest value", "join": "the items glued into one text",
            "split": "the text cut into pieces", "format": "the text with the values filled in", "type": "the kind of the value",
        }.get(name)
        extra = f", using the keyword arguments {_say_names(kws)}" if kws and name in ("dict",) else ""
        if base:
            return base + extra
        return f"the result of calling {speak_clean(name) or 'a function'}"
    return "that value"


def detail_expr(n):
    A = _ast
    if isinstance(n, A.Dict) and n.keys:
        ks = [k.value for k in n.keys if isinstance(k, A.Constant)]
        d = f"with {_plural(len(n.keys), 'key and value pair', 'key and value pairs')}"
        return d + (f", and the keys are {_say_names(ks)}" if ks and len(ks) == len(n.keys) else "")
    if isinstance(n, (A.List, A.Tuple, A.Set)) and n.elts:
        return f"with {_plural(len(n.elts), 'item')}"
    return ""


def describe_stmt(st):
    A = _ast
    if isinstance(st, A.Assign):
        tgt = st.targets[0]
        if isinstance(tgt, A.Name):
            det = detail_expr(st.value)
            return f"we store {describe_expr(st.value)} in the variable {speak_clean(tgt.id)}" + (f", {det}" if det else "")
        if isinstance(tgt, A.Subscript):
            return f"we set the key of {_short(tgt.value)} to a new value"
        if isinstance(tgt, A.Tuple):
            return "we unpack the values into separate variables"
        return "we store the value"
    if isinstance(st, A.AugAssign):
        return f"we update {_short(st.target)} using its current value"
    if isinstance(st, A.Expr) and isinstance(st.value, A.Call):
        c = st.value
        if isinstance(c.func, A.Name) and c.func.id == "print":
            if not c.args:
                return "print writes an empty line"
            a = c.args[0]
            what = "what is stored in " + _short(a) if isinstance(a, A.Name) else describe_expr(a)
            return f"print shows {what}"
        return describe_expr(c)
    if isinstance(st, A.For):
        return f"we loop over {_short(st.iter)}, and run the indented lines once for each item"
    if isinstance(st, A.While):
        return "we repeat the indented lines while the condition stays true"
    if isinstance(st, A.If):
        return "we check a condition, and run the indented lines only when it is true"
    if isinstance(st, A.FunctionDef):
        args = [a.arg for a in st.args.args]
        return f"we define a function called {speak_clean(st.name)}" + (f" that takes {_say_names(args)}" if args else "")
    if isinstance(st, A.ClassDef):
        return f"we define a class called {speak_clean(st.name)}"
    if isinstance(st, (A.Import, A.ImportFrom)):
        return "we bring in the tools we need"
    if isinstance(st, A.Delete):
        return "we delete it, so it is gone"
    if isinstance(st, A.Return):
        return "the function gives its result back"
    if isinstance(st, A.With):
        return "we open it safely, and it is closed for us afterwards"
    if isinstance(st, A.Try):
        return "we try the risky part, and handle the error if there is one"
    return ""


def speak_output(lines):
    out = []
    for ln in lines[:2]:
        t = ln.replace("{}", "an empty dictionary,").replace("[]", "an empty list,").replace("()", "an empty tuple,")
        t = re.sub(r"<class '(\w+)'>", r"class \1", t)
        t = re.sub(r"(\w)'(\w)", r"\1\2", t).rstrip(" ,;")
        t = re.sub(r"[{}\[\]'\"()]", " ", t).replace(":", " is ").replace("=", " equals ")
        t = speak_clean(t)
        t = " ".join(t.split()[:22])
        if t:
            out.append(t)
    return out


def comment_intro(first_line):
    m = re.match(r"\s*#\s*(?:example|step|part)?\s*(\d+)?\s*[:.\-)]?\s*(.*)$", first_line, re.I)
    if not m:
        return ""
    num, rest = m.group(1), speak_clean(m.group(2)).strip(" .:")
    if not rest:
        return ""
    if re.match(r"\s*#\s*(example|step|part)", first_line, re.I) and num:
        word = re.match(r"\s*#\s*(\w+)", first_line).group(1).lower()
        return f"{word.capitalize()} {NUM_WORDS.get(int(num), num)}. {rest[0].upper() + rest[1:]}."
    return rest[0].upper() + rest[1:] + "."


def narrate_chunk(chunk_lines, new_out):
    """What a viewer should hear while these lines are typed and then run."""
    code = "\n".join(chunk_lines)
    comment = comment_intro(chunk_lines[0]) if chunk_lines and chunk_lines[0].lstrip().startswith("#") else ""
    parts = [comment] if comment else []
    try:
        tree = _ast.parse(textwrap.dedent(code))
        sents = [describe_stmt(s) for s in tree.body]
    except Exception:
        sents = []
    sents = [s for s in sents if s and not s.startswith("the result of calling")]
    if len(sents) > 4:
        sents = sents[:3] + ["and the lines that follow work the same way"]
    for k, s in enumerate(sents):
        lead = ("First, " if k == 0 else "Then, " if k < len(sents) - 1 else "Finally, ") if len(sents) > 1 else ""
        s = lead + (s if lead else s[0].upper() + s[1:])
        parts.append(s.rstrip(".") + ".")
    sp = speak_output(new_out)
    if sp:
        parts.append("Run it, and the terminal shows " + (sp[0] if len(sp) == 1 else sp[0] + ", and then " + sp[1]) + ".")
    elif new_out == [] and any("print" in c for c in chunk_lines):
        pass
    return " ".join(parts)


def chunk_code(lines):
    """Cut the code into the examples a viewer can follow one at a time: [(first_line, end_line_exclusive)]."""
    n = len(lines)
    cuts = [0]
    for k in range(1, n):
        if lines[k].strip() and not lines[k - 1].strip():
            nxt = lines[k]
            if nxt[:1] in " \t" or re.match(r"(else|elif|except|finally)\b", nxt):
                continue
            cuts.append(k)
    cuts.append(n)
    chunks = [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1)]
    merged = []
    for a, b in chunks:
        body = [x for x in lines[a:b] if x.strip()]
        only_comments = all(x.lstrip().startswith("#") for x in body)
        if merged and (only_comments is False) and False:
            pass
        merged.append([a, b])
    # a part that is only comments is joined with the next one; a part that cannot stand alone is joined too
    out, i = [], 0
    while i < len(merged):
        a, b = merged[i]
        while i + 1 < len(merged):
            body = [x for x in lines[a:b] if x.strip()]
            only_comments = all(x.lstrip().startswith("#") for x in body)
            ok = True
            try:
                compile("\n".join(lines[:b]), "x", "exec")
            except SyntaxError:
                ok = False
            if only_comments or not ok:
                i += 1
                b = merged[i][1]
            else:
                break
        out.append((a, b))
        i += 1
    return out


def explain_code(code, name):
    if not (CF_ACCOUNT and CF_TOKEN):
        return ""
    try:
        r = requests.post(
            f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/run/{LLM_MODEL}",
            headers={"Authorization": f"Bearer {CF_TOKEN}"},
            json={"messages": [
                {"role": "system", "content": "You narrate a Python tutorial video. In at most two short plain sentences, "
                 "say what the code shown does and why it is written that way. Mention only what is visible in the code. "
                 "No code, no symbols, no bullet points."},
                {"role": "user", "content": f"Topic: {name}\n\n{code[:1800]}"}],
                "max_tokens": 110, "temperature": 0.2}, timeout=45)
        if not r.ok:
            return ""
        return speak_clean(str((r.json().get("result") or {}).get("response") or ""))[:400]
    except Exception as e:
        log(f"  code explanation skipped ({str(e)[:80]})")
        return ""


def heading_title(h1):
    parts = [screen_clean(BeautifulSoup(x, "html.parser").get_text(" ")) for x in re.split(r"<br\s*/?>", str(h1))]
    out = parts[0] if parts else ""
    for nxt in parts[1:]:
        if not nxt:
            continue
        joiner = " " if (out[-1:] in "\u2014\u2013-:\u00b7," or nxt[:1].islower()) else ": "
        out = out + joiner + nxt
    return out.rstrip(" .!:;")


def steps_after_code(scenes):
    out, i, n = [], 0, len(scenes)
    while i < n:
        j = i
        while j < n and scenes[j]["kind"] == "text" and scenes[j].get("items"):
            j += 1
        if j > i and j < n and scenes[j]["kind"] == "code" and scenes[j]["heading"] == scenes[i]["heading"]:
            pending = scenes[i:j]
            k = j
            while k < n and scenes[k]["kind"] == "code" and scenes[k]["heading"] == scenes[i]["heading"]:
                k += 1
            out.extend(scenes[j:k])
            last = scenes[k - 1]
            cur = {"heading": last["heading"], "lines": last["lines"], "start": last["start"],
                   "fname": last["fname"], "lang": last.get("lang", "python"), "out": last.get("out") or []}
            for sc in pending:
                for it in sc["items"]:
                    for chunk in chunk_text(it, LAPTOP_WORDS):
                        out.append({"kind": "laptop_text", "heading": last["heading"], "body": chunk, "code": cur,
                                    "speech": speak_clean(chunk)})
            i = k
        else:
            out.append(scenes[i])
            i += 1
    return out


def short_title(t):
    t = re.split(r"\s*[|:\u2013\u2014]\s*", screen_clean(t))[0]
    return t.strip(" .!")


def greeting(title, hook=""):
    topic = short_title(title)
    lang = topic.split()[0] if topic.split() and topic.split()[0] in LANG_LABEL.values() else ""
    kind = f"{lang} lesson" if lang else "lesson"
    first = (f"Hello everyone and I wish you all a very good day. Hi, my name is Glenn and I welcome you to another "
             f"interesting {kind}: {speak_clean(topic)}.")
    return first + " " + (speak_clean(hook) if hook else "Let us go straight to it.")


def flat_sections(soup, root):
    out, cur = [], None
    for ch in list(root.children):
        if not isinstance(ch, Tag) or ch.name == "h1":
            continue
        if ch.name == "h2" or cur is None:
            cur = soup.new_tag("section")
            out.append(cur)
        cur.append(ch.extract())
    return out


DEMO_HARNESS = r'''
import json, os, sys, time, traceback
import tkinter as tk
from PIL import ImageGrab

STEPS = []
STATE = {"root": None, "n": 0}


def pump(wait=0.25):
    root = STATE["root"]
    root.update_idletasks()
    root.update()
    time.sleep(wait)
    root.update()


def _box(path):
    root = STATE["root"]
    x, y, w, h = (int(root.tk.call("winfo", k, path)) for k in ("rootx", "rooty", "width", "height"))
    return x, y, x + w, y + h


def grab(dialog=None):
    box = _box(".")
    if dialog:
        other = _box(dialog)
        box = (min(box[0], other[0]), min(box[1], other[1]), max(box[2], other[2]), max(box[3], other[3]))
    STATE["n"] += 1
    name = "shot%03d.png" % STATE["n"]
    ImageGrab.grab(bbox=box, xdisplay=os.environ.get("DISPLAY")).convert("RGB").save(name)
    return name


def _add(frames, narration):
    STEPS.append({"frames": frames, "say": narration, "title": STATE["root"].title()})


def start(factory):
    root = tk.Tk()
    STATE["root"] = root
    app = factory(root)
    root.geometry("+380+150")
    pump(0.8)
    return app


def say(narration):
    pump()
    _add([grab()], narration)


def type_text(widget, text, narration, parts=10):
    widget.delete("1.0", "end")
    frames, done = [], 0
    for k in range(1, parts + 1):
        cut = len(text) * k // parts
        widget.insert("end", text[done:cut])
        done = cut
        pump(0.1)
        frames.append(grab())
    _add(frames, narration)


def _find_button(widget, label):
    for child in widget.winfo_children():
        try:
            if str(child.cget("text")) == label:
                return child
        except Exception:
            pass
        found = _find_button(child, label)
        if found is not None:
            return found
    return None


def click(label, narration):
    root = STATE["root"]
    button = _find_button(root, label)
    if button is None:
        raise RuntimeError("button not found: " + label)
    dialog = ".__tk__messagebox"
    seen = {"ok": False, "tries": 0}

    def handle():
        seen["tries"] += 1
        if not int(root.tk.call("winfo", "exists", dialog)) or not int(root.tk.call("winfo", "ismapped", dialog)):
            if seen["tries"] < 30:
                root.after(300, handle)
            return
        root.update_idletasks()
        _add([grab(dialog)], narration)
        seen["ok"] = True
        root.tk.call(dialog + ".ok", "invoke")

    job = root.after(900, handle)
    button.invoke()
    if not seen["ok"]:
        root.after_cancel(job)
        pump()
        _add([grab()], narration)


def show_file(path, heading, narration):
    with open(path, encoding="utf-8") as fh:
        lines = [ln.rstrip() for ln in fh if ln.strip()]
    STEPS.append({"file": lines[:6], "heading": heading, "say": narration})


namespace = {"__name__": "video_app"}
exec(compile(open("app.py", encoding="utf-8").read(), "app.py", "exec"), namespace)
namespace.update(start=start, say=say, type_text=type_text, click=click, show_file=show_file, pump=pump)
exec(compile(open("demo.py", encoding="utf-8").read(), "demo.py", "exec"), namespace)
with open("steps.json", "w", encoding="utf-8") as fh:
    json.dump(STEPS, fh)
if STATE["root"] is not None:
    STATE["root"].destroy()
'''


_DEMO_CACHE = {}


def run_demo(source, driver):
    key = (source, driver)
    if key in _DEMO_CACHE:
        return _DEMO_CACHE[key]
    d = tempfile.mkdtemp(prefix="demo_")
    Path(d, "app.py").write_text(source, encoding="utf-8")
    Path(d, "demo.py").write_text(driver, encoding="utf-8")
    Path(d, "harness.py").write_text(DEMO_HARNESS, encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", ""), "HOME": d, "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8",
           "PYTHONDONTWRITEBYTECODE": "1", "TZ": os.environ.get("TZ") or "Asia/Manila"}
    cmd = [sys.executable, "harness.py"]
    if os.environ.get("DISPLAY"):
        env["DISPLAY"] = os.environ["DISPLAY"]
        if os.environ.get("XAUTHORITY"):
            env["XAUTHORITY"] = os.environ["XAUTHORITY"]
    elif shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24"] + cmd
    else:
        raise SystemExit("::error title=App demo failed::xvfb is not installed. Update tutorial-video.yml.")
    try:
        p = subprocess.run(cmd, cwd=d, env=env, capture_output=True, timeout=120)
        failed = p.returncode != 0 or not Path(d, "steps.json").exists()
        detail = (p.stderr or p.stdout).decode("utf-8", "replace")[-900:]
    except subprocess.TimeoutExpired:
        failed, detail = True, "the app did not finish within 120 seconds"
    if failed:
        raise SystemExit("::error title=App demo failed::" + detail.strip().replace("%", "%25").replace("\r", "").replace("\n", "%0A"))
    steps = json.loads(Path(d, "steps.json").read_text(encoding="utf-8"))
    for st in steps:
        if "frames" in st:
            st["frames"] = [str(Path(d, f)) for f in st["frames"]]
    log(f"  ran the finished app: {len(steps)} demo steps captured")
    _DEMO_CACHE[key] = steps
    return steps


def run_web_demo(tag):
    """Run the finished Flask app from the repo and take browser screenshots of it, step by step."""
    import socket
    try:
        spec = json.loads(tag.string or "{}")
    except ValueError as e:
        raise SystemExit(f"::error title=App demo failed::the video-web block on the page is not valid JSON ({e})")
    steps_in = spec.get("steps", []) if isinstance(spec, dict) else spec
    app_dir = Path(tag.get("data-app") or ".")
    if not app_dir.is_dir():
        raise SystemExit(f"::error title=App demo failed::folder '{app_dir}' (data-app) is not in the repository")
    module, var = tag.get("data-module") or "app", tag.get("data-var") or "app"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit("::error title=App demo failed::playwright is not installed. Add 'playwright' to pip install in tutorial-video.yml.")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    base = f"http://127.0.0.1:{port}"
    d = Path(tempfile.mkdtemp(prefix="webdemo_"))
    errlog = open(d / "server.log", "w")
    code = (f"import sys; sys.path.insert(0, '.'); import {module} as m; "
            f"m.{var}.run(host='127.0.0.1', port={port}, debug=False, use_reloader=False)")
    env = dict(os.environ, SECRET_KEY="video-demo-only", PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=str(app_dir), stdout=errlog, stderr=errlog, env=env)
    steps, n = [], 0
    try:
        for _ in range(60):
            if proc.poll() is not None:
                break
            try:
                requests.get(base + "/", timeout=1)
                break
            except Exception:
                time.sleep(0.5)
        if proc.poll() is not None:
            errlog.flush()
            raise SystemExit("::error title=App demo failed::the Flask app did not start: " +
                             (d / "server.log").read_text(errors="replace")[-600:].replace("\n", " | "))
        with sync_playwright() as pw:
            chan = os.environ.get("WEB_CHANNEL", "chrome")
            try:
                browser = pw.chromium.launch(channel=chan) if chan else pw.chromium.launch()
            except Exception:
                browser = pw.chromium.launch()
            page = browser.new_context(viewport={"width": WEB_W, "height": WEB_H}).new_page()
            page.goto(base + "/")

            def snap():
                nonlocal n
                n += 1
                p = d / f"web{n:03d}.png"
                page.screenshot(path=str(p))
                return str(p)

            for st in steps_in:
                if st.get("path"):
                    page.goto(base + st["path"])
                frames = []
                if st.get("fill"):
                    frames.append(snap())
                    for name, val in st["fill"].items():
                        loc = page.locator(f'[name="{name}"]').first
                        if loc.evaluate("e => e.tagName") == "SELECT":
                            loc.select_option(str(val))
                        else:
                            loc.fill(str(val))
                    frames.append(snap())
                if st.get("submit"):
                    page.locator("button[type=submit], input[type=submit]").first.click()
                    page.wait_for_load_state("load")
                if st.get("scroll"):
                    page.evaluate("s => { const e = document.querySelector(s); if (e) e.scrollIntoView(); }", st["scroll"])
                frames.append(snap())
                steps.append({"frames": frames, "say": speak_clean(st.get("say", "")), "preview": bool(st.get("preview")),
                              "submit": bool(st.get("submit")), "title": tag.get("data-title") or page.title() or "Finished app"})
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        errlog.close()
    log(f"  ran the finished Flask app: {len(steps)} screenshots steps captured")
    return steps


def demo_scenes(steps):
    out = []
    for k, st in enumerate(steps):
        if "file" in st:
            out.append(dict(kind="text", heading=st["heading"], items=st["file"], speech=st["say"]))
        else:
            out.append(dict(kind="demo", frames=st["frames"], title=st["title"], speech=st["say"], preview=st.get("preview"), submit=st.get("submit"),
                            chapter="See the app working" if k == 0 else ""))
    return out


def demo_frame(sc, path, idx, total):
    img = laptop_setup([""], "app is running", 1)["base"].copy()
    d = ImageDraw.Draw(img)
    d.rectangle([154, 32, 1126, 522], fill=(37, 52, 74))
    shot = Image.open(path).convert("RGB")
    bar = 30
    scale = min(960 / shot.width, (478 - bar) / shot.height)
    shot = shot.resize((int(shot.width * scale), int(shot.height * scale)), Image.LANCZOS)
    x, y = (W - shot.width) // 2, 38 + (478 - bar - shot.height) // 2
    d.rectangle([x, y, x + shot.width, y + bar], fill=(226, 230, 236))
    for k, c in enumerate(((239, 68, 68), (245, 158, 11), (16, 185, 129))):
        d.ellipse([x + 10 + k * 18, y + 9, x + 22 + k * 18, y + 21], fill=c)
    d.text((x + 72, y + 7), sc["title"][:48], font=load_font(14, True), fill=(30, 41, 59))
    img.paste(shot, (x, y + bar))
    size = 24
    while True:
        font = load_font(size)
        rows = wrap(d, sc["speech"], font, W - 200)
        if len(rows) * int(size * 1.35) <= 108 or size <= 15:
            break
        size -= 1
    d.rounded_rectangle([60, 576, W - 60, 704], radius=10, fill=PANEL, outline=(40, 64, 96), width=2)
    d.rectangle([60, 584, 66, 696], fill=GOLD)
    ty = 640 - len(rows) * int(size * 1.35) // 2
    for ln in rows:
        d.text((90, ty), ln, font=font, fill=TEXT)
        ty += int(size * 1.35)
    d.rectangle([0, H - 8, W, H], fill=(6, 12, 20))
    d.rectangle([0, H - 8, int(W * (idx + 1) / total), H], fill=BLUE_LT)
    return img


def demo_clip(sc, idx, total, mp3, out, tmp):
    frames = sc["frames"]
    dur = probe_duration(mp3) + (1.4 if len(frames) == 1 else 1.8)
    if len(frames) == 1:
        times = [dur]
    else:
        step = min(0.45, (dur - 1.8) / len(frames))
        times = [step] * (len(frames) - 1) + [dur - step * (len(frames) - 1)]
    listing = tmp / f"d{idx}.txt"
    paths = []
    for k, f in enumerate(frames):
        pth = tmp / f"d{idx}_{k}.png"
        demo_frame(sc, f, idx, total).save(pth)
        paths.append(pth)
    with open(listing, "w", encoding="utf-8") as fh:
        for pth, secs in zip(paths, times):
            fh.write(f"file '{pth}'\nduration {secs:.3f}\n")
        fh.write(f"file '{paths[-1]}'\n")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(mp3),
         "-af", f"apad=whole_dur={dur:.2f}", "-t", f"{dur:.2f}", "-vf", f"fps={FPS},format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-r", str(FPS),
         "-c:a", "aac", "-b:a", "64k", "-ar", "24000", "-ac", "1", str(out)])
    return dur


PAUSE_OPEN = os.environ.get("PAUSE_OPEN", "Let us take a short pause.")
PAUSE_CLOSE = os.environ.get("PAUSE_CLOSE", "Now, let us get back to typing the code.")


def page_shots(soup):
    """Screenshots of a finished app saved inside the page: <img data-video-shot data-say="..." src="data:image/...">."""
    d, out = None, []
    for k, img in enumerate(soup.select("img[data-video-shot]")):
        m = re.match(r"data:image/(?:jpeg|png);base64,(.+)", img.get("src", ""), re.S)
        if not m:
            continue
        d = d or Path(tempfile.mkdtemp(prefix="shots_"))
        f = d / f"shot{k}.img"
        f.write_bytes(base64.b64decode(m.group(1)))
        out.append(dict(kind="demo", frames=[str(f)], title=img.get("data-title") or "The app",
                        speech=speak_clean(img.get("data-say", "")), chapter="" if out else "The finished app"))
    return out


def build_scenes(page_html, page_url, limit=None):
    soup = BeautifulSoup(page_html, "html.parser")
    demo_tag = soup.find("script", id="video-demo")
    demo = []
    if demo_tag is not None and os.environ.get("APP_DEMO", "1") != "0":
        source = soup.find(id=demo_tag.get("data-source") or "full")
        if source is None:
            raise SystemExit("::error title=App demo failed::the page has a demo but no full source code block")
        demo = run_demo(source.get_text(), demo_tag.string or "")
    web_tag = soup.find("script", id="video-web")
    if not demo and web_tag is not None and os.environ.get("APP_DEMO", "1") != "0":
        demo = run_web_demo(web_tag)
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    shots_in = page_shots(soup)
    h1 = soup.find("h1")
    title = heading_title(h1) if h1 else screen_clean((soup.title.string or "").split("|")[0] if soup.title else "Tutorial")
    title = title.rstrip(" .!:;")
    md = soup.find("meta", attrs={"name": "description"})
    desc = screen_clean(md["content"]) if md and md.get("content") else ""
    title = os.environ.get("TITLE", "").strip() or title
    desc = screen_clean(os.environ.get("DESC", "")) or desc
    canon = soup.find("link", rel="canonical")
    link = os.environ.get("LINK", "").strip() or (canon["href"] if canon and canon.get("href") else page_url) or ""
    author = soup.find("meta", attrs={"name": "author"})
    author = screen_clean(author["content"]) if author and author.get("content") else ""

    b = Builder(limit)
    b.walk_mode = bool(soup.body is not None and soup.body.has_attr("data-walkthrough")) or os.environ.get("WALKTHROUGH") == "1"
    root = soup.find("main") or soup.body or soup
    hook = soup.find("meta", attrs={"name": "video-hook"})
    own = soup.find("meta", attrs={"name": "video-intro"})
    own = speak_clean(own["content"]) if own and own.get("content") else ""
    intro = os.environ.get("INTRO_TEXT", "").strip() or own or greeting(title, hook["content"] if hook and hook.get("content") else "")
    b.add(kind="title", title=title, desc=desc, author=author, speech=intro)
    root = soup.find("main") or soup.body or soup
    sections = [s for s in root.find_all("section") if not s.find_parent("section")]
    if not sections:
        sections = flat_sections(soup, root)
    for sec in sections:
        classes = " ".join(sec.get("class") or [])
        if "hero" in classes.split() or (sec.get("id") or "").lower() in INTRO_SECTIONS or SKIP_SECTION.search(sec.get("id") or ""):
            continue
        h2 = sec.find("h2")
        if h2 is not None and SKIP_SECTION.search(el_text(h2)):
            continue
        lab = sec.select_one(".section-label")
        label = screen_clean(lab.get_text("")) if lab else ""
        stitle = el_text(h2) if h2 else ""
        is_pause = "interlude" in classes.split()
        if stitle and not is_pause:
            b.add(kind="section", label=label, title=stitle, speech=speak_clean(stitle), chapter=stitle)
            b.heading, b.spoken = stitle, stitle
            b.cur = None
        elif stitle:
            b.heading, b.spoken = stitle, stitle
            b.cur = None
        first_new = len(b.scenes)
        b.walk(sec, h2)
        if is_pause:
            # An interjection: the presenter-intro clip plays; the last line hands over to the typing clip.
            mine = b.scenes[first_new:]
            for sc_ in mine:
                if sc_["kind"] in ("text", "laptop_text"):
                    sc_["kind"] = "interlude"
                    sc_.pop("code", None)
            texts = [sc_ for sc_ in mine if sc_["kind"] == "interlude"]
            if texts:
                texts[0]["chapter"] = stitle
                texts[0]["speech"] = PAUSE_OPEN + " " + texts[0]["speech"]
                texts[-1]["speech"] = texts[-1]["speech"].rstrip() + " " + PAUSE_CLOSE
    scenes = straight_to_code(steps_after_code(b.scenes))
    if b.walk_mode and OUTPUT_SCENE:
        scenes = output_after(scenes)
    if demo:
        shots = demo_scenes(demo)
        ready = [s for s in shots if s["kind"] == "demo"]
        preview = os.environ.get("DEMO_PREVIEW", "").strip()
        best = (next((s for s in ready if s.get("preview")), None) or next((s for s in ready if s.get("submit")), None)
                or next((s for s in ready if "unlocked" in s["speech"].lower()), ready[-1] if ready else None))
        if best is not None:
            default_preview = "Here is the finished app we are going to build."
            scenes.insert(1, dict(best, frames=[best["frames"][-1]], chapter="Finished work",
                                  speech=preview or default_preview))
        scenes += shots
    scenes = add_midpoint(scenes)
    scenes[1:1] = shots_in          # the finished app is shown right after the introduction, then the typing starts
    b.scenes = scenes
    b.scenes.append(dict(kind="outro", heading="Thank you for watching",
          items=[f"Website: {SITE_URL.replace('https://', '')}", f"YouTube: {YT_HANDLE}", "Both links are in the description"],
          speech=("Thank you for watching, and I hope you enjoyed this lesson. If you want more lessons like this, visit "
                  "poetic codes dot vercel dot app, and subscribe to my YouTube channel, Poetic Bytes. "
                  "Both links are in the description below, so you can just tap them. I will see you in the next lesson."),
          chapter="Thank you"))
    app = soup.find("meta", attrs={"name": "video-app"})
    if app and app.get("content"):
        end = dict(title="Try the app", url=app["content"], sub="Open it on your phone or tablet")
    else:
        end = dict(title="Try the code live", url=link or BRAND)
    b.scenes.append(dict(end, kind="end", speech="See you in the next lesson.", chapter=""))
    return b.scenes, {"title": title, "desc": desc, "link": link}


# ------------------------------------------------ code first, then the explanation, then the terminal -------------------
OUTPUT_SCENE = os.environ.get("OUTPUT_SCENE", "1") != "0"
OUTPUT_OPEN = os.environ.get("OUTPUT_OPEN", "Now, here is the output in the terminal.")


def say_output(lines, limit=4):
    """The terminal lines as a person would read them aloud (links and symbols are not spelled out)."""
    said = []
    for ln in lines[:limit]:
        t = re.sub(r"\b(?:https?://|sms:|mailto:)\S+", "a link", ln)
        t = t.replace("[]", "an empty list").replace("{}", "an empty dictionary").replace(" = ", " equals ")
        t = re.sub(r"(\w)'(\w)", r"\1\2", t)
        t = re.sub(r"[\[\]{}()'\"]", " ", t).replace(":", ",")
        t = speak_clean(t).strip(" ,.;")
        if t:
            said.append(t + ".")
    if len(lines) > limit:
        said.append("And the rest is on the screen.")
    return " ".join(said)


def output_after(scenes):
    """For each example: no output while it is typed and explained, then one terminal slide with all of it."""
    out, i = [], 0
    while i < len(scenes):
        sc = scenes[i]
        if sc["kind"] != "code":
            out.append(sc)
            i += 1
            continue
        group = [sc]                                  # all the typed parts of one code block, with their explanations
        j = i + 1
        while j < len(scenes):
            nx = scenes[j]
            if nx["kind"] == "laptop_text" or (nx["kind"] == "code" and nx.get("part", (1, 1))[0] > 1):
                group.append(nx)
                j += 1
            else:
                break
        codes = [g for g in group if g["kind"] == "code"]
        result = next((g["out"] for g in reversed(codes) if g.get("out")), [])
        i = j
        if not result:
            out += group
            continue
        for g in group:
            if g["kind"] == "code":
                for key in ("speech", "cap"):
                    if g.get(key):
                        g[key] = re.sub(r"\s*Run it, and the terminal shows.*$", "", g[key], flags=re.S)
                g["out"] = []
            else:
                g["code"] = dict(g["code"], out=[])
        out += group
        last = codes[-1]
        out.append(dict(kind="output", heading=last["heading"], fname=last["fname"], lang=last.get("lang", "python"),
                        out=result, speech=OUTPUT_OPEN + " " + say_output(result)))
    return out


def draw_output(sc, idx, total):
    """A full-width terminal, large enough to read on a phone."""
    img = background()
    d = ImageDraw.Draw(img)
    chrome(img, d, idx, total, "Terminal output")
    x0, y0, x1, y1 = 70, 70, W - 70, H - 66
    d.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=(6, 11, 17), outline=(60, 70, 90), width=2)
    for k, c in enumerate(((239, 68, 68), (245, 158, 11), (16, 185, 129))):
        d.ellipse([x0 + 18 + k * 24, y0 + 16, x0 + 30 + k * 24, y0 + 28], fill=c)
    prompt = {"python": "$ python ", "javascript": "$ node ", "js": "$ node "}.get(sc["lang"], "$ ") + sc["fname"]
    for size in range(30, 15, -1):
        f = load_font(size, mono=True)
        cols = max(20, int((x1 - x0 - 60) / f.getlength("M")))
        rows = []
        for ln in sc["out"]:
            rows += textwrap.wrap(ln, cols, replace_whitespace=False, drop_whitespace=False) or [""]
        lh = int(size * 1.6)
        if (len(rows) + 2) * lh <= y1 - y0 - 80:
            break
    y = y0 + 54
    d.text((x0 + 30, y), prompt, font=f, fill=(134, 239, 172))
    for k, ln in enumerate(rows):
        d.text((x0 + 30, y + (k + 1) * lh + 8), ln, font=f, fill=TEXT)
    return img


def straight_to_code(scenes):
    """Drop each lesson's title and lead-in slides, so that the typing clip and the first example come at once.
    The lesson name is spoken (and kept as a chapter) on that first example."""
    out, i = [], 0
    while i < len(scenes):
        sc = scenes[i]
        if sc["kind"] == "section":
            j = i + 1
            while j < len(scenes) and scenes[j]["kind"] == "text":
                j += 1
            if j < len(scenes) and scenes[j]["kind"] == "code":
                first = scenes[j]
                first.update(lesson=sc["title"], chapter=sc["title"],
                             speech=speak_clean(sc["title"]) + ". " + first["speech"])
                i = j
                continue
        out.append(sc)
        i += 1
    return out


def add_midpoint(scenes):
    """Half way through, he appears again: where we are, what is already covered and what is still to come."""
    if len(scenes) < MID_MIN:
        return scenes
    def topic(sc):
        nm = (sc.get("name") or sc.get("heading") or "").strip()
        nm = re.sub(r"^\s*(Exercise|Project)\s+\d+\s*[\u2013\u2014-]\s*", "", nm).strip()
        return re.sub(r"^\d+(\.\d+)*\.?\s*", "", nm)
    words = [len((sc.get("speech") or "").split()) for sc in scenes]
    half, acc, pos = sum(words) / 2, 0, None
    for i, w in enumerate(words):
        acc += w
        if acc >= half and i > 3 and scenes[i]["kind"] == "text":
            pos = i
            break
    if pos is None:
        return scenes
    if scenes[pos - 1]["kind"] == "section":
        pos -= 1
    done, ahead = [], []
    for i, sc in enumerate(scenes):
        if sc["kind"] != "code":
            continue
        nm = topic(sc)
        if nm and nm not in done and nm not in ahead:
            (done if i < pos else ahead).append(nm)
    sp = lambda L: ", ".join(speak_clean(x) for x in L[:-1]) + (", and " if len(L) > 1 else "") + speak_clean(L[-1])
    if done:
        text = f"We have already covered {sp(done[-4:])}."
    else:
        text = "We are right in the middle of the lesson."
    if ahead:
        text += f" Still ahead are {sp(ahead[:4])}" + (", and more." if len(ahead) > 4 else ".")
    else:
        text += " We are close to the end."
    mid = dict(kind="mid", heading="Halfway there",
               items=[x for x in ([("So far: " + ", ".join(done[-3:])) if done else ""] + [("Coming up: " + ", ".join(ahead[:3])) if ahead else ""]) if x],
               speech="I hope you enjoy this video so far. Here is where we are. " + text + " Stay with me, because there is more to come.",
               chapter="Halfway")
    return scenes[:pos] + [mid] + scenes[pos:]


def load_font(size, bold=False, mono=False):
    base = "DejaVuSansMono" if mono else "DejaVuSans"
    name = base + ("-Bold" if bold else "") + ".ttf"
    for d in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/usr/share/fonts/TTF",
              "/Library/Fonts", "C:\\Windows\\Fonts"):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def wrap(draw, text, font, max_w):
    lines, cur = [], ""
    for word in text.split():
        t = (cur + " " + word).strip()
        if draw.textlength(t, font=font) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def background():
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / (H - 1)
        d.line([(0, y), (W, y)], fill=tuple(int(BG1[i] + (BG2[i] - BG1[i]) * t) for i in range(3)))
    return img


def chrome(img, d, idx, total, label=""):
    d.text((PADX, 30), (label or BRAND).upper(), font=load_font(18, True), fill=MUTED)
    bw = d.textlength(BRAND.upper(), font=load_font(16, True))
    d.text((W - PADX - bw, H - 44), BRAND.upper(), font=load_font(16, True), fill=MUTED)
    d.rectangle([0, H - 8, W, H], fill=(6, 12, 20))
    d.rectangle([0, H - 8, int(W * (idx + 1) / total), H], fill=BLUE_LT)


# ---------------------------------------------------------------- presenter (your photo on screen) --
PRESENTER_CROP = os.environ.get("PRESENTER_CROP", "0.595,0.32,0.62")   # face centre x, y and size, as fractions of the photo
PRESENTER_BADGE = int(os.environ.get("PRESENTER_BADGE", "104"))
_PRES_CACHE = {}
MOUTH_ANIM = os.environ.get("MOUTH_ANIM", "0") != "0"      # open and close the jaw in time with the voice
PERSON_H = int(os.environ.get("PERSON_H", "200"))
PERSON_X = int(os.environ.get("PERSON_X", "390"))
PERSON_Y = int(os.environ.get("PERSON_Y", "436"))
MOUTH_XY = tuple(int(v) for v in os.environ.get("MOUTH_XY", "797,254").split(","))   # mouth line in the ORIGINAL photo (x,y pixels)
MOUTH_LEVELS = 6
LAYOUT = os.environ.get("LAYOUT", "desk")   # "desk" = presenter seen from behind at a widescreen; "laptop" = the old laptop scene
TALK_BADGE = int(os.environ.get("TALK_BADGE", "150"))


# --------------------------------------------------------------- mouth animation (follows the real audio) --
def audio_envelopes(mp3_path, fps=FPS):
    """Return per-frame normalized volume (0.0..1.0) from an audio file via ffmpeg PCM."""
    import math, struct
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
            raw.append(min(1.0, rms * 6.0))       # boost speech amplitude into 0..1
    smooth = []                                   # smooth a little so the mouth does not jitter every frame
    for i in range(len(raw)):
        win = raw[max(0, i - 1):min(len(raw), i + 2)]
        smooth.append(sum(win) / len(win))
    return smooth


def jaw_open(im, shift):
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
    cy = my + 2 + shift / 2
    ImageDraw.Draw(hole).ellipse([mx - 24, cy - max(1.2, shift * 0.5), mx + 24, cy + max(1.2, shift * 0.5)], fill=(52, 20, 24, 235))
    out.paste(hole.filter(ImageFilter.GaussianBlur(1.1)), (0, 0), hole.filter(ImageFilter.GaussianBlur(1.1)))
    return out


def mouth_level(v):
    if v < 0.07:
        return 0
    return max(1, min(MOUTH_LEVELS - 1, int(v * MOUTH_LEVELS * 0.9)))


def presenter_path():
    p = os.environ.get("PRESENTER", "").strip()
    if p:
        return Path(p) if Path(p).is_file() else None
    for base in (Path(__file__).resolve().parent, Path(__file__).resolve().parent.parent, Path.cwd(), Path.cwd() / "scripts"):
        for ext in ("jpg", "jpeg", "png", "webp"):
            q = base / f"presenter.{ext}"
            if q.is_file():
                return q
    return None


def presenter_circle(size, level=0):
    """The presenter photo cut into a circle with a gold ring (cached). None if there is no photo."""
    key = (size, level)
    if key in _PRES_CACHE:
        return _PRES_CACHE[key]
    path = presenter_path()
    out = None
    if path:
        try:
            im = Image.open(path).convert("RGB")
            im = jaw_open(im, int(round(level * 2.3)))
            cx, cy, sz = (float(v) for v in PRESENTER_CROP.split(","))
            half = sz * im.height / 2
            box = (cx * im.width - half, cy * im.height - half, cx * im.width + half, cy * im.height + half)
            box = (max(0, min(box[0], im.width - 2 * half)), max(0, min(box[1], im.height - 2 * half)))
            box = (box[0], box[1], box[0] + 2 * half, box[1] + 2 * half)
            ring = max(3, size // 28)
            face = im.crop(tuple(int(v) for v in box)).resize((size - 2 * ring, size - 2 * ring), Image.LANCZOS)
            out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            ImageDraw.Draw(out).ellipse([0, 0, size - 1, size - 1], fill=GOLD)
            mask = Image.new("L", face.size, 0)
            ImageDraw.Draw(mask).ellipse([0, 0, face.size[0] - 1, face.size[1] - 1], fill=255)
            out.paste(face, (ring, ring), mask)
        except Exception as e:
            log(f"  presenter photo not used: {e}")
            out = None
    _PRES_CACHE[key] = out
    return out


def mouth_track(mp3, dur, size, tmp, tag):
    """A video track of the presenter whose jaw follows the narration volume. None if not available."""
    if not MOUTH_ANIM or presenter_circle(size) is None or not Path(mp3).exists():
        return None
    try:
        env = audio_envelopes(mp3)
    except Exception as e:
        log(f"  mouth animation skipped: {e}")
        return None
    paths = []
    for lv in range(MOUTH_LEVELS):
        p = tmp / f"mouth_{tag}_{size}_{lv}.png"
        presenter_circle(size, lv).save(p)
        paths.append(p)
    n = max(2, int(dur * FPS) + 1)
    lst = tmp / f"mouth_{tag}.txt"
    with open(lst, "w") as fh:
        for k in range(n):
            lv = mouth_level(env[k]) if k < len(env) else 0
            fh.write(f"file '{paths[lv].resolve()}'\nduration {1 / FPS:.4f}\n")
        fh.write(f"file '{paths[0].resolve()}'\n")
    return lst


def caption_chunks(text, dur, width=1120, size=27):
    """Split the narration into 1-2 line captions timed across the clip."""
    words = speak_clean(text).split()
    if not words or dur < 1:
        return []
    f = load_font(size)
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    chunks, cur = [], []
    for w_ in words:
        trial = cur + [w_]
        if len(wrap(probe, " ".join(trial), f, width)) > 2 and cur:
            chunks.append(cur)
            cur = [w_]
        else:
            cur = trial
    if cur:
        chunks.append(cur)
    total = sum(len(c) for c in chunks)
    t0, span, out = 0.15, max(0.5, dur - 0.5), []
    for c in chunks:
        t1 = t0 + span * len(c) / total
        out.append((" ".join(c), t0, t1))
        t0 = t1
    return out


def caption_png(text, path, width=1120, size=27):
    f = load_font(size)
    img = Image.new("RGBA", (W, 112), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    rows = wrap(d, text, f, width)[:2]
    d.rounded_rectangle([60, 6, W - 60, 106], radius=14, fill=(8, 16, 28, 225), outline=(31, 64, 96, 255), width=2)
    d.rectangle([60, 20, 66, 92], fill=GOLD)
    lh = int(size * 1.35)
    y = 6 + (100 - len(rows) * lh) // 2
    for ln in rows:
        d.text((90, y), ln, font=f, fill=TEXT)
        y += lh
    img.save(path)



# ------------------------------------------------ teacher panel: full-length photo beside the text, pointing at the words --
FULL_W = int(os.environ.get("FULL_W", "281"))
FULL_H = int(os.environ.get("FULL_H", "500"))
FULL_Y = int(os.environ.get("FULL_Y", "92"))
TEACHER = os.environ.get("TEACHER", "1") != "0"


def full_photo_path():
    for base in (Path(__file__).resolve().parent, Path(__file__).resolve().parent.parent, Path.cwd(), Path.cwd() / "scripts"):
        for ext in ("jpg", "jpeg", "png", "webp"):
            q = base / f"presenter-full.{ext}"
            if q.is_file():
                return q
    return None


TEACH_W = int(os.environ.get("TEACH_W", "330"))
TEACH_H = int(os.environ.get("TEACH_H", "440"))


def teach_dims():
    """With the clip the panel follows the clip's shape; with the standing photo it is the tall photo panel."""
    return (TEACH_W, TEACH_H) if intro_video_path() else (FULL_W, FULL_H)


def teacher_on():
    return TEACHER and (full_photo_path() is not None or intro_video_path() is not None)


def full_panel(tmp):
    """The standing photo as a rounded panel with a gold edge, padded so that it can sway without being cut off."""
    im = Image.open(full_photo_path()).convert("RGB")
    k = max(FULL_W / im.width, FULL_H / im.height)
    im = im.resize((int(im.width * k) + 1, int(im.height * k) + 1), Image.LANCZOS)
    x0, y0 = (im.width - FULL_W) // 2, 0
    im = im.crop((x0, y0, x0 + FULL_W, y0 + FULL_H))
    pad = 24
    out = Image.new("RGBA", (FULL_W + 2 * pad, FULL_H + 2 * pad), (0, 0, 0, 0))
    m = Image.new("L", im.size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=26, fill=255)
    ring = Image.new("RGBA", (FULL_W + 8, FULL_H + 8), (0, 0, 0, 0))
    ImageDraw.Draw(ring).rounded_rectangle([0, 0, ring.width - 1, ring.height - 1], radius=30, fill=GOLD + (255,))
    out.paste(ring, (pad - 4, pad - 4), ring)
    out.paste(im, (pad, pad), m)
    p = tmp / "teacher_panel.png"
    out.save(p)
    return p, pad


def pointer_hand(path, h=46):
    """A small hand pointing to the left (towards the words), drawn so no photo is needed."""
    k = 4
    w = int(h * 1.5)
    im = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    skin, edge = (240, 190, 150, 255), (150, 100, 70, 255)
    d.rounded_rectangle([w * k * .36, h * k * .30, w * k * .98, h * k * .78], radius=int(h * k * .2), fill=skin, outline=edge, width=k)   # palm
    d.rounded_rectangle([0, h * k * .34, w * k * .56, h * k * .50], radius=int(h * k * .08), fill=skin, outline=edge, width=k)              # finger
    for j in range(3):
        y = h * k * (.52 + j * .0)
        d.line([(w * k * .50, h * k * (.56 + j * .07)), (w * k * .62, h * k * (.56 + j * .07))], fill=edge, width=k)
    d.rounded_rectangle([w * k * .78, h * k * .22, w * k * 1.0, h * k * .36], radius=int(h * k * .05), fill=(236, 226, 205, 255))              # cuff
    im.resize((w, h), Image.LANCZOS).save(path)
    return w, h


def band_png(path, w, h):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle([0, 0, w - 1, h - 1], radius=8, fill=(255, 217, 102, 46), outline=(255, 217, 102, 120), width=1)
    im.save(path)


def teacher_pass(src, dst, tmp, idx, sc, dur):
    """Text slides: the standing presenter sways gently at the right, the sentence being read is highlighted and a hand
    points to it. Returns the new clip, or src when the slide has no recorded lines."""
    rows = sc.get("_rows") or []
    if not rows:
        return None
    hand = tmp / "hand.png"
    hw, hh = pointer_hand(hand)
    total = sum(max(1, r["words"]) for r in rows)
    t0, span = 0.35, max(1.0, (dur or 4.0) * 0.9)
    if intro_video_path():      # the clip of him keeps talking and gesturing beside the text
        cw, ch = TEACH_W, TEACH_H
        loop = intro_loop(intro_video_path(), tmp, cw, ch)
        fx, fy = W - PADX + 10 - cw, 96
        frame = tmp / "teach_frame.png"
        fi = Image.new("RGBA", (cw + 12, ch + 12), (0, 0, 0, 0))
        ImageDraw.Draw(fi).rounded_rectangle([0, 0, fi.width - 1, fi.height - 1], radius=10, fill=GOLD + (255,))
        fi.save(frame)
        inputs = ["-i", str(src), "-loop", "1", "-i", str(frame), "-loop", "1", "-i", str(hand), "-stream_loop", "-1", "-i", str(loop)]
        fc = f"[0:v][1:v]overlay={fx - 6}:{fy - 6}[f0];[f0][3:v]overlay={fx}:{fy}:shortest=1[v0]"
        last, n, acc = "v0", 4, 0
    else:
        panel, pad = full_panel(tmp)
        px, py = W - PADX + 10 - FULL_W - pad, FULL_Y - pad
        inputs = ["-i", str(src), "-loop", "1", "-i", str(panel), "-loop", "1", "-i", str(hand)]
        fc = (f"[1:v]format=rgba,rotate=a='0.012*sin(2*PI*t/3.4)':ow=iw:oh=ih:c=none[ph];"
              f"[0:v][ph]overlay=x='{px}+3*sin(2*PI*t/2.6)':y='{py}+2*sin(2*PI*t/1.9)':format=auto[v0]")
        last, n, acc = "v0", 3, 0
    for k, r in enumerate(rows):
        a = t0 + span * acc / total
        acc += max(1, r["words"])
        b = t0 + span * acc / total
        bp = tmp / f"band{idx}_{k}.png"
        band_png(bp, r["w"] + 24, r["lh"])
        inputs += ["-loop", "1", "-i", str(bp)]
        en = f"between(t,{a:.2f},{b:.2f})"
        fc += f";[{last}][{n}:v]overlay={r['x'] - 12}:{r['y']}:enable='{en}'[b{k}]"
        fc += f";[b{k}][2:v]overlay=x='{r['x'] + r['w'] + 18}+4*sin(2*PI*t*2)':y={r['y'] + (r['lh'] - hh) // 2}:enable='{en}'[h{k}]"
        last, n = f"h{k}", n + 1
    if sc.get("speech", "").strip():
        for k, (txt, c0, c1) in enumerate(caption_chunks(sc["speech"], dur)):
            cp = tmp / f"cap{idx}_{k}.png"
            caption_png(txt, cp)
            inputs += ["-loop", "1", "-i", str(cp)]
            fc += f";[{last}][{n}:v]overlay=0:H-h-6:enable='between(t,{c0:.2f},{c1:.2f})'[c{k}]"
            last, n = f"c{k}", n + 1
    fc += f";[{last}]format=yuv420p[v]"
    run(["ffmpeg", "-y"] + inputs + ["-filter_complex", fc, "-map", "[v]", "-map", "0:a", "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "25", "-r", str(FPS), "-c:a", "copy", "-shortest", "-movflags", "+faststart", str(dst)])
    Path(src).unlink(missing_ok=True)
    return dst


# ------------------------------------------------------------ intro video: a short clip of him that loops during the intro --
INTRO_PW = int(os.environ.get("INTRO_PW", "386"))
INTRO_PH = int(os.environ.get("INTRO_PH", "520"))
INTRO_PY = int(os.environ.get("INTRO_PY", "58"))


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


def clip_ok(path, what):
    """A clip that cannot be read (cut off during upload, wrong format) is skipped with a warning, instead of stopping a long run."""
    if path is None:
        return None
    key = str(path)
    if key not in _CLIP_OK:
        good = False
        try:
            p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_type:format=duration",
                                "-of", "csv=p=0", key], capture_output=True, text=True, timeout=60)
            good = p.returncode == 0 and "video" in p.stdout
        except Exception:
            good = False
        if not good:
            log(f"  WARNING: {what} {Path(path).name} cannot be read (the file is probably incomplete: upload it again). It is skipped.")
        _CLIP_OK[key] = good
    return path if _CLIP_OK[key] else None


def _intro_video_path_raw():
    p = os.environ.get("INTRO_VIDEO", "").strip()
    if p and Path(p).is_file():
        return Path(p)
    return find_clip(("presenter-intro", "intro.", "intro-"))


def intro_video_path():
    return clip_ok(_intro_video_path_raw(), "the introduction clip")


def intro_crop(path, tmp):
    """The clip may be a portrait video with black bars inside a 16:9 frame: find the picture and crop the bars off."""
    try:
        fr = tmp / "intro_first.png"
        run(["ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", str(path), "-frames:v", "1", str(fr)])
        im = Image.open(fr).convert("L")
        cols = [x for x in range(im.width) if im.crop((x, 0, x + 1, im.height)).getextrema()[1] > 28]
        rows = [y for y in range(im.height) if im.crop((0, y, im.width, y + 1)).getextrema()[1] > 28]
        if cols and rows:
            x0, x1, y0, y1 = cols[0], cols[-1] + 1, rows[0], rows[-1] + 1
            return (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2, x0, y0
    except Exception:
        pass
    return None


def intro_loop(path, tmp, pw=None, ph=None):
    """A forward-then-backward copy of the clip, so that it repeats without a jump."""
    pw, ph = pw or INTRO_PW, ph or INTRO_PH
    out = tmp / ("intro_loop.mp4" if (pw, ph) == (INTRO_PW, INTRO_PH) else f"intro_loop_{pw}x{ph}.mp4")
    if out.exists():
        return out
    crop = intro_crop(path, tmp)
    cf = f"crop={crop[0]}:{crop[1]}:{crop[2]}:{crop[3]}," if crop else ""
    run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-filter_complex",
         f"[0:v]{cf}scale={pw}:{ph}:force_original_aspect_ratio=increase,crop={pw}:{ph},fps={FPS},setsar=1,split[a][b];"
         f"[b]reverse[r];[a][r]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", str(out)])
    return out


def intro_pass(src, dst, tmp, idx, sc, dur):
    """Title slide: the clip of him plays on the right, in a gold frame, for as long as the intro is spoken."""
    loop = intro_loop(intro_video_path(), tmp)
    x = W - PADX + 20 - INTRO_PW
    frame = tmp / "intro_frame.png"
    fi = Image.new("RGBA", (INTRO_PW + 12, INTRO_PH + 12), (0, 0, 0, 0))
    ImageDraw.Draw(fi).rounded_rectangle([0, 0, fi.width - 1, fi.height - 1], radius=10, fill=GOLD + (255,))
    fi.save(frame)
    inputs = ["-i", str(src), "-i", str(frame), "-stream_loop", "-1", "-i", str(loop)]
    fc = (f"[0:v][1:v]overlay={x - 6}:{INTRO_PY - 6}[f];[f][2:v]overlay={x}:{INTRO_PY}:shortest=1[v0]")
    last, n = "v0", 3
    if sc.get("speech", "").strip():
        for k, (txt, c0, c1) in enumerate(caption_chunks(sc["speech"], dur)):
            cp = tmp / f"cap{idx}_{k}.png"
            caption_png(txt, cp)
            inputs += ["-loop", "1", "-i", str(cp)]
            fc += f";[{last}][{n}:v]overlay=0:H-h-6:enable='between(t,{c0:.2f},{c1:.2f})'[c{k}]"
            last, n = f"c{k}", n + 1
    fc += f";[{last}]format=yuv420p[v]"
    run(["ffmpeg", "-y"] + inputs + ["-filter_complex", fc, "-map", "[v]", "-map", "0:a", "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "25", "-r", str(FPS), "-c:a", "copy", "-t", f"{dur:.3f}", "-movflags", "+faststart", str(dst)])
    Path(src).unlink(missing_ok=True)
    return dst


# ----------------------------------------- typing video: him turning to the desk, sitting and typing, during the code scenes --
TYPE_W = int(os.environ.get("TYPE_W", "300"))       # the clip is a portrait video: it is shown whole, never cropped
TYPE_H = int(os.environ.get("TYPE_H", "534"))
TYPE_X = int(os.environ.get("TYPE_X", "962"))
TYPE_Y = int(os.environ.get("TYPE_Y", "93"))
SCENE_SCALE = float(os.environ.get("SCENE_SCALE", "0.73"))   # the code screen is made a little smaller to leave room for him
TYPE_TAIL = float(os.environ.get("TYPE_TAIL", "3"))


def _typing_video_path_raw():
    p = os.environ.get("TYPING_VIDEO", "").strip()
    if p and Path(p).is_file():
        return Path(p)
    return find_clip(("presenter-typing", "typing.", "typing-"))


def typing_video_path():
    """The typing clip; until there is a readable one, the talking clip is used in the code scenes."""
    return clip_ok(_typing_video_path_raw(), "the typing clip") or intro_video_path()


def typing_frame_layer():
    return Image.new("RGBA", (W, H), (0, 0, 0, 0))     # the frame is drawn in typing_pass, around the whole clip


def typing_parts(path, tmp):
    """norm.mp4 is the whole clip cropped to the panel; tail.mp4 is its last seconds played forward and back, to repeat."""
    norm, tail = tmp / "typing_norm.mp4", tmp / "typing_tail.mp4"
    if norm.exists() and tail.exists():
        return norm, tail
    crop = intro_crop(path, tmp)
    cf = f"crop={crop[0]}:{crop[1]}:{crop[2]}:{crop[3]}," if crop else ""
    vf = f"{cf}scale={TYPE_W}:{TYPE_H}:force_original_aspect_ratio=decrease,pad={TYPE_W}:{TYPE_H}:(ow-iw)/2:(oh-ih)/2:color=0x0a1020,fps={FPS},setsar=1"
    run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", str(norm)])
    total = probe_duration(norm)
    start = max(0.0, total - TYPE_TAIL)
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-i", str(norm), "-filter_complex",
         "[0:v]split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-an",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", str(tail)])
    return norm, tail


def typing_pass(src, dst, tmp, idx, dur, first):
    """Code scenes: the clip of him sits under the big screen. In the first code scene it plays once from the start (he turns,
    sits down and starts typing); after that, and in every other code scene, the typing part repeats."""
    norm, tail = typing_parts(typing_video_path(), tmp)
    if first:
        inputs = ["-i", str(src), "-i", str(norm), "-stream_loop", "-1", "-i", str(tail)]
        fc = "[1:v][2:v]concat=n=2:v=1:a=0[m];"
    else:
        inputs = ["-i", str(src), "-stream_loop", "-1", "-i", str(tail)]
        fc = "[1:v]null[m];"
    sw, sh = int(W * SCENE_SCALE) // 2 * 2, int(H * SCENE_SCALE) // 2 * 2
    sx, sy = 18, (H - sh) // 2
    fc += (f"[0:v]scale={sw}:{sh},pad={W}:{H}:{sx}:{sy}:color=0x0a1020[bg];"
           f"[bg]drawbox=x={TYPE_X - 5}:y={TYPE_Y - 5}:w={TYPE_W + 10}:h={TYPE_H + 10}:color=0xd4a63a:t=fill[bf];"
           f"[bf][m]overlay={TYPE_X}:{TYPE_Y}:shortest=1,format=yuv420p[v]")
    run(["ffmpeg", "-y"] + inputs + ["-filter_complex", fc, "-map", "[v]", "-map", "0:a", "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "25", "-r", str(FPS), "-c:a", "copy", "-t", f"{dur:.3f}", "-movflags", "+faststart", str(dst)])
    Path(src).unlink(missing_ok=True)
    return dst


def presenter_pass(src, dst, tmp, idx, sc=None, dur=0.0):
    """Presenter badge top-right with a live voice meter, plus captions below on the slides where he is speaking."""
    if sc is not None and sc.get("kind") in ("title", "mid", "outro", "interlude") and intro_video_path():
        return intro_pass(src, dst, tmp, idx, sc, dur)
    if sc is not None and sc.get("kind") in ("text", "mid", "outro") and teacher_on():
        done = teacher_pass(src, dst, tmp, idx, sc, dur)
        if done:
            return done
    talk = sc is not None and sc.get("kind") not in ("code", "laptop_text", "demo")
    size = TALK_BADGE if talk else PRESENTER_BADGE
    badge = presenter_circle(size)
    if badge is None:
        return src
    bp = tmp / f"badge{idx}.png"
    badge.save(bp)
    bw = size
    inputs = ["-i", str(src)]
    mp3 = tmp / f"a{idx}.mp3"
    is_title = sc is not None and sc.get("kind") == "title"
    track = mouth_track(mp3, dur or 0, 300 if is_title else size, tmp, f"t{idx}")
    pic = ["-f", "concat", "-safe", "0", "-i", str(track)] if track else ["-loop", "1", "-i", str(bp)]
    if is_title:
        if not track:
            bp300 = tmp / f"badge_title{idx}.png"
            presenter_circle(300).save(bp300)
            pic = ["-loop", "1", "-i", str(bp300)]
        if MOUTH_ANIM or track:
            inputs += pic
            fc, last, nxt = f"[1:v]format=rgba[b];[0:v][b]overlay={W - PADX - 300 + 10}:190[v2]", "v2", 2
        else:
            fc, last, nxt = "[0:v]null[v2]", "v2", 1
    else:
        inputs += pic
        fc = (f"[0:a]showwaves=s={bw}x24:mode=cline:rate={FPS}:colors=0xFFD966,format=rgba,colorkey=black:0.15:0.0[w];"
              f"[1:v]format=rgba[b];[0:v][b]overlay=W-w-20:14[v1];[v1][w]overlay=W-w-20:{14 + bw + 4}[v2]")
        last, nxt = "v2", 2
    if talk and sc.get("speech", "").strip() and sc.get("kind") != "end":
        for k, (txt, t0, t1) in enumerate(caption_chunks(sc["speech"], dur)):
            cp = tmp / f"cap{idx}_{k}.png"
            caption_png(txt, cp)
            inputs += ["-loop", "1", "-i", str(cp)]
            fc += f";[{last}][{k + nxt}:v]overlay=0:H-h-6:enable='between(t,{t0:.2f},{t1:.2f})'[c{k}]"
            last = f"c{k}"
    fc += f";[{last}]format=yuv420p[v]"
    run(["ffmpeg", "-y"] + inputs + ["-filter_complex", fc,
         "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-r", str(FPS),
         "-c:a", "copy", "-shortest", "-movflags", "+faststart", str(dst)])
    Path(src).unlink(missing_ok=True)
    return dst


def draw_title(sc, idx, total):
    img = background()
    d = ImageDraw.Draw(img)
    chrome(img, d, idx, total, "Tutorial")
    iv = bool(intro_video_path())
    f = load_font(48 if iv else 58, True)
    big = presenter_circle(300)
    tw = W - 2 * PADX - (330 if big else 0) - (INTRO_PW - 280 if iv else 0)
    lines = wrap(d, sc["title"], f, tw)[:4 if iv else 3]
    if big and not MOUTH_ANIM and not intro_video_path():      # with the mouth animation the photo is laid over the slide later, so that it does not drift with the slow zoom
        img.paste(big, (W - PADX - 300 + 10, 190), big)
    y = 150
    d.rectangle([PADX - 28, y, PADX - 22, y + len(lines) * (62 if iv else 74) + 6], fill=GOLD)
    for ln in lines:
        d.text((PADX, y), ln, font=f, fill=TEXT)
        y += (62 if iv else 74)
    y += 26
    df = load_font(26)
    for ln in wrap(d, sc.get("desc", ""), df, tw - 60)[:4]:
        d.text((PADX, y), ln, font=df, fill=MUTED)
        y += 38
    if sc.get("author"):
        d.text((PADX, H - 110), "By " + sc["author"], font=load_font(22, True), fill=BLUE_LT)
    return img


def draw_section(sc, idx, total):
    img = background()
    d = ImageDraw.Draw(img)
    chrome(img, d, idx, total, "Tutorial")
    if sc.get("label"):
        d.text((PADX, 250), sc["label"].upper(), font=load_font(26, True), fill=GOLD)
    f = load_font(54, True)
    y = 300
    for ln in wrap(d, sc["title"], f, W - 2 * PADX)[:3]:
        d.text((PADX, y), ln, font=f, fill=TEXT)
        y += 70
    d.rectangle([PADX, y + 14, PADX + 120, y + 18], fill=BLUE)
    return img


def text_reserve(sc):
    k = sc.get("kind")
    if k in ("mid", "outro", "interlude") and intro_video_path():
        return INTRO_PW + 30
    if teacher_on() and k in ("text", "mid", "outro"):
        return teach_dims()[0] + 30
    return 0


def draw_text(sc, idx, total):
    img = background()
    d = ImageDraw.Draw(img)
    chrome(img, d, idx, total)
    y = 78
    hf = load_font(34, True)
    for ln in wrap(d, sc.get("heading", ""), hf, W - 2 * PADX)[:2]:
        d.text((PADX, y), ln, font=hf, fill=GOLD)
        y += 46
    top, bottom = max(y + 24, 190), H - 80
    items = sc.get("items")
    bullet = bool(items)
    chunks = items or [sc.get("body", "")]
    maxw = W - 2 * PADX - (36 if bullet else 0) - text_reserve(sc)
    chosen = None
    for size in range(40, 21, -2):
        font = load_font(size)
        lh = int(size * 1.42)
        rows = [wrap(d, c, font, maxw) for c in chunks]
        total_h = sum(len(r) * lh for r in rows) + int(lh * 0.5) * (len(rows) - 1)
        chosen = (font, lh, rows)
        if total_h <= bottom - top:
            break
    font, lh, rows = chosen
    y0 = top
    d.rectangle([PADX - 28, top + 4, PADX - 24, min(bottom, top + sum(len(r) for r in rows) * lh)], fill=BLUE)
    sc["_rows"] = []
    for r in rows:
        for k, ln in enumerate(r):
            x = PADX + (36 if bullet else 0)
            if bullet and k == 0:
                d.ellipse([PADX + 6, y0 + lh // 2 - 7, PADX + 20, y0 + lh // 2 + 7], fill=BLUE_LT)
            d.text((x, y0), ln, font=font, fill=TEXT)
            sc["_rows"].append({"x": x, "y": y0, "lh": lh, "w": int(d.textlength(ln, font=font)), "words": len(ln.split())})
            y0 += lh
        y0 += int(lh * 0.5)
    return img


def tok_color(t):
    if t in Token.Comment:
        return (100, 132, 165)
    if t in Token.Literal.String:
        return (134, 239, 172)
    if t in Token.Literal.Number:
        return (251, 146, 60)
    if t in Token.Name.Decorator:
        return GOLD
    if t in Token.Name.Function or t in Token.Name.Class:
        return BLUE_LT
    if t in Token.Name.Builtin:
        return (45, 212, 191)
    if t in Token.Name.Tag:
        return BLUE_LT
    if t in Token.Keyword:
        return (192, 132, 252)
    return TEXT


def lex_lines(lines, lang="python"):
    out = [[]]
    try:
        lexer = get_lexer_by_name(lang)
    except Exception:
        lexer = TextLexer()
    for tt, val in lex("\n".join(lines), lexer):
        col = tok_color(tt)
        for k, part in enumerate(val.split("\n")):
            if k:
                out.append([])
            if part:
                out[-1].append((part, col))
    return (out + [[] for _ in lines])[:len(lines)]


_BG = [None]


def cached_bg():
    if _BG[0] is None:
        _BG[0] = background()
    return _BG[0].copy()


def laptop_setup(lines, fname, start, lang="python", out=None):
    img = cached_bg()
    d = ImageDraw.Draw(img)
    lx0, lx1, ly0, ly1 = 140, 1140, 16, 536
    d.ellipse([lx0 - 40, ly1 + 8, lx1 + 90, ly1 + 40], fill=(6, 10, 16))
    d.rounded_rectangle([lx0, ly0, lx1, ly1], radius=20, fill=(46, 53, 68), outline=(78, 88, 108), width=2)
    d.ellipse([(lx0 + lx1) // 2 - 3, ly0 + 5, (lx0 + lx1) // 2 + 3, ly0 + 11], fill=(20, 24, 32))
    sx0, sy0, sx1, sy1 = lx0 + 14, ly0 + 16, lx1 - 14, ly1 - 14
    d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=6, fill=CODE_BG)
    d.rectangle([sx0, sy0, sx1, sy0 + 30], fill=PANEL)
    for k, c in enumerate(((239, 68, 68), (245, 158, 11), (16, 185, 129))):
        d.ellipse([sx0 + 14 + k * 22, sy0 + 10, sx0 + 26 + k * 22, sy0 + 22], fill=c)
    tf = load_font(14)
    tw = int(d.textlength(fname, font=tf)) + 40
    d.rectangle([sx0 + 90, sy0 + 4, sx0 + 90 + tw, sy0 + 30], fill=CODE_BG)
    d.ellipse([sx0 + 102, sy0 + 13, sx0 + 110, sy0 + 21], fill=GOLD)
    d.text((sx0 + 120, sy0 + 8), fname, font=tf, fill=TEXT)
    d.rectangle([sx0, sy1 - 24, sx1, sy1], fill=(18, 52, 86))
    sf = load_font(13)
    right = f"{LANG_LABEL.get(lang, lang.capitalize())}   UTF-8   Spaces: 4"
    d.text((sx1 - 14 - d.textlength(right, font=sf), sy1 - 20), right, font=sf, fill=(190, 215, 240))
    d.rounded_rectangle([90, ly1, 1190, ly1 + 18], radius=8, fill=(70, 79, 98))
    d.rounded_rectangle([560, ly1, 720, ly1 + 7], radius=4, fill=(40, 46, 58))
    out = list(out or [])
    term_h = (34 + len(out) * 21 + 12) if out else 0
    geo = {"sx0": sx0, "sy0": sy0, "sx1": sx1, "sy1": sy1, "code_top": sy0 + 40,
           "avail_h": (sy1 - 24) - (sy0 + 40) - 6 - term_h, "code_w": sx1 - sx0 - 30,
           "term_top": (sy1 - 24) - term_h}
    n = max(len(lines), 10)
    size = min(22, int(geo["avail_h"] / (n * 1.42)))
    longest = max((len(l) for l in lines), default=1)
    size = max(14, min(size, int((geo["code_w"] - 14) / ((longest + 3) * 0.603))))
    font = load_font(size, mono=True)
    return {"base": img, "geo": geo, "font": font, "lh": int(size * 1.42), "cw": font.getlength("M"),
            "toks": lex_lines(lines, lang), "lines": lines, "start": start, "out": out, "fname": fname}


# ------------------------------------------------------------------ desk scene (presenter from behind) --
def desk_enabled():
    return LAYOUT == "desk"


_SIL = [None]


def silhouette():
    """The presenter seen from behind: bucket hat, shoulders, lit from the widescreen in front of him."""
    if _SIL[0] is not None:
        return _SIL[0]
    k = 2
    lay = Image.new("RGBA", (W * k, H * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    cx, cy = 390, 505
    def S(v): return int(v * k)
    def shapes(dx, dy, fills):
        sh, hd, hat, brim = fills
        d.ellipse([S(cx - 215 + dx), S(cy + 62 + dy), S(cx + 215 + dx), S(cy + 330 + dy)], fill=sh)          # shoulders
        d.rectangle([S(cx - 26 + dx), S(cy + 30 + dy), S(cx + 26 + dx), S(cy + 100 + dy)], fill=hd)         # neck
        d.ellipse([S(cx - 50 + dx), S(cy - 52 + dy), S(cx + 50 + dx), S(cy + 52 + dy)], fill=hd)            # head
        d.ellipse([S(cx - 58 + dx), S(cy - 8 + dy), S(cx - 46 + dx), S(cy + 22 + dy)], fill=hd)             # ears
        d.ellipse([S(cx + 46 + dx), S(cy - 8 + dy), S(cx + 58 + dx), S(cy + 22 + dy)], fill=hd)
        d.rounded_rectangle([S(cx - 54 + dx), S(cy - 92 + dy), S(cx + 54 + dx), S(cy - 22 + dy)], radius=S(34), fill=hat)  # hat crown
        d.ellipse([S(cx - 100 + dx), S(cy - 52 + dy), S(cx + 100 + dx), S(cy - 8 + dy)], fill=brim)         # brim
    shapes(0, -3, (70, 130, 190, 150) and ((58, 100, 150, 255),) * 4)                                        # rim light
    shapes(0, 0, ((38, 42, 52, 255), (30, 28, 30, 255), (52, 58, 46, 255), (44, 50, 40, 255)))
    d.ellipse([S(cx - 36), S(cy - 30), S(cx + 36), S(cy + 26)], fill=(24, 22, 24, 255))                     # back of the head under the hat
    d.ellipse([S(cx - 100), S(cy - 50), S(cx + 100), S(cy - 10)], outline=(66, 74, 58, 255), width=S(2))     # brim edge
    _SIL[0] = lay.resize((W, H), Image.LANCZOS)
    return _SIL[0]


_PERSON = [None, False]


def desk_person(path=None):
    """The real presenter (from presenter.jpg) in front of the widescreen: head and shoulders, feathered edges.
    Returns None when there is no photo, and the drawn silhouette is used instead."""
    if _PERSON[1]:
        return _PERSON[0]
    _PERSON[1] = True
    path = path or presenter_path()
    if not path:
        return None
    try:
        im = Image.open(path).convert("RGB")
        cx = 0.5 if "back" in Path(path).name else float(PRESENTER_CROP.split(",")[0])
        fw, fh = 0.50 * im.height, 0.60 * im.height
        x0 = max(0, min(cx * im.width - fw / 2, im.width - fw))
        im = im.crop((int(x0), 0, int(x0 + fw), int(fh)))
        ph = PERSON_H
        im = im.resize((int(im.width * ph / im.height), ph), Image.LANCZOS)
        mask = Image.new("L", im.size, 0)
        w, h = im.size
        ImageDraw.Draw(mask).rounded_rectangle([int(w * .04), int(h * .02), int(w * .96), h + 80], radius=int(w * .28), fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(max(6, w // 28)))
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rgba = im.convert("RGBA")
        rgba.putalpha(mask)
        lay.paste(rgba, (PERSON_X - w // 2, PERSON_Y), rgba)
        _PERSON[0] = lay
    except Exception:
        _PERSON[0] = None
    return _PERSON[0]


def back_photo():
    """A real photo of him from behind: presenter-back.jpg (root, scripts folder or next to this file)."""
    for base in (Path(__file__).resolve().parent, Path(__file__).resolve().parent.parent, Path.cwd(), Path.cwd() / "scripts"):
        for ext in ("jpg", "jpeg", "png", "webp"):
            q = base / f"presenter-back.{ext}"
            if q.is_file():
                return q
    return None


PIP_W = int(os.environ.get("PIP_W", "372"))
PIP_H = int(os.environ.get("PIP_H", "168"))
_PIP = [None, False]


def desk_pip():
    """The real photo of him at the laptop, shown as a framed panel under the big screen while the code is typed."""
    if _PIP[1]:
        return _PIP[0]
    _PIP[1] = True
    path = presenter_path()
    if not path:
        return None
    try:
        im = Image.open(path).convert("RGB")
        cw = im.width * 0.95
        ch = cw * PIP_H / PIP_W
        cy = 0.40 * im.height
        x0 = max(0, im.width * 0.5 - cw / 2)
        y0 = max(0, min(cy - ch / 2, im.height - ch))
        im = im.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch))).resize((PIP_W, PIP_H), Image.LANCZOS)
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        x, y = int(os.environ.get("PIP_X", "70")), int(os.environ.get("PIP_Y", "452"))
        m = Image.new("L", im.size, 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, PIP_W - 1, PIP_H - 1], radius=16, fill=255)
        ImageDraw.Draw(lay).rounded_rectangle([x - 3, y - 3, x + PIP_W + 2, y + PIP_H + 2], radius=19, fill=GOLD + (255,))
        lay.paste(im, (x, y), m)
        _PIP[0] = lay
    except Exception:
        _PIP[0] = None
    return _PIP[0]


def desk_figure():
    """While the code is typed the camera is behind him: the back-view photo if there is one, otherwise the drawn
    back view. DESK_PERSON=front shows the front photo instead."""
    if typing_video_path():
        return typing_frame_layer()
    mode = os.environ.get("DESK_PERSON", "photo")
    if mode == "front":
        return desk_person() or silhouette()
    if mode == "photo" and not back_photo():
        return desk_pip() or silhouette()
    bp = back_photo()
    if bp:
        os.environ["PRESENTER_BACK_USED"] = "1"
        return desk_person(bp) or silhouette()
    return silhouette()


def desk_setup(lines, fname, start, lang="python", out=None):
    img = cached_bg()
    d = ImageDraw.Draw(img)
    mx0, mx1, my0, my1 = 70, 1210, 12, 424
    d.polygon([(0, 438), (W, 438), (W, 590), (0, 590)], fill=(17, 22, 31))                                  # desk
    d.rectangle([0, 438, W, 441], fill=(44, 56, 76))
    d.rounded_rectangle([600, my1, 680, 446], radius=4, fill=(32, 38, 50))                                  # stand
    d.rounded_rectangle([540, 440, 740, 450], radius=5, fill=(40, 48, 62))
    d.rounded_rectangle([mx0 - 4, my0 - 4, mx1 + 4, my1 + 4], radius=16, fill=(10, 13, 19), outline=(60, 70, 90), width=2)
    sx0, sy0, sx1, sy1 = mx0 + 10, my0 + 10, mx1 - 10, my1 - 10
    d.rectangle([sx0, sy0, sx1, sy1], fill=CODE_BG)
    d.rectangle([sx0, sy0, sx1, sy0 + 28], fill=PANEL)
    for k, c in enumerate(((239, 68, 68), (245, 158, 11), (16, 185, 129))):
        d.ellipse([sx0 + 12 + k * 20, sy0 + 9, sx0 + 22 + k * 20, sy0 + 19], fill=c)
    tf = load_font(14)
    tw = int(d.textlength(fname, font=tf)) + 40
    d.rectangle([sx0 + 84, sy0 + 3, sx0 + 84 + tw, sy0 + 28], fill=CODE_BG)
    d.ellipse([sx0 + 96, sy0 + 12, sx0 + 104, sy0 + 20], fill=GOLD)
    d.text((sx0 + 114, sy0 + 7), fname, font=tf, fill=TEXT)
    d.rectangle([sx0, sy1 - 22, sx1, sy1], fill=(18, 52, 86))
    sf = load_font(13)
    right = f"{LANG_LABEL.get(lang, lang.capitalize())}   UTF-8   Spaces: 4"
    d.text((sx1 - 14 - d.textlength(right, font=sf), sy1 - 19), right, font=sf, fill=(190, 215, 240))
    split = sx0 + int((sx1 - sx0) * 0.62)
    d.rectangle([split, sy0 + 28, sx1, sy1 - 22], fill=(6, 11, 17))                                          # terminal beside the code
    d.rectangle([split, sy0 + 28, split + 2, sy1 - 22], fill=(31, 64, 96))
    d.text((split + 16, sy0 + 38), "TERMINAL", font=load_font(11, True), fill=(110, 140, 170))
    d.rounded_rectangle([420, 456, 860, 492], radius=8, fill=(26, 31, 42), outline=(52, 62, 82))              # keyboard
    for r in range(3):
        for c in range(26):
            d.rectangle([430 + c * 16.5, 461 + r * 10, 443 + c * 16.5, 468 + r * 10], fill=(40, 47, 62))
    d.rounded_rectangle([960, 470, 1010, 500], radius=8, fill=(30, 36, 48))                                   # mouse pad / mug
    d.ellipse([1070, 452, 1110, 472], fill=(60, 44, 34))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([100, 300, 1180, 640], fill=(40, 90, 150, 38))
    img = Image.alpha_composite(img.convert("RGBA"), glow.filter(ImageFilter.GaussianBlur(40))).convert("RGB")
    fig = desk_figure()
    img.paste(fig, (0, 0), fig)
    out = list(out or [])
    pane_w = sx1 - (split + 16) - 14
    geo = {"sx0": sx0, "sy0": sy0, "sx1": sx1, "sy1": sy1, "code_top": sy0 + 38,
           "avail_h": (sy1 - 22) - (sy0 + 38) - 8, "code_w": split - sx0 - 30,
           "code_x1": split, "split": split, "term_top": sy0 + 28, "term_w": pane_w, "bar": 22}
    n = max(len(lines), 10)
    size = min(22, int(geo["avail_h"] / (n * 1.42)))
    longest = max((len(l) for l in lines), default=1)
    size = max(13, min(size, int((geo["code_w"] - 14) / ((longest + 3) * 0.603))))
    font = load_font(size, mono=True)
    return {"base": img, "geo": geo, "font": font, "lh": int(size * 1.42), "cw": font.getlength("M"),
            "toks": lex_lines(lines, lang), "lines": lines, "start": start, "out": out, "fname": fname, "desk": True,
            "prompt": {"python": "$ python ", "javascript": "$ node ", "js": "$ node "}.get(lang, "$ open ") + fname}


def laptop_frame(lp, nchars, caption, idx, total, cursor=True, show_out=False):
    img = lp["base"].copy()
    d = ImageDraw.Draw(img)
    g, font, lh, cw, toks, start = lp["geo"], lp["font"], lp["lh"], lp["cw"], lp["toks"], lp["start"]
    x0 = g["sx0"] + 16
    gutter = int(cw * 3) + 14

    rem, cur_n, cur_col = nchars, len(toks) - 1, None
    for n, lt in enumerate(toks):
        ln = sum(len(t) for t, _ in lt)
        if rem <= ln:
            cur_n, cur_col = n, rem
            break
        rem -= ln + 1
    if cur_col is None:
        cur_col = sum(len(t) for t, _ in toks[-1]) if toks else 0
    y = g["code_top"]
    for n, lt in enumerate(toks[:cur_n + 1]):
        if n == cur_n:
            d.rectangle([g["sx0"] + 4, y - 2, g.get("code_x1", g["sx1"]) - 4, y + lh - 3], fill=(16, 38, 54))
        d.text((x0, y), str(start + n).rjust(2), font=font, fill=(70, 100, 130))
        shown, limit = 0, (cur_col if n == cur_n else 10 ** 6)
        for text, colr in lt:
            if shown >= limit:
                break
            seg = text[:limit - shown]
            d.text((x0 + gutter + shown * cw, y), seg, font=font, fill=colr)
            shown += len(seg)
        if n == cur_n and cursor:
            cx = x0 + gutter + cur_col * cw
            d.rectangle([cx, y + 1, cx + 2, y + lh - 5], fill=BLUE_LT)
        y += lh
    if lp.get("desk"):
        mf = load_font(15, mono=True)
        px, ty = g["split"] + 16, g["term_top"] + 30
        d.text((px, ty), lp["prompt"], font=mf, fill=(134, 239, 172))
        if show_out:
            maxc = max(10, int(g["term_w"] / (mf.getlength("M") or 9)))
            rows = []
            for ln in lp["out"]:
                rows += textwrap.wrap(ln, maxc, replace_whitespace=False, drop_whitespace=False) or [""]
            room = int((g["sy1"] - g["bar"] - ty - 30) / 21)
            if len(rows) > room:
                rows = rows[:room - 1] + ["..."]
            for k, ln in enumerate(rows):
                d.text((px, ty + 26 + k * 21), ln, font=mf, fill=TEXT)
        else:
            d.rectangle([px + mf.getlength(lp["prompt"]) + 6, ty + 2,
                         px + mf.getlength(lp["prompt"]) + 14, ty + 18], fill=BLUE_LT)
    elif lp.get("out") and show_out:
        tt = g["term_top"]
        d.rectangle([g["sx0"], tt, g["sx1"], g["sy1"] - 24], fill=(6, 11, 17))
        d.rectangle([g["sx0"], tt, g["sx1"], tt + 2], fill=(31, 64, 96))
        mf = load_font(15, mono=True)
        d.text((g["sx0"] + 16, tt + 8), "TERMINAL", font=load_font(11, True), fill=(110, 140, 170))
        d.text((g["sx0"] + 16, tt + 24), "$ python " + lp.get("fname", "main.py"), font=mf, fill=(134, 239, 172))
        for k, ln in enumerate(lp["out"]):
            d.text((g["sx0"] + 16, tt + 45 + k * 21), ln, font=mf, fill=TEXT)
    sf = load_font(13)
    d.text((g["sx0"] + 14, g["sy1"] - 20), f"Ln {start + cur_n}, Col {cur_col + 1}", font=sf, fill=(190, 215, 240))

    py0, py1 = 574, H - 16
    d.rounded_rectangle([60, py0, W - 60, py1], radius=14, fill=PANEL, outline=(31, 64, 96), width=2)
    d.rectangle([60, py0 + 14, 66, py1 - 14], fill=GOLD)
    cap = screen_clean(caption)
    for size in range(28, 19, -2):
        cf = load_font(size)
        rows = wrap(d, cap, cf, W - 2 * 60 - 60)
        clh = int(size * 1.35)
        if len(rows) * clh <= py1 - py0 - 20:
            break
    maxrows = max(1, (py1 - py0 - 20) // clh)
    if len(rows) > maxrows:
        rows = rows[:maxrows]
        rows[-1] = rows[-1].rstrip(" ,.;:") + "\u2026"
    y = py0 + (py1 - py0 - len(rows) * clh) // 2
    for ln in rows:
        d.text((90, y), ln, font=cf, fill=TEXT)
        y += clh
    d.rectangle([0, H - 8, W, H], fill=(6, 12, 20))
    d.rectangle([0, H - 8, int(W * (idx + 1) / total), H], fill=BLUE_LT)
    return img


def draw_laptop_text(sc, idx, total):
    c = sc["code"]
    lp = (desk_setup if desk_enabled() else laptop_setup)(c["lines"], c["fname"], c["start"], c.get("lang", "python"), c.get("out"))
    return laptop_frame(lp, sum(len(l) + 1 for l in c["lines"]), sc["body"], idx, total, cursor=False, show_out=bool(c.get("out")))


def run_stages(sc):
    """Where the code can be run one example at a time: [(characters typed so far, terminal output at that moment)].
    The lines are cut at the blank lines; every cut whose cumulative code prints something becomes a 'run' moment."""
    lines = sc["lines"]
    if sc.get("pre") is not None:
        return []                       # each example is already its own scene
    if not (RUN_STEPWISE and SHOW_OUTPUT and sc.get("lang", "python") == "python" and sc.get("full")):
        return []
    full, base = sc["full"], sc.get("start", 1) - 1
    cuts, n = [], 0
    for k, ln in enumerate(lines[:-1]):
        if not ln.strip() and k > 0 and lines[k - 1].strip():
            cuts.append(k - 1)            # the last code line before the blank line
    stages, prev = [], None
    for k in cuts:
        code = "\n".join(full[:base + k + 1])
        if not re.search(r"^[ \t]*[^#\s]", code, re.M):
            continue
        out = run_snippet(code)
        if not out or out == prev:
            continue
        prev = out
        stages.append((sum(len(l) + 1 for l in lines[:k + 1]) - 1, out))
    return stages[:RUN_MAX_STAGES]


def typing_clip(sc, idx, total, mp3, out, tmp):
    lines = sc["lines"]
    lp = (desk_setup if desk_enabled() else laptop_setup)(lines, sc["fname"], sc["start"], sc.get("lang", "python"), sc.get("out"))
    nchars = max(1, sum(len(l) + 1 for l in lines) - 1)
    pre = min(int(sc.get("pre", 0)), nchars - 1)
    stages = run_stages(sc)
    lead = probe_duration(mp3)
    if sc.get("pre") is not None:        # one example: typed over most of the explanation, then run while the end is spoken
        secs = min(26.0, max(3.0, (nchars - pre) / TYPE_CPS, 0.62 * lead))
    else:
        secs = max(lead + 0.4 - RUN_PAUSE * len(stages), min(26.0, max(4.0, nchars / TYPE_CPS)))
    nframes = max(2, int(secs * TYPE_FPS))
    step = secs / nframes
    items, last_n, pending = [], -1, list(stages)       # items: (png path, seconds)
    for k in range(nframes):
        n = nchars if k == nframes - 1 else pre + int((nchars - pre) * (k + 1) / nframes)
        if n == last_n and items:
            items.append((items[-1][0], step))
            continue
        last_n = n
        pth = tmp / f"t{idx}_{k}.png"
        laptop_frame(lp, n, sc.get("cap") or sc["speech"], idx, total, cursor=(k % 4 != 3 or k == nframes - 1),
                     show_out=(k == nframes - 1 and bool(sc.get("out")))).save(pth)
        items.append((pth, step))
        while pending and n >= pending[0][0] and k != nframes - 1:
            at, outl = pending.pop(0)
            rp = tmp / f"t{idx}_run{at}.png"
            laptop_frame(dict(lp, out=outl), at, sc["speech"], idx, total, cursor=False, show_out=True).save(rp)
            items.append((rp, RUN_PAUSE))
    hold = 2.6 if sc.get("out") else 1.2
    if sc.get("pre") is not None:
        hold = max(hold, lead + 0.9 - secs)
    listing = tmp / f"t{idx}.txt"
    with open(listing, "w", encoding="utf-8") as fh:
        for k, (pth, secs_k) in enumerate(items):
            fh.write(f"file '{pth}'\nduration {secs_k + (hold if k == len(items) - 1 else 0):.3f}\n")
        fh.write(f"file '{items[-1][0]}'\n")
    dur = sum(x[1] for x in items) + hold
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(mp3),
         "-af", f"apad=whole_dur={dur:.2f}", "-t", f"{dur:.2f}", "-vf", f"fps={FPS},format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-r", str(FPS),
         "-c:a", "aac", "-b:a", "64k", "-ar", "24000", "-ac", "1", str(out)])
    for pth in {x[0] for x in items}:
        pth.unlink(missing_ok=True)
    return dur


def draw_table(sc, idx, total):
    img = background()
    d = ImageDraw.Draw(img)
    chrome(img, d, idx, total)
    d.text((60, 70), screen_clean(sc.get("heading", ""))[:60], font=load_font(32, True), fill=GOLD)
    head, rows = sc["head"], sc["rows"]
    ncol = len(head)
    font, hfont = load_font(22), load_font(20, True)
    weights = [max(8, min(34, max(len(head[c]), *(len(r[c]) if c < len(r) else 0 for r in rows)))) for c in range(ncol)]
    tw = W - 2 * 60
    widths = [int(tw * w / sum(weights)) for w in weights]
    y = 150
    x = 60
    d.rectangle([60, y, 60 + tw, y + 48], fill=BLUE_DEEP)
    for c in range(ncol):
        d.text((x + 14, y + 12), head[c].upper()[:30], font=hfont, fill=TEXT)
        x += widths[c]
    y += 48
    for i, r in enumerate(rows):
        cells = [wrap(d, (r[c] if c < len(r) else ""), font, widths[c] - 28)[:3] for c in range(ncol)]
        rh = max(len(c) for c in cells) * 32 + 22
        d.rectangle([60, y, 60 + tw, y + rh], fill=PANEL if i % 2 == 0 else (13, 24, 40))
        x = 60
        for c in range(ncol):
            for k, ln in enumerate(cells[c]):
                d.text((x + 14, y + 11 + k * 32), ln, font=font, fill=BLUE_LT if c == 0 else TEXT)
            x += widths[c]
        y += rh
    return img


def draw_end(sc, idx, total):
    img = background()
    d = ImageDraw.Draw(img)
    chrome(img, d, idx, total, "Tutorial")
    f = load_font(56, True)
    w = d.textlength(sc["title"], font=f)
    d.text(((W - w) / 2, 250), sc["title"], font=f, fill=TEXT)
    uf = load_font(34, True)
    url = sc["url"].replace("https://", "").replace("http://", "")
    w = d.textlength(url, font=uf)
    d.text(((W - w) / 2, 350), url, font=uf, fill=GOLD)
    sf = load_font(24)
    t = sc.get("sub") or "Run every example in your browser - no setup"
    w = d.textlength(t, font=sf)
    d.text(((W - w) / 2, 420), t, font=sf, fill=MUTED)
    for k, t in enumerate((f"Website  {SITE_URL.replace('https://', '')}", f"YouTube  {YT_HANDLE}")):
        w = d.textlength(t, font=uf)
        d.text(((W - w) / 2, 500 + k * 54), t, font=uf, fill=GOLD)
    return img


RENDER = {"title": draw_title, "section": draw_section, "text": draw_text, "laptop_text": draw_laptop_text, "output": draw_output,
          "table": draw_table, "end": draw_end, "mid": draw_text, "outro": draw_text, "interlude": draw_text}


async def _edge(text, out, voice):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate=RATE).save(out)


def probe_duration(path):
    p = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)])
    return float(p.stdout.decode().strip())


def silence(out, secs):
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", f"{secs:.2f}",
         "-c:a", "libmp3lame", str(out)])


def synth(text, out):
    if not text.strip():
        silence(out, 0.3)
        return
    if TTS_FAKE:
        silence(out, max(1.5, len(text.split()) / 2.6))
        return
    voices = [VOICE] + [v for v in VOICE_FALLBACKS if v != VOICE]
    last = None
    for attempt in range(6):
        v = voices[min(attempt // 2, len(voices) - 1)]
        try:
            asyncio.run(_edge(text, str(out), v))
            if Path(out).exists() and Path(out).stat().st_size > 1000:
                return
        except Exception as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"narration failed: {last}")


def make_clip(png, mp3, out, pad):
    dur = probe_duration(mp3) + pad
    run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(png), "-i", str(mp3),
         "-af", f"apad=pad_dur={pad:.2f}", "-t", f"{dur:.2f}",
         "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "27", "-pix_fmt", "yuv420p",
         "-r", str(FPS), "-c:a", "aac", "-b:a", "64k", "-ar", "24000", "-ac", "1", str(out)])
    return dur


def srt_time(sec):
    ms = int(round(sec * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_subtitles(cues, path):
    n, out = 0, []
    for start, dur, text in cues:
        pieces = chunk_text(text, 14) or [text]
        total = sum(len(p.split()) for p in pieces) or 1
        at = start
        for p in pieces:
            span = dur * len(p.split()) / total
            n += 1
            out.append(f"{n}\n{srt_time(at)} --> {srt_time(at + span)}\n{p}\n")
            at += span
    Path(path).write_text("\n".join(out), encoding="utf-8")


def stamp(secs):
    secs = int(secs)
    return f"{secs // 60}:{secs % 60:02d}"


def cinema_plan(scenes, durs):
    groups, cur = [], None
    for i, sc in enumerate(scenes):
        k = sc["kind"]
        if k == "code" or cur is None or k != "laptop_text" or cur["kind"] != "laptop":
            if k in ("code", "laptop_text"):
                cur = {"kind": "laptop", "idx": []}
            else:
                cur = {"kind": k, "idx": []}
            groups.append(cur)
        cur["idx"].append(i)
    plan = [None] * len(scenes)
    for gi, g in enumerate(groups):
        frames = [max(1, round(durs[i] * FPS)) for i in g["idx"]]
        total = sum(frames)
        if g["kind"] in ("laptop", "demo"):
            z0, z1 = 1.0, 1.0 + CINEMA_ZOOM * 0.6
            dx, dy = 0.006, 0.004
        elif gi % 2 == 0:
            z0, z1 = 1.0, 1.0 + CINEMA_ZOOM
            dx, dy = (-0.01, 0.006) if gi % 4 == 0 else (0.01, -0.006)
        else:
            z0, z1 = 1.0 + CINEMA_ZOOM, 1.0
            dx, dy = (0.01, 0.006) if gi % 4 == 1 else (-0.01, -0.006)
        off = 0
        for j, i in enumerate(g["idx"]):
            plan[i] = {"z0": z0, "z1": z1, "dx": dx, "dy": dy, "off": off, "total": total, "frames": frames[j],
                       "fade_in": j == 0, "fade_out": j == len(g["idx"]) - 1}
            off += frames[j]
    return plan


def cinema_clip(src, dst, p, dur):
    tot = max(1, p["total"] - 1)
    prog = f"((on+{p['off']})/{tot})"
    z = f"{p['z0']:.5f}+({p['z1'] - p['z0']:.5f})*{prog}"
    x = f"iw/2-(iw/zoom/2)+({p['dx']})*iw*({prog}-0.5)"
    y = f"ih/2-(ih/zoom/2)+({p['dy']})*ih*({prog}-0.5)"
    vf = [f"scale={W * CINEMA_UP}:{H * CINEMA_UP}:flags=bicubic",
          f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={W}x{H}:fps={FPS}"]
    if CINEMA_VIGNETTE:
        vf.append("vignette=PI/5")
    f = min(CINEMA_FADE, dur / 3)
    af = []
    if p["fade_in"]:
        vf.append(f"fade=t=in:st=0:d={f:.2f}")
        af.append(f"afade=t=in:st=0:d={f:.2f}")
    if p["fade_out"]:
        vf.append(f"fade=t=out:st={max(0, dur - f):.2f}:d={f:.2f}")
        af.append(f"afade=t=out:st={max(0, dur - f):.2f}:d={f:.2f}")
    vf.append("format=yuv420p")
    cmd = ["ffmpeg", "-y", "-i", str(src), "-vf", ",".join(vf)]
    if af:
        cmd += ["-af", ",".join(af)]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "64k", "-ar", "24000", "-ac", "1", str(dst)]
    run(cmd)


def render_video(scenes, stem, title, desc, link):
    tmp = Path(tempfile.mkdtemp(prefix="tut_"))
    clips, durs, t, chapters, cues = [], [], 0.0, [], []
    try:
        for i, sc in enumerate(scenes):
            png, mp3, clip = tmp / f"s{i}.png", tmp / f"a{i}.mp3", tmp / f"c{i}.mp4"
            synth(sc.get("speech", ""), mp3)
            if sc.get("chapter"):
                chapters.append((t, sc["chapter"]))
            if sc.get("speech", "").strip():
                cues.append((t, probe_duration(mp3), sc["speech"]))
            if sc["kind"] == "code":
                d_ = typing_clip(sc, i, len(scenes), mp3, clip, tmp)
            elif sc["kind"] == "demo":
                d_ = demo_clip(sc, i, len(scenes), mp3, clip, tmp)
            else:
                RENDER[sc["kind"]](sc, i, len(scenes)).save(png)
                d_ = make_clip(png, mp3, clip, sc.get("pad", 0.9))
            t += d_
            durs.append(d_)
            clips.append(clip)
            if (i + 1) % 10 == 0 or i + 1 == len(scenes):
                log(f"  slide {i + 1}/{len(scenes)} ready ({t / 60:.1f} min so far)")
        if CINEMA:
            plan = cinema_plan(scenes, durs)
            graded = []
            for i, c in enumerate(clips):
                g = tmp / f"g{i}.mp4"
                cinema_clip(c, g, plan[i], durs[i])
                c.unlink(missing_ok=True)
                graded.append(g)
                if (i + 1) % 20 == 0 or i + 1 == len(clips):
                    log(f"  cinematic pass {i + 1}/{len(clips)}")
            clips = graded
        if typing_video_path() and desk_enabled():
            first_code = True
            for i, c in enumerate(clips):
                if scenes[i]["kind"] == "interlude":
                    first_code = True          # after an interjection he turns, sits and types again from the start
                if scenes[i]["kind"] in ("code", "laptop_text"):
                    clips[i] = typing_pass(c, tmp / f"ty{i}.mp4", tmp, i, durs[i], first_code)
                    first_code = False
            log("  typing video added")
        if presenter_circle(PRESENTER_BADGE) is not None or intro_video_path():
            for i, c in enumerate(clips):
                if scenes[i]["kind"] in ("end", "output") or (desk_enabled() and scenes[i]["kind"] in ("code", "laptop_text")):
                    continue
                clips[i] = presenter_pass(c, tmp / f"p{i}.mp4", tmp, i, scenes[i], durs[i])
            log("  presenter badge added")
        listing = tmp / "list.txt"
        listing.write_text("".join(f"file '{c}'\n" for c in clips), encoding="utf-8")
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        final = OUT_DIR / f"{stem}.mp4"
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-c", "copy", "-movflags", "+faststart", str(final)])
        lines = [title, "", desc, ""]
        lines += [f"Website: {SITE_URL}", f"YouTube: {YT_URL}", ""]
        if link:
            lines += [f"Read the tutorial and run the code in your browser: {link}", ""]
        chapters = [(c_t, c) for c_t, c in chapters if c]
        if len(chapters) >= 2:
            lines += ["Chapters:"]
            if chapters[0][0] > 1:
                lines += ["0:00 Intro"]
            lines += [f"{stamp(c_t)} {c}" for c_t, c in chapters]
        (OUT_DIR / f"{stem}.description.txt").write_text("\n".join(lines), encoding="utf-8")
        write_subtitles(cues, OUT_DIR / f"{stem}.srt")
        if chapters:
            (OUT_DIR / f"{stem}.chapters.txt").write_text(
                "\n".join(["0:00 Intro"] * (chapters[0][0] > 1) + [f"{stamp(c_t)} {c}" for c_t, c in chapters]), encoding="utf-8")
        (OUT_DIR / f"{stem}.script.txt").write_text("\n\n".join(c[2] for c in cues), encoding="utf-8")
        log(f"  done: {final} ({final.stat().st_size / 1048576:.1f} MB, {t / 60:.1f} min)")
        return final
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def estimate_minutes(scenes):
    t = 0.0
    for sc in scenes:
        if sc["kind"] == "code":
            n = sum(len(l) + 1 for l in sc["lines"])
            t += max(4.0, min(26.0, n / TYPE_CPS)) + 1.2
        else:
            t += len(sc.get("speech", "").split()) / 2.5 + 0.9
    return t / 60


def split_videos(scenes, meta):
    title_sc, end_sc, body = scenes[0], scenes[-1], scenes[1:-1]
    groups = []
    for sc in body:
        if sc["kind"] == "section" or sc.get("lesson") or not groups:
            groups.append([sc.get("lesson") or sc.get("title") or meta["title"], []])
        groups[-1][1].append(sc)
    overview, vids = [], []
    for gtitle, items in groups:
        if any(x["kind"] == "code" for x in items):
            vids.append({"title": gtitle, "scenes": items})
        elif not vids:
            overview += items
        else:
            vids[-1]["scenes"] += items
    if len(vids) <= 1:      # one topic only: keep the whole lesson as ONE video (intro, overview, lesson, halfway, outro)
        return [(slugify(meta["title"])[:30], scenes)]
    out = []
    if sum(len(x.get("speech", "").split()) for x in overview) >= 40:
        out.append(("overview", [title_sc] + overview + [end_sc]))
    for v in vids:
        items = v["scenes"][1:] if v["scenes"][0]["kind"] == "section" else v["scenes"]
        head = dict(title_sc, title=v["title"], desc=meta["title"],
                    speech=(title_sc["speech"] if not out else speak_clean(v["title"])))
        out.append((slugify(v["title"])[:30], [head] + items + [end_sc]))
    return out


def main():
    src = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("PAGE", "")).strip()
    if not src:
        log("Give the tutorial page: a URL or an .html file, e.g. python tutorial_video.py https://poetic-bytes.vercel.app/shopping-cart.html")
        return 1
    log(f"tutorial_video.py {SCRIPT_VERSION}  page: {src}")
    page_html, page_url = get_page(src)
    scenes, meta = build_scenes(page_html, page_url, limit=10 ** 9)
    kinds = {}
    for s_ in scenes:
        kinds[s_["kind"]] = kinds.get(s_["kind"], 0) + 1
    words = sum(len(s_.get("speech", "").split()) for s_ in scenes)
    est = estimate_minutes(scenes)
    log(f"  '{meta['title']}': {len(scenes)} slides {kinds}, {words} narrated words, about {est:.0f} min in one video")
    log("  outline of what will be made:")
    for i, s_ in enumerate(scenes):
        if s_["kind"] == "section":
            log(f"    section: {s_.get('title', '')[:60]}")
        elif s_["kind"] == "code" and s_["part"][0] == 1:
            log(f"      code:  {s_.get('name', '')[:50]}  ({s_['fname']}, {len(s_['lines'])}+ lines)")
    if os.environ.get("OUTLINE_ONLY") == "1":
        return 0
    if kinds.get("code", 0) < MIN_CODE_BLOCKS:
        log(f"  skipped: only {kinds.get('code', 0)} code block(s), so this does not look like a tutorial page")
        return 3

    base = os.environ.get("OUT_NAME") or slugify(meta["title"])
    if SPLIT_MODE == "1" or (SPLIT_MODE == "auto" and (est > SPLIT_MINUTES or words > MAX_WORDS)):
        vids = split_videos(scenes, meta)
        log(f"  long page: making {len(vids)} videos, one per topic")
        only = {int(x) for x in re.split(r"[,\s]+", os.environ.get("ONLY", "")) if x.isdigit()}
        for n, (name, vscenes) in enumerate(vids, 1):
            if only and n not in only:
                continue
            title = meta["title"] if name == "overview" else next(x["title"] for x in vscenes if x["kind"] == "title")
            log(f"\
--- video {n}/{len(vids)}: {name}")
            render_video(vscenes, f"{base}--{n:02d}-{name}", title, meta["desc"], meta["link"])
    else:
        scenes, _ = build_scenes(page_html, page_url, limit=MAX_WORDS)
        render_video(scenes, base, meta["title"], meta["desc"], meta["link"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
