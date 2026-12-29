import ctypes
import ctypes.wintypes
import threading
import time
import uuid

from .db import get_conn

WM_HOTKEY = 0x0312
VK_F9 = 0x78
MOD_NOREPEAT = 0x4000
HOTKEY_ID = 1


class LiveStreamMarker:
    """
    Global Windows hotkey listener (F9) to mark viral moments while streaming live.
    Plays a subtle confirmation beep and saves timestamp offsets in SQLite.
    """

    def __init__(self):
        self.active = False
        self.session_name = ""
        self.session_start = 0.0
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None

    def start_session(self, session_name: str = "") -> dict:
        if self.active:
            return self.status()
        self.session_name = session_name.strip() or time.strftime("Stream_%Y%m%d_%H%M")
        self.session_start = time.time()
        self.active = True
        self._thread = threading.Thread(target=self._hotkey_loop, daemon=True)
        self._thread.start()
        return self.status()

    def stop_session(self) -> dict:
        self.active = False
        if self._thread_id:
            # WM_QUIT = 0x0012
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)
            self._thread_id = None
        return self.status()

    def add_marker(self, note: str = "Momento marcado en vivo") -> dict:
        offset = round(max(0.0, time.time() - self.session_start), 2) if self.active else 0.0
        sess = self.session_name or time.strftime("Stream_%Y%m%d")
        mid = uuid.uuid4().hex[:10]
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO live_markers (id, session_name, offset_sec, note, created_at) VALUES (?, ?, ?, ?, ?)",
                (mid, sess, offset, note, time.time()),
            )
        try:
            import winsound
            winsound.Beep(980, 120)
        except Exception:
            pass
        return {"id": mid, "session_name": sess, "offset_sec": offset, "note": note}

    def list_markers(self, session_name: str | None = None, limit: int = 40) -> list[dict]:
        with get_conn() as conn:
            if session_name:
                rows = conn.execute(
                    "SELECT * FROM live_markers WHERE session_name = ? ORDER BY offset_sec ASC LIMIT ?",
                    (session_name, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM live_markers ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def status(self) -> dict:
        elapsed = round(time.time() - self.session_start, 1) if self.active else 0.0
        return {
            "active": self.active,
            "session_name": self.session_name,
            "elapsed_sec": elapsed,
            "hotkey": "F9",
            "markers": self.list_markers(self.session_name if self.active else None, limit=20),
        }

    def _hotkey_loop(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        registered = user32.RegisterHotKey(None, HOTKEY_ID, MOD_NOREPEAT, VK_F9)
        msg = ctypes.wintypes.MSG()
        try:
            while self.active and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    self.add_marker("Hotkey F9")
        finally:
            if registered:
                user32.UnregisterHotKey(None, HOTKEY_ID)
