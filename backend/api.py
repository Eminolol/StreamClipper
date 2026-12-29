import json
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .broll import download_pexels_clip, list_local_broll, search_pexels_broll
from .config import (
    BROLL_DIR,
    DEFAULT_OLLAMA_MODEL,
    DEFAULT_WHISPER_MODEL,
    FRONTEND_DIR,
    MUSIC_DIR,
    PROJECTS_DIR,
    SFX_DIR,
    WATCH_OBS_DIR,
    ensure_dirs,
    get_ffmpeg_exe,
)
from .db import get_conn, init_db, row_to_dict
from .dubbing import dub_clip_local
from .live_marker import LiveStreamMarker
from .pipeline import render_single_clip_by_id, run_full_pipeline
from .publishers.youtube import is_youtube_configured
from .renderer import render_compilation_16_9
from .scheduler import PublishSchedulerLoop, process_due_queue_items, schedule_clip_publish
from .subtitles import SUBTITLE_PRESETS, translate_words_via_ollama
from .watcher import OBSWatchFolder

app = FastAPI(title="StreamClipper Local", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _start_pipeline_async(project_id: str, **kwargs):
    t = threading.Thread(target=run_full_pipeline, args=(project_id,), kwargs=kwargs, daemon=True)
    t.start()


obs_watcher = OBSWatchFolder(on_new_video=lambda pid: _start_pipeline_async(pid))
publish_scheduler = PublishSchedulerLoop(interval_sec=30)
live_marker = LiveStreamMarker()


@app.on_event("startup")
def _on_startup():
    ensure_dirs()
    init_db()
    publish_scheduler.start()


@app.on_event("shutdown")
def _on_shutdown():
    obs_watcher.stop()
    publish_scheduler.stop()
    live_marker.stop_session()


# --- Pydantic Models ---
class CreateProjectRequest(BaseModel):
    title: str = "Nuevo Proyecto"
    source_type: str = "file"  # file | url
    source_value: str
    game_or_topic: str = ""
    language: str = "auto"
    preset_id: str = "default-split"
    max_clips: int = 5
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    whisper_model: str = DEFAULT_WHISPER_MODEL
    enable_visual_signals: bool = False
    auto_render_top: int = 3


class UpdateClipRequest(BaseModel):
    title: str | None = None
    hook_title: str | None = None
    start_sec: float | None = None
    end_sec: float | None = None
    subtitles: list[dict] | None = None
    render_options: dict[str, Any] | None = None


class FeedbackRequest(BaseModel):
    liked: int  # 1 or -1


class PresetRequest(BaseModel):
    name: str
    mode: str = "split_screen"
    facecam_rect: dict[str, float]
    gameplay_rect: dict[str, float]
    subtitle_style: dict[str, Any] = {}


class ScheduleRequest(BaseModel):
    clip_id: str
    platform: str  # youtube_shorts | tiktok | instagram_reels
    scheduled_at: str  # ISO 8601
    title: str
    description: str = ""
    hashtags: str = ""


class TranslateRequest(BaseModel):
    target_lang: str = "English"
    model_name: str = DEFAULT_OLLAMA_MODEL


class CompilationRequest(BaseModel):
    clip_ids: list[str]


# --- System & Assets ---
@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "watch_obs_running": obs_watcher.running,
        "watch_obs_dir": str(WATCH_OBS_DIR),
        "youtube_configured": is_youtube_configured(),
        "default_ollama_model": DEFAULT_OLLAMA_MODEL,
        "default_whisper_model": DEFAULT_WHISPER_MODEL,
    }


@app.get("/api/assets")
def list_assets():
    music = [str(p) for p in sorted(MUSIC_DIR.glob("*")) if p.is_file()]
    sfx = [str(p) for p in sorted(SFX_DIR.glob("*")) if p.is_file()]
    broll = list_local_broll()
    return {"music": music, "sfx": sfx, "broll": broll}


@app.get("/api/subtitle-presets")
def get_subtitle_presets():
    return SUBTITLE_PRESETS


# --- Live Stream Hotkey Marker (F9) ---
@app.get("/api/live-marker/status")
def live_marker_status():
    return live_marker.status()


@app.post("/api/live-marker/toggle")
def live_marker_toggle(session_name: str = ""):
    if live_marker.active:
        return live_marker.stop_session()
    return live_marker.start_session(session_name)


