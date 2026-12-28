import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT_DIR = Path(r"F:\gemini\stream-clipper")

# Keep all AI caches and tools on F:
os.environ["OLLAMA_MODELS"] = str(ROOT_DIR / "models" / "ollama")
os.environ["HF_HOME"] = str(ROOT_DIR / "models" / "huggingface")
os.environ["TORCH_HOME"] = str(ROOT_DIR / "models" / "torch")
_extra_paths = [
    str(ROOT_DIR / "tools" / "ffmpeg" / "bin"),
    str(ROOT_DIR / "tools" / "ollama"),
]
os.environ["PATH"] = os.pathsep.join(_extra_paths) + os.pathsep + os.environ.get("PATH", "")

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

HOST = "127.0.0.1"
PORT = 8765
URL = f"http://{HOST}:{PORT}"


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _ensure_ollama():
    if _port_open("127.0.0.1", 11434):
        return
    ollama_exe = ROOT_DIR / "tools" / "ollama" / "ollama.exe"
    if ollama_exe.exists():
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        log_path = ROOT_DIR / "models" / "ollama.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "ab") as log_f:
            subprocess.Popen(
                [str(ollama_exe), "serve"],
                cwd=str(ROOT_DIR),
                stdout=log_f,
                stderr=log_f,
                creationflags=creationflags,
            )


def _start_backend_server():
    import uvicorn
    from backend.api import app

    config = uvicorn.Config(app, host=HOST, port=PORT, log_level="warning")
    server = uvicorn.Server(config)
    server.run()


def _ensure_backend():
    if _port_open(HOST, PORT):
        return
    t = threading.Thread(target=_start_backend_server, daemon=True)
    t.start()
    for _ in range(60):
        if _port_open(HOST, PORT):
            return
        time.sleep(0.25)


def _launch_edge_app_fallback():
    for candidate in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ):
        if Path(candidate).exists():
            subprocess.Popen([candidate, f"--app={URL}", "--window-size=1360,860"])
            return True
    import webbrowser
    webbrowser.open(URL)
    return False


def main():
    os.chdir(str(ROOT_DIR))
    _ensure_ollama()
    _ensure_backend()

    try:
        import webview

        webview.create_window(
            title="StreamClipper",
            url=URL,
            width=1360,
            height=860,
            min_size=(1024, 680),
            background_color="#0d1117",
        )
        webview.start(gui="edgechromium")
    except Exception:
        _launch_edge_app_fallback()
        # Keep backend alive if we started it in this process
        while _port_open(HOST, PORT):
            time.sleep(2)


if __name__ == "__main__":
    main()
