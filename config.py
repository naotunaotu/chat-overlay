import json
import os
import sys


def get_app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


_CONFIG_FILE = os.path.join(get_app_dir(), "config.json")

_DEFAULTS = {
    "text_color": "#ffffff",
    "bg_color": "#000000",
    "bg_opacity": 160,
    "position_x": 100,
    "position_y": 700,
    "click_through": True,
    "show_username": True,
    "window_width": 520,
    "window_height": 300,
    "last_channel": "",
    "last_channel2": "",
    "auto_connect": True,
    "outline_enabled": True,
    "outline_color": "#000000",
    "outline_width": 2,
    "show_emotes": True,
    "show_platform": True,
    "highlight_events": True,
    "auto_fade": True,
    "fade_seconds": 20,
    "font_family": "",
    "font_size": 0,   # 0 = auto (window height / 20)
    "sound_enabled": False,
    "sound_volume": 40,
    "hotkeys_enabled": True,
    "obs_enabled": True,
    "obs_port": 19510,
}


def load() -> dict:
    if os.path.exists(_CONFIG_FILE):
        try:
            with open(_CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {k: data.get(k, v) for k, v in _DEFAULTS.items()}
        except Exception:
            pass
    return _DEFAULTS.copy()


def save(config: dict) -> None:
    with open(_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)
