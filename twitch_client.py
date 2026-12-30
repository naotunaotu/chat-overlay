import random
import re
import socket
import ssl
import threading
import time
from typing import Callable

from chat_message import ChatMessage, sanitize_color
from emotes import EmoteCache, parse_emotes_tag

_EVENT_PREFIX = {
    "sub":                 "【サブスク】",
    "resub":               "【サブスク】",
    "subgift":             "【ギフト】",
    "submysterygift":      "【ギフト】",
    "giftpaidupgrade":     "【ギフト】",
    "anongiftpaidupgrade": "【ギフト】",
    "raid":                "【レイド】",
    "announcement":        "【お知らせ】",
}
_EVENT_PREFIX_DEFAULT = "【イベント】"


def _unescape_tag_value(value: str) -> str:
    out = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            if nxt == ":":
                out.append(";")
            elif nxt == "s":
                out.append(" ")
            elif nxt == "\\":
                out.append("\\")
            elif nxt == "r":
                out.append("\r")
            elif nxt == "n":
                out.append("\n")
            else:
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _parse_tags(tag_str: str) -> dict[str, str]:
    tags: dict[str, str] = {}
    for pair in tag_str.split(";"):
        if not pair:
            continue
        if "=" in pair:
            key, _, value = pair.partition("=")
            tags[key] = _unescape_tag_value(value)
        else:
            tags[pair] = ""
    return tags


