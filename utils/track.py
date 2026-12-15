import asyncio
import os
import shutil
import tempfile
import time
import yt_dlp
from dataclasses import dataclass
from discord import FFmpegPCMAudio

def _prepare_cookiefile():
    """Return a writable copy of the YouTube cookies file, if one is available.

    Servers usually get "Sign in to confirm you're not a bot" from YouTube, so
    cookies are needed there. yt-dlp writes cookies back on exit, which fails on
    a read-only mount, so we work on a temporary copy.
    """
    candidates = [os.getenv('YTDLP_COOKIES'), '/cookies/youtube.txt', 'cookies.txt']
    for path in candidates:
        if path and os.path.isfile(path) and os.path.getsize(path) > 0:
            fd, tmp = tempfile.mkstemp(prefix='yt-cookies-', suffix='.txt')
            os.close(fd)
            shutil.copyfile(path, tmp)
            print(f"[yt-dlp] usando cookies de {path}")
            return tmp
    return None


_BASE_OPTS = {
    'quiet': True,
    'no_warnings': True,
    # YouTube requires solving JS challenges; use node/deno as the runtime.
    'js_runtimes': {'node': {}, 'deno': {}},
}

_COOKIEFILE = _prepare_cookiefile()
if _COOKIEFILE:
    _BASE_OPTS['cookiefile'] = _COOKIEFILE

YDL_OPTS_INFO = {
    **_BASE_OPTS,
    'format': 'bestaudio/best',
    'default_search': 'ytsearch',
    'noplaylist': True,
}

YDL_OPTS_FLAT = {
    **_BASE_OPTS,
    'extract_flat': True,
}

_FFMPEG_BEFORE_OPTS = '-nostdin -reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5'


# Fastest YouTube client that still returns the Opus audio stream; fall back to
# yt-dlp's defaults if YouTube ever breaks it.
_YDL_OPTS_FAST = {**YDL_OPTS_INFO, 'extractor_args': {'youtube': {'player_client': ['tv_downgraded']}}}

# googlevideo stream URLs expire after ~6h; refresh well before that.
_STREAM_URL_TTL = 4 * 3600


@dataclass
class TrackInfo:
    title: str
    watch_url: str
    length: int       # seconds; 0 when unknown
    _yt_query: str    # URL passed to yt-dlp at playback time
    stream_url: str = ''      # direct audio URL, cached from the last extraction
    fetched_at: float = 0.0   # time.time() when stream_url was fetched

    def has_fresh_stream(self) -> bool:
        return bool(self.stream_url) and time.time() - self.fetched_at < _STREAM_URL_TTL


def _extract_info(query: str) -> dict:
    """Full yt-dlp extraction (blocking). Tries the fast client first."""
    last_exc = None
    for opts in (_YDL_OPTS_FAST, YDL_OPTS_INFO):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(query, download=False)
            if 'entries' in info:
                info = info['entries'][0]
            if info.get('url'):
                return info
        except Exception as e:
            last_exc = e
    raise last_exc or RuntimeError(f'nenhum stream de áudio encontrado para {query}')


async def search_track(query: str) -> TrackInfo:
    """Search/resolve a track; the stream URL from this same extraction is kept for playback."""
    info = await asyncio.to_thread(_extract_info, query)
    return TrackInfo(
        title=info['title'],
        watch_url=info['webpage_url'],
        length=info.get('duration', 0) or 0,
        _yt_query=info['webpage_url'],
        stream_url=info['url'],
        fetched_at=time.time(),
    )


async def fetch_playlist_tracks(url: str) -> tuple:
    def _extract():
        with yt_dlp.YoutubeDL(YDL_OPTS_FLAT) as ydl:
            info = ydl.extract_info(url, download=False)
        playlist_title = info.get('title', 'Playlist')
        tracks = []
        for entry in info.get('entries', []):
            entry_url = entry.get('url') or entry.get('webpage_url')
            if not entry_url:
                continue
            tracks.append(TrackInfo(
                title=entry.get('title', 'Unknown'),
                watch_url=entry_url,
                length=entry.get('duration', 0) or 0,
                _yt_query=entry_url,
            ))
        return playlist_title, tracks
    return await asyncio.to_thread(_extract)


async def ensure_stream_url(track: TrackInfo) -> str:
    """Make sure the track has a usable stream URL (extracting only if needed)."""
    if not track.has_fresh_stream():
        info = await asyncio.to_thread(_extract_info, track._yt_query)
        track.stream_url = info['url']
        track.fetched_at = time.time()
    return track.stream_url


def make_source(track: TrackInfo) -> FFmpegPCMAudio:
    return FFmpegPCMAudio(track.stream_url, before_options=_FFMPEG_BEFORE_OPTS, options='-vn')


async def get_audio_source(track: TrackInfo) -> FFmpegPCMAudio:
    await ensure_stream_url(track)
    return make_source(track)
