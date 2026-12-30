import math
import time

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPixmap, QTextDocument
from PyQt6.QtWidgets import QWidget

_OUTLINE_DIRS = [
    (-1, 0), (1, 0), (0, -1), (0, 1),
    (-1, -1), (1, -1), (-1, 1), (1, 1),
]

_DOC_MARGIN = 2
_HL_PAD_X = 6
_HL_PAD_Y = 2


class CommentLabel(QWidget):
    """A single chat comment, pre-rendered to a cached QPixmap."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._pixmap = QPixmap()
        self._opacity = 1.0
        self.created_at = time.monotonic()
        self.is_highlight = False

    def set_opacity(self, opacity: float) -> None:
        clamped = max(0.0, min(1.0, opacity))
        if abs(clamped - self._opacity) >= 0.015 or (clamped in (0.0, 1.0) and clamped != self._opacity):
            self._opacity = clamped
            self.update()

    def set_content(
        self,
        main_html: str,
        outline_html: str,
        font: QFont,
        wrap_width: int | None,
        outline_width: int,
        highlight: bool = False,
    ) -> None:
        pad_x = _HL_PAD_X if highlight else 0
        pad_y = _HL_PAD_Y if highlight else 0

        main_doc = QTextDocument()
        main_doc.setDefaultFont(font)
        main_doc.setDocumentMargin(_DOC_MARGIN)
        main_doc.setHtml(main_html)

        outline_doc = QTextDocument()
        outline_doc.setDefaultFont(font)
        outline_doc.setDocumentMargin(_DOC_MARGIN)
        outline_doc.setHtml(outline_html)

        if wrap_width is not None:
            inner_wrap = max(40, wrap_width - pad_x * 2)
            main_doc.setTextWidth(inner_wrap)
            outline_doc.setTextWidth(inner_wrap)
            content_w = inner_wrap
        else:
            main_doc.setTextWidth(-1)
            outline_doc.setTextWidth(-1)
            content_w = math.ceil(max(main_doc.idealWidth(), outline_doc.idealWidth()))

        content_h = math.ceil(max(main_doc.size().height(), outline_doc.size().height()))

        total_w = max(1, content_w + (outline_width + pad_x) * 2)
        total_h = max(1, content_h + (outline_width + pad_y) * 2)

        dpr = self.devicePixelRatioF() or 1.0
        pixmap = QPixmap(max(1, int(total_w * dpr)), max(1, int(total_h * dpr)))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        if highlight:
            bg_rect = QRectF(outline_width, outline_width, total_w - outline_width * 2, total_h - outline_width * 2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 175, 0, 75))
            painter.drawRoundedRect(bg_rect, 4.0, 4.0)
            bar_rect = QRectF(outline_width, outline_width + 2, 3.0, max(2.0, bg_rect.height() - 4))
            painter.setBrush(QColor("#FFB400"))
            painter.drawRoundedRect(bar_rect, 1.5, 1.5)

        ox = outline_width + pad_x
        oy = outline_width + pad_y

        if outline_width > 0:
            for dx, dy in _OUTLINE_DIRS:
                for radius in range(1, outline_width + 1):
                    painter.save()
                    painter.translate(ox + dx * radius, oy + dy * radius)
                    outline_doc.drawContents(painter)
                    painter.restore()

        painter.save()
        painter.translate(ox, oy)
        main_doc.drawContents(painter)
        painter.restore()
        painter.end()

        self._pixmap = pixmap
        self.setFixedSize(total_w, total_h)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        if self._opacity < 1.0:
            painter.setOpacity(self._opacity)
        painter.drawPixmap(0, 0, self._pixmap)