class TwitchClient:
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
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._gen = 0

    @staticmethod
    def extract_channel(url_or_name: str) -> str:
        m = re.search(r"twitch\.tv/([a-zA-Z0-9_]+)", url_or_name)
        if m:
            return m.group(1).lower()
        return url_or_name.strip().lstrip("#").lower()

    def connect(self, url_or_name: str) -> str:
        self.disconnect()
        channel = self.extract_channel(url_or_name)
        self._gen += 1
        gen = self._gen
        self._thread = threading.Thread(target=self._run, args=(channel, gen), daemon=True)
        self._thread.start()
        return channel

    def disconnect(self) -> None:
        self._gen += 1
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def _run(self, channel: str, gen: int) -> None:
        attempt = 0
        while gen == self._gen:
            sock: socket.socket | None = None
            try:
                nick = f"justinfan{random.randint(10000, 99999)}"
                raw_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                raw_sock.settimeout(15)
                ctx = ssl.create_default_context()
                sock = ctx.wrap_socket(raw_sock, server_hostname="irc.chat.twitch.tv")
                sock.connect(("irc.chat.twitch.tv", 6697))
                sock.settimeout(None)
                self._sock = sock

                if gen != self._gen:
                    return

                sock.send(b"CAP REQ :twitch.tv/tags twitch.tv/commands\r\n")
                sock.send(f"NICK {nick}\r\n".encode("utf-8"))
                sock.send(f"JOIN #{channel}\r\n".encode("utf-8"))

                attempt = 0
                joined = False
                buf = ""
                missed_pings = 0
                while gen == self._gen:
                    sock.settimeout(300)
                    try:
                        chunk = sock.recv(4096).decode("utf-8", errors="ignore")
                    except socket.timeout:
                        missed_pings += 1
                        if missed_pings >= 2:
                            raise
                        sock.send(b"PING :tmi.twitch.tv\r\n")
                        continue
                    if not chunk:
                        raise ConnectionError("connection closed by server")
                    missed_pings = 0
                    buf += chunk
                    while "\r\n" in buf:
                        line, buf = buf.split("\r\n", 1)
                        if not joined and (f" JOIN #{channel}" in line or " 366 " in line):
                            joined = True
                            if gen == self._gen and self.on_connect:
                                self.on_connect(channel)
                        self._handle_line(line, sock, gen)

            except Exception as e:
                if gen != self._gen:
                    return
                attempt += 1
                wait = min(2 ** attempt, 30)
                if self.on_error:
                    self.on_error(f"切断されました（{e}）。{wait}秒後に再接続します…")
                waited = 0.0
                while waited < wait and gen == self._gen:
                    time.sleep(0.5)
                    waited += 0.5
            finally:
                if sock:
                    try:
                        sock.close()
                    except Exception:
                        pass
                    if self._sock is sock:
                        self._sock = None

    def _handle_line(self, line: str, sock: socket.socket, gen: int) -> None:
        tags: dict[str, str] = {}
        if line.startswith("@"):
            tag_str, _, line = line.partition(" ")
            tags = _parse_tags(tag_str[1:])

        if line.startswith("PING"):
            try:
                sock.send(b"PONG :tmi.twitch.tv\r\n")
            except Exception:
                pass
            return

        if gen != self._gen:
            return

        m = re.match(r":([^!]+)![^ ]+ PRIVMSG #[^ ]+ :(.+)", line)
        if m:
            self._handle_privmsg(m.group(1), m.group(2), tags)
            return

        m = re.match(r":tmi\.twitch\.tv USERNOTICE #[^ ]+(?: :(.*))?$", line)
        if m:
            self._handle_usernotice(m.group(1) or "", tags)

    def _handle_privmsg(self, login: str, message: str, tags: dict[str, str]) -> None:
        is_action = False
        if message.startswith("\x01ACTION ") and message.endswith("\x01"):
            # /me — emote offsets refer to the unwrapped text
            message = message[len("\x01ACTION "):-1]
            is_action = True
        username = tags.get("display-name") or login
        color = sanitize_color(tags.get("color"), login)
        emotes = self._resolve_emotes(message, tags.get("emotes", ""))

        bits = tags.get("bits")
        is_highlight = bool(bits) or tags.get("msg-id") == "highlighted-message"
        if bits:
            prefix = f"【{bits} bits】 "
            emotes = [(s + len(prefix), e + len(prefix), p) for s, e, p in emotes]
            message = prefix + message

        self.on_message(ChatMessage(
            username=username, login=login, color=color,
            message=message, emotes=emotes, is_action=is_action,
            platform="twitch", is_highlight=is_highlight,
        ))

    def _handle_usernotice(self, user_text: str, tags: dict[str, str]) -> None:
        """Subs, gift subs, raids, announcements etc."""
        system_msg = tags.get("system-msg", "").replace("\r", " ").replace("\n", " ").strip()
        if not system_msg and not user_text:
            return

        login = tags.get("login", "")
        display = tags.get("display-name") or login
        prefix = _EVENT_PREFIX.get(tags.get("msg-id", ""), _EVENT_PREFIX_DEFAULT)
        emotes = self._resolve_emotes(user_text, tags.get("emotes", "")) if user_text else []

        if system_msg:
            # system-msg already contains the user's name -> no separate username
            if user_text:
                head = f"{prefix}{system_msg}「"
                emotes = [(s + len(head), e + len(head), p) for s, e, p in emotes]
                message = f"{head}{user_text}」"
            else:
                message = f"{prefix}{system_msg}"
            username = ""
        else:
            # e.g. announcements: plain user message -> show author as usual
            head = prefix
            emotes = [(s + len(head), e + len(head), p) for s, e, p in emotes]
            message = f"{head}{user_text}"
            username = display

        self.on_message(ChatMessage(
            username=username,
            login=login,
            color=sanitize_color(tags.get("color"), login),
            message=message,
            emotes=emotes,
            platform="twitch",
            is_highlight=True,
        ))

    def _resolve_emotes(self, message: str, emotes_tag: str) -> list[tuple[int, int, str]]:
        if not self._emote_cache or not emotes_tag:
            return []
        resolved: list[tuple[int, int, str]] = []
        for start, end, emote_id in parse_emotes_tag(emotes_tag):
            if not (0 <= start <= end < len(message)):
                continue
            path = self._emote_cache.get(emote_id)
            if path:
                resolved.append((start, end, path))
        return resolved