@app.post("/api/live-marker/mark")
def live_marker_mark(note: str = "Momento marcado"):
    return live_marker.add_marker(note)


# --- B-Roll (Local & Pexels) ---
@app.get("/api/broll/search")
def broll_search(q: str, api_key: str = ""):
    try:
        return {"results": search_pexels_broll(q, api_key=api_key)}
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/broll/download")
def broll_download(url: str, label: str = "broll"):
    try:
        p = download_pexels_clip(url, label=label)
        return {"path": str(p), "name": p.name}
    except Exception as exc:
        raise HTTPException(500, str(exc))


@app.post("/api/watcher/toggle")
def toggle_watcher():
    if obs_watcher.running:
        obs_watcher.stop()
    else:
        obs_watcher.start()
    return {"watch_obs_running": obs_watcher.running, "watch_obs_dir": str(WATCH_OBS_DIR)}


# --- Presets ---
@app.get("/api/presets")
def list_presets():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM obs_presets ORDER BY created_at ASC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["facecam_rect"] = json.loads(d["facecam_rect_json"])
        d["gameplay_rect"] = json.loads(d["gameplay_rect_json"])
        d["subtitle_style"] = json.loads(d["subtitle_style_json"])
        out.append(d)
    return out


@app.post("/api/presets")
def create_preset(req: PresetRequest):
    pid = uuid.uuid4().hex[:10]
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO obs_presets (id, name, mode, facecam_rect_json, gameplay_rect_json, subtitle_style_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid, req.name, req.mode,
                json.dumps(req.facecam_rect),
                json.dumps(req.gameplay_rect),
                json.dumps(req.subtitle_style),
                time.time(),
            ),
        )
    return {"id": pid, "name": req.name}


# --- Projects ---
@app.get("/api/projects")
def list_projects():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
    result = []
    for r in rows:
        d = dict(r)
        d["trend_report"] = json.loads(d.get("trend_report_json") or "{}")
        result.append(d)
    return result


@app.post("/api/projects")
def create_project(req: CreateProjectRequest):
    pid = uuid.uuid4().hex[:10]
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO projects (id, title, source_type, source_value, game_or_topic, language, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'queued', ?)
            """,
            (pid, req.title, req.source_type, req.source_value, req.game_or_topic, req.language, time.time()),
        )
    _start_pipeline_async(
        pid,
        preset_id=req.preset_id,
        max_clips=req.max_clips,
        ollama_model=req.ollama_model,
        whisper_model=req.whisper_model,
        enable_visual_signals=req.enable_visual_signals,
        auto_render_top=req.auto_render_top,
    )
    return {"id": pid, "status": "queued"}


@app.post("/api/projects/upload")
async def upload_project(
    file: UploadFile = File(...),
    title: str = Form("Nuevo Proyecto"),
    game_or_topic: str = Form(""),
    language: str = Form("auto"),
    preset_id: str = Form("default-split"),
    max_clips: int = Form(5),
    ollama_model: str = Form(DEFAULT_OLLAMA_MODEL),
):
    pid = uuid.uuid4().hex[:10]
    proj_dir = PROJECTS_DIR / pid
    proj_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(file.filename or "upload.mp4").name
    dest = proj_dir / safe_name
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO projects (id, title, source_type, source_value, game_or_topic, language, status, created_at)
            VALUES (?, ?, 'file', ?, ?, ?, 'queued', ?)
            """,
            (pid, title or dest.stem, str(dest), game_or_topic, language, time.time()),
        )
    _start_pipeline_async(
        pid,
        preset_id=preset_id,
        max_clips=max_clips,
        ollama_model=ollama_model,
    )
    return {"id": pid, "status": "queued"}


@app.get("/api/projects/{project_id}")
def get_project(project_id: str):
    with get_conn() as conn:
        proj = row_to_dict(conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone())
        if not proj:
            raise HTTPException(404, "Proyecto no encontrado")
        clips = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM clips WHERE project_id = ? ORDER BY virality_score DESC",
                (project_id,),
            ).fetchall()
        ]
    proj["trend_report"] = json.loads(proj.get("trend_report_json") or "{}")
    for c in clips:
        c["seo"] = json.loads(c.get("seo_json") or "{}")
        c["subtitles"] = json.loads(c.get("subtitles_json") or "[]")
        c["render_options"] = json.loads(c.get("render_options_json") or "{}")
    proj["clips"] = clips
    return proj


