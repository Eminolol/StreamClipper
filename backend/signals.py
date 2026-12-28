import json
import re
import wave
from pathlib import Path
from typing import Any

import numpy as np


HYPE_PATTERNS = re.compile(
    r"\b(kekw|lul|lulw|lmao|omegalul|clip|clip\s*it|nooo+|wtf|pog|poggers|gg|clutch|insane|jajaja+|xd+|god)\b",
    re.IGNORECASE,
)


def analyze_audio_signals(
    wav_path: Path,
    window_sec: float = 0.5,
    peak_z_threshold: float = 1.6,
    silence_db_threshold: float = -36.0,
    min_silence_sec: float = 0.7,
) -> dict[str, Any]:
    """Computes RMS energy peaks (laughs/screams/hype) and silence intervals from 16kHz mono WAV."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
        channels = wf.getnchannels()

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)

    win_len = max(1, int(sr * window_sec))
    n_windows = len(samples) // win_len
    if n_windows == 0:
        return {"peaks": [], "silences": [], "duration": len(samples) / max(1, sr)}

    trimmed = samples[: n_windows * win_len].reshape(n_windows, win_len)
    rms = np.sqrt(np.mean(trimmed ** 2, axis=1) + 1e-12)
    db = 20.0 * np.log10(rms + 1e-12)

    mean_rms = float(np.mean(rms))
    std_rms = float(np.std(rms)) + 1e-9
    z_scores = (rms - mean_rms) / std_rms

    # Merge adjacent audio peaks into events
    peaks = []
    in_peak = False
    p_start = 0.0
    p_max_z = 0.0
    for i, z in enumerate(z_scores):
        t = i * window_sec
        if z >= peak_z_threshold:
            if not in_peak:
                in_peak = True
                p_start = t
                p_max_z = float(z)
            else:
                p_max_z = max(p_max_z, float(z))
        elif in_peak:
            peaks.append({
                "start": round(p_start, 2),
                "end": round(t, 2),
                "intensity": round(p_max_z, 2),
            })
            in_peak = False
    if in_peak:
        peaks.append({
            "start": round(p_start, 2),
            "end": round(n_windows * window_sec, 2),
            "intensity": round(p_max_z, 2),
        })

    # Detect silence intervals
    silences = []
    in_sil = False
    s_start = 0.0
    for i, level in enumerate(db):
        t = i * window_sec
        if level < silence_db_threshold:
            if not in_sil:
                in_sil = True
                s_start = t
        elif in_sil:
            if t - s_start >= min_silence_sec:
                silences.append({"start": round(s_start, 2), "end": round(t, 2)})
            in_sil = False
    if in_sil:
        end_t = n_windows * window_sec
        if end_t - s_start >= min_silence_sec:
            silences.append({"start": round(s_start, 2), "end": round(end_t, 2)})

    # Keep top 40 most intense peaks sorted chronologically
    peaks_top = sorted(peaks, key=lambda x: x["intensity"], reverse=True)[:40]
    peaks_top.sort(key=lambda x: x["start"])

    return {
        "duration": round(len(samples) / sr, 2),
        "peaks": peaks_top,
        "silences": silences,
    }


def analyze_chat_spikes(chat_json_path: Path | None, bin_sec: float = 5.0) -> list[dict]:
    """Detects Twitch/YouTube chat bursts and hype-emote explosions."""
    if not chat_json_path or not chat_json_path.exists():
        return []
    messages = json.loads(chat_json_path.read_text(encoding="utf-8"))
    if not messages:
        return []

    max_t = max(m["t"] for m in messages)
    n_bins = max(1, int(max_t // bin_sec) + 1)
    counts = np.zeros(n_bins, dtype=np.float32)
    hype_counts = np.zeros(n_bins, dtype=np.float32)

    for m in messages:
        idx = min(n_bins - 1, max(0, int(m["t"] // bin_sec)))
        counts[idx] += 1.0
        if HYPE_PATTERNS.search(m.get("text", "")):
            hype_counts[idx] += 2.0

    score = counts + hype_counts
    mean_s = float(np.mean(score))
    std_s = float(np.std(score)) + 1e-6

    spikes = []
    for i, val in enumerate(score):
        z = (float(val) - mean_s) / std_s
        if z >= 1.8 and counts[i] >= 3:
            spikes.append({
                "start": round(max(0.0, i * bin_sec - 5.0), 2),
                "end": round((i + 1) * bin_sec, 2),
                "messages": int(counts[i]),
                "intensity": round(z, 2),
            })
    spikes.sort(key=lambda x: x["intensity"], reverse=True)
    return sorted(spikes[:25], key=lambda x: x["start"])


def analyze_visual_spikes(video_path: Path, sample_fps: float = 0.5) -> list[dict]:
    """Lightweight GPU/CPU visual change detector for silent gameplay highlights."""
    try:
        import cv2
    except ImportError:
        return []

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, int(fps / sample_fps))
    prev_gray = None
    diffs = []
    frame_idx = 0

    while True:
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ok, frame = cap.read()
        if not ok:
            break
        small = cv2.resize(frame, (160, 90))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        if prev_gray is not None:
            diff = float(np.mean(cv2.absdiff(gray, prev_gray)))
            diffs.append((frame_idx / fps, diff))
        prev_gray = gray
        frame_idx += step
        if len(diffs) > 3600:  # Cap at 2 hours of samples for speed
            break
    cap.release()

    if not diffs:
        return []
    vals = np.array([d[1] for d in diffs], dtype=np.float32)
    mean_v, std_v = float(np.mean(vals)), float(np.std(vals)) + 1e-6
    spikes = [
        {"time": round(t, 2), "intensity": round((v - mean_v) / std_v, 2)}
        for t, v in diffs
        if (v - mean_v) / std_v >= 2.2
    ]
    spikes.sort(key=lambda x: x["intensity"], reverse=True)
    return sorted(spikes[:25], key=lambda x: x["time"])


def run_signal_analysis(
    wav_path: Path,
    video_path: Path,
    chat_path: Path | None,
    output_json_path: Path,
    enable_visual: bool = False,
) -> dict[str, Any]:
    audio_sig = analyze_audio_signals(wav_path)
    chat_spikes = analyze_chat_spikes(chat_path)
    visual_spikes = analyze_visual_spikes(video_path) if enable_visual else []

    result = {
        "duration": audio_sig["duration"],
        "audio_peaks": audio_sig["peaks"],
        "silences": audio_sig["silences"],
        "chat_spikes": chat_spikes,
        "visual_spikes": visual_spikes,
    }
    output_json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
