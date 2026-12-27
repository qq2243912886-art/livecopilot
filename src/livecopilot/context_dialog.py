"""Resume / JD / custom-instruction editor (Ctrl+Shift+I)."""
from __future__ import annotations

from typing import Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .config import ContextSettings


class ContextDialog(QDialog):
    def __init__(self, ctx: ContextSettings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("LiveCopilot · 简历 / JD / 自定义提示词")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.resize(720, 640)
        self.setStyleSheet(
            """
            QDialog { background: #0f141c; color: #e8eef6; }
            QLabel { color: #9fb3c8; font-size: 12px; }
            QPlainTextEdit, QLineEdit {
                background: #161d28; color: #e8eef6; border: 1px solid #2b3647;
                border-radius: 6px; padding: 6px; font-size: 13px;
            }
            QPushButton {
                background: #2557c7; color: white; border: none; border-radius: 6px;
                padding: 7px 18px; font-size: 13px;
            }
            QPushButton#cancel { background: #2b3647; }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        layout.addWidget(QLabel("候选人简历（回答会优先引用这里的真实经历；纯文本粘贴即可）"))
        self.resume = QPlainTextEdit()
        self.resume.setPlaceholderText("粘贴简历内容：教育背景、项目经历、技术栈、量化结果……")
        self.resume.setPlainText(ctx.resume_text or "")
        layout.addWidget(self.resume, 3)

        layout.addWidget(QLabel("目标岗位 JD（可选，用于贴合岗位要求）"))
        self.jd = QPlainTextEdit()
        self.jd.setPlaceholderText("粘贴岗位 JD 或职位描述")
        self.jd.setPlainText(ctx.jd_text or "")
        layout.addWidget(self.jd, 2)

        row = QHBoxLayout()
        row.addWidget(QLabel("自定义提示词（可选）"))
        self.custom = QLineEdit()
        self.custom.setPlaceholderText("例如：回答控制在 150 字内 / 先给结论")
        self.custom.setText(ctx.custom_prompt or "")
        row.addWidget(self.custom, 1)
        layout.addLayout(row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存并关闭")
        save.clicked.connect(self.accept)
        save.setDefault(True)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def values(self) -> Tuple[str, str, str]:
        return (
            self.resume.toPlainText().strip(),
            self.jd.toPlainText().strip(),
            self.custom.text().strip(),
        )
