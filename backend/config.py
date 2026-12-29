import os
from pathlib import Path

ROOT_DIR = Path(r"F:\gemini\stream-clipper")
TOOLS_DIR = ROOT_DIR / "tools"
MODELS_DIR = ROOT_DIR / "models"
ASSETS_DIR = ROOT_DIR / "assets"
SFX_DIR = ASSETS_DIR / "sfx"
MUSIC_DIR = ASSETS_DIR / "music"
BROLL_DIR = ASSETS_DIR / "broll"
FONTS_DIR = ASSETS_DIR / "fonts"
WORKSPACE_DIR = ROOT_DIR / "workspace"
WATCH_OBS_DIR = WORKSPACE_DIR / "watch_obs"
PROJECTS_DIR = WORKSPACE_DIR / "projects"
PRESETS_DIR = WORKSPACE_DIR / "presets"
FRONTEND_DIR = ROOT_DIR / "frontend"
DB_PATH = ROOT_DIR / "data.db"

FFMPEG_BIN = TOOLS_DIR / "ffmpeg" / "bin" / "ffmpeg.exe"
FFPROBE_BIN = TOOLS_DIR / "ffmpeg" / "bin" / "ffprobe.exe"

# Ensure all AI caches stay on F:
os.environ.setdefault("OLLAMA_MODELS", str(MODELS_DIR / "ollama"))
os.environ.setdefault("HF_HOME", str(MODELS_DIR / "huggingface"))
os.environ.setdefault("TORCH_HOME", str(MODELS_DIR / "torch"))

# Add portable FFmpeg to PATH for libraries like faster-whisper / yt-dlp / demucs
_ffmpeg_dir = str(TOOLS_DIR / "ffmpeg" / "bin")
if _ffmpeg_dir not in os.environ.get("PATH", ""):
    os.environ["PATH"] = _ffmpeg_dir + os.pathsep + os.environ.get("PATH", "")

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
DEFAULT_OLLAMA_MODEL = os.environ.get("STREAMCLIPPER_LLM", "qwen2.5:7b")
DEFAULT_WHISPER_MODEL = os.environ.get("STREAMCLIPPER_WHISPER", "large-v3-turbo")


def get_ffmpeg_exe() -> str:
    if FFMPEG_BIN.exists():
        return str(FFMPEG_BIN)
    return "ffmpeg"


def get_ffprobe_exe() -> str:
    if FFPROBE_BIN.exists():
        return str(FFPROBE_BIN)
    return "ffprobe"


def ensure_dirs() -> None:
    for d in (
        TOOLS_DIR, MODELS_DIR, SFX_DIR, MUSIC_DIR, BROLL_DIR, FONTS_DIR,
        WATCH_OBS_DIR, PROJECTS_DIR, PRESETS_DIR, FRONTEND_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)
