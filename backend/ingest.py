import json
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from .config import get_ffmpeg_exe, get_ffprobe_exe


def probe_video(video_path: Path) -> dict:
    cmd = [
        get_ffprobe_exe(),
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate:format=duration",
        "-of", "json",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(res.stdout)
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    width = int(streams[0].get("width", 1920)) if streams else 1920
    height = int(streams[0].get("height", 1080)) if streams else 1080
    duration = float(fmt.get("duration", 0.0))
    return {"width": width, "height": height, "duration": duration}


def extract_audio_wav(video_path: Path, wav_path: Path) -> Path:
    cmd = [
        get_ffmpeg_exe(),
        "-y",
        "-i", str(video_path),
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-c:a", "pcm_s16le",
        str(wav_path),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return wav_path


def download_video_url(
    url: str,
    project_dir: Path,
    progress_cb: Callable[[int, str], None] | None = None,
) -> tuple[Path, str]:
    import yt_dlp

    out_template = str(project_dir / "source.%(ext)s")
    downloaded_title = "Stream VOD"

    def _hook(d):
        if not progress_cb:
            return
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = int(done * 100 / total) if total else 0
            progress_cb(min(99, pct), f"Descargando video ({pct}%)...")
        elif d.get("status") == "finished":
            progress_cb(100, "Descarga completa, procesando...")

    ydl_opts = {
        "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best",
        "merge_output_format": "mp4",
        "outtmpl": out_template,
        "ffmpeg_location": str(Path(get_ffmpeg_exe()).parent),
        "progress_hooks": [_hook],
        "quiet": True,
        "no_warnings": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        downloaded_title = info.get("title") or downloaded_title
        filename = Path(ydl.prepare_filename(info))
        mp4_candidate = filename.with_suffix(".mp4")
        final_path = mp4_candidate if mp4_candidate.exists() else filename
    return final_path, downloaded_title


def download_stream_chat(url: str, chat_json_path: Path, max_messages: int = 25000) -> Path | None:
    """Downloads Twitch/YouTube chat timestamps when available (best-effort)."""
    lower = url.lower()
    if not any(host in lower for host in ("twitch.tv", "youtube.com", "youtu.be", "kick.com")):
        return None
    try:
        from chat_downloader import ChatDownloader

        chat = ChatDownloader().get_chat(url, max_messages=max_messages)
        messages = []
        for msg in chat:
            t = msg.get("time_in_seconds")
            if t is None:
                continue
            messages.append({
                "t": float(t),
                "text": str(msg.get("message", ""))[:160],
                "author": str((msg.get("author") or {}).get("name", ""))[:40],
            })
        if messages:
            chat_json_path.write_text(json.dumps(messages, ensure_ascii=False), encoding="utf-8")
            return chat_json_path
    except Exception:
        return None
    return None


def ingest_source(
    source_type: str,
    source_value: str,
    project_dir: Path,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    project_dir.mkdir(parents=True, exist_ok=True)
    chat_path = None
    detected_title = None

    if source_type == "url":
        if progress_cb:
            progress_cb(5, "Descargando video desde URL...")
        video_path, detected_title = download_video_url(source_value, project_dir, progress_cb)
        if progress_cb:
            progress_cb(15, "Buscando chat del stream (si está disponible)...")
        chat_path = download_stream_chat(source_value, project_dir / "chat.json")
    else:
        src = Path(source_value)
        if not src.exists():
            raise FileNotFoundError(f"No se encontró el video: {source_value}")
        # Keep original file if already inside project_dir, otherwise link/copy reference
        video_path = src
        detected_title = src.stem

    if progress_cb:
        progress_cb(20, "Analizando propiedades del video y extrayendo audio...")
    meta = probe_video(video_path)
    wav_path = extract_audio_wav(video_path, project_dir / "audio_16k.wav")
    return {
        "video_path": str(video_path),
        "audio_path": str(wav_path),
        "chat_path": str(chat_path) if chat_path else "",
        "width": meta["width"],
        "height": meta["height"],
        "duration": meta["duration"],
        "title": detected_title or "Proyecto",
    }
