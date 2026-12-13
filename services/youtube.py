from copy import deepcopy
from threading import Lock
from time import monotonic
from typing import Any

import yt_dlp

HOME_CACHE_TTL_SECONDS = 15 * 60
_home_cache_lock = Lock()
_home_cache: dict[str, Any] | None = None
_home_cache_created_at = 0.0


def _thumbnail(info: dict[str, Any]) -> str | None:
    thumbnail = info.get("thumbnail")
    if thumbnail:
        return thumbnail

    thumbnails = info.get("thumbnails") or []
    if thumbnails:
        return thumbnails[-1].get("url")
    return None


def _track(info: dict[str, Any]) -> dict[str, Any] | None:
    video_id = info.get("id")
    if not video_id:
        return None

    return {
        "id": video_id,
        "title": info.get("title") or "Untitled",
        "artist": info.get("uploader") or info.get("channel") or info.get("creator") or "Unknown artist",
        "duration": info.get("duration"),
        "thumbnail": _thumbnail(info),
        "source": "youtube",
        "youtubeId": video_id,
    }


def search_youtube(query: str, limit: int = 15) -> list[dict[str, Any]]:
    options = {
        "extract_flat": True,
        "quiet": True,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(options) as youtube_dl:
        result = youtube_dl.extract_info(f"ytsearch{limit}:{query}", download=False)

    entries = result.get("entries") or []
    return [track for entry in entries if (track := _track(entry)) is not None]


def get_video_metadata(video_id: str) -> dict[str, Any] | None:
    options = {
        "extract_flat": True,
        "quiet": True,
        "noplaylist": True,
    }
    url = f"https://www.youtube.com/watch?v={video_id}"
    with yt_dlp.YoutubeDL(options) as youtube_dl:
        result = youtube_dl.extract_info(url, download=False)
    if not result:
        return None
    return _track(result)


def get_home_sections() -> dict[str, list[dict[str, Any]]]:
    global _home_cache, _home_cache_created_at

    with _home_cache_lock:
        now = monotonic()
        if _home_cache is not None and now - _home_cache_created_at < HOME_CACHE_TTL_SECONDS:
            return deepcopy(_home_cache)

        sections = {
            "quickPicks": search_youtube("popular music hits", limit=10),
            "popular": search_youtube("popular songs music", limit=10),
            "trending": search_youtube("trending music videos", limit=10),
        }
        _home_cache = sections
        _home_cache_created_at = monotonic()
        return deepcopy(sections)
