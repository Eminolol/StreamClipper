import subprocess
from pathlib import Path
from typing import Any

from .config import get_ffmpeg_exe


def _escape_ffmpeg_path(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    s = s.replace(":", r"\:")
    s = s.replace("'", r"\'")
    return s


def compute_keep_intervals(
    clip_start: float,
    clip_end: float,
    silences: list[dict] | None,
    pad: float = 0.15,
    min_silence_to_cut: float = 0.75,
) -> list[tuple[float, float]]:
    """
    Given absolute project silence intervals and a clip [clip_start, clip_end],
    returns clip-relative keep intervals [(s, e), ...] after removing dead air.
    """
    duration = max(0.5, clip_end - clip_start)
    if not silences:
        return [(0.0, round(duration, 3))]

    cuts = []
    for s in silences:
        ss = float(s.get("start", 0.0)) - clip_start
        se = float(s.get("end", 0.0)) - clip_start
        if se <= 0.0 or ss >= duration:
            continue
        cs = max(0.0, ss + pad)
        ce = min(duration, se - pad)
        if ce - cs >= min_silence_to_cut:
            cuts.append((cs, ce))

    if not cuts:
        return [(0.0, round(duration, 3))]

    cuts.sort()
    keep: list[tuple[float, float]] = []
    cursor = 0.0
    for cs, ce in cuts:
        if cs > cursor + 0.1:
            keep.append((round(cursor, 3), round(cs, 3)))
        cursor = max(cursor, ce)
    if duration > cursor + 0.1:
        keep.append((round(cursor, 3), round(duration, 3)))

    return keep if keep else [(0.0, round(duration, 3))]


def detect_face_center_x(video_path: Path, start_sec: float, end_sec: float) -> float:
    """Detects average horizontal face center (0.0..1.0) in the clip using OpenCV."""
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
    broll_inputs: list[tuple[int, float, float]] | None = None,
) -> str:
    """Builds a 1080x1920 vertical FFmpeg filtergraph with optional B-Roll overlays & ASS subtitles."""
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

        fc_zoom = (
            ",scale=1160:825:force_original_aspect_ratio=increase,crop=1080:768"
            if punch_in_zoom
            else ",scale=1080:768:force_original_aspect_ratio=increase,crop=1080:768"
        )
        parts = [
            "[0:v]split=2[vfc][vgp]",
            f"[vfc]crop={fw}:{fh}:{fx}:{fy}{fc_zoom}[top]",
            f"[vgp]crop={gw}:{gh}:{gx}:{gy},scale=1080:1152:force_original_aspect_ratio=increase,crop=1080:1152[bot]",
            "[top][bot]vstack=inputs=2[vbase]",
        ]
        last_label = "[vbase]"
    else:
        target_w = min(src_w, int(src_h * 9 / 16))
        crop_x = int(face_center_x * src_w - target_w / 2)
        crop_x = max(0, min(src_w - target_w, crop_x))
        zoom_part = ",scale=1150:2044,crop=1080:1920" if punch_in_zoom else ",scale=1080:1920"
        parts = [f"[0:v]crop={target_w}:{src_h}:{crop_x}:0{zoom_part}[vbase]"]
        last_label = "[vbase]"

    # Optional B-Roll overlays (placed in upper/center 1080x768 window during [start, end])
    for idx, (inp_idx, b_start, b_end) in enumerate(broll_inputs or []):
        blabel = f"[br{idx}]"
        out_label = f"[vbr{idx}]"
        parts.append(
            f"[{inp_idx}:v]scale=1080:768:force_original_aspect_ratio=increase,crop=1080:768,"
            f"setpts=PTS-STARTPTS+{b_start:.3f}/TB{blabel}"
        )
        parts.append(
            f"{last_label}{blabel}overlay=0:0:enable='between(t,{b_start:.3f},{b_end:.3f})':eof_action=pass{out_label}"
        )
        last_label = out_label

    if ass_path and ass_path.exists():
        esc = _escape_ffmpeg_path(ass_path)
        parts.append(f"{last_label}ass='{esc}'[vout]")
    else:
        parts.append(f"{last_label}null[vout]")

    return ";".join(parts)


