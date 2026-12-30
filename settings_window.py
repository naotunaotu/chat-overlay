from typing import Callable

import config as cfg
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QFontComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class SettingsWindow(QWidget):
    connect_requested = pyqtSignal(list)
    disconnect_requested = pyqtSignal()
    hotkeys_toggled = pyqtSignal(bool)
    obs_toggled = pyqtSignal(bool)
    sound_test_requested = pyqtSignal()

    def __init__(
        self,
        overlay,
        config: dict,
        get_obs_url: Callable[[], str] | None = None,
    ):
        super().__init__()
        self.overlay = overlay
        self.config = config
        self._get_obs_url = get_obs_url
        self._connected = False
        self._close_hides = False

        self.setWindowTitle("Chat Overlay 設定")
        self.setFixedWidth(440)
        self._build_ui()

        overlay.position_changed.connect(self._on_overlay_moved)
        overlay.click_through_changed.connect(self.sync_click_through)

    def _build_ui(self):
        root = QVBoxLayout(self)

        # ── 接続 ─────────────────────────────────────────────────────────────
        grp = QGroupBox("接続")
        lay = QVBoxLayout(grp)

        row = QHBoxLayout()
        self._url = QLineEdit()
        self._url.setPlaceholderText("Twitch / YouTube の URL またはチャンネル名")
        self._connect_btn = QPushButton("接続")
        self._connect_btn.clicked.connect(self._toggle_connect)
        row.addWidget(self._url)
        row.addWidget(self._connect_btn)
        lay.addLayout(row)

        self._url2 = QLineEdit()
        self._url2.setPlaceholderText("同時配信用URL（オプション・空欄可）")
        lay.addWidget(self._url2)

        self._status = QLabel("未接続")
        self._status.setWordWrap(True)
        lay.addWidget(self._status)

        self._auto_connect_cb = QCheckBox("起動時に前回のチャンネルへ自動接続")
        self._auto_connect_cb.setChecked(self.config["auto_connect"])
        self._auto_connect_cb.toggled.connect(self._on_auto_connect_toggled)
        lay.addWidget(self._auto_connect_cb)

        root.addWidget(grp)

        # ── 表示設定 ──────────────────────────────────────────────────────────
        grp2 = QGroupBox("表示設定")
        lay2 = QVBoxLayout(grp2)

        # チェック項目（2列で整理）
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)

        self._username_cb = QCheckBox("ユーザー名を表示")
        self._username_cb.setChecked(self.config["show_username"])
        self._username_cb.toggled.connect(self._on_username_toggled)
        grid.addWidget(self._username_cb, 0, 0)

        self._emotes_cb = QCheckBox("エモートを表示")
        self._emotes_cb.setChecked(self.config["show_emotes"])
        self._emotes_cb.toggled.connect(self._on_emotes_toggled)
        grid.addWidget(self._emotes_cb, 0, 1)

        self._platform_cb = QCheckBox("配信サイトの色マーク (●)")
        self._platform_cb.setChecked(self.config["show_platform"])
        self._platform_cb.toggled.connect(self._on_platform_toggled)
        grid.addWidget(self._platform_cb, 1, 0)

        self._highlight_cb = QCheckBox("スパチャ・通知を強調")
        self._highlight_cb.setChecked(self.config["highlight_events"])
        self._highlight_cb.toggled.connect(self._on_highlight_toggled)
        grid.addWidget(self._highlight_cb, 1, 1)

        lay2.addLayout(grid)

        # 自動フェードアウト
        rfade = QHBoxLayout()
        self._fade_cb = QCheckBox("一定時間でコメントを消す")
        self._fade_cb.setChecked(self.config["auto_fade"])
        self._fade_cb.toggled.connect(self._on_fade_toggled)
        rfade.addWidget(self._fade_cb)
        rfade.addWidget(QLabel("時間:"))
        self._fade_spin = QSpinBox()
        self._fade_spin.setRange(3, 300)
        self._fade_spin.setSuffix(" 秒")
        self._fade_spin.setValue(self.config["fade_seconds"])
        self._fade_spin.setEnabled(self.config["auto_fade"])
        self._fade_spin.valueChanged.connect(self._on_fade_seconds_changed)
        rfade.addWidget(self._fade_spin)
        rfade.addStretch()
        lay2.addLayout(rfade)

        # フォント
        rf = QHBoxLayout()
        rf.addWidget(QLabel("フォント:"))
        self._font_combo = QFontComboBox()
        if self.config["font_family"]:
            self._font_combo.setCurrentFont(QFont(self.config["font_family"]))
        self._font_combo.currentFontChanged.connect(self._on_font_changed)
        rf.addWidget(self._font_combo, 1)
        lay2.addLayout(rf)

        # フォントサイズ
        rf2 = QHBoxLayout()
        self._font_auto_cb = QCheckBox("サイズ自動（高さに連動）")
        auto = self.config["font_size"] <= 0
        self._font_auto_cb.setChecked(auto)
        self._font_auto_cb.toggled.connect(self._on_font_auto_toggled)
        rf2.addWidget(self._font_auto_cb)
        rf2.addWidget(QLabel("サイズ:"))
        self._font_size_spin = QSpinBox()
        self._font_size_spin.setRange(8, 72)
        self._font_size_spin.setValue(
            self.config["font_size"] if not auto
            else max(8, self.config["window_height"] // 20)
        )
        self._font_size_spin.setEnabled(not auto)
        self._font_size_spin.valueChanged.connect(self._on_font_size_changed)
        rf2.addWidget(self._font_size_spin)
        rf2.addStretch()
        lay2.addLayout(rf2)

        # 文字色・背景色・濃さ
        r3 = QHBoxLayout()
        r3.addWidget(QLabel("文字色:"))
        self._color_btn = QPushButton()
        self._color_btn.setFixedSize(48, 22)
        self._refresh_color_btn()
        self._color_btn.clicked.connect(self._pick_color)
        r3.addWidget(self._color_btn)

        r3.addWidget(QLabel("背景色:"))
        self._bg_color_btn = QPushButton()
        self._bg_color_btn.setFixedSize(48, 22)
        self._refresh_bg_color_btn()
        self._bg_color_btn.clicked.connect(self._pick_bg_color)
        r3.addWidget(self._bg_color_btn)

        r3.addWidget(QLabel("濃さ:"))
        self._opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self._opacity_slider.setRange(0, 255)
        self._opacity_slider.setValue(self.config["bg_opacity"])
        self._opacity_slider.valueChanged.connect(self._on_opacity_changed)
        self._opacity_val = QLabel(str(self.config["bg_opacity"]))
        self._opacity_val.setFixedWidth(28)
        r3.addWidget(self._opacity_slider, 1)
        r3.addWidget(self._opacity_val)
        lay2.addLayout(r3)

        # 縁取り
        r3b = QHBoxLayout()
        self._outline_cb = QCheckBox("文字を縁取りする")
        self._outline_cb.setChecked(self.config["outline_enabled"])
        self._outline_cb.toggled.connect(self._on_outline_toggled)
        r3b.addWidget(self._outline_cb)
        r3b.addWidget(QLabel("色:"))
        self._outline_color_btn = QPushButton()
        self._outline_color_btn.setFixedSize(48, 22)
        self._refresh_outline_color_btn()
        self._outline_color_btn.clicked.connect(self._pick_outline_color)
        r3b.addWidget(self._outline_color_btn)
        r3b.addWidget(QLabel("太さ:"))
        self._outline_width_spin = QSpinBox()
        self._outline_width_spin.setRange(1, 6)
        self._outline_width_spin.setValue(self.config["outline_width"])
        self._outline_width_spin.valueChanged.connect(self._on_outline_width_changed)
        r3b.addWidget(self._outline_width_spin)
        r3b.addStretch()
        lay2.addLayout(r3b)

        # ウィンドウ幅 / 高さ
        r4 = QHBoxLayout()
        r4.addWidget(QLabel("幅:"))
        self._width_spin = QSpinBox()
        self._width_spin.setRange(200, 1920)
        self._width_spin.setValue(self.config["window_width"])
        self._width_spin.valueChanged.connect(self._on_size_changed)
        r4.addWidget(self._width_spin)
        r4.addWidget(QLabel("高さ:"))
        self._height_spin = QSpinBox()
        self._height_spin.setRange(50, 1080)
        self._height_spin.setValue(self.config["window_height"])
        self._height_spin.valueChanged.connect(self._on_size_changed)
        r4.addWidget(self._height_spin)
        r4.addStretch()
        lay2.addLayout(r4)

        root.addWidget(grp2)

        # ── 位置・操作 ────────────────────────────────────────────────────────
        grp3 = QGroupBox("位置・操作")
        lay3 = QVBoxLayout(grp3)

        self._ct_cb = QCheckBox("クリック透過（オフにするとドラッグで移動できます）")
        self._ct_cb.setChecked(self.config["click_through"])
        self._ct_cb.toggled.connect(self._on_click_through_toggled)
        lay3.addWidget(self._ct_cb)

        r5 = QHBoxLayout()
        r5.addWidget(QLabel("X:"))
        self._x_spin = QSpinBox()
        self._x_spin.setRange(-9999, 9999)
        self._x_spin.setValue(self.config["position_x"])
        self._x_spin.valueChanged.connect(self._on_xy_changed)
        r5.addWidget(self._x_spin)
        r5.addWidget(QLabel("Y:"))
        self._y_spin = QSpinBox()
        self._y_spin.setRange(-9999, 9999)
        self._y_spin.setValue(self.config["position_y"])
        self._y_spin.valueChanged.connect(self._on_xy_changed)
        r5.addWidget(self._y_spin)
        r5.addStretch()
        reset_btn = QPushButton("リセット")
        reset_btn.setToolTip("位置・サイズ・背景の濃さを初期値に戻します")
        reset_btn.clicked.connect(self._on_reset)
        r5.addWidget(reset_btn)
        lay3.addLayout(r5)

        rcorner = QHBoxLayout()
        rcorner.addWidget(QLabel("配置:"))
        for label, corner in [("左上", "tl"), ("左下", "bl"), ("右上", "tr"), ("右下", "br")]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, c=corner: self._place_corner(c))
            rcorner.addWidget(btn)
        rcorner.addStretch()
        lay3.addLayout(rcorner)

        self._hotkey_cb = QCheckBox("ショートカットキー（Alt+Shift+H: 表示切替 / Alt+Shift+L: 透過切替）")
        self._hotkey_cb.setChecked(self.config["hotkeys_enabled"])
        self._hotkey_cb.toggled.connect(self._on_hotkeys_toggled)
        lay3.addWidget(self._hotkey_cb)

        root.addWidget(grp3)

        # ── 通知音・OBS連携 ───────────────────────────────────────────────────
        grp4 = QGroupBox("通知音・OBS連携")
        lay4 = QVBoxLayout(grp4)

        rsnd = QHBoxLayout()
        self._sound_cb = QCheckBox("コメント着信音")
        self._sound_cb.setChecked(self.config["sound_enabled"])
        self._sound_cb.toggled.connect(self._on_sound_toggled)
        rsnd.addWidget(self._sound_cb)
        rsnd.addWidget(QLabel("音量:"))
        self._sound_slider = QSlider(Qt.Orientation.Horizontal)
        self._sound_slider.setRange(5, 100)
        self._sound_slider.setValue(self.config["sound_volume"])
        self._sound_slider.valueChanged.connect(self._on_sound_volume_changed)
        rsnd.addWidget(self._sound_slider, 1)
        self._sound_val = QLabel(f"{self.config['sound_volume']}%")
        self._sound_val.setFixedWidth(34)
        rsnd.addWidget(self._sound_val)
        test_btn = QPushButton("テスト")
        test_btn.clicked.connect(self.sound_test_requested.emit)
        rsnd.addWidget(test_btn)
        lay4.addLayout(rsnd)

        robs = QHBoxLayout()
        self._obs_cb = QCheckBox("OBSブラウザソース用にローカル配信する")
        self._obs_cb.setChecked(self.config["obs_enabled"])
        self._obs_cb.toggled.connect(self._on_obs_toggled)
        robs.addWidget(self._obs_cb)
        robs.addStretch()
        self._copy_obs_btn = QPushButton("OBS用URLをコピー")
        self._copy_obs_btn.setEnabled(self.config["obs_enabled"])
        self._copy_obs_btn.clicked.connect(self._copy_obs_url)
        robs.addWidget(self._copy_obs_btn)
        lay4.addLayout(robs)

        root.addWidget(grp4)

        # ── 保存 ──────────────────────────────────────────────────────────────
        save_btn = QPushButton("設定を保存")
        save_btn.clicked.connect(lambda: cfg.save(self.config))
        root.addWidget(save_btn)

    # ── 接続制御 ─────────────────────────────────────────────────────────────

    def _toggle_connect(self):
        if self._connected:
            self.disconnect_requested.emit()
        else:
            urls = [u for u in (self._url.text().strip(), self._url2.text().strip()) if u]
            if urls:
                self._connected = True
                self._connect_btn.setText("切断")
                self._status.setText("接続中…")
                self.connect_requested.emit(urls)

    def set_connected(self, label: str):
        self._connected = True
        self._connect_btn.setText("切断")
        self._status.setText(f"接続中: {label}")

    def set_status_text(self, text: str):
        self._status.setText(text)

    def set_disconnected(self):
        self._connected = False
        self._connect_btn.setText("接続")
        self._status.setText("未接続")

    def set_error(self, msg: str):
        self._status.setText(f"エラー: {msg}")

    def set_urls(self, url1: str, url2: str = ""):
        self._url.setText(url1)
        self._url2.setText(url2)

    def _on_auto_connect_toggled(self, checked: bool):
        self.config["auto_connect"] = checked

    # ── 表示設定スロット ──────────────────────────────────────────────────────

    def _refresh_bg_color_btn(self):
        self._bg_color_btn.setStyleSheet(
            f"background-color: {self.config['bg_color']}; border: 1px solid #555;"
        )

    def _pick_bg_color(self):
        c = QColorDialog.getColor(QColor(self.config["bg_color"]), self)
        if c.isValid():
            self.config["bg_color"] = c.name()
            self._refresh_bg_color_btn()
            self.overlay.update()

    def _refresh_color_btn(self):
        self._color_btn.setStyleSheet(
            f"background-color: {self.config['text_color']}; border: 1px solid #555;"
        )

    def _pick_color(self):
        c = QColorDialog.getColor(QColor(self.config["text_color"]), self)
        if c.isValid():
            self.config["text_color"] = c.name()
            self._refresh_color_btn()
            self.overlay.update_style()

    def _on_opacity_changed(self, v: int):
        self.config["bg_opacity"] = v
        self._opacity_val.setText(str(v))
        self.overlay.update()

    def _on_size_changed(self):
        self.config["window_width"] = self._width_spin.value()
        self.config["window_height"] = self._height_spin.value()
        self.overlay.request_update_style()

    def _refresh_outline_color_btn(self):
        self._outline_color_btn.setStyleSheet(
            f"background-color: {self.config['outline_color']}; border: 1px solid #555;"
        )

    def _pick_outline_color(self):
        c = QColorDialog.getColor(QColor(self.config["outline_color"]), self)
        if c.isValid():
            self.config["outline_color"] = c.name()
            self._refresh_outline_color_btn()
            self.overlay.update_style()

    def _on_outline_toggled(self, checked: bool):
        self.config["outline_enabled"] = checked
        self.overlay.update_style()

    def _on_outline_width_changed(self, v: int):
        self.config["outline_width"] = v
        self.overlay.request_update_style()

    def _on_username_toggled(self, checked: bool):
        self.config["show_username"] = checked
        self.overlay.update_style()

    def _on_emotes_toggled(self, checked: bool):
        self.config["show_emotes"] = checked
        self.overlay.update_style()

    def _on_platform_toggled(self, checked: bool):
        self.config["show_platform"] = checked
        self.overlay.update_style()

    def _on_highlight_toggled(self, checked: bool):
        self.config["highlight_events"] = checked
        self.overlay.update_style()

    def _on_fade_toggled(self, checked: bool):
        self.config["auto_fade"] = checked
        self._fade_spin.setEnabled(checked)
        self.overlay.update_style()

    def _on_fade_seconds_changed(self, v: int):
        self.config["fade_seconds"] = v
        self.overlay.request_update_style()

    def _on_font_changed(self, font: QFont):
        self.config["font_family"] = font.family()
        self.overlay.request_update_style()

    def _on_font_auto_toggled(self, checked: bool):
        self._font_size_spin.setEnabled(not checked)
        self.config["font_size"] = 0 if checked else self._font_size_spin.value()
        self.overlay.update_style()

    def _on_font_size_changed(self, v: int):
        if not self._font_auto_cb.isChecked():
            self.config["font_size"] = v
            self.overlay.request_update_style()

    # ── 位置・操作スロット ────────────────────────────────────────────────────

    def _on_click_through_toggled(self, checked: bool):
        self.overlay.set_click_through(checked)

    def sync_click_through(self, enabled: bool):
        self._ct_cb.blockSignals(True)
        self._ct_cb.setChecked(enabled)
        self._ct_cb.blockSignals(False)

    def _on_xy_changed(self):
        x, y = self._x_spin.value(), self._y_spin.value()
        self.config["position_x"] = x
        self.config["position_y"] = y
        self.overlay.move(x, y)

    def _target_screen_geometry(self):
        screen = QApplication.screenAt(self.overlay.geometry().center())
        if screen is None:
            screen = QApplication.primaryScreen()
        return screen.availableGeometry()

    def _place_corner(self, corner: str):
        area = self._target_screen_geometry()
        pad = 20
        w = self.config["window_width"]
        h = self.config["window_height"]
        x = area.left() + pad if "l" in corner else area.right() - w - pad + 1
        y = area.top() + pad if "t" in corner else area.bottom() - h - pad + 1
        self.config["position_x"] = x
        self.config["position_y"] = y
        self._sync_ui()
        self.overlay.move(x, y)

    def _on_reset(self):
        area = self._target_screen_geometry()
        self.config.update({
            "window_width":  520,
            "window_height": 300,
            "position_x":    area.left() + 20,
            "position_y":    area.bottom() - 320,
            "bg_opacity":    160,
        })
        self._sync_ui()
        self.overlay.update_style()
        self.overlay.move(self.config["position_x"], self.config["position_y"])
        self.overlay.update()

    def _on_hotkeys_toggled(self, checked: bool):
        self.config["hotkeys_enabled"] = checked
        self.hotkeys_toggled.emit(checked)

    # ── 通知音・OBSスロット ───────────────────────────────────────────────────

    def _on_sound_toggled(self, checked: bool):
        self.config["sound_enabled"] = checked

    def _on_sound_volume_changed(self, v: int):
        self.config["sound_volume"] = v
        self._sound_val.setText(f"{v}%")

    def _on_obs_toggled(self, checked: bool):
        self.config["obs_enabled"] = checked
        self._copy_obs_btn.setEnabled(checked)
        self.obs_toggled.emit(checked)

    def _copy_obs_url(self):
        url = self._get_obs_url() if self._get_obs_url else f"http://127.0.0.1:{self.config['obs_port']}/"
        QApplication.clipboard().setText(url)
        self._copy_obs_btn.setText("コピーしました")
        QTimer.singleShot(1500, lambda: self._copy_obs_btn.setText("OBS用URLをコピー"))

    def update_obs_tooltip(self, url: str):
        self._copy_obs_btn.setToolTip(f"OBSのブラウザソースに貼り付け: {url}")

    # ── 同期・クローズ ────────────────────────────────────────────────────────

    def _sync_ui(self):
        widgets = [
            self._x_spin, self._y_spin,
            self._width_spin, self._height_spin,
            self._opacity_slider, self._ct_cb,
        ]
        for w in widgets:
            w.blockSignals(True)

        self._x_spin.setValue(self.config["position_x"])
        self._y_spin.setValue(self.config["position_y"])
        self._width_spin.setValue(self.config["window_width"])
        self._height_spin.setValue(self.config["window_height"])
        self._opacity_slider.setValue(self.config["bg_opacity"])
        self._opacity_val.setText(str(self.config["bg_opacity"]))
        self._ct_cb.setChecked(self.config["click_through"])

        for w in widgets:
            w.blockSignals(False)

    def _on_overlay_moved(self, x: int, y: int):
        self._x_spin.blockSignals(True)
        self._y_spin.blockSignals(True)
        self._x_spin.setValue(x)
        self._y_spin.setValue(y)
        self._x_spin.blockSignals(False)
        self._y_spin.blockSignals(False)

    def set_close_hides(self, enabled: bool):
        self._close_hides = enabled

    def closeEvent(self, event):
        cfg.save(self.config)
        if self._close_hides:
            event.ignore()
            self.hide()
        else:
            QApplication.quit()
