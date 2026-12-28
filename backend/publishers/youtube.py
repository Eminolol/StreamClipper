import json
from pathlib import Path

from ..config import ROOT_DIR

CLIENT_SECRETS_PATH = ROOT_DIR / "youtube_client_secrets.json"
TOKEN_PATH = ROOT_DIR / "youtube_token.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def is_youtube_configured() -> bool:
    return CLIENT_SECRETS_PATH.exists()


def upload_youtube_short(
    video_path: Path,
    title: str,
    description: str,
    hashtags: str = "#Shorts",
    publish_at_iso: str | None = None,
    privacy_status: str = "private",
) -> dict:
    """
    Uploads a vertical clip to YouTube Shorts via YouTube Data API v3.
    If publish_at_iso is provided (RFC 3339, e.g. '2026-12-30T18:00:00Z'), YouTube schedules it automatically.
    """
    if not CLIENT_SECRETS_PATH.exists():
        raise FileNotFoundError(
            f"Coloca tu archivo OAuth de Google Cloud en {CLIENT_SECRETS_PATH} para subir a YouTube Shorts."
        )

    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = None
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRETS_PATH), SCOPES)
            creds = flow.run_local_server(port=0)
        TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")

    youtube = build("youtube", "v3", credentials=creds)

    full_title = title if "#shorts" in title.lower() else f"{title[:90]} #Shorts"
    full_desc = f"{description}\n\n{hashtags}".strip()

    status_body = {"privacyStatus": "private" if publish_at_iso else privacy_status}
    if publish_at_iso:
        status_body["publishAt"] = publish_at_iso

    body = {
        "snippet": {
            "title": full_title[:100],
            "description": full_desc[:4900],
            "categoryId": "20",  # Gaming
        },
        "status": status_body,
    }

    media = MediaFileUpload(str(video_path), chunksize=-1, resumable=True, mimetype="video/mp4")
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = req.execute()
    vid_id = response.get("id", "")
    return {
        "video_id": vid_id,
        "url": f"https://youtube.com/shorts/{vid_id}" if vid_id else "",
        "scheduled_at": publish_at_iso or "immediate",
    }
