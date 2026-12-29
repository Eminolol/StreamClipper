import json
import sqlite3
import time
from contextlib import contextmanager
from typing import Any

from .config import DB_PATH, ensure_dirs


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_value TEXT NOT NULL,
    game_or_topic TEXT DEFAULT '',
    language TEXT DEFAULT 'auto',
    video_path TEXT DEFAULT '',
    audio_path TEXT DEFAULT '',
    duration_sec REAL DEFAULT 0,
    width INTEGER DEFAULT 1920,
    height INTEGER DEFAULT 1080,
    status TEXT DEFAULT 'created',
    progress INTEGER DEFAULT 0,
    progress_msg TEXT DEFAULT '',
    trend_report_json TEXT DEFAULT '{}',
    transcript_path TEXT DEFAULT '',
    signals_path TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS clips (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    hook_title TEXT DEFAULT '',
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    virality_score INTEGER DEFAULT 0,
    hook_score INTEGER DEFAULT 0,
    emotion_score INTEGER DEFAULT 0,
    self_contained_score INTEGER DEFAULT 0,
    pacing_score INTEGER DEFAULT 0,
    trend_alignment_score INTEGER DEFAULT 0,
    reason TEXT DEFAULT '',
    seo_json TEXT DEFAULT '{}',
    subtitles_json TEXT DEFAULT '[]',
    render_options_json TEXT DEFAULT '{}',
    output_path TEXT DEFAULT '',
    thumbnail_path TEXT DEFAULT '',
    feedback INTEGER DEFAULT 0,
    status TEXT DEFAULT 'candidate',
    created_at REAL NOT NULL,
    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS obs_presets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    mode TEXT NOT NULL DEFAULT 'split_screen',
    facecam_rect_json TEXT DEFAULT '{"x":0.02,"y":0.05,"w":0.28,"h":0.28}',
    gameplay_rect_json TEXT DEFAULT '{"x":0.20,"y":0.0,"w":0.60,"h":1.0}',
    subtitle_style_json TEXT DEFAULT '{"font":"Arial","font_size":62,"primary_color":"#FFFFFF","highlight_color":"#FFD700","outline_color":"#000000","position":"middle"}',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS style_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clip_id TEXT NOT NULL,
    liked INTEGER NOT NULL,
    game_or_topic TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS publish_queue (
    id TEXT PRIMARY KEY,
    clip_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    scheduled_at TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    hashtags TEXT DEFAULT '',
    status TEXT DEFAULT 'scheduled',
    result_info TEXT DEFAULT '',
    created_at REAL NOT NULL,
    FOREIGN KEY(clip_id) REFERENCES clips(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS live_markers (
    id TEXT PRIMARY KEY,
    session_name TEXT NOT NULL,
    offset_sec REAL NOT NULL,
    note TEXT DEFAULT '',
    created_at REAL NOT NULL
);
"""


def init_db() -> None:
    ensure_dirs()
    with get_conn() as conn:
        conn.executescript(SCHEMA_SQL)
        # Seed a default OBS Split-Screen preset if none exists
        row = conn.execute("SELECT COUNT(*) FROM obs_presets").fetchone()
        if row and row[0] == 0:
            now = time.time()
            conn.execute(
                """
                INSERT INTO obs_presets (id, name, mode, facecam_rect_json, gameplay_rect_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "default-split",
                    "OBS Stream (Facecam Arriba + Gameplay Abajo)",
                    "split_screen",
                    json.dumps({"x": 0.02, "y": 0.05, "w": 0.28, "h": 0.30}),
                    json.dumps({"x": 0.18, "y": 0.0, "w": 0.64, "h": 1.0}),
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO obs_presets (id, name, mode, facecam_rect_json, gameplay_rect_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "default-facetrack",
                    "Just Chatting / Video Hablando (Face-Tracking 9:16)",
                    "face_track",
                    json.dumps({"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}),
                    json.dumps({"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}),
                    now,
                ),
            )


@contextmanager
def get_conn():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def get_style_preferences_summary(limit: int = 12) -> str:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT liked, game_or_topic, summary FROM style_feedback ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    if not rows:
        return "Sin historial previo todavía."
    liked = [f"- [{r['game_or_topic']}] {r['summary']}" for r in rows if r["liked"] > 0]
    disliked = [f"- [{r['game_or_topic']}] {r['summary']}" for r in rows if r["liked"] < 0]
    parts = []
    if liked:
        parts.append("Clips que SÍ le gustaron al creador:\n" + "\n".join(liked[:6]))
    if disliked:
        parts.append("Clips que NO le gustaron al creador:\n" + "\n".join(disliked[:6]))
    return "\n\n".join(parts) if parts else "Sin historial previo todavía."
