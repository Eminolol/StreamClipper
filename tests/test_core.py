import math
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from backend.config import get_ffmpeg_exe
from backend.dubbing import synthesize_dub_audio
from backend.renderer import build_video_filtergraph, compute_keep_intervals, render_clip
from backend.signals import analyze_audio_signals
from backend.subtitles import SUBTITLE_PRESETS, generate_karaoke_ass, remap_words_for_jump_cuts
from backend.trends import extract_keywords
from backend.virality import normalize_clip_candidates


def _make_test_wav(path: Path, duration_sec: float = 6.0, sr: int = 16000):
    """Creates a synthetic WAV with silence (0-2s), a loud spike (2-3s), and normal speech tone (3-6s)."""
    n_samples = int(duration_sec * sr)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n_samples):
            t = i / sr
            if t < 2.0:
                amp = 0.001
            elif 2.0 <= t < 3.0:
                amp = 0.85
            else:
                amp = 0.12
            val = int(max(-1.0, min(1.0, amp * math.sin(2 * math.pi * 440.0 * t))) * 32767)
            frames += struct.pack("<h", val)
        wf.writeframes(bytes(frames))


def test_audio_signals_peaks_and_silences(tmp_path: Path):
    wav = tmp_path / "test.wav"
    _make_test_wav(wav)
    res = analyze_audio_signals(wav)
    assert res["duration"] == pytest.approx(6.0, abs=0.2)
    assert len(res["peaks"]) >= 1
    assert any(1.5 <= p["start"] <= 3.0 for p in res["peaks"])
    assert len(res["silences"]) >= 1
    assert res["silences"][0]["start"] < 1.0


def test_karaoke_ass_generation(tmp_path: Path):
    ass = tmp_path / "karaoke.ass"
    words = [
        {"word": "Esto", "start": 0.0, "end": 0.3, "speaker": 0},
        {"word": "es", "start": 0.3, "end": 0.5, "speaker": 0},
        {"word": "increible", "start": 0.5, "end": 1.1, "speaker": 1},
    ]
    generate_karaoke_ass(words, ass, hook_title="CLUTCH IMPOSIBLE", speaker_colors=True)
    text = ass.read_text(encoding="utf-8")
    assert "CLUTCH IMPOSIBLE" in text
    assert "ESTO" in text and "INCREIBLE" in text
    assert "Dialogue: 1," in text


def test_virality_normalization():
    raw = [
        {
            "title": "Jugada loca",
            "hook_title": "NO PUEDE SER",
            "start_sec": 10.0,
            "end_sec": 35.0,
            "virality_score": 115,  # should clamp to 100
            "hook_score": 90,
            "emotion_score": 95,
            "reason": "Gran reacción",
        }
    ]
    clips = normalize_clip_candidates(raw, duration=120.0, default_hashtags=["#Valorant", "#Shorts"])
    assert len(clips) == 1
    assert clips[0]["virality_score"] == 100
    assert "tiktok" in clips[0]["seo"]
    assert "youtube_shorts" in clips[0]["seo"]


def test_trends_keyword_extraction():
    kws = extract_keywords("Clutch épico en Valorant Ranked", "Valorant", "jugada clutch ace valorant mapa ascent")
    assert kws[0].lower() == "valorant"
    assert "clutch" in [k.lower() for k in kws]


def test_video_filtergraph_and_real_ffmpeg_render(tmp_path: Path):
    fg = build_video_filtergraph("split_screen", 1920, 1080)
    assert "vstack=inputs=2" in fg

    # Generate a 4-second synthetic 1280x720 MP4 with audio using FFmpeg and render a 9:16 split-screen clip
    src_mp4 = tmp_path / "src.mp4"
    subprocess.run(
        [
            get_ffmpeg_exe(), "-y",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=4",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(src_mp4),
        ],
        check=True,
        capture_output=True,
    )
    ass = tmp_path / "sub.ass"
    generate_karaoke_ass(
        [{"word": "Hola", "start": 0.2, "end": 0.8}, {"word": "Twitch", "start": 0.8, "end": 1.6}],
        ass,
        hook_title="PRUEBA LOCAL",
    )
    out_mp4 = tmp_path / "clip_9_16.mp4"
    render_clip(
        video_path=src_mp4,
        output_path=out_mp4,
        start_sec=0.0,
        end_sec=3.0,
        src_w=1280,
        src_h=720,
        options={"mode": "split_screen", "normalize_audio": True},
        ass_path=ass,
    )
    assert out_mp4.exists() and out_mp4.stat().st_size > 10_000


def test_jump_cuts_and_subtitle_remap():
    silences = [{"start": 12.0, "end": 15.0}]
    keep = compute_keep_intervals(10.0, 20.0, silences, pad=0.15, min_silence_to_cut=0.75)
    assert len(keep) == 2
    words = [
        {"word": "Antes", "start": 0.5, "end": 1.0, "speaker": 0},
        {"word": "Despues", "start": 6.0, "end": 6.8, "speaker": 0},
    ]
    remapped = remap_words_for_jump_cuts(words, keep)
    assert len(remapped) == 2
    assert remapped[1]["start"] < 6.0


def test_viral_subtitle_presets_and_local_dubbing(tmp_path: Path):
    assert "hormozi" in SUBTITLE_PRESETS and "mrbeast" in SUBTITLE_PRESETS
    ass = tmp_path / "mrbeast.ass"
    generate_karaoke_ass(
        [{"word": "clutch", "start": 0.0, "end": 0.5, "speaker": 0}],
        ass,
        style={"preset": "mrbeast"},
    )
    assert "Impact" in ass.read_text(encoding="utf-8")

    dub_wav = tmp_path / "dub_en.wav"
    res = synthesize_dub_audio("This is an awesome clutch", "English", dub_wav)
    assert dub_wav.exists() and dub_wav.stat().st_size > 1000
    assert res["engine"] in ("xtts_v2_voice_clone", "windows_sapi_offline")