def _create_jump_cut_temp(
    video_path: Path,
    temp_out: Path,
    clip_start: float,
    keep_intervals: list[tuple[float, float]],
) -> Path:
    """Pre-cuts silent pauses from the clip into a clean temp video so downstream filters stay simple."""
    ffmpeg = get_ffmpeg_exe()
    filter_parts = []
    concat_in = []
    for i, (ks, ke) in enumerate(keep_intervals):
        abs_s = clip_start + ks
        abs_e = clip_start + ke
        filter_parts.append(
            f"[0:v]trim=start={abs_s:.3f}:end={abs_e:.3f},setpts=PTS-STARTPTS[v{i}];"
            f"[0:a]atrim=start={abs_s:.3f}:end={abs_e:.3f},asetpts=PTS-STARTPTS[a{i}]"
        )
        concat_in.append(f"[v{i}][a{i}]")
    n = len(keep_intervals)
    fc = ";".join(filter_parts) + f";{''.join(concat_in)}concat=n={n}:v=1:a=1[vout][aout]"
    cmd = [
        ffmpeg, "-y",
        "-i", str(video_path),
        "-filter_complex", fc,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
        "-c:a", "aac", "-b:a", "192k",
        str(temp_out),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return temp_out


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
    keep_intervals: list[tuple[float, float]] | None = None,
) -> Path:
    """
    Renders a vertical 1080x1920 clip using GPU NVENC (fallback libx264) with:
    - Split-screen OBS or Face-Tracking
    - Optional Jump Cuts (silence removal)
    - Optional B-Roll video overlays
    - Optional SFX timeline overlays (adelay + amix)
    - Audio normalization LUFS -14 + compressor + background music auto-ducking
    """
    opts = options or {}
    mode = opts.get("mode", "split_screen")
    facecam_rect = opts.get("facecam_rect")
    gameplay_rect = opts.get("gameplay_rect")
    normalize_audio = opts.get("normalize_audio", True)
    punch_in_zoom = opts.get("punch_in_zoom", False)
    music_path = Path(opts["music_path"]) if opts.get("music_path") else None
    music_volume = float(opts.get("music_volume", 0.14))
    sfx_events = opts.get("sfx_events") or []
    broll_events = opts.get("broll_events") or []

    ffmpeg = get_ffmpeg_exe()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Optional Jump Cuts pre-pass
    temp_jump_file: Path | None = None
    active_video = video_path
    active_start = start_sec
    duration = max(1.0, end_sec - start_sec)

    if keep_intervals and len(keep_intervals) > 1:
        temp_jump_file = output_path.with_name(f"{output_path.stem}_jump_tmp.mp4")
        _create_jump_cut_temp(video_path, temp_jump_file, start_sec, keep_intervals)
        active_video = temp_jump_file
        active_start = 0.0
        duration = sum(max(0.1, e - s) for s, e in keep_intervals)

    face_cx = 0.5
    if mode == "face_track":
        face_cx = detect_face_center_x(active_video, active_start, active_start + duration)

    inputs = ["-ss", f"{active_start:.3f}", "-t", f"{duration:.3f}", "-i", str(active_video)]
    voice_idx = 0
    next_idx = 1

    if override_audio_path and override_audio_path.exists():
        if temp_jump_file is None:
            inputs += ["-ss", f"{start_sec:.3f}", "-t", f"{duration:.3f}", "-i", str(override_audio_path)]
        else:
            inputs += ["-t", f"{duration:.3f}", "-i", str(override_audio_path)]
        voice_idx = next_idx
        next_idx += 1

    has_music = music_path is not None and music_path.exists()
    music_idx = -1
    if has_music:
        inputs += ["-stream_loop", "-1", "-t", f"{duration:.3f}", "-i", str(music_path)]
        music_idx = next_idx
        next_idx += 1

    # Add valid B-Roll video inputs
    broll_inputs: list[tuple[int, float, float]] = []
    for br in broll_events:
        bp = Path(str(br.get("path", "")))
        if bp.exists():
            bs = max(0.0, float(br.get("start", 0.0)))
            be = min(duration, float(br.get("end", bs + 3.0)))
            if be > bs + 0.2:
                inputs += ["-stream_loop", "-1", "-t", f"{(be - bs):.3f}", "-i", str(bp)]
                broll_inputs.append((next_idx, bs, be))
                next_idx += 1

    # Add valid SFX audio inputs
    sfx_inputs: list[tuple[int, int, float]] = []
    for sfx in sfx_events:
        sp = Path(str(sfx.get("path", "")))
        if sp.exists():
            delay_ms = max(0, int(round(float(sfx.get("time", 0.0)) * 1000.0)))
            vol = float(sfx.get("volume", 0.85))
            inputs += ["-i", str(sp)]
            sfx_inputs.append((next_idx, delay_ms, vol))
            next_idx += 1

    v_filter = build_video_filtergraph(
        mode=mode,
        src_w=src_w,
        src_h=src_h,
        facecam_rect=facecam_rect,
        gameplay_rect=gameplay_rect,
        face_center_x=face_cx,
        ass_path=ass_path,
        punch_in_zoom=punch_in_zoom,
        broll_inputs=broll_inputs,
    )

    # Audio chain
    a_chain = f"[{voice_idx}:a]"
    if normalize_audio:
        a_chain += "acompressor=threshold=-18dB:ratio=3:attack=10:release=120,loudnorm=I=-14:TP=-1.5:LRA=11"
    else:
        a_chain += "anull"

    audio_parts = []
    if has_music:
        audio_parts.append(
            f"{a_chain}[voice];"
            f"[{music_idx}:a]volume={music_volume:.2f}[bgm];"
            "[voice]asplit=2[v1][v2];"
            "[bgm][v1]sidechaincompress=threshold=0.04:ratio=6:attack=20:release=350[ducked];"
            "[v2][ducked]amix=inputs=2:duration=first:dropout_transition=2[amain]"
        )
        base_a = "[amain]"
    else:
        audio_parts.append(f"{a_chain}[amain]")
        base_a = "[amain]"

    if sfx_inputs:
        mix_labels = [base_a]
        for idx, (s_inp, delay_ms, vol) in enumerate(sfx_inputs):
            lbl = f"[sfx{idx}]"
            audio_parts.append(f"[{s_inp}:a]volume={vol:.2f},adelay={delay_ms}|{delay_ms}{lbl}")
            mix_labels.append(lbl)
        audio_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0[aout]"
        )
    else:
        audio_parts.append(f"{base_a}anull[aout]")

    full_filter = f"{v_filter};{';'.join(audio_parts)}"

    last_err = ""
    try:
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
    finally:
        if temp_jump_file and temp_jump_file.exists():
            try:
                temp_jump_file.unlink()
            except OSError:
                pass

    raise RuntimeError(f"FFmpeg falló al renderizar clip: {last_err[-800:]}")


def extract_thumbnail(clip_path: Path, thumb_path: Path, hook_title: str = "") -> Path:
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

    last_err = ""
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
