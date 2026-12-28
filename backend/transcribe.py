import json
from pathlib import Path
from typing import Callable

from .config import DEFAULT_WHISPER_MODEL, MODELS_DIR

_WHISPER_CACHE: dict[str, object] = {}


def _get_whisper_model(model_size: str = DEFAULT_WHISPER_MODEL):
    if model_size in _WHISPER_CACHE:
        return _WHISPER_CACHE[model_size]

    import torch
    from faster_whisper import WhisperModel

    device = "cuda" if torch.cuda.is_available() else "cpu"
    compute_type = "float16" if device == "cuda" else "int8"
    download_root = str(MODELS_DIR / "whisper")
    Path(download_root).mkdir(parents=True, exist_ok=True)

    model = WhisperModel(
        model_size,
        device=device,
        compute_type=compute_type,
        download_root=download_root,
    )
    _WHISPER_CACHE[model_size] = model
    return model


def transcribe_audio(
    wav_path: Path,
    output_json_path: Path,
    language: str = "auto",
    model_size: str = DEFAULT_WHISPER_MODEL,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    """Transcribes WAV audio with word-level timestamps using faster-whisper on GPU."""
    if progress_cb:
        progress_cb(25, f"Cargando Whisper ({model_size}) en GPU...")

    model = _get_whisper_model(model_size)
    lang_arg = None if (not language or language == "auto") else language

    if progress_cb:
        progress_cb(30, "Transcribiendo audio palabra por palabra...")

    segments_iter, info = model.transcribe(
        str(wav_path),
        language=lang_arg,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
    )

    segments = []
    words = []
    for seg in segments_iter:
        seg_words = []
        if seg.words:
            for w in seg.words:
                wd = {
                    "word": w.word.strip(),
                    "start": round(float(w.start), 3),
                    "end": round(float(w.end), 3),
                    "prob": round(float(w.probability), 3),
                    "speaker": 0,
                }
                if wd["word"]:
                    seg_words.append(wd)
                    words.append(wd)
        segments.append({
            "id": seg.id,
            "start": round(float(seg.start), 3),
            "end": round(float(seg.end), 3),
            "text": seg.text.strip(),
            "speaker": 0,
            "words": seg_words,
        })

    # Lightweight speaker turn heuristic based on pauses (>1.6s) when multi-speaker mode is toggled
    speaker_id = 0
    for idx in range(1, len(segments)):
        gap = segments[idx]["start"] - segments[idx - 1]["end"]
        if gap >= 1.6:
            speaker_id = (speaker_id + 1) % 3
        segments[idx]["speaker"] = speaker_id
        for w in segments[idx]["words"]:
            w["speaker"] = speaker_id

    result = {
        "language": info.language,
        "language_probability": round(float(info.language_probability), 3),
        "duration": round(float(info.duration), 2),
        "segments": segments,
        "words": words,
    }
    output_json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
