import subprocess
import sys
from pathlib import Path

from .config import MODELS_DIR


def remove_copyright_music_demucs(audio_wav_path: Path, out_dir: Path) -> Path:
    """
    Separates vocals from background music using Demucs (htdemucs) on GPU.
    Returns path to isolated vocals.wav so copyrighted background songs are removed.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "-m", "demucs",
        "--two-stems=vocals",
        "-n", "htdemucs",
        "-o", str(out_dir),
        str(audio_wav_path),
    ]
    env_hint = {"TORCH_HOME": str(MODELS_DIR / "torch")}
    import os
    env = {**os.environ, **env_hint}
    res = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if res.returncode != 0:
        raise RuntimeError(
            "Demucs no está instalado o falló. Instálalo en el venv con 'pip install demucs'. "
            f"Detalle: {res.stderr[-400:]}"
        )

    vocals = out_dir / "htdemucs" / audio_wav_path.stem / "vocals.wav"
    if not vocals.exists():
        raise FileNotFoundError(f"No se generó la pista vocal esperada en {vocals}")
    return vocals
