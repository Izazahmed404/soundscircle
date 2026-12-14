import json
import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Lock
from time import monotonic, sleep
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

ARCHIVE_BASE_URL = "https://archive.org"
ARCHIVE_SEARCH_URL = f"{ARCHIVE_BASE_URL}/advancedsearch.php"
ARCHIVE_AUDIO_COLLECTION = "netlabels"
ARCHIVE_LICENSES = (
    "https://creativecommons.org/publicdomain/zero/1.0/",
    "https://creativecommons.org/licenses/by/4.0/",
    "https://creativecommons.org/licenses/by-sa/4.0/",
)
ARCHIVE_AUDIO_EXTENSIONS = {
    ".aac": 3,
    ".flac": 6,
    ".m4a": 2,
    ".m3u8": 5,
    ".mp3": 0,
    ".ogg": 1,
    ".opus": 4,
}
CACHE_TTL_SECONDS = 15 * 60
MAX_SEARCH_RESULTS = 12
MAX_CANDIDATES = 16
_cache_lock = Lock()
_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_logger = logging.getLogger(__name__)


class OpenAudioCatalogError(Exception):
    pass


def _request_json(url: str) -> dict[str, Any]:
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "SoundCircle/1.0 (Internet Archive open-audio catalog)",
        },
    )
    for attempt in range(2):
        try:
            with urlopen(request, timeout=8) as response:
                payload = json.loads(response.read())
            break
        except HTTPError as error:
            if error.code not in {408, 429, 500, 502, 503, 504} or attempt == 1:
                raise OpenAudioCatalogError(
                    "Internet Archive returned an invalid response."
                ) from error
        except (URLError, TimeoutError, json.JSONDecodeError) as error:
            if attempt == 1:
                raise OpenAudioCatalogError(
                    "Internet Archive returned an invalid response."
                ) from error
        sleep(0.25 * (2**attempt))

    if not isinstance(payload, dict):
        raise OpenAudioCatalogError("Internet Archive returned an invalid response.")
    return payload


def _license_query() -> str:
    licenses = " OR ".join(f'"{license_url}"' for license_url in ARCHIVE_LICENSES)
    return f"licenseurl:({licenses})"


def _search_query(query: str | None) -> str:
    base = (
        f"mediatype:audio AND collection:{ARCHIVE_AUDIO_COLLECTION} "
        f"AND {_license_query()}"
    )
    if not query:
        return base

    phrase = query.strip()[:120].replace("\\", "\\\\").replace('"', '\\"')
    return f'{base} AND (title:"{phrase}" OR creator:"{phrase}")'


def _search_identifiers(query: str, rows: int) -> list[str]:
    parameters = [
        ("q", query),
        ("fl[]", "identifier"),
        ("rows", str(rows)),
        ("page", "1"),
        ("output", "json"),
        ("sort[]", "downloads desc"),
    ]
    payload = _request_json(f"{ARCHIVE_SEARCH_URL}?{urlencode(parameters)}")
    response = payload.get("response")
    documents = response.get("docs") if isinstance(response, dict) else None
    if not isinstance(documents, list):
        raise OpenAudioCatalogError("Internet Archive search returned invalid results.")

    identifiers = []
    for document in documents:
        identifier = document.get("identifier") if isinstance(document, dict) else None
        if isinstance(identifier, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,200}", identifier):
            identifiers.append(identifier)
    return identifiers


