import subprocess
from pathlib import Path
from typing import Any

from .config import get_ffmpeg_exe


def _escape_ffmpeg_path(p: Path) -> str:
    # FFmpeg filtergraph escaping for Windows paths (C\:/path/to/file.ass)
    s = str(p.resolve()).replace("\\", "/")
    s = s.replace(":", r"\:")
    s = s.replace("'", r"\'")
    return s


def detect_face_center_x(video_path: Path, start_sec: float, end_sec: float) -> float:
    """Detects average horizontal face center (0.0..1.0) in the clip using OpenCV Haar/MediaPipe."""
    try:
        import cv2
    except ImportError:
        return 0.5

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return 0.5

    cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    face_cascade = cv2.CascadeClassifier(cascade_path)
    centers = []
    duration = max(1.0, end_sec - start_sec)
    sample_times = [start_sec + duration * frac for frac in (0.15, 0.35, 0.55, 0.75, 0.90)]

    for t in sample_times:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
        ok, frame = cap.read()
        if not ok:
            continue
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=4, minSize=(40, 40))
        if len(faces) > 0:
            # Largest face
            fx, fy, fw, fh = max(faces, key=lambda b: b[2] * b[3])
            centers.append((fx + fw / 2.0) / float(w))
    cap.release()
    if not centers:
        return 0.5
    return max(0.18, min(0.82, sum(centers) / len(centers)))


def build_video_filtergraph(
    mode: str,
    src_w: int,
    src_h: int,
    facecam_rect: dict | None = None,
    gameplay_rect: dict | None = None,
    face_center_x: float = 0.5,
    ass_path: Path | None = None,
    punch_in_zoom: bool = False,
) -> str:
    """Builds a 1080x1920 vertical FFmpeg filtergraph for split_screen or face_track."""
    if mode == "split_screen":
        fc = facecam_rect or {"x": 0.02, "y": 0.05, "w": 0.28, "h": 0.30}
        gp = gameplay_rect or {"x": 0.18, "y": 0.0, "w": 0.64, "h": 1.0}

        fx = max(0, int(fc["x"] * src_w))
        fy = max(0, int(fc["y"] * src_h))
        fw = max(64, min(src_w - fx, int(fc["w"] * src_w)))
        fh = max(64, min(src_h - fy, int(fc["h"] * src_h)))

        gx = max(0, int(gp["x"] * src_w))
        gy = max(0, int(gp["y"] * src_h))
        gw = max(64, min(src_w - gx, int(gp["w"] * src_w)))
        gh = max(64, min(src_h - gy, int(gp["h"] * src_h)))

        # Top 768px = Facecam (1080x768), Bottom 1152px = Gameplay (1080x1152) -> Total 1080x1920
        fc_zoom = ",scale=1160:825:force_original_aspect_ratio=increase,crop=1080:768" if punch_in_zoom else ",scale=1080:768:force_original_aspect_ratio=increase,crop=1080:768"
        parts = [
            f"[0:v]split=2[vfc][vgp]",
            f"[vfc]crop={fw}:{fh}:{fx}:{fy}{fc_zoom}[top]",
            f"[vgp]crop={gw}:{gh}:{gx}:{gy},scale=1080:1152:force_original_aspect_ratio=increase,crop=1080:1152[bot]",
            f"[top][bot]vstack=inputs=2[vstacked]",
        ]
        last_label = "[vstacked]"
    else:
        # 9:16 crop centered around detected face_center_x
        target_w = min(src_w, int(src_h * 9 / 16))
        crop_x = int(face_center_x * src_w - target_w / 2)
        crop_x = max(0, min(src_w - target_w, crop_x))
        zoom_part = ",scale=1150:2044,crop=1080:1920" if punch_in_zoom else ",scale=1080:1920"
        parts = [f"[0:v]crop={target_w}:{src_h}:{crop_x}:0{zoom_part}[vcrop]"]
        last_label = "[vcrop]"

    if ass_path and ass_path.exists():
        esc = _escape_ffmpeg_path(ass_path)
        parts.append(f"{last_label}ass='{esc}'[vout]")
    else:
        parts.append(f"{last_label}null[vout]")

    return ";".join(parts)


