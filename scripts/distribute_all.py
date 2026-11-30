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


def detect_topic(title: str, description: str) -> dict | None:
    haystack = f"{title} {description[:600]}"
    for topic in TOPIC_CONFIG:
        if topic["pattern"].search(haystack):
            return topic
    return None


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