def _parse_duration(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        duration = float(value)
    elif isinstance(value, str):
        text = value.strip()
        try:
            duration = float(text)
        except ValueError:
            parts = text.split(":")
            if not parts or len(parts) > 3:
                return None
            try:
                duration = 0.0
                for part in parts:
                    duration = duration * 60 + float(part)
            except ValueError:
                return None
    else:
        return None

    return duration if math.isfinite(duration) and duration > 0 else None


def _metadata_text(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(item.strip() for item in value if isinstance(item, str) and item.strip())
    return value.strip() if isinstance(value, str) else ""


def _map_archive_item(identifier: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    metadata = payload.get("metadata")
    files = payload.get("files")
    if not isinstance(metadata, dict) or not isinstance(files, list):
        return None
    if metadata.get("licenseurl") not in ARCHIVE_LICENSES:
        return None

    audio_files = []
    for item in files:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if (
            not isinstance(name, str)
            or not name
            or item.get("private") in (True, "true", "1")
        ):
            continue
        parts = name.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            continue
        extension = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if extension in ARCHIVE_AUDIO_EXTENSIONS:
            audio_files.append((ARCHIVE_AUDIO_EXTENSIONS[extension], name, item))

    if not audio_files:
        return None

    _, file_name, audio_file = min(audio_files, key=lambda entry: entry[0])
    encoded_identifier = quote(identifier, safe="")
    encoded_file_name = quote(file_name, safe="/")
    audio_url = f"{ARCHIVE_BASE_URL}/download/{encoded_identifier}/{encoded_file_name}"
    title = _metadata_text(metadata.get("title")) or file_name.rsplit("/", 1)[-1]
    artist = _metadata_text(metadata.get("creator")) or "Internet Archive contributor"
    duration = _parse_duration(audio_file.get("length")) or _parse_duration(
        metadata.get("runtime")
    )

    track: dict[str, Any] = {
        "id": f"archive:{identifier}:{file_name}",
        "title": title,
        "artist": artist,
        "source": "archive",
        "thumbnail": f"{ARCHIVE_BASE_URL}/services/img/{encoded_identifier}",
        "audioUrl": audio_url,
    }
    if duration is not None:
        track["duration"] = duration
    return track


def _resolve_archive_item(identifier: str) -> dict[str, Any] | None:
    metadata_url = f"{ARCHIVE_BASE_URL}/metadata/{quote(identifier, safe='')}"
    try:
        return _map_archive_item(identifier, _request_json(metadata_url))
    except OpenAudioCatalogError as error:
        _logger.warning("Could not load Internet Archive item metadata for %s: %s", identifier, error)
        return None


def _resolve_tracks(identifiers: list[str], limit: int) -> list[dict[str, Any]]:
    with ThreadPoolExecutor(max_workers=4) as executor:
        resolved = executor.map(_resolve_archive_item, identifiers[:MAX_CANDIDATES])
        return [track for track in resolved if track is not None][:limit]


def _cached_tracks(cache_key: str) -> list[dict[str, Any]] | None:
    with _cache_lock:
        cached = _cache.get(cache_key)
        if cached is None or monotonic() - cached[0] >= CACHE_TTL_SECONDS:
            return None
        return deepcopy(cached[1])


def _store_tracks(cache_key: str, tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    with _cache_lock:
        _cache[cache_key] = (monotonic(), deepcopy(tracks))
    return tracks


def search_open_audio(query: str, limit: int = 8) -> list[dict[str, Any]]:
    term = query.strip()
    if not term:
        return []
    result_limit = min(max(limit, 1), MAX_SEARCH_RESULTS)
    cache_key = f"search:{term.casefold()}:{result_limit}"
    cached = _cached_tracks(cache_key)
    if cached is not None:
        return cached

    identifiers = _search_identifiers(
        _search_query(term),
        min(result_limit * 2, MAX_CANDIDATES),
    )
    return _store_tracks(cache_key, _resolve_tracks(identifiers, result_limit))


def get_open_home_tracks(limit: int = 8) -> list[dict[str, Any]]:
    result_limit = min(max(limit, 1), MAX_SEARCH_RESULTS)
    cache_key = f"home:{result_limit}"
    cached = _cached_tracks(cache_key)
    if cached is not None:
        return cached

    identifiers = _search_identifiers(
        _search_query(None),
        min(result_limit * 2, MAX_CANDIDATES),
    )
    return _store_tracks(cache_key, _resolve_tracks(identifiers, result_limit))
