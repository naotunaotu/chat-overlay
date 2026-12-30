from dataclasses import dataclass, field
import re

_DEFAULT_COLORS = [
    "#FF4545", "#4D8BFF", "#3CBB4C", "#CC5C5C", "#FF7F50",
    "#9ACD32", "#FF4500", "#4EB380", "#DAA520", "#D2691E",
    "#5F9EA0", "#1E90FF", "#FF69B4", "#9A5CE6", "#31D68B",
]
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}\Z")


def default_color(seed: str) -> str:
    """Deterministic fallback name color (readable on dark backgrounds)."""
    if not seed:
        return _DEFAULT_COLORS[0]
    idx = (ord(seed[0]) + ord(seed[-1])) % len(_DEFAULT_COLORS)
    return _DEFAULT_COLORS[idx]


def sanitize_color(color: str | None, fallback_seed: str = "") -> str:
    if color and _HEX_COLOR_RE.match(color):
        return color
    return default_color(fallback_seed)


@dataclass
class ChatMessage:
    username: str
    login: str
    color: str
    message: str
    # (start, end, local_image_path) with inclusive code-point offsets into message
    emotes: list[tuple[int, int, str]] = field(default_factory=list)
    is_action: bool = False      # /me message
    platform: str = ""           # "twitch" | "youtube" | ""
    is_highlight: bool = False   # Super Chat, Bits, Sub, Gift, Raid, Membership
