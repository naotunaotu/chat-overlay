from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import queue
import threading
import urllib.parse

from chat_message import ChatMessage
import config as cfg

_HTML_PAGE = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>Chat Overlay OBS</title>
<style>
  html, body {
    margin: 0; padding: 0; width: 100%; height: 100%;
    overflow: hidden; background: transparent;
  }
  #stack {
    display: flex; flex-direction: column; justify-content: flex-end;
    width: 100%; height: 100%; padding: 6px; box-sizing: border-box;
    gap: 2px;
  }
  .item {
    font-family: var(--font-family, sans-serif);
    font-size: var(--font-size, 20px);
    color: var(--text-color, #ffffff);
    line-height: 1.35;
    word-break: break-word;
    -webkit-text-stroke: var(--outline-stroke, 4px) var(--outline-color, #000000);
    paint-order: stroke fill;
    transition: opacity 1s linear;
  }
  .item.hl {
    background: rgba(255, 175, 0, 0.30);
    border-left: 3px solid #FFB400;
    border-radius: 4px;
    padding: 2px 6px;
  }
  .item img {
    height: 1.15em;
    vertical-align: middle;
  }
  .dot { margin-right: 0.25em; }
  .name { font-weight: bold; }
  .action { font-style: italic; }
</style>
</head>
<body>
<div id="stack"></div>
<script>
(function() {
  const stack = document.getElementById("stack");
  const PLAT = { twitch: "#A970FF", youtube: "#FF3B3B" };
  let conf = {};

  function applyConfig(c) {
    conf = c || {};
    const r = document.documentElement.style;
    const pt = conf.font_size > 0 ? conf.font_size : Math.max(8, Math.floor((conf.window_height || 300) / 20));
    // Convert Qt point size (~1.33px/pt) to CSS px
    const px = Math.round(pt * 1.33);
    r.setProperty("--font-size", px + "px");
    r.setProperty("--font-family", conf.font_family ? ("'" + conf.font_family.replace(/'/g, "") + "', sans-serif") : "sans-serif");
    r.setProperty("--text-color", conf.text_color || "#ffffff");
    r.setProperty("--outline-color", conf.outline_color || "#000000");
    const ow = conf.outline_enabled === false ? 0 : (conf.outline_width || 0);
    r.setProperty("--outline-stroke", (ow * 2) + "px");
  }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
  }

  function renderBody(m) {
    const emotes = (conf.show_emotes !== false && Array.isArray(m.emotes)) ? m.emotes : [];
    const text = Array.from(m.message || "");
    if (!emotes.length) return esc(m.message || "");
    const parts = [];
    let pos = 0;
    emotes.slice().sort((a, b) => a[0] - b[0]).forEach(([s, e, file]) => {
      if (s < pos || e >= text.length) return;
      if (s > pos) parts.push(esc(text.slice(pos, s).join("")));
      parts.push('<img src="/emote/' + encodeURIComponent(file) + '">');
      pos = e + 1;
    });
    parts.push(esc(text.slice(pos).join("")));
    return parts.join("");
  }

  function addComment(m) {
    const el = document.createElement("div");
    const isHl = Boolean(m.is_highlight && conf.highlight_events !== false);
    el.className = "item" + (isHl ? " hl" : "");
    let html = "";
    if (conf.show_platform !== false && PLAT[m.platform]) {
      html += '<span class="dot" style="color:' + PLAT[m.platform] + '">●</span>';
    }
    let body = renderBody(m);
    if (m.is_action) body = '<span class="action">' + body + '</span>';
    if (conf.show_username !== false && m.username) {
      html += '<span class="name" style="color:' + esc(m.color) + '">' + esc(m.username) + '</span>: ' + body;
    } else {
      html += body;
    }
    el.innerHTML = html;
    stack.appendChild(el);

    while (stack.children.length > 25) {
      stack.removeChild(stack.firstChild);
    }

    if (conf.auto_fade !== false) {
      const ttlMs = Math.max(3, conf.fade_seconds || 20) * (m.is_highlight ? 2.5 : 1.0) * 1000;
      setTimeout(() => { el.style.opacity = "0"; }, Math.max(0, ttlMs - 1000));
      setTimeout(() => { if (el.parentNode) el.remove(); }, ttlMs);
    }
  }

  function connect() {
    const es = new EventSource("/events");
    es.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "config") applyConfig(msg.data);
      else if (msg.type === "comment") addComment(msg.data);
      else if (msg.type === "clear") stack.innerHTML = "";
    };
    es.onerror = () => {
      es.close();
      setTimeout(connect, 2000);
    };
  }
  connect();
})();
</script>
</body>
</html>
"""


def _serialize_message(msg: ChatMessage) -> dict:
    return {
        "username": msg.username,
        "color": msg.color,
        "message": msg.message,
        "emotes": [[s, e, os.path.basename(p)] for s, e, p in msg.emotes],
        "is_action": msg.is_action,
        "platform": msg.platform,
        "is_highlight": msg.is_highlight,
    }


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class ObsServer:
    def __init__(self, config: dict):
        self.config = config
        self.port: int = int(config.get("obs_port", 19510))
        self._emote_dir = os.path.join(cfg.get_app_dir(), "emote_cache")
        self._server: _QuietServer | None = None
        self._lock = threading.Lock()
        self._clients: set[queue.Queue] = set()
        self._recent: deque[dict] = deque(maxlen=15)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    @property
    def is_running(self) -> bool:
        return self._server is not None

    def set_enabled(self, enabled: bool) -> None:
        if enabled and not self._server:
            self.start()
        elif not enabled and self._server:
            self.stop()

    def start(self) -> bool:
        if self._server:
            return True
        base_port = int(self.config.get("obs_port", 19510))
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass  # Suppress stderr writes (critical when console=False in PyInstaller)

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                if path == "/":
                    body = _HTML_PAGE.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if path.startswith("/emote/"):
                    name = urllib.parse.unquote(path[len("/emote/"):])
                    if name and os.path.basename(name) == name:
                        full = os.path.join(owner._emote_dir, name)
                        if os.path.isfile(full):
                            with open(full, "rb") as f:
                                data = f.read()
                            self.send_response(200)
                            self.send_header("Content-Type", "image/png")
                            self.send_header("Cache-Control", "public, max-age=86400")
                            self.send_header("Content-Length", str(len(data)))
                            self.end_headers()
                            self.wfile.write(data)
                            return
                    self.send_response(404)
                    self.end_headers()
                    return

                if path == "/events":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()

                    q: queue.Queue = queue.Queue(maxsize=100)
                    with owner._lock:
                        owner._clients.add(q)
                        recent = list(owner._recent)
                    try:
                        self._send_sse({"type": "config", "data": owner._public_config()})
                        for item in recent:
                            self._send_sse({"type": "comment", "data": item})
                        while owner._server is not None:
                            try:
                                payload = q.get(timeout=15)
                            except queue.Empty:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                                continue
                            if payload is None:
                                break
                            self._send_sse(payload)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                        pass
                    finally:
                        with owner._lock:
                            owner._clients.discard(q)
                    return

                self.send_response(404)
                self.end_headers()

            def _send_sse(self, obj: dict) -> None:
                raw = f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(raw)
                self.wfile.flush()

        for offset in range(10):
            candidate = base_port + offset
            try:
                srv = _QuietServer(("127.0.0.1", candidate), Handler)
                self.port = candidate
                self._server = srv
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                return True
            except OSError:
                continue
        return False

    def stop(self) -> None:
        srv = self._server
        self._server = None
        if not srv:
            return
        with self._lock:
            for q in self._clients:
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass
            self._clients.clear()
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass

    def _public_config(self) -> dict:
        keys = (
            "text_color", "outline_enabled", "outline_color", "outline_width",
            "show_username", "show_emotes", "show_platform", "highlight_events",
            "auto_fade", "fade_seconds", "font_family", "font_size", "window_height",
        )
        return {k: self.config.get(k) for k in keys}

    def push_comment(self, msg: ChatMessage) -> None:
        data = _serialize_message(msg)
        with self._lock:
            self._recent.append(data)
        self._broadcast({"type": "comment", "data": data})

    def push_clear(self) -> None:
        with self._lock:
            self._recent.clear()
        self._broadcast({"type": "clear"})

    def push_config(self) -> None:
        self._broadcast({"type": "config", "data": self._public_config()})

    def _broadcast(self, payload: dict) -> None:
        if not self._server:
            return
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(payload)
            except queue.Full:
                pass