def render_clip(
    video_path: Path,
    output_path: Path,
    start_sec: float,
    end_sec: float,
    src_w: int,
    src_h: int,
    options: dict[str, Any] | None = None,
    ass_path: Path | None = None,
    override_audio_path: Path | None = None,
) -> Path:
    """Renders a vertical 1080x1920 clip using GPU NVENC (fallback libx264) with audio normalization."""
    opts = options or {}
    mode = opts.get("mode", "split_screen")
    facecam_rect = opts.get("facecam_rect")
    gameplay_rect = opts.get("gameplay_rect")
    normalize_audio = opts.get("normalize_audio", True)
    punch_in_zoom = opts.get("punch_in_zoom", False)
    music_path = Path(opts["music_path"]) if opts.get("music_path") else None
    music_volume = float(opts.get("music_volume", 0.14))

    face_cx = 0.5
    if mode == "face_track":
        face_cx = detect_face_center_x(video_path, start_sec, end_sec)

    v_filter = build_video_filtergraph(
        mode=mode,
        src_w=src_w,
        src_h=src_h,
        facecam_rect=facecam_rect,
        gameplay_rect=gameplay_rect,
        face_center_x=face_cx,
        ass_path=ass_path,
        punch_in_zoom=punch_in_zoom,
    )

    duration = max(1.0, end_sec - start_sec)
    ffmpeg = get_ffmpeg_exe()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    inputs = ["-ss", f"{start_sec:.3f}", "-t", f"{duration:.3f}", "-i", str(video_path)]
    voice_idx = 0
    next_idx = 1

    if override_audio_path and override_audio_path.exists():
        inputs += ["-ss", f"{start_sec:.3f}", "-t", f"{duration:.3f}", "-i", str(override_audio_path)]
        voice_idx = next_idx
        next_idx += 1

    has_music = music_path is not None and music_path.exists()
    music_idx = -1
    if has_music:
        inputs += ["-stream_loop", "-1", "-t", f"{duration:.3f}", "-i", str(music_path)]
        music_idx = next_idx
        next_idx += 1

    # Audio chain: compressor + LUFS normalization + optional auto-ducking background music
    a_chain = f"[{voice_idx}:a]"
    if normalize_audio:
        a_chain += "acompressor=threshold=-18dB:ratio=3:attack=10:release=120,loudnorm=I=-14:TP=-1.5:LRA=11"
    else:
        a_chain += "anull"

    if has_music:
        a_filter = (
            f"{a_chain}[voice];"
            f"[{music_idx}:a]volume={music_volume:.2f}[bgm];"
            f"[voice]asplit=2[v1][v2];"
            f"[bgm][v1]sidechaincompress=threshold=0.04:ratio=6:attack=20:release=350[ducked];"
            f"[v2][ducked]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
    else:
        a_filter = f"{a_chain}[aout]"

    full_filter = f"{v_filter};{a_filter}"

    # Try GPU NVENC first, fallback to libx264 if NVENC is unavailable
    for codec_args in (
        ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "21", "-pix_fmt", "yuv420p"],
        ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p"],
    ):
        cmd = [
            ffmpeg, "-y",
            *inputs,
            "-filter_complex", full_filter,
            "-map", "[vout]",
            "-map", "[aout]",
            *codec_args,
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(output_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and output_path.exists():
            return output_path
        last_err = res.stderr

    raise RuntimeError(f"FFmpeg falló al renderizar clip: {last_err[-800:]}")


def extract_thumbnail(clip_path: Path, thumb_path: Path, hook_title: str = "") -> Path:
    """Extracts a sharp vertical thumbnail frame from the rendered clip with optional title text."""
    ffmpeg = get_ffmpeg_exe()
    cmd = [
        ffmpeg, "-y",
        "-ss", "1.5",
        "-i", str(clip_path),
        "-vframes", "1",
        "-q:v", "2",
        str(thumb_path),
    ]
    subprocess.run(cmd, capture_output=True, text=True)
    return thumb_path


def render_compilation_16_9(
    source_video: Path,
    segments: list[tuple[float, float, str]],
    output_path: Path,
) -> tuple[Path, str]:
    """Joins approved clips into a 16:9 horizontal YouTube highlights video + returns YouTube chapters."""
    if not segments:
        raise ValueError("No hay clips seleccionados para la compilación 16:9.")

    ffmpeg = get_ffmpeg_exe()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    filter_parts = []
    concat_inputs = []
    chapters = []
    cursor = 0.0

    for i, (start, end, title) in enumerate(segments):
        dur = max(1.0, end - start)
        m, s = divmod(int(cursor), 60)
        h, m = divmod(m, 60)
        ts = f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
        chapters.append(f"{ts} {title}")
        cursor += dur

        filter_parts.append(
            f"[0:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS[v{i}];"
            f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS,loudnorm=I=-14:TP=-1.5:LRA=11[a{i}]"
        )
        concat_inputs.append(f"[v{i}][a{i}]")

    n = len(segments)
    filter_complex = ";".join(filter_parts) + f";{''.join(concat_inputs)}concat=n={n}:v=1:a=1[vout][aout]"

    for codec_args in (
        ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "20", "-pix_fmt", "yuv420p"],
        ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p"],
    ):
        cmd = [
            ffmpeg, "-y",
            "-i", str(source_video),
            "-filter_complex", filter_complex,
            "-map", "[vout]",
            "-map", "[aout]",
            *codec_args,
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(output_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and output_path.exists():
            return output_path, "\n".join(chapters)
        last_err = res.stderr

    raise RuntimeError(f"Error generando compilación 16:9: {last_err[-800:]}")
