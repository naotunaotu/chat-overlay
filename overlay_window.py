import ctypes
import html
import sys
import time

from chat_message import ChatMessage
from comment_label import CommentLabel
from emotes import get_placeholder_path
from PyQt6.QtCore import Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter
from PyQt6.QtWidgets import QWidget

_PLATFORM_COLORS = {
    "twitch":  "#A970FF",
    "youtube": "#FF3B3B",
}
_FADE_TICK_MS = 80
_FADE_DURATION_S = 1.0


class OverlayWindow(QWidget):
    message_signal        = pyqtSignal(object)
    clear_signal          = pyqtSignal()
    position_changed      = pyqtSignal(int, int)
    click_through_changed = pyqtSignal(bool)
    style_updated         = pyqtSignal()

    def __init__(self, config: dict):
        super().__init__()
        self.config = config
        self._comments:     list[CommentLabel] = []
        self._emote_aspect: dict[str, float]   = {}
        self._drag_offset = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._fade_timer = QTimer(self)
        self._fade_timer.setInterval(_FADE_TICK_MS)
        self._fade_timer.timeout.connect(self._tick_fade)

        self._style_debounce = QTimer(self)
        self._style_debounce.setSingleShot(True)
        self._style_debounce.setInterval(50)
        self._style_debounce.timeout.connect(self.update_style)

        self.message_signal.connect(self._add_stack)
        self.clear_signal.connect(self._clear_all)
        self.move(config["position_x"], config["position_y"])
        self.setFixedSize(config["window_width"], config["window_height"])

    # ── public API (thread-safe) ──────────────────────────────────────────────

    def add_comment(self, msg: ChatMessage) -> None:
        self.message_signal.emit(msg)

    def clear_comments(self) -> None:
        self.clear_signal.emit()

    def request_update_style(self) -> None:
        self._style_debounce.start()

    def update_style(self) -> None:
        self._style_debounce.stop()
        self.setFixedSize(self.config["window_width"], self.config["window_height"])
        for lbl in self._comments:
            self._style_stack_label(lbl, lbl.property("chat_msg"))
        self._trim_to_limit()
        self._reposition_stack()
        self._sync_fade_timer()
        self.update()
        self.style_updated.emit()

    def set_click_through(self, enabled: bool) -> None:
        self.config["click_through"] = enabled
        self._apply_clickthrough()
        self.click_through_changed.emit(enabled)

    def toggle_click_through(self) -> None:
        self.set_click_through(not self.config.get("click_through", True))

    def toggle_visibility(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self._apply_clickthrough()

    def _clear_all(self) -> None:
        for lbl in self._comments:
            lbl.deleteLater()
        self._comments.clear()
        self._fade_timer.stop()

    # ── stack mode ────────────────────────────────────────────────────────────

    def _add_stack(self, msg: ChatMessage) -> None:
        lbl = CommentLabel(self)
        lbl.is_highlight = bool(msg.is_highlight)
        lbl.setProperty("chat_msg", msg)
        self._style_stack_label(lbl, msg)
        lbl.show()
        self._comments.append(lbl)
        self._trim_to_limit()
        self._reposition_stack()
        self._sync_fade_timer()

    def _style_stack_label(self, lbl: CommentLabel, msg: ChatMessage) -> None:
        main_html, outline_html = self._build_htmls(msg)
        margin = 6
        wrap_width = self.config["window_width"] - margin * 2
        highlight = bool(msg.is_highlight and self.config.get("highlight_events", True))
        lbl.set_content(
            main_html, outline_html, self._make_font(),
            wrap_width, self._outline_width(), highlight=highlight,
        )

    def _reposition_stack(self) -> None:
        margin = 6
        ow = self._outline_width()
        y  = self.config["window_height"] - margin

        for lbl in reversed(self._comments):
            lbl_h = lbl.height()
            y -= lbl_h + 1
            lbl.move(margin - ow, y)
        # labels with y < 0 overflow upward and are clipped by the window boundary

    # ── auto fade ─────────────────────────────────────────────────────────────

    def _sync_fade_timer(self) -> None:
        if self.config.get("auto_fade", True) and self._comments:
            if not self._fade_timer.isActive():
                self._fade_timer.start()
        else:
            self._fade_timer.stop()
            for lbl in self._comments:
                lbl.set_opacity(1.0)

    def _tick_fade(self) -> None:
        if not self.config.get("auto_fade", True) or not self._comments:
            self._sync_fade_timer()
            return
        base_ttl = max(3, int(self.config.get("fade_seconds", 20)))
        now = time.monotonic()
        expired: list[CommentLabel] = []
        for lbl in self._comments:
            ttl = base_ttl * (2.5 if lbl.is_highlight else 1.0)
            age = now - lbl.created_at
            if age >= ttl:
                expired.append(lbl)
            elif age >= ttl - _FADE_DURATION_S:
                lbl.set_opacity((ttl - age) / _FADE_DURATION_S)
            else:
                lbl.set_opacity(1.0)
        if expired:
            for lbl in expired:
                self._comments.remove(lbl)
                lbl.deleteLater()
            self._reposition_stack()
            if not self._comments:
                self._fade_timer.stop()

    def _font_size(self) -> int:
        size = self.config.get("font_size", 0)
        if size > 0:
            return size
        return max(8, self.config["window_height"] // 20)

    def _make_font(self) -> QFont:
        font = QFont()
        family = self.config.get("font_family", "")
        if family:
            font.setFamily(family)
        font.setPointSize(self._font_size())
        return font

    def _outline_width(self) -> int:
        if not self.config.get("outline_enabled", True):
            return 0
        return self.config.get("outline_width", 2)

    def _calc_max_comments(self) -> int:
        line_h = QFontMetrics(self._make_font()).height() + 4
        return max(1, (self.config["window_height"] - 12) // line_h)

    def _trim_to_limit(self) -> None:
        limit = self._calc_max_comments()
        while len(self._comments) > limit:
            self._comments.pop(0).deleteLater()

    # ── helpers ───────────────────────────────────────────────────────────────

    def _build_htmls(self, msg: ChatMessage) -> tuple[str, str]:
        text_color    = self.config["text_color"]
        outline_color = self.config.get("outline_color", "#000000")
        main_html    = self._html_for(msg, msg.color, text_color, use_placeholder=False)
        outline_html = self._html_for(msg, outline_color, outline_color, use_placeholder=True)
        return main_html, outline_html

    def _html_for(self, msg: ChatMessage, name_color: str, body_color: str,
                  use_placeholder: bool) -> str:
        dot_html = ""
        if self.config.get("show_platform", True) and msg.platform in _PLATFORM_COLORS:
            dot_c = body_color if use_placeholder else _PLATFORM_COLORS[msg.platform]
            dot_html = f'<span style="color:{dot_c}">●</span> '

        message = self._message_html(msg, use_placeholder)
        if msg.is_action:
            message = f"<i>{message}</i>"
        if self.config.get("show_username") and msg.username:
            name = html.escape(msg.username)
            return (
                f'{dot_html}<span style="color:{name_color}"><b>{name}</b></span>'
                f'<span style="color:{body_color}">: {message}</span>'
            )
        return f'{dot_html}<span style="color:{body_color}">{message}</span>'

    def _message_html(self, msg: ChatMessage, use_placeholder: bool) -> str:
        emotes = msg.emotes if self.config.get("show_emotes", True) else []
        if not emotes:
            return html.escape(msg.message)

        emote_h = QFontMetrics(self._make_font()).height()
        text = msg.message
        parts: list[str] = []
        pos = 0
        for start, end, path in sorted(emotes):
            if start < pos or end >= len(text):
                continue   # out of bounds or overlapping a previous range
            if start > pos:
                parts.append(html.escape(text[pos:start]))
            emote_w = self._emote_width(path, emote_h)
            src = get_placeholder_path() if use_placeholder else path
            url = QUrl.fromLocalFile(src).toString()
            parts.append(
                f'<img src="{url}" width="{emote_w}" height="{emote_h}" '
                f'style="vertical-align: middle">'
            )
            pos = end + 1
        parts.append(html.escape(text[pos:]))
        return "".join(parts)

    def _emote_width(self, path: str, height: int) -> int:
        aspect = self._emote_aspect.get(path)
        if aspect is None:
            img = QImage(path)
            aspect = (img.width() / img.height()) if img.height() > 0 else 1.0
            self._emote_aspect[path] = aspect
        return max(1, round(height * aspect))

    def _apply_clickthrough(self) -> None:
        if sys.platform != "win32":
            return
        GWL_EXSTYLE       = -20
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_LAYERED     = 0x00080000
        hwnd   = int(self.winId())
        styles = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if self.config["click_through"]:
            styles |= WS_EX_TRANSPARENT | WS_EX_LAYERED
        else:
            styles &= ~WS_EX_TRANSPARENT
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, styles)

    # ── Qt overrides ──────────────────────────────────────────────────────────

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_clickthrough()

    def paintEvent(self, event):
        painter = QPainter(self)
        color = QColor(self.config.get("bg_color", "#000000"))
        # Keep alpha >= 1 so Windows retains mouse hit-testing for dragging even at opacity 0
        # (when click_through is ON, WS_EX_TRANSPARENT passes clicks through regardless).
        color.setAlpha(max(1, self.config["bg_opacity"]))
        painter.fillRect(self.rect(), color)

    def mousePressEvent(self, event):
        if not self.config["click_through"] and event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )

    def mouseMoveEvent(self, event):
        if (
            not self.config["click_through"]
            and self._drag_offset is not None
            and event.buttons() == Qt.MouseButton.LeftButton
        ):
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            self.move(new_pos)
            self.config["position_x"] = new_pos.x()
            self.config["position_y"] = new_pos.y()
            self.position_changed.emit(new_pos.x(), new_pos.y())

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
