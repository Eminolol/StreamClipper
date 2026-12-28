import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from .config import WATCH_OBS_DIR
from .db import get_conn

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".flv", ".ts"}


def _wait_until_file_stable(path: Path, checks: int = 3, interval: float = 1.5) -> bool:
    last_size = -1
    stable = 0
    for _ in range(40):
        if not path.exists():
            return False
        size = path.stat().st_size
        if size > 0 and size == last_size:
            stable += 1
            if stable >= checks:
                return True
        else:
            stable = 0
            last_size = size
        time.sleep(interval)
    return path.exists()


class _OBSHandler(FileSystemEventHandler):
    def __init__(self, on_new_video: Callable[[str], None]):
        self.on_new_video = on_new_video
        self._seen: set[str] = set()

    def on_created(self, event):
        if event.is_directory:
            return
        p = Path(event.src_path)
        if p.suffix.lower() not in VIDEO_EXTS:
            return
        key = str(p.resolve())
        if key in self._seen:
            return
        self._seen.add(key)

        def _worker():
            if _wait_until_file_stable(p):
                pid = uuid.uuid4().hex[:10]
                with get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO projects (id, title, source_type, source_value, game_or_topic, language, status, created_at)
                        VALUES (?, ?, 'file', ?, 'Stream OBS', 'auto', 'queued', ?)
                        """,
                        (pid, p.stem, str(p), time.time()),
                    )
                self.on_new_video(pid)

        threading.Thread(target=_worker, daemon=True).start()


class OBSWatchFolder:
    def __init__(self, on_new_video: Callable[[str], None]):
        self.on_new_video = on_new_video
        self.observer: Observer | None = None
        self.running = False

    def start(self):
        if self.running:
            return
        WATCH_OBS_DIR.mkdir(parents=True, exist_ok=True)
        self.observer = Observer()
        self.observer.schedule(_OBSHandler(self.on_new_video), str(WATCH_OBS_DIR), recursive=False)
        self.observer.start()
        self.running = True

    def stop(self):
        if self.observer and self.running:
            self.observer.stop()
            self.observer.join(timeout=3)
            self.running = False
