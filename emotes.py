import hashlib
import os
import re
import threading
import urllib.request

import config as cfg
from PyQt6.QtGui import QImage

_CACHE_DIR = os.path.join(cfg.get_app_dir(), "emote_cache")
_CDN_URL = "https://static-cdn.jtvnw.net/emoticons/v2/{emote_id}/static/dark/2.0"
_DOWNLOAD_TIMEOUT = 5
_ID_RE = re.compile(r"[A-Za-z0-9_\-]+\Z")


def get_placeholder_path() -> str:
    """Transparent PNG that reserves emote space in the outline render pass."""
    os.makedirs(_CACHE_DIR, exist_ok=True)
    path = os.path.join(_CACHE_DIR, "_transparent.png")
    if not os.path.exists(path):
        img = QImage(8, 8, QImage.Format.Format_ARGB32)
        img.fill(0)
        img.save(path, "PNG")
    return path


def parse_emotes_tag(tag: str) -> list[tuple[int, int, str]]:
    """Parse the IRC `emotes` tag ("25:0-4,12-16/1902:6-10") into
    a sorted list of (start, end, emote_id). Indices are code-point offsets."""
    result: list[tuple[int, int, str]] = []
    if not tag:
        return result
    for part in tag.split("/"):
        emote_id, _, ranges = part.partition(":")
        if not emote_id or not ranges:
            continue
        for rng in ranges.split(","):
            m = re.match(r"(\d+)-(\d+)\Z", rng)
            if m:
                start, end = int(m.group(1)), int(m.group(2))
                if start <= end:
                    result.append((start, end, emote_id))
    result.sort()
    return result


class EmoteCache:
    """Downloads Twitch emote images to a local disk cache.

    get() blocks (bounded by _DOWNLOAD_TIMEOUT) and is intended to be called
    from the network thread, never from the UI thread. Cache hits are just
    an os.path.exists check.
    """

    def __init__(self):
        os.makedirs(_CACHE_DIR, exist_ok=True)
        self._lock = threading.Lock()
        self._failed: set[str] = set()

    def get(self, emote_id: str) -> str | None:
        """Twitch emote by CDN id."""
        if not _ID_RE.match(emote_id):
            return None
        url = _CDN_URL.format(emote_id=emote_id)
        return self._fetch(url, f"{emote_id}.png")

    def get_url(self, url: str) -> str | None:
        """Arbitrary emote image URL (YouTube custom emoji etc.)."""
        if not url.startswith("https://"):
            return None
        key = hashlib.md5(url.encode("utf-8")).hexdigest()[:20]
        return self._fetch(url, f"u_{key}.png")

    def _fetch(self, url: str, filename: str) -> str | None:
        path = os.path.join(_CACHE_DIR, filename)
        if os.path.exists(path):
            return path
        with self._lock:
            if url in self._failed:
                return None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=_DOWNLOAD_TIMEOUT) as resp:
                data = resp.read()
            tmp = f"{path}.{threading.get_ident()}.tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
            return path
        except Exception:
            with self._lock:
                self._failed.add(url)
            return None
