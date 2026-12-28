import datetime
import re
from collections import Counter
from typing import Any


STOPWORDS = {
    "de", "la", "que", "el", "en", "y", "a", "los", "del", "se", "las", "por", "un", "para",
    "con", "no", "una", "su", "al", "lo", "como", "mas", "pero", "sus", "le", "ya", "o",
    "este", "si", "porque", "esta", "entre", "cuando", "muy", "sin", "sobre", "tambien",
    "me", "hasta", "hay", "donde", "quien", "desde", "todo", "nos", "durante", "todos",
    "uno", "les", "ni", "contra", "otros", "ese", "eso", "ante", "ellos", "e", "esto",
    "mi", "antes", "algunos", "que", "unos", "yo", "otro", "otras", "otra", "el", "tanto",
    "esa", "estos", "mucho", "quienes", "nada", "muchos", "cual", "poco", "ella", "estar",
    "the", "and", "for", "that", "this", "with", "you", "are", "not", "but", "have", "was",
    "just", "like", "what", "when", "they", "from", "your", "out", "about", "there", "here",
    "video", "stream", "clip", "shorts", "directo", "hola", "bueno", "entonces", "aqui",
    "ver", "vamos", "voy", "tengo", "puede", "hacer", "haciendo", "creo", "pues", "asi",
}


def extract_keywords(title: str, game_or_topic: str, transcript_text: str, top_n: int = 8) -> list[str]:
    keywords: list[str] = []
    if game_or_topic and game_or_topic.strip():
        keywords.append(game_or_topic.strip())

    # Extract meaningful tokens from title first, then transcript
    combined = f"{title} {title} {transcript_text[:8000]}"
    tokens = re.findall(r"[a-zA-ZáéíóúñÁÉÍÓÚÑ0-9]{3,}", combined.lower())
    counts = Counter(t for t in tokens if t not in STOPWORDS and not t.isdigit())
    for word, _ in counts.most_common(top_n * 2):
        if word not in [k.lower() for k in keywords]:
            keywords.append(word)
        if len(keywords) >= top_n:
            break
    return keywords


def fetch_youtube_rising_shorts(query: str, limit: int = 12) -> list[dict[str, Any]]:
    """Queries recent YouTube Shorts via yt-dlp and ranks them by view velocity (views/day)."""
    try:
        import yt_dlp
    except ImportError:
        return []

    search_q = f"ytsearch{limit}:{query} shorts"
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
    }
    results = []
    today = datetime.date.today()

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(search_q, download=False)
            entries = (info or {}).get("entries") or []
            for entry in entries:
                if not entry:
                    continue
                views = int(entry.get("view_count") or 0)
                upload_date = entry.get("upload_date")  # YYYYMMDD
                age_days = 14
                if upload_date and len(str(upload_date)) == 8:
                    try:
                        dt = datetime.datetime.strptime(str(upload_date), "%Y%m%d").date()
                        age_days = max(1, (today - dt).days)
                    except ValueError:
                        pass
                velocity = round(views / max(1, age_days), 1)
                results.append({
                    "title": entry.get("title") or "",
                    "channel": entry.get("channel") or entry.get("uploader") or "",
                    "views": views,
                    "age_days": age_days,
                    "views_per_day": velocity,
                    "url": entry.get("url") or f"https://www.youtube.com/watch?v={entry.get('id', '')}",
                })
    except Exception:
        return []

    results.sort(key=lambda x: x["views_per_day"], reverse=True)
    return results[:8]


def fetch_google_rising_trends(keywords: list[str], geo: str = "") -> list[dict[str, Any]]:
    """Queries Google Trends rising queries for the top 1-2 topic keywords (best-effort)."""
    if not keywords:
        return []
    try:
        from pytrends.request import TrendReq

        pytrends = TrendReq(hl="es-ES", tz=360, timeout=(5, 12))
        kw_list = keywords[:2]
        pytrends.build_payload(kw_list, timeframe="now 7-d", geo=geo)
        related = pytrends.related_queries()
        rising_items = []
        for kw in kw_list:
            df = (related.get(kw) or {}).get("rising")
            if df is not None and not df.empty:
                for _, row in df.head(6).iterrows():
                    rising_items.append({
                        "base_keyword": kw,
                        "query": str(row.get("query", "")),
                        "growth": str(row.get("value", "")),
                    })
        return rising_items[:10]
    except Exception:
        return []


def build_trend_report(
    title: str,
    game_or_topic: str,
    transcript_text: str,
    language: str = "es",
) -> dict[str, Any]:
    keywords = extract_keywords(title, game_or_topic, transcript_text)
    primary_query = game_or_topic.strip() if game_or_topic.strip() else " ".join(keywords[:3])

    yt_shorts = fetch_youtube_rising_shorts(primary_query) if primary_query else []
    google_rising = fetch_google_rising_trends(keywords[:2])

    # Build suggested hashtags from keywords + rising queries
    raw_tags = list(keywords[:5]) + [g["query"] for g in google_rising[:4]]
    hashtags = []
    seen = set()
    for tag in raw_tags:
        clean = re.sub(r"[^a-zA-Z0-9áéíóúñÁÉÍÓÚÑ]", "", tag.title())
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            hashtags.append(f"#{clean}")
    for extra in ("#Shorts", "#Gaming" if game_or_topic else "#Viral", "#Clips"):
        if extra.lower() not in seen:
            hashtags.append(extra)

    return {
        "primary_query": primary_query,
        "keywords": keywords,
        "youtube_rising_shorts": yt_shorts,
        "google_rising_queries": google_rising,
        "suggested_hashtags": hashtags[:12],
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
