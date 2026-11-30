import json
from pathlib import Path

out_path = Path("scripts/targets.json")
out_path.parent.mkdir(parents=True, exist_ok=True)

data = {
    "facebook_targets": [
        {
            "target_id": f"fb_{i:02d}",
            "label": f"Facebook Target {i:02d}",
            "posts_per_run": 1,
            "enabled": False,
        }
        for i in range(1, 51)
    ],
    "youtube_playlist_targets": [
        {
            "target_id": f"yt_{i:02d}",
            "label": f"YouTube Target {i:02d}",
            "posts_per_run": 1,
            "enabled": False,
        }
        for i in range(1, 51)
    ],
}

out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
print(f"Wrote 50 FB + 50 YT targets to {out_path}")