@app.get("/api/projects/{project_id}/frame")
def get_project_frame(project_id: str, t: float = 5.0):
    """Extracts a JPG frame from the source video so the editor can visually draw Facecam/Gameplay boxes."""
    with get_conn() as conn:
        proj = row_to_dict(conn.execute("SELECT video_path FROM projects WHERE id = ?", (project_id,)).fetchone())
    if not proj or not proj["video_path"] or not Path(proj["video_path"]).exists():
        raise HTTPException(404, "Video fuente no disponible")
    frame_path = PROJECTS_DIR / project_id / "preview_frame.jpg"
    subprocess.run(
        [get_ffmpeg_exe(), "-y", "-ss", f"{max(0.0, t):.2f}", "-i", proj["video_path"], "-vframes", "1", "-q:v", "3", str(frame_path)],
        capture_output=True,
    )
    if not frame_path.exists():
        raise HTTPException(500, "No se pudo extraer fotograma")
    return FileResponse(str(frame_path), media_type="image/jpeg")


@app.post("/api/projects/{project_id}/compilation")
def create_compilation(project_id: str, req: CompilationRequest):
    with get_conn() as conn:
        proj = row_to_dict(conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone())
        if not proj:
            raise HTTPException(404, "Proyecto no encontrado")
        segs = []
        for cid in req.clip_ids:
            c = row_to_dict(conn.execute("SELECT start_sec, end_sec, title FROM clips WHERE id = ?", (cid,)).fetchone())
            if c:
                segs.append((float(c["start_sec"]), float(c["end_sec"]), c["title"]))
    out_path = PROJECTS_DIR / project_id / f"compilation_16_9_{int(time.time())}.mp4"
    mp4, chapters = render_compilation_16_9(Path(proj["video_path"]), segs, out_path)
    return {"output_path": str(mp4), "chapters": chapters}


