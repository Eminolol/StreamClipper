import subprocess
from pathlib import Path

from .config import DEFAULT_OLLAMA_MODEL, get_ffmpeg_exe
from .subtitles import translate_words_via_ollama


def extract_voice_reference(source_video: Path, start_sec: float, ref_wav: Path, duration: float = 6.0) -> Path:
    """Extracts a clean 6-second voice reference sample from the streamer's clip for voice cloning."""
    cmd = [
        get_ffmpeg_exe(), "-y",
        "-ss", f"{max(0.0, start_sec):.2f}",
        "-t", f"{duration:.2f}",
        "-i", str(source_video),
        "-vn", "-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le",
        str(ref_wav),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return ref_wav


def synthesize_dub_audio(
    text: str,
    target_lang: str,
    output_wav: Path,
    speaker_ref_wav: Path | None = None,
) -> dict:
    """
    Generates local dubbed audio for a clip:
    1) Uses Coqui XTTS-v2 on GPU (cloning the streamer's own voice from speaker_ref_wav) if `TTS` is installed.
    2) Falls back to local Windows SAPI neural/system speech so dubbing works offline with zero extra installs.
    """
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    lang_code = "en" if target_lang.lower().startswith("en") else "es"

    # Attempt 1: Local Coqui XTTS-v2 voice cloning on GPU
    try:
        import torch
        from TTS.api import TTS

        device = "cuda" if torch.cuda.is_available() else "cpu"
        tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)
        if speaker_ref_wav and speaker_ref_wav.exists():
            tts.tts_to_file(
                text=text,
                speaker_wav=str(speaker_ref_wav),
                language=lang_code,
                file_path=str(output_wav),
            )
            return {"engine": "xtts_v2_voice_clone", "audio_path": str(output_wav)}
    except Exception:
        pass

    # Attempt 2: Built-in offline Windows SAPI SpeechSynthesizer (instant, zero downloads)
    safe_text = text.replace("'", "''").replace("\n", " ")
    ps_script = f"""
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = $synth.GetInstalledVoices() | ForEach-Object {{ $_.VoiceInfo }}
$match = $voices | Where-Object {{ $_.Culture.TwoLetterISOLanguageName -eq '{lang_code}' }} | Select-Object -First 1
if ($match) {{ $synth.SelectVoice($match.Name) }}
$synth.SetOutputToWaveFile('{str(output_wav)}')
$synth.Speak('{safe_text}')
$synth.Dispose()
"""
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0 or not output_wav.exists():
        raise RuntimeError(f"No se pudo sintetizar el doblaje local: {res.stderr[-300:]}")
    return {"engine": "windows_sapi_offline", "audio_path": str(output_wav)}


def dub_clip_local(
    words: list[dict],
    source_video: Path,
    clip_start: float,
    out_dir: Path,
    target_lang: str = "English",
    model_name: str = DEFAULT_OLLAMA_MODEL,
) -> dict:
    """Translates subtitles via Ollama and generates a dubbed WAV track locally."""
    translated_words = translate_words_via_ollama(words, target_lang=target_lang, model_name=model_name)
    full_text = " ".join(w["word"] for w in translated_words).strip()
    if not full_text:
        raise ValueError("El clip no tiene texto transcrito para doblar.")

    ref_wav = out_dir / "voice_ref.wav"
    extract_voice_reference(source_video, clip_start, ref_wav)
    dub_wav = out_dir / f"dub_{target_lang.lower()}.wav"
    synth = synthesize_dub_audio(full_text, target_lang=target_lang, output_wav=dub_wav, speaker_ref_wav=ref_wav)
    return {
        "engine": synth["engine"],
        "dub_audio_path": synth["audio_path"],
        "translated_subtitles": translated_words,
    }
