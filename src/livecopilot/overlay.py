"""Always-on-top translucent answer overlay, excluded from screen capture."""
from __future__ import annotations

import sys
from typing import Callable, Optional

from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizeGrip,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import win_native
from .config import UISettings

_STATE_COLORS = {
    "listening": "#38d39f",
    "answering": "#5b9cff",
    "capturing": "#f0b429",
    "paused": "#8a94a6",
    "error": "#ff5d5d",
    "idle": "#5c6675",
}

_STATE_LABELS = {
    "listening": "监听中",
    "answering": "生成中",
    "capturing": "截屏解题",
    "paused": "已暂停",
    "error": "错误",
    "idle": "空闲",
}


class OverlayWindow(QWidget):
    def __init__(self, ui: UISettings, on_moved: Optional[Callable[[int, int], None]] = None):
        super().__init__()
        self.ui = ui
        self._on_moved = on_moved
        self._drag_pos: Optional[QPoint] = None
        self._header_h = 30
        self._answer_text = ""
        self._answer_prefix = ""
        self._last_question = ""
        self._footer_default = (
            "Ctrl+Enter 立即回答 · Ctrl+Shift+C 截图解题 · Ctrl+Shift+A 自动回答 · "
            "Ctrl+Shift+P 暂停 · Ctrl+Shift+I 简历/JD · Ctrl+Shift+Q 结束"
        )
        self._setup_window()
        self._build_ui()
        self._restore_geometry()

    # ------------------------------------------------------------------
    def _setup_window(self) -> None:
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWindowTitle("LiveCopilot")

    def _build_ui(self) -> None:
        alpha = int(max(0.3, min(1.0, self.ui.opacity)) * 255)
        self.setStyleSheet(
            f"""
            #panel {{
                background-color: rgba(13, 17, 23, {alpha});
                border: 1px solid rgba(120, 150, 200, 0.30);
                border-radius: 12px;
                font-family: "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC",
                             "Noto Sans CJK SC", "WenQuanYi Micro Hei", sans-serif;
            }}
            #status {{ color: #cfd8e3; font-size: 12px; }}
            #mode {{ color: #8a94a6; font-size: 11px; }}
            #question {{ color: #9fb3c8; font-size: 12px; }}
            #answer {{
                color: #e8eef6;
                font-size: {max(10, int(self.ui.font_size))}px;
                background: transparent;
                border: none;
            }}
            #footer {{ color: #6b7687; font-size: 10px; }}
            """
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._panel = QWidget(self)
        self._panel.setObjectName("panel")
        outer.addWidget(self._panel)

        lay = QVBoxLayout(self._panel)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(6)

        # header row
        header = QHBoxLayout()
        header.setSpacing(8)
        self._dot = QLabel("●")
        self._dot.setStyleSheet("color: #38d39f; font-size: 12px;")
        self._status = QLabel(_STATE_LABELS["idle"])
        self._status.setObjectName("status")
        self._mode = QLabel("自动回答: 开")
        self._mode.setObjectName("mode")
        title = QLabel("LiveCopilot")
        title.setStyleSheet("color: #4c5a6e; font-size: 10px;")
        header.addWidget(self._dot)
        header.addWidget(self._status)
        header.addStretch(1)
        header.addWidget(title)
        header.addWidget(self._mode)
        lay.addLayout(header)

        # last question / live partial
        self._question = QLabel("")
        self._question.setObjectName("question")
        self._question.setWordWrap(True)
        self._question.setMaximumHeight(64)
        self._question.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._question.setVisible(False)
        lay.addWidget(self._question)

        # streaming answer
        self.answer = QTextEdit()
        self.answer.setObjectName("answer")
        self.answer.setReadOnly(True)
        self.answer.setFrameShape(QFrame.Shape.NoFrame)
        self.answer.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.answer.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.answer.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        f = QFont()
        f.setPointSize(max(9, int(self.ui.font_size - 2)))
        self.answer.setFont(f)
        lay.addWidget(self.answer, 1)

        # footer (hints + flash)
        footer_row = QHBoxLayout()
        self._footer = QLabel(self._footer_default)
        self._footer.setObjectName("footer")
        self._footer.setWordWrap(True)
        footer_row.addWidget(self._footer, 1)
        grip = QSizeGrip(self._panel)
        grip.setFixedSize(12, 12)
        footer_row.addWidget(grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        lay.addLayout(footer_row)

    # ------------------------------------------------------------------
    def _restore_geometry(self) -> None:
        screen = QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else None
        w = max(320, int(self.ui.width))
        h = max(180, int(self.ui.height))
        if self.ui.x is not None and self.ui.y is not None and self.ui.x >= 0 and self.ui.y >= 0:
            x, y = int(self.ui.x), int(self.ui.y)
            if geo:
                x = min(max(x, geo.left()), max(geo.left(), geo.right() - w))
                y = min(max(y, geo.top()), max(geo.top(), geo.bottom() - h))
            self.setGeometry(x, y, w, h)
        elif geo:
            self.setGeometry(geo.right() - w - 24, geo.top() + 80, w, h)
        else:
            self.resize(w, h)

    # ------------------------------------------------------------------
    # Stealth
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        QTimer.singleShot(0, self.apply_stealth)

    def apply_stealth(self) -> None:
        """Exclude this window from screen capture (Windows 10 2004+)."""
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
        except Exception:
            return
        ok, affinity = win_native.apply_stealth(hwnd)
        if not ok:
            # Retry once after the window is fully mapped.
            QTimer.singleShot(250, self.apply_stealth)

    def set_click_through(self, enabled: bool) -> bool:
        if sys.platform != "win32":
            return False
        try:
            return win_native.set_click_through(int(self.winId()), enabled)
        except Exception:
            return False

    # ------------------------------------------------------------------
    # UI updates (called on the GUI thread through signals)
    # ------------------------------------------------------------------
    def set_state(self, state: str, extra: str = "") -> None:
        color = _STATE_COLORS.get(state, "#5c6675")
        label = _STATE_LABELS.get(state, state)
        self._dot.setStyleSheet(f"color: {color}; font-size: 12px;")
        self._status.setText(label + (f" · {extra}" if extra else ""))

    def set_mode_text(self, text: str) -> None:
        self._mode.setText(text)

    def set_partial(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            if self._last_question:
                self._question.setText("Q: " + self._last_question)
                self._question.setVisible(True)
            else:
                self._question.setVisible(False)
            return
        self._question.setText("🎙 " + text)
        self._question.setVisible(True)

    def set_question(self, text: str) -> None:
        self._last_question = (text or "").strip()
        if self._last_question:
            self._question.setText("Q: " + self._last_question)
            self._question.setVisible(True)
        else:
            self._question.setVisible(False)

    def begin_answer(self, header: str = "") -> None:
        self._answer_prefix = header or ""
        self._answer_text = ""
        self.answer.setPlainText(self._answer_prefix)
        self.answer.setVisible(True)

    def append_answer(self, delta: str) -> None:
        if not delta:
            return
        self._answer_text += delta
        self.answer.setPlainText(self._answer_prefix + self._answer_text)
        bar = self.answer.verticalScrollBar()
        bar.setValue(bar.maximum())

    def set_answer(self, text: str) -> None:
        self._answer_prefix = ""
        self._answer_text = text or ""
        self.answer.setPlainText(self._answer_text)
        bar = self.answer.verticalScrollBar()
        bar.setValue(bar.maximum())

    def scroll_answer(self, delta: int) -> None:
        bar = self.answer.verticalScrollBar()
        bar.setValue(max(0, min(bar.maximum(), bar.value() + delta)))

    def flash(self, text: str, ms: int = 2000) -> None:
        self._footer.setText(text)
        QTimer.singleShot(ms, lambda: self._footer.setText(self._footer_default))

    def set_footer_default(self, text: str) -> None:
        self._footer_default = text

    # ------------------------------------------------------------------
    # Dragging by the header
    # ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= self._header_h:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None:
            self._drag_pos = None
            if self._on_moved:
                self._on_moved(self.x(), self.y())
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    # ------------------------------------------------------------------
    def remember_geometry(self) -> None:
        self.ui.x = self.x()
        self.ui.y = self.y()
        self.ui.width = self.width()
        self.ui.height = self.height()
