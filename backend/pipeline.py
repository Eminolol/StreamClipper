import json
import time
import uuid
from pathlib import Path
from typing import Callable

from .config import DEFAULT_OLLAMA_MODEL, DEFAULT_WHISPER_MODEL, PROJECTS_DIR
from .db import get_conn, row_to_dict
from .ingest import ingest_source
from .renderer import compute_keep_intervals, extract_thumbnail, render_clip
from .signals import run_signal_analysis
from .subtitles import extract_clip_words, generate_karaoke_ass, remap_words_for_jump_cuts
from .transcribe import transcribe_audio
from .trends import build_trend_report
from .virality import select_and_score_clips


def _update_project(project_id: str, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [project_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE projects SET {cols} WHERE id = ?", vals)


def run_full_pipeline(
    project_id: str,
    preset_id: str = "default-split",
    max_clips: int = 5,
    ollama_model: str = DEFAULT_OLLAMA_MODEL,
    whisper_model: str = DEFAULT_WHISPER_MODEL,
    enable_visual_signals: bool = False,
    auto_render_top: int = 3,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    with get_conn() as conn:
        proj = row_to_dict(conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone())
        preset = row_to_dict(conn.execute("SELECT * FROM obs_presets WHERE id = ?", (preset_id,)).fetchone())

    if not proj:
        raise ValueError(f"Proyecto no encontrado: {project_id}")

    project_dir = PROJECTS_DIR / project_id
    project_dir.mkdir(parents=True, exist_ok=True)

    def _emit(pct: int, msg: str):
        _update_project(project_id, progress=pct, progress_msg=msg)
        if progress_cb:
            progress_cb(pct, msg)

    try:
        _update_project(project_id, status="processing")
        _emit(5, "Iniciando ingesta del video...")

        ing = ingest_source(
            proj["source_type"],
            proj["source_value"],
            project_dir,
            progress_cb=_emit,
        )
        title = proj["title"] if proj["title"] and proj["title"] != "Nuevo Proyecto" else ing["title"]
        _update_project(
            project_id,
            title=title,
            video_path=ing["video_path"],
            audio_path=ing["audio_path"],
            width=ing["width"],
            height=ing["height"],
            duration_sec=ing["duration"],
        )

        # 2. Transcribe on GPU
        transcript_path = project_dir / "transcript.json"
        transcript = transcribe_audio(
            Path(ing["audio_path"]),
            transcript_path,
            language=proj.get("language") or "auto",
            model_size=whisper_model,
            progress_cb=_emit,
        )
        _update_project(project_id, transcript_path=str(transcript_path))

        # 3. Signals (Audio peaks, silences, chat spikes, optional visual HUD)
        _emit(50, "Analizando picos de audio, silencios y chat...")
        signals_path = project_dir / "signals.json"
        signals = run_signal_analysis(
            Path(ing["audio_path"]),
            Path(ing["video_path"]),
            Path(ing["chat_path"]) if ing["chat_path"] else None,
            signals_path,
            enable_visual=enable_visual_signals,
        )
        _update_project(project_id, signals_path=str(signals_path))

        # 4. Rising Trends Research
        _emit(62, "Buscando tendencias crecientes en YouTube Shorts y Google Trends...")
        full_text = " ".join(seg["text"] for seg in transcript.get("segments") or [])
        trend_report = build_trend_report(
            title=title,
            game_or_topic=proj.get("game_or_topic") or "",
            transcript_text=full_text,
            language=transcript.get("language") or "es",
        )
        _update_project(project_id, trend_report_json=json.dumps(trend_report, ensure_ascii=False))

        # 5. Virality Scoring with local Ollama
        _emit(72, f"Calculando % de viralidad con Ollama ({ollama_model})...")
        candidates = select_and_score_clips(
            transcript=transcript,
            signals=signals,
            trend_report=trend_report,
            game_or_topic=proj.get("game_or_topic") or "",
            max_clips=max_clips,
            model_name=ollama_model,
        )

        # Prepare default render options from selected OBS preset
        default_opts = {
            "mode": preset["mode"] if preset else "split_screen",
            "facecam_rect": json.loads(preset["facecam_rect_json"]) if preset else {"x": 0.02, "y": 0.05, "w": 0.28, "h": 0.30},
            "gameplay_rect": json.loads(preset["gameplay_rect_json"]) if preset else {"x": 0.18, "y": 0.0, "w": 0.64, "h": 1.0},
            "subtitle_style": json.loads(preset["subtitle_style_json"]) if preset else {},
            "normalize_audio": True,
            "punch_in_zoom": False,
            "speaker_colors": False,
            "music_path": "",
            "music_volume": 0.14,
            "remove_copyright_music": False,
        }

        clip_ids = []
        now = time.time()
        with get_conn() as conn:
            for c in candidates:
                cid = uuid.uuid4().hex[:10]
                words = extract_clip_words(transcript, c["start_sec"], c["end_sec"])
                conn.execute(
                    """
                    INSERT INTO clips (
                        id, project_id, title, hook_title, start_sec, end_sec,
                        virality_score, hook_score, emotion_score, self_contained_score,
                        pacing_score, trend_alignment_score, reason, seo_json,
                        subtitles_json, render_options_json, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid, project_id, c["title"], c["hook_title"], c["start_sec"], c["end_sec"],
                        c["virality_score"], c["hook_score"], c["emotion_score"], c["self_contained_score"],
                        c["pacing_score"], c["trend_alignment_score"], c["reason"],
                        json.dumps(c["seo"], ensure_ascii=False),
                        json.dumps(words, ensure_ascii=False),
                        json.dumps(default_opts, ensure_ascii=False),
                        "candidate", now,
                    ),
                )
                clip_ids.append(cid)

        # 6. Auto-render top N clips on GPU
        clips_to_render = clip_ids[: max(0, auto_render_top)]
        for idx, cid in enumerate(clips_to_render):
            pct = 78 + int((idx / max(1, len(clips_to_render))) * 20)
            _emit(pct, f"Renderizando clip {idx + 1}/{len(clips_to_render)} en GPU (NVENC)...")
            render_single_clip_by_id(cid)

        _update_project(project_id, status="ready", progress=100, progress_msg="¡Listo! Clips generados.")
        return {"project_id": project_id, "clips_created": len(clip_ids)}
    except Exception as exc:
        _update_project(project_id, status="error", progress_msg=f"Error: {exc}")
        raise


def render_single_clip_by_id(clip_id: str) -> dict:
    with get_conn() as conn:
        clip = row_to_dict(conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone())
        if not clip:
            raise ValueError(f"Clip no encontrado: {clip_id}")
        proj = row_to_dict(conn.execute("SELECT * FROM projects WHERE id = ?", (clip["project_id"],)).fetchone())

    project_dir = PROJECTS_DIR / proj["id"]
    clips_dir = project_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    words = json.loads(clip["subtitles_json"] or "[]")
    opts = json.loads(clip["render_options_json"] or "{}")

    # Optional Jump Cuts (auto-remove dead silences & remap subtitle timestamps)
    keep_intervals = None
    if opts.get("remove_silences") and proj.get("signals_path") and Path(proj["signals_path"]).exists():
        sig_data = json.loads(Path(proj["signals_path"]).read_text(encoding="utf-8"))
        keep_intervals = compute_keep_intervals(
            float(clip["start_sec"]),
            float(clip["end_sec"]),
            sig_data.get("silences") or [],
        )
        if len(keep_intervals) > 1:
            words = remap_words_for_jump_cuts(words, keep_intervals)

    ass_path = clips_dir / f"{clip_id}.ass"
    generate_karaoke_ass(
        words=words,
        ass_path=ass_path,
        style=opts.get("subtitle_style"),
        hook_title=clip.get("hook_title") or "",
        speaker_colors=bool(opts.get("speaker_colors", False)),
    )

    override_audio = None
    if opts.get("dub_audio_path") and Path(opts["dub_audio_path"]).exists():
        override_audio = Path(opts["dub_audio_path"])
    elif opts.get("remove_copyright_music") and proj.get("audio_path"):
        from .pro_audio import remove_copyright_music_demucs
        override_audio = remove_copyright_music_demucs(Path(proj["audio_path"]), project_dir / "demucs")

    out_mp4 = clips_dir / f"{clip_id}.mp4"
    render_clip(
        video_path=Path(proj["video_path"]),
        output_path=out_mp4,
        start_sec=float(clip["start_sec"]),
        end_sec=float(clip["end_sec"]),
        src_w=int(proj["width"]),
        src_h=int(proj["height"]),
        options=opts,
        ass_path=ass_path,
        override_audio_path=override_audio,
        keep_intervals=keep_intervals,
    )

    thumb_path = clips_dir / f"{clip_id}.jpg"
    extract_thumbnail(out_mp4, thumb_path, clip.get("hook_title") or "")

    with get_conn() as conn:
        conn.execute(
            "UPDATE clips SET output_path = ?, thumbnail_path = ?, status = 'rendered' WHERE id = ?",
            (str(out_mp4), str(thumb_path), clip_id),
        )

    return {"clip_id": clip_id, "output_path": str(out_mp4), "thumbnail_path": str(thumb_path)}
