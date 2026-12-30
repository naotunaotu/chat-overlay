import math
import os
import struct
import sys
import time
import wave

import config as cfg

_SAMPLE_RATE = 44100
_COOLDOWN_S = 0.35


def _build_chime_wav(path: str, volume_pct: int) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    amp = max(0.0, min(1.0, volume_pct / 100.0)) * 0.35
    duration = 0.085
    n_samples = int(_SAMPLE_RATE * duration)
    frames = bytearray()

    for i in range(n_samples):
        t = i / _SAMPLE_RATE
        # Soft attack (4ms) + exponential decay so there is no click
        attack = min(1.0, t / 0.004)
        decay = math.exp(-t * 36.0)
        env = amp * attack * decay
        sample = env * (
            0.75 * math.sin(2.0 * math.pi * 880.0 * t)
            + 0.25 * math.sin(2.0 * math.pi * 1320.0 * t)
        )
        val = max(-32767, min(32767, int(sample * 32767)))
        frames += struct.pack("<h", val)

    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(_SAMPLE_RATE)
        wf.writeframes(bytes(frames))


class SoundNotifier:
    def __init__(self, config: dict):
        self.config = config
        self._wav_path = os.path.join(cfg.get_app_dir(), "emote_cache", "_notify.wav")
        self._rendered_vol: int | None = None
        self._last_played = 0.0

    def notify(self) -> None:
        if not self.config.get("sound_enabled", False):
            return
        now = time.monotonic()
        if now - self._last_played < _COOLDOWN_S:
            return
        self._last_played = now
        self._play()

    def play_test(self) -> None:
        self._play()

    def _play(self) -> None:
        if sys.platform != "win32":
            return
        vol = max(1, min(100, int(self.config.get("sound_volume", 40))))
        if self._rendered_vol != vol or not os.path.exists(self._wav_path):
            try:
                _build_chime_wav(self._wav_path, vol)
                self._rendered_vol = vol
            except Exception:
                return
        try:
            import winsound
            winsound.PlaySound(
                self._wav_path,
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
        except Exception:
            pass