# --- Clips ---
@app.patch("/api/clips/{clip_id}")
def update_clip(clip_id: str, req: UpdateClipRequest):
    fields = {}
    if req.title is not None:
        fields["title"] = req.title
    if req.hook_title is not None:
        fields["hook_title"] = req.hook_title
    if req.start_sec is not None:
        fields["start_sec"] = req.start_sec
    if req.end_sec is not None:
        fields["end_sec"] = req.end_sec
    if req.subtitles is not None:
        fields["subtitles_json"] = json.dumps(req.subtitles, ensure_ascii=False)
    if req.render_options is not None:
        fields["render_options_json"] = json.dumps(req.render_options, ensure_ascii=False)
    if not fields:
        return {"updated": False}
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [clip_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE clips SET {cols} WHERE id = ?", vals)
    return {"updated": True}


@app.post("/api/clips/{clip_id}/render")
def render_clip_endpoint(clip_id: str):
    try:
        return render_single_clip_by_id(clip_id)
    except Exception as exc:
        raise HTTPException(500, str(exc))


@app.post("/api/clips/{clip_id}/translate")
def translate_clip_subtitles(clip_id: str, req: TranslateRequest):
    with get_conn() as conn:
        clip = row_to_dict(conn.execute("SELECT subtitles_json FROM clips WHERE id = ?", (clip_id,)).fetchone())
    if not clip:
        raise HTTPException(404, "Clip no encontrado")
    words = json.loads(clip["subtitles_json"] or "[]")
    translated = translate_words_via_ollama(words, target_lang=req.target_lang, model_name=req.model_name)
    with get_conn() as conn:
        conn.execute("UPDATE clips SET subtitles_json = ? WHERE id = ?", (json.dumps(translated, ensure_ascii=False), clip_id))
    return {"subtitles": translated}


@app.post("/api/clips/{clip_id}/dub")
def dub_clip_endpoint(clip_id: str, req: TranslateRequest):
    with get_conn() as conn:
        clip = row_to_dict(conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone())
        if not clip:
            raise HTTPException(404, "Clip no encontrado")
        proj = row_to_dict(conn.execute("SELECT * FROM projects WHERE id = ?", (clip["project_id"],)).fetchone())

    words = json.loads(clip["subtitles_json"] or "[]")
    out_dir = PROJECTS_DIR / proj["id"] / "clips" / f"{clip_id}_dub"
    try:
        res = dub_clip_local(
            words=words,
            source_video=Path(proj["video_path"]),
            clip_start=float(clip["start_sec"]),
            out_dir=out_dir,
            target_lang=req.target_lang,
            model_name=req.model_name,
        )
    except Exception as exc:
        raise HTTPException(500, str(exc))

    opts = json.loads(clip["render_options_json"] or "{}")
    opts["dub_audio_path"] = res["dub_audio_path"]
    with get_conn() as conn:
        conn.execute(
            "UPDATE clips SET subtitles_json = ?, render_options_json = ? WHERE id = ?",
            (
                json.dumps(res["translated_subtitles"], ensure_ascii=False),
                json.dumps(opts, ensure_ascii=False),
                clip_id,
            ),
        )
    return res


@app.get("/api/clips/{clip_id}/suggest-sfx")
def suggest_sfx_timestamps(clip_id: str):
    """Returns suggested clip-relative timestamps for SFX based on detected audio peaks."""
    with get_conn() as conn:
        clip = row_to_dict(conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone())
        if not clip:
            raise HTTPException(404, "Clip no encontrado")
        proj = row_to_dict(conn.execute("SELECT signals_path FROM projects WHERE id = ?", (clip["project_id"],)).fetchone())

    suggestions = []
    if proj and proj.get("signals_path") and Path(proj["signals_path"]).exists():
        sig = json.loads(Path(proj["signals_path"]).read_text(encoding="utf-8"))
        cs, ce = float(clip["start_sec"]), float(clip["end_sec"])
        for p in sig.get("audio_peaks") or []:
            ps = float(p["start"])
            if cs <= ps <= ce:
                suggestions.append({"time": round(ps - cs, 2), "intensity": p["intensity"]})
    return {"suggestions": suggestions[:6]}


@app.post("/api/clips/{clip_id}/feedback")
def clip_feedback(clip_id: str, req: FeedbackRequest):
    with get_conn() as conn:
        clip = row_to_dict(conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone())
        if not clip:
            raise HTTPException(404, "Clip no encontrado")
        proj = row_to_dict(conn.execute("SELECT game_or_topic FROM projects WHERE id = ?", (clip["project_id"],)).fetchone())
        conn.execute("UPDATE clips SET feedback = ? WHERE id = ?", (req.liked, clip_id))
        conn.execute(
            "INSERT INTO style_feedback (clip_id, liked, game_or_topic, summary, created_at) VALUES (?, ?, ?, ?, ?)",
            (clip_id, req.liked, (proj or {}).get("game_or_topic", ""), f"{clip['title']} — {clip['reason']}", time.time()),
        )
    return {"ok": True}


@app.get("/api/clips/{clip_id}/video")
def serve_clip_video(clip_id: str):
    with get_conn() as conn:
        clip = row_to_dict(conn.execute("SELECT output_path FROM clips WHERE id = ?", (clip_id,)).fetchone())
    if not clip or not clip["output_path"] or not Path(clip["output_path"]).exists():
        raise HTTPException(404, "Clip aún no renderizado")
    return FileResponse(clip["output_path"], media_type="video/mp4")


@app.get("/api/clips/{clip_id}/thumbnail")
def serve_clip_thumb(clip_id: str):
    with get_conn() as conn:
        clip = row_to_dict(conn.execute("SELECT thumbnail_path FROM clips WHERE id = ?", (clip_id,)).fetchone())
    if not clip or not clip["thumbnail_path"] or not Path(clip["thumbnail_path"]).exists():
        raise HTTPException(404, "Miniatura aún no generada")
    return FileResponse(clip["thumbnail_path"], media_type="image/jpeg")


# --- Publish Queue / Scheduler ---
@app.get("/api/schedule")
def list_schedule():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM publish_queue ORDER BY scheduled_at ASC").fetchall()
    return [dict(r) for r in rows]


@app.post("/api/schedule")
def add_schedule(req: ScheduleRequest):
    return schedule_clip_publish(
        clip_id=req.clip_id,
        platform=req.platform,
        scheduled_at_iso=req.scheduled_at,
        title=req.title,
        description=req.description,
        hashtags=req.hashtags,
    )


@app.post("/api/schedule/run-now")
def run_schedule_now():
    return {"processed": process_due_queue_items()}


# Serve Frontend
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
