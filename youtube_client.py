from collections import deque
import json
import re
import threading
import time
import urllib.request
from typing import Callable

from chat_message import ChatMessage, default_color
from emotes import EmoteCache

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_HTTP_TIMEOUT = 15
_FALLBACK_CLIENT_VERSION = "2.20240701.00.00"


def _http_get(url: str) -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": _UA,
        "Accept-Language": "ja,en;q=0.8",
        "Cookie": "CONSENT=YES+cb; SOCS=CAI",
    })
    with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _http_post_json(url: str, payload: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={
        "User-Agent": _UA,
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def _find_initial_data(page: str) -> dict:
    for marker in ('window["ytInitialData"]', "var ytInitialData", "ytInitialData"):
        idx = page.find(marker)
        if idx == -1:
            continue
        brace = page.find("{", idx)
        if brace == -1:
            continue
        try:
            data, _ = json.JSONDecoder().raw_decode(page, brace)
            return data
        except ValueError:
            continue
    raise RuntimeError("チャットページの解析に失敗しました")


class YouTubeClient:
    def __init__(
        self,
        on_message: Callable[[ChatMessage], None],
        on_connect: Callable[[str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        emote_cache: EmoteCache | None = None,
    ):
        self.on_message = on_message
        self.on_connect = on_connect
        self.on_error = on_error
        self._emote_cache = emote_cache
        self._thread: threading.Thread | None = None
        self._gen = 0
        self._seen_ids: set[str] = set()
        self._seen_order: deque[str] = deque()

    @staticmethod
    def extract_video_id(url_or_id: str) -> str | None:
        m = re.search(r"(?:v=|youtu\.be/|/live/|/shorts/)([A-Za-z0-9_-]{11})", url_or_id)
        return m.group(1) if m else None

    def connect(self, url: str) -> None:
        self.disconnect()
        self._gen += 1
        gen = self._gen
        self._thread = threading.Thread(target=self._run, args=(url, gen), daemon=True)
        self._thread.start()

    def disconnect(self) -> None:
        self._gen += 1

    # ── worker thread ─────────────────────────────────────────────────────────

    def _run(self, url: str, gen: int) -> None:
        attempt = 0
        while gen == self._gen:
            try:
                video_id = self.extract_video_id(url) or self._resolve_channel_live(url)
                if not video_id:
                    raise RuntimeError("ライブ配信が見つかりません")

                api_key, client_version, continuation = self._fetch_chat_page(video_id)

                if gen != self._gen:
                    return
                if self.on_connect:
                    self.on_connect(video_id)

                attempt = 0
                while gen == self._gen:
                    lcc = self._poll(api_key, client_version, continuation)
                    if lcc is None:
                        raise RuntimeError("配信が終了しました")
                    for msg in self._parse_actions(lcc.get("actions", [])):
                        if gen != self._gen:
                            return
                        self.on_message(msg)
                    continuation, timeout_ms = self._next_continuation(lcc)
                    self._sleep(min(max(timeout_ms, 1000), 10000) / 1000, gen)

            except Exception as e:
                if gen != self._gen:
                    return
                attempt += 1
                wait = min(2 ** attempt, 30)
                if self.on_error:
                    self.on_error(f"切断されました（{e}）。{wait}秒後に再接続します…")
                self._sleep(wait, gen)

    def _sleep(self, seconds: float, gen: int) -> None:
        waited = 0.0
        while waited < seconds and gen == self._gen:
            time.sleep(0.25)
            waited += 0.25

    def _resolve_channel_live(self, url: str) -> str | None:
        """Resolve a channel URL (e.g. youtube.com/@handle) to its live video id."""
        if "youtube.com" not in url and "youtu.be" not in url:
            return None
        target = url.strip()
        if not target.startswith("http"):
            target = "https://" + target
        candidates = [target]
        if not target.rstrip("/").endswith("/live"):
            candidates.append(target.rstrip("/") + "/live")
        for candidate in candidates:
            try:
                page = _http_get(candidate)
            except Exception:
                continue
            m = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', page)
            if m:
                return m.group(1)
        return None

    def _fetch_chat_page(self, video_id: str) -> tuple[str, str, str]:
        page = _http_get(f"https://www.youtube.com/live_chat?is_popout=1&v={video_id}")

        m = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', page)
        if not m:
            raise RuntimeError("APIキーが取得できません")
        api_key = m.group(1)

        m = re.search(r'"INNERTUBE_CONTEXT_CLIENT_VERSION":"([^"]+)"', page)
        client_version = m.group(1) if m else _FALLBACK_CLIENT_VERSION

        data = _find_initial_data(page)
        renderer = data.get("contents", {}).get("liveChatRenderer")
        if not renderer:
            raise RuntimeError("チャットが見つかりません（ライブ配信中か確認してください）")
        # Record backlog message IDs already on the page so initial poll / reconnects
        # do not re-emit old history.
        self._record_action_ids(renderer.get("actions", []))
        continuation, _ = self._next_continuation(renderer)
        return api_key, client_version, continuation

    def _poll(self, api_key: str, client_version: str, continuation: str) -> dict | None:
        url = (
            "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat"
            f"?key={api_key}&prettyPrint=false"
        )
        payload = {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": client_version,
                    "hl": "ja",
                },
            },
            "continuation": continuation,
        }
        data = _http_post_json(url, payload)
        return data.get("continuationContents", {}).get("liveChatContinuation")

    @staticmethod
    def _next_continuation(lcc: dict) -> tuple[str, int]:
        for cont in lcc.get("continuations", []):
            for value in cont.values():
                if isinstance(value, dict) and "continuation" in value:
                    return value["continuation"], int(value.get("timeoutMs", 3000))
        raise RuntimeError("continuationが取得できません")

    # ── message parsing ───────────────────────────────────────────────────────

    def _mark_seen(self, item_id: str) -> bool:
        """Return True if item_id has not been seen before."""
        if not item_id:
            return True
        if item_id in self._seen_ids:
            return False
        self._seen_ids.add(item_id)
        self._seen_order.append(item_id)
        while len(self._seen_order) > 2000:
            old = self._seen_order.popleft()
            self._seen_ids.discard(old)
        return True

    def _record_action_ids(self, actions: list) -> None:
        for action in actions:
            item = action.get("addChatItemAction", {}).get("item", {})
            for renderer in item.values():
                if isinstance(renderer, dict) and "id" in renderer:
                    self._mark_seen(renderer["id"])

    def _parse_actions(self, actions: list) -> list[ChatMessage]:
        out: list[ChatMessage] = []
        for action in actions:
            item = action.get("addChatItemAction", {}).get("item", {})

            # 1. Normal text / Super Chat / Membership milestone
            renderer = (
                item.get("liveChatTextMessageRenderer")
                or item.get("liveChatPaidMessageRenderer")
                or item.get("liveChatMembershipItemRenderer")
            )
            if renderer:
                if not self._mark_seen(renderer.get("id", "")):
                    continue
                author = renderer.get("authorName", {}).get("simpleText", "")
                channel_id = renderer.get("authorExternalChannelId", author)
                text, emotes = self._runs_to_text(
                    renderer.get("message", {}).get("runs", [])
                )
                is_highlight = False
                amount = renderer.get("purchaseAmountText", {}).get("simpleText")
                header_sub, _ = self._runs_to_text(
                    renderer.get("headerSubtext", {}).get("runs", [])
                )
                if amount:   # Super Chat
                    is_highlight = True
                    prefix = f"【{amount}】 " if text else f"【{amount}】"
                    emotes = [(s + len(prefix), e + len(prefix), p) for s, e, p in emotes]
                    text = prefix + text
                elif "liveChatMembershipItemRenderer" in item:
                    is_highlight = True
                    label = header_sub or "メンバー登録"
                    prefix = f"【{label}】 " if text else f"【{label}】"
                    emotes = [(s + len(prefix), e + len(prefix), p) for s, e, p in emotes]
                    text = prefix + text

                if text:
                    out.append(ChatMessage(
                        username=author,
                        login=channel_id,
                        color=default_color(channel_id),
                        message=text,
                        emotes=emotes,
                        platform="youtube",
                        is_highlight=is_highlight,
                    ))
                continue

            # 2. Super Sticker
            sticker = item.get("liveChatPaidStickerRenderer")
            if sticker:
                if not self._mark_seen(sticker.get("id", "")):
                    continue
                author = sticker.get("authorName", {}).get("simpleText", "")
                channel_id = sticker.get("authorExternalChannelId", author)
                amount = sticker.get("purchaseAmountText", {}).get("simpleText", "スタンプ")
                out.append(ChatMessage(
                    username=author,
                    login=channel_id,
                    color=default_color(channel_id),
                    message=f"【{amount} スタンプ】",
                    platform="youtube",
                    is_highlight=True,
                ))
                continue

            # 3. Gift memberships announcement
            gift = item.get("liveChatSponsorshipsGiftPurchaseAnnouncementRenderer")
            if gift:
                if not self._mark_seen(gift.get("id", "")):
                    continue
                header = gift.get("header", {}).get("liveChatSponsorshipsHeaderRenderer", {})
                author = header.get("authorName", {}).get("simpleText", "")
                channel_id = gift.get("authorExternalChannelId", author)
                primary, _ = self._runs_to_text(header.get("primaryText", {}).get("runs", []))
                msg_text = f"【ギフト】 {primary}" if primary else "【メンバーシップギフト】"
                out.append(ChatMessage(
                    username=author,
                    login=channel_id,
                    color=default_color(channel_id),
                    message=msg_text,
                    platform="youtube",
                    is_highlight=True,
                ))

        return out

    def _runs_to_text(self, runs: list) -> tuple[str, list[tuple[int, int, str]]]:
        parts: list[str] = []
        emotes: list[tuple[int, int, str]] = []
        pos = 0
        for run in runs:
            if "text" in run:
                t = run["text"]
                parts.append(t)
                pos += len(t)
            elif "emoji" in run:
                emoji = run["emoji"]
                if emoji.get("isCustomEmoji"):
                    shortcuts = emoji.get("shortcuts") or []
                    label = shortcuts[0] if shortcuts else f":{emoji.get('emojiId', 'emoji')}:"
                    path = None
                    if self._emote_cache:
                        thumbs = emoji.get("image", {}).get("thumbnails", [])
                        if thumbs:
                            path = self._emote_cache.get_url(thumbs[-1].get("url", ""))
                    start = pos
                    parts.append(label)
                    pos += len(label)
                    if path:
                        emotes.append((start, pos - 1, path))
                else:
                    t = emoji.get("emojiId", "")
                    parts.append(t)
                    pos += len(t)
        return "".join(parts), emotes
