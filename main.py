import sys

from chat_message import ChatMessage
import config as cfg
from emotes import EmoteCache
from hotkeys import GlobalHotkeys
from obs_server import ObsServer
from overlay_window import OverlayWindow
from PyQt6.QtCore import QObject, QPointF, QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
from settings_window import SettingsWindow
from sound_notifier import SoundNotifier
from twitch_client import TwitchClient
from youtube_client import YouTubeClient


def render_app_icon_image(size: int) -> QImage:
    ss = size * 4
    img = QImage(ss, ss, QImage.Format.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    s = float(ss)
    pad = s * 0.045
    tile = QRectF(pad, pad, s - pad * 2, s - pad * 2)
    radius = s * 0.22

    grad = QLinearGradient(0, tile.top(), 0, tile.bottom())
    grad.setColorAt(0.0, QColor("#323846"))
    grad.setColorAt(1.0, QColor("#20242E"))
    p.setBrush(grad)
    p.setPen(QPen(QColor("#4D566B"), max(2.0, s * 0.025)))
    p.drawRoundedRect(tile, radius, radius)

    # Subtle back frame suggesting a screen behind the overlay
    back_rect = QRectF(s * 0.16, s * 0.17, s * 0.58, s * 0.45)
    p.setPen(QPen(QColor(255, 255, 255, 58), max(2.0, s * 0.028)))
    p.setBrush(QColor(255, 255, 255, 18))
    p.drawRoundedRect(back_rect, s * 0.08, s * 0.08)

    # Foreground chat bubble
    bx, by, bw, bh = s * 0.20, s * 0.25, s * 0.64, s * 0.48
    br = s * 0.115
    bubble = QPainterPath()
    bubble.addRoundedRect(QRectF(bx, by, bw, bh), br, br)
    tail = QPainterPath()
    tail.moveTo(QPointF(bx + bw * 0.18, by + bh - 1))
    tail.lineTo(QPointF(bx + bw * 0.08, by + bh + s * 0.115))
    tail.lineTo(QPointF(bx + bw * 0.36, by + bh - 1))
    tail.closeSubpath()
    bubble = bubble.united(tail)

    p.save()
    p.translate(0, s * 0.025)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0, 90))
    p.drawPath(bubble)
    p.restore()

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#FFFFFF"))
    p.drawPath(bubble)

    # Stacked chat lines (Twitch purple + YouTube red)
    dot_r = s * 0.046
    line_h = s * 0.072
    row1_y = by + bh * 0.34
    row2_y = by + bh * 0.67
    dot_cx = bx + bw * 0.20
    line_x = bx + bw * 0.32

    p.setBrush(QColor("#9146FF"))
    p.drawEllipse(QPointF(dot_cx, row1_y), dot_r, dot_r)
    p.setBrush(QColor("#2B303C"))
    p.drawRoundedRect(QRectF(line_x, row1_y - line_h / 2, bw * 0.52, line_h), line_h / 2, line_h / 2)

    p.setBrush(QColor("#FF3B3B"))
    p.drawEllipse(QPointF(dot_cx, row2_y), dot_r, dot_r)
    p.setBrush(QColor("#2B303C"))
    p.drawRoundedRect(QRectF(line_x, row2_y - line_h / 2, bw * 0.40, line_h), line_h / 2, line_h / 2)

    p.end()
    return img.scaled(
        size, size,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _build_tray_icon() -> QIcon:
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(QPixmap.fromImage(render_app_icon_image(sz)))
    return icon


class App(QObject):
    _sig_slot_connected = pyqtSignal(int, str)
    _sig_slot_error = pyqtSignal(int, str)
    _sig_notify_sound = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.config = cfg.load()
        self._ensure_position_visible()

        self._obs = ObsServer(self.config)
        if self.config.get("obs_enabled", True):
            self._obs.start()

        self._sound = SoundNotifier(self.config)
        self.overlay = OverlayWindow(self.config)
        self.settings = SettingsWindow(
            self.overlay,
            self.config,
            get_obs_url=lambda: self._obs.url,
        )
        self.settings.update_obs_tooltip(self._obs.url)

        self._hotkeys = GlobalHotkeys(
            on_toggle_visibility=self.overlay.toggle_visibility,
            on_toggle_lock=self.overlay.toggle_click_through,
        )
        self._hotkeys.set_enabled(self.config.get("hotkeys_enabled", True))

        self._emote_cache = EmoteCache()
        self._clients: list = []
        self._pending_urls: list[str] = []
        self._slot_status: dict[int, str] = {}

        self.settings.connect_requested.connect(self._do_connect)
        self.settings.disconnect_requested.connect(self._do_disconnect)
        self.settings.hotkeys_toggled.connect(self._hotkeys.set_enabled)
        self.settings.obs_toggled.connect(self._on_obs_toggled)
        self.settings.sound_test_requested.connect(self._sound.play_test)

        self.overlay.style_updated.connect(self._obs.push_config)

        self._sig_slot_connected.connect(self._on_slot_connected)
        self._sig_slot_error.connect(self._on_slot_error)
        self._sig_notify_sound.connect(self._sound.notify)

        icon = _build_tray_icon()
        QApplication.instance().setWindowIcon(icon)
        self._setup_tray(icon)

        self.overlay.show()
        self.settings.show()

        QApplication.instance().aboutToQuit.connect(self._on_quit)

        urls = [u for u in (self.config.get("last_channel", ""),
                            self.config.get("last_channel2", "")) if u]
        if urls:
            self.settings.set_urls(
                self.config.get("last_channel", ""),
                self.config.get("last_channel2", ""),
            )
            if self.config.get("auto_connect"):
                self._do_connect(urls)

    def _setup_tray(self, icon: QIcon):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Chat Overlay")

        self._tray_menu = QMenu()
        open_action = self._tray_menu.addAction("設定を開く")
        open_action.triggered.connect(self._show_settings)

        vis_action = self._tray_menu.addAction("オーバーレイ表示 / 非表示 (Alt+Shift+H)")
        vis_action.triggered.connect(self.overlay.toggle_visibility)

        lock_action = self._tray_menu.addAction("クリック透過 ON / OFF (Alt+Shift+L)")
        lock_action.triggered.connect(self.overlay.toggle_click_through)

        self._tray_menu.addSeparator()
        quit_action = self._tray_menu.addAction("終了")
        quit_action.triggered.connect(QApplication.quit)
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

        self.settings.set_close_hides(True)

    def _on_tray_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._show_settings()

    def _show_settings(self):
        self.settings.setWindowState(
            (self.settings.windowState() & ~Qt.WindowState.WindowMinimized)
            | Qt.WindowState.WindowActive
        )
        self.settings.showNormal()
        self.settings.raise_()
        self.settings.activateWindow()

    def _ensure_position_visible(self):
        """Keep multi-monitor positions intact; only rescue onto primary screen
        if the saved rect does not intersect any connected monitor."""
        w = self.config["window_width"]
        h = self.config["window_height"]
        rect = QRect(self.config["position_x"], self.config["position_y"], w, h)
        for scr in QApplication.screens():
            inter = rect.intersected(scr.geometry())
            if inter.width() >= 40 and inter.height() >= 40:
                return
        area = QApplication.primaryScreen().availableGeometry()
        self.config["position_x"] = max(area.left(), min(self.config["position_x"], area.right() - w))
        self.config["position_y"] = max(area.top(), min(self.config["position_y"], area.bottom() - h))

    def _on_obs_toggled(self, enabled: bool):
        self._obs.set_enabled(enabled)
        self.settings.update_obs_tooltip(self._obs.url)

    def _on_incoming_message(self, msg: ChatMessage):
        self.overlay.add_comment(msg)
        self._obs.push_comment(msg)
        self._sig_notify_sound.emit()

    def _refresh_status_label(self):
        if not self._slot_status:
            return
        parts = [self._slot_status[k] for k in sorted(self._slot_status)]
        joined = " / ".join(parts)
        self.settings.set_status_text(joined)
        if hasattr(self, "tray"):
            self.tray.setToolTip(f"Chat Overlay - {joined[:60]}")

    def _on_slot_connected(self, slot: int, label: str):
        self._slot_status[slot] = f"接続中: {label}"
        self.settings.set_connected(label)
        self._refresh_status_label()
        if self._pending_urls:
            self.config["last_channel"] = self._pending_urls[0]
            self.config["last_channel2"] = (
                self._pending_urls[1] if len(self._pending_urls) > 1 else ""
            )
        cfg.save(self.config)

    def _on_slot_error(self, slot: int, msg: str):
        self._slot_status[slot] = msg
        self._refresh_status_label()

    def _make_client(self, slot: int, url: str):
        if "youtube.com" in url or "youtu.be" in url:
            return YouTubeClient(
                on_message=self._on_incoming_message,
                on_connect=lambda vid, s=slot: self._sig_slot_connected.emit(s, f"YouTube ({vid})"),
                on_error=lambda err, s=slot: self._sig_slot_error.emit(s, f"[YouTube] {err}"),
                emote_cache=self._emote_cache,
            )
        return TwitchClient(
            on_message=self._on_incoming_message,
            on_connect=lambda ch, s=slot: self._sig_slot_connected.emit(s, f"Twitch #{ch}"),
            on_error=lambda err, s=slot: self._sig_slot_error.emit(s, f"[Twitch] {err}"),
            emote_cache=self._emote_cache,
        )

    def _disconnect_all(self):
        for client in self._clients:
            client.disconnect()
        self._clients.clear()
        self._slot_status.clear()

    def _do_connect(self, urls: list):
        self._disconnect_all()
        self._pending_urls = list(urls)
        for idx, url in enumerate(urls):
            tag = "YouTube" if ("youtube.com" in url or "youtu.be" in url) else "Twitch"
            self._slot_status[idx] = f"[{tag}] 接続中…"
            client = self._make_client(idx, url)
            self._clients.append(client)
            client.connect(url)
        self._refresh_status_label()

    def _do_disconnect(self):
        self._disconnect_all()
        self.overlay.clear_comments()
        self._obs.push_clear()
        self.settings.set_disconnected()
        if hasattr(self, "tray"):
            self.tray.setToolTip("Chat Overlay")

    def _on_quit(self):
        self._hotkeys.unregister()
        self._obs.stop()
        self._disconnect_all()
        cfg.save(self.config)


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    coordinator = App()  # noqa: F841
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
