import os
import re
from pathlib import Path
from typing import Any

import httpx

from .config import BROLL_DIR


def list_local_broll() -> list[dict[str, str]]:
    BROLL_DIR.mkdir(parents=True, exist_ok=True)
    exts = {".mp4", ".mov", ".mkv", ".webm"}
    return [
        {"name": p.name, "path": str(p)}
        for p in sorted(BROLL_DIR.iterdir())
        if p.is_file() and p.suffix.lower() in exts
    ]


def search_pexels_broll(query: str, api_key: str = "", per_page: int = 6) -> list[dict[str, Any]]:
    """Searches free stock B-roll videos on Pexels (uses PEXELS_API_KEY env var or passed key)."""
    key = (api_key or os.environ.get("PEXELS_API_KEY", "")).strip()
    if not key:
        raise ValueError(
            "Configura PEXELS_API_KEY (gratis en pexels.com/api) o coloca tus videos directo en F:\\gemini\\stream-clipper\\assets\\broll\\."
        )
    resp = httpx.get(
        "https://api.pexels.com/videos/search",
        params={"query": query, "per_page": per_page, "orientation": "portrait"},
        headers={"Authorization": key},
        timeout=20.0,
    )
    resp.raise_for_status()
    data = resp.json()
    out = []
    for v in data.get("videos") or []:
        files = v.get("video_files") or []
        best = sorted(files, key=lambda f: abs((f.get("width") or 0) - 720))[0] if files else None
        if not best:
            continue
        out.append({
            "id": v.get("id"),
            "duration": v.get("duration"),
            "image": v.get("image"),
            "download_url": best.get("link"),
            "width": best.get("width"),
            "height": best.get("height"),
        })
    return out


def download_pexels_clip(download_url: str, label: str = "broll") -> Path:
    BROLL_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9_-]", "_", label)[:40] or "broll"
    out_path = BROLL_DIR / f"{safe}.mp4"
    with httpx.stream("GET", download_url, follow_redirects=True, timeout=60.0) as r:
        r.raise_for_status()
        with out_path.open("wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    return out_path
