import datetime
import json
import shutil
import threading
import time
import uuid
from pathlib import Path

from .config import WORKSPACE_DIR
from .db import get_conn, row_to_dict
from .publishers.youtube import is_youtube_configured, upload_youtube_short


READY_EXPORT_DIR = WORKSPACE_DIR / "ready_to_post"


def schedule_clip_publish(
    clip_id: str,
    platform: str,
    scheduled_at_iso: str,
    title: str,
    description: str = "",
    hashtags: str = "",
) -> dict:
    item_id = uuid.uuid4().hex[:10]
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO publish_queue (id, clip_id, platform, scheduled_at, title, description, hashtags, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled', ?)
            """,
            (item_id, clip_id, platform, scheduled_at_iso, title, description, hashtags, time.time()),
        )
    return {"id": item_id, "status": "scheduled"}


def process_due_queue_items() -> list[dict]:
    """Checks scheduled items that are due (or YouTube items ready to pre-schedule via API)."""
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    processed = []

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM publish_queue WHERE status = 'scheduled' ORDER BY scheduled_at ASC"
        ).fetchall()

    for r in rows:
        item = dict(r)
        with get_conn() as conn:
            clip = row_to_dict(conn.execute("SELECT * FROM clips WHERE id = ?", (item["clip_id"],)).fetchone())
        if not clip or not clip.get("output_path") or not Path(clip["output_path"]).exists():
            continue

        platform = item["platform"].lower()
        video_path = Path(clip["output_path"])

        if platform == "youtube_shorts" and is_youtube_configured():
            try:
                res = upload_youtube_short(
                    video_path=video_path,
                    title=item["title"],
                    description=item["description"],
                    hashtags=item["hashtags"],
                    publish_at_iso=item["scheduled_at"],
                )
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE publish_queue SET status = 'published_scheduled', result_info = ? WHERE id = ?",
                        (json.dumps(res, ensure_ascii=False), item["id"]),
                    )
                processed.append({"id": item["id"], "status": "published_scheduled", "result": res})
            except Exception as exc:
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE publish_queue SET status = 'error', result_info = ? WHERE id = ?",
                        (str(exc), item["id"]),
                    )
        elif item["scheduled_at"] <= now_iso:
            # Export ready-to-post bundle for TikTok / Instagram Reels / unconfigured YouTube
            bundle_dir = READY_EXPORT_DIR / f"{platform}_{item['id']}"
            bundle_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(video_path, bundle_dir / video_path.name)
            if clip.get("thumbnail_path") and Path(clip["thumbnail_path"]).exists():
                shutil.copy2(clip["thumbnail_path"], bundle_dir / Path(clip["thumbnail_path"]).name)
            post_txt = (
                f"Plataforma: {platform}\n"
                f"Programado: {item['scheduled_at']}\n\n"
                f"Título:\n{item['title']}\n\n"
                f"Descripción:\n{item['description']}\n\n"
                f"Hashtags:\n{item['hashtags']}\n"
            )
            (bundle_dir / "post_info.txt").write_text(post_txt, encoding="utf-8")
            with get_conn() as conn:
                conn.execute(
                    "UPDATE publish_queue SET status = 'ready_bundle', result_info = ? WHERE id = ?",
                    (str(bundle_dir), item["id"]),
                )
            processed.append({"id": item["id"], "status": "ready_bundle", "dir": str(bundle_dir)})

    return processed


class PublishSchedulerLoop:
    def __init__(self, interval_sec: int = 30):
        self.interval_sec = interval_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            try:
                process_due_queue_items()
            except Exception:
                pass
            self._stop.wait(self.interval_sec)

    def stop(self):
        self._stop.set()
