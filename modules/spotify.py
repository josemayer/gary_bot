import os
import re
import time
import base64
import requests
from collections import namedtuple
from dotenv import load_dotenv

load_dotenv()

clientId = os.getenv("SPOTIPY_CLIENT_ID")
clientSecret = os.getenv("SPOTIPY_CLIENT_SECRET")

API = "https://api.spotify.com/v1"
_LINK_RE = re.compile(r"open\.spotify\.com/(?:intl-[\w-]+/)?(playlist|album)/([A-Za-z0-9]+)")
_MAX_TRACKS = 500

_token = {"value": None, "expires": 0.0}


class SpotifyError(Exception):
    pass


def auth():
    """Client Credentials token, cached until shortly before it expires."""
    if _token["value"] and time.time() < _token["expires"] - 60:
        return _token["value"]
    if not clientId or not clientSecret:
        raise SpotifyError("SPOTIPY_CLIENT_ID/SPOTIPY_CLIENT_SECRET não configurados")

    basic = base64.b64encode(f"{clientId}:{clientSecret}".encode()).decode()
    r = requests.post(
        "https://accounts.spotify.com/api/token",
        headers={"Authorization": f"Basic {basic}"},
        data={"grant_type": "client_credentials"},
        timeout=10,
    )
    if r.status_code != 200:
        raise SpotifyError(f"falha na autenticação do Spotify ({r.status_code}): {r.text[:200]}")
    data = r.json()
    _token["value"] = data["access_token"]
    _token["expires"] = time.time() + data.get("expires_in", 3600)
    return _token["value"]


def get_id_by_link(url):
    """Return ('playlists'|'albums', id) for a Spotify link, or raise SpotifyError."""
    m = _LINK_RE.search(url)
    if not m:
        raise SpotifyError(f"link do Spotify não reconhecido: {url}")
    return m.group(1) + "s", m.group(2)


def _get(url, params=None):
    r = requests.get(url, headers={"Authorization": f"Bearer {auth()}"}, params=params, timeout=15)
    if r.status_code != 200:
        raise SpotifyError(f"Spotify API {r.status_code} em {url}: {r.text[:200]}")
    return r.json()


def _track_info(track):
    return {
        "title": track["name"],
        "length": (track.get("duration_ms") or 0) // 1000,
        "watch_url": track.get("external_urls", {}).get("spotify", ""),
        "artists": [a["name"] for a in track.get("artists", [])],
    }


def _collect(page, is_playlist, out):
    """Append the tracks of one page, then follow `next` links (Spotify pages at 50/100)."""
    while page and len(out) < _MAX_TRACKS:
        for entry in page.get("items", []):
            # Playlists wrap each track (newer API: 'item', older: 'track'); albums don't.
            track = (entry.get("item") or entry.get("track")) if is_playlist else entry
            if not track or track.get("type", "track") != "track" or not track.get("name"):
                continue  # removed/local tracks and podcast episodes
            out.append(_track_info(track))
        page = _get(page["next"]) if page.get("next") else None
    return out[:_MAX_TRACKS]


def playlist_musics(url):
    """Return (name, [track dicts]) for a Spotify playlist or album link."""
    kind, list_id = get_id_by_link(url)
    data = _get(f"{API}/{kind}/{list_id}")
    first_page = data.get("items") if isinstance(data.get("items"), dict) else data.get("tracks")
    tracks = _collect(first_page, kind == "playlists", [])
    return data.get("name", "Spotify"), tracks


def dict_to_object(dict_playlist):
    return namedtuple("music_info", dict_playlist.keys())(*dict_playlist.values())
