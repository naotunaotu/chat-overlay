import ctypes
import ctypes.wintypes
import sys
from typing import Callable

from PyQt6.QtCore import QAbstractNativeEventFilter
from PyQt6.QtWidgets import QApplication

_WM_HOTKEY = 0x0312
_MOD_ALT = 0x0001
_MOD_SHIFT = 0x0004
_MOD_NOREPEAT = 0x4000

_ID_TOGGLE_VISIBILITY = 101
_ID_TOGGLE_LOCK = 102


class GlobalHotkeys(QAbstractNativeEventFilter):
    """Win32 global shortcuts:
      Alt+Shift+H -> toggle overlay show/hide
      Alt+Shift+L -> toggle click-through lock
    """

    def __init__(
        self,
        on_toggle_visibility: Callable[[], None],
        on_toggle_lock: Callable[[], None],
    ):
        super().__init__()
        self._on_toggle_visibility = on_toggle_visibility
        self._on_toggle_lock = on_toggle_lock
        self._registered = False
        self._installed = False

    def set_enabled(self, enabled: bool) -> None:
        if sys.platform != "win32":
            return
        if enabled and not self._registered:
            app = QApplication.instance()
            if app and not self._installed:
                app.installNativeEventFilter(self)
                self._installed = True
            mods = _MOD_ALT | _MOD_SHIFT | _MOD_NOREPEAT
            ok1 = ctypes.windll.user32.RegisterHotKey(None, _ID_TOGGLE_VISIBILITY, mods, ord("H"))
            ok2 = ctypes.windll.user32.RegisterHotKey(None, _ID_TOGGLE_LOCK, mods, ord("L"))
            self._registered = bool(ok1 or ok2)
        elif not enabled and self._registered:
            self.unregister()

    def unregister(self) -> None:
        if sys.platform != "win32" or not self._registered:
            return
        ctypes.windll.user32.UnregisterHotKey(None, _ID_TOGGLE_VISIBILITY)
        ctypes.windll.user32.UnregisterHotKey(None, _ID_TOGGLE_LOCK)
        self._registered = False

    def nativeEventFilter(self, eventType, message):
        if sys.platform == "win32" and self._registered and eventType == b"windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY:
                if msg.wParam == _ID_TOGGLE_VISIBILITY:
                    self._on_toggle_visibility()
                    return True, 0
                if msg.wParam == _ID_TOGGLE_LOCK:
                    self._on_toggle_lock()
                    return True, 0
        return False, 0
