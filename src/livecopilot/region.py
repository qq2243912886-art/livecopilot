"""Full-screen region selector used by the screenshot solver (Ctrl+Shift+C)."""
from __future__ import annotations

import sys

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from . import win_native


def pixmap_to_png_bytes(pix: QPixmap) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pix.save(buf, "PNG")
    buf.close()
    return bytes(ba)


def _compose_virtual_desktop() -> tuple[QPixmap, QRect]:
    """Grab every screen and compose them on one canvas (logical coords)."""
    app = QApplication.instance()
    screens = app.screens() if app is not None else []
    if not screens:
        return QPixmap(), QRect()

    vgeom = QRect()
    for s in screens:
        vgeom = vgeom.united(s.geometry())
    canvas = QPixmap(vgeom.size())
    canvas.fill(QColor("#000000"))
    painter = QPainter(canvas)
    for s in screens:
        shot = s.grabWindow(0)
        target = QRect(
            s.geometry().topLeft() - vgeom.topLeft(),
            s.geometry().size(),
        )
        painter.drawPixmap(target, shot)
    painter.end()
    return canvas, vgeom


class RegionSelector(QWidget):
    """Fullscreen dimmed overlay; drag a rectangle to capture it."""

    selected = Signal(QPixmap)
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self._bg = QPixmap()
        self._origin = QPoint(0, 0)
        self._start: QPoint | None = None
        self._current: QPoint | None = None
        self._done = False

    # ------------------------------------------------------------------
    def start(self) -> None:
        """Grab the desktop *before* showing ourselves, then show fullscreen."""
        self._bg, vgeom = _compose_virtual_desktop()
        if self._bg.isNull():
            self.cancelled.emit()
            return
        self._origin = vgeom.topLeft()
        self.setGeometry(vgeom)
        self._start = None
        self._current = None
        self._done = False
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if sys.platform == "win32":
            try:
                win_native.set_display_affinity(int(self.winId()), True)
            except Exception:
                pass

    # ------------------------------------------------------------------
    def _selection_rect(self) -> QRect:
        if self._start is None or self._current is None:
            return QRect()
        return QRect(self._start, self._current).normalized()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._bg)
        # dim everything
        painter.fillRect(self.rect(), QColor(0, 0, 0, 120))
        rect = self._selection_rect()
        if rect.width() > 1 and rect.height() > 1:
            # un-dim the selection
            painter.drawPixmap(rect, self._bg, rect)
            pen = QPen(QColor("#3b82f6"), 2)
            painter.setPen(pen)
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
            label = f"{rect.width()} × {rect.height()}"
            painter.setPen(QColor("#ffffff"))
            ty = rect.top() - 8 if rect.top() > 20 else rect.bottom() + 18
            painter.drawText(rect.left() + 2, ty, label)
        else:
            painter.setPen(QColor("#e8eef6"))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "拖动鼠标框选题目区域 · Esc / 右键取消",
            )
        painter.end()

    # ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.position().toPoint()
            self._current = self._start
            self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._start is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._start is None:
            return
        self._current = event.position().toPoint()
        rect = self._selection_rect()
        self._done = True
        if rect.width() < 8 or rect.height() < 8:
            self._cancel()
            return
        crop = self._bg.copy(rect)
        self.hide()
        self.close()
        self.selected.emit(crop)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()

    def _cancel(self) -> None:
        if self._done:
            return
        self._done = True
        self.hide()
        self.close()
        self.cancelled.emit()
