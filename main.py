import logging
import os
import re

import yt_dlp
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from services.open_audio import OpenAudioCatalogError, get_open_home_tracks, search_open_audio
from services.youtube import get_home_sections, get_video_metadata, search_youtube

app = FastAPI()
logger = logging.getLogger(__name__)

allowed_origins = os.getenv("CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in allowed_origins],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/home")
def home() -> dict[str, list]:
    try:
        sections = get_home_sections()
    except yt_dlp.utils.DownloadError as error:
        raise HTTPException(status_code=503, detail="Home recommendations are temporarily unavailable") from error

    try:
        sections["quickPicks"] = get_open_home_tracks() + sections["quickPicks"]
    except OpenAudioCatalogError as error:
        logger.warning("Internet Archive home catalog is unavailable: %s", error)
    return sections


@app.get("/api/search")
def search(q: str = Query(..., min_length=1), limit: int = Query(15, ge=1, le=50)) -> dict[str, list]:
    query = q.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Search query must not be empty")

    youtube_tracks = []
    youtube_error = None
    try:
        youtube_tracks = search_youtube(query, limit)
    except yt_dlp.utils.DownloadError as error:
        youtube_error = error

    try:
        open_tracks = search_open_audio(query, min(limit, 8))
    except OpenAudioCatalogError as error:
        logger.warning("Internet Archive search is unavailable: %s", error)
        open_tracks = []

    if youtube_error and not open_tracks:
        raise HTTPException(status_code=400, detail="YouTube search failed") from youtube_error
    return {"tracks": [*open_tracks, *youtube_tracks]}


@app.get("/api/stream/{video_id}")
def stream(video_id: str) -> dict[str, str | int | float | None]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise HTTPException(status_code=400, detail="Invalid YouTube video ID")

    try:
        track = get_video_metadata(video_id)
    except yt_dlp.utils.DownloadError as error:
        raise HTTPException(status_code=404, detail="YouTube video was not found") from error

    if track is None:
        raise HTTPException(status_code=404, detail="YouTube video was not found")

    return {
        "url": f"https://www.youtube.com/embed/{video_id}",
        "title": track["title"],
        "artist": track["artist"],
        "duration": track["duration"],
    }
