import asyncio
import os
import shutil
import tempfile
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


@dataclass
class TrackInfo:
    title: str
    watch_url: str
    length: int       # seconds; 0 when unknown
    _yt_query: str    # URL passed to yt-dlp at playback time


async def search_track(query: str) -> TrackInfo:
    def _extract():
        with yt_dlp.YoutubeDL(YDL_OPTS_INFO) as ydl:
            info = ydl.extract_info(query, download=False)
            if 'entries' in info:
                info = info['entries'][0]
            return TrackInfo(
                title=info['title'],
                watch_url=info['webpage_url'],
                length=info.get('duration', 0) or 0,
                _yt_query=info['webpage_url'],
            )
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _extract)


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
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _extract)


async def get_audio_source(track: TrackInfo) -> FFmpegPCMAudio:
    def _extract():
        with yt_dlp.YoutubeDL(YDL_OPTS_INFO) as ydl:
            info = ydl.extract_info(track._yt_query, download=False)
            if 'entries' in info:
                info = info['entries'][0]
            return info['url']

    loop = asyncio.get_running_loop()
    url = await loop.run_in_executor(None, _extract)
    return FFmpegPCMAudio(url, before_options=_FFMPEG_BEFORE_OPTS, options='-vn')
