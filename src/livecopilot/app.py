"""Application controller: wires audio → ASR → detector → LLM → overlay."""
from __future__ import annotations

import sys
import threading
import time
from typing import List, Optional, Tuple

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QDialog

from .asr import MockASR, StreamingASR, create_asr
from .audio import MicCapture, SystemLoopbackCapture
from .config import (
    DEFAULT_HOTKEYS,
    Settings,
    load_settings,
    save_settings,
)
from .context_dialog import ContextDialog
from .demo import DEMO_RESUME, DEMO_SCRIPT, FakeLLM
from .detect import QuestionDetector
from .hotkeys import HotkeyManager
from .llm import LLMClient
from .overlay import OverlayWindow
from .prompts import AnswerContext, is_skip_answer
from .region import RegionSelector, pixmap_to_png_bytes


class Controller(QObject):
    # --- thread-safe signals (emitted from ASR / LLM / hotkey threads) ---
    sig_partial = Signal(str, str)        # speaker, text
    sig_final = Signal(str, str)          # speaker, text
    sig_status = Signal(str)              # ASR status line
    sig_answer_begin = Signal(int, str)   # generation, header
    sig_answer_delta = Signal(int, str)   # generation, text chunk
    sig_answer_done = Signal(int, str)    # generation, full text
    sig_answer_error = Signal(int, str)   # generation, error message
    sig_state = Signal(str, str)          # state, extra
    sig_flash = Signal(str)               # transient footer message
    sig_question = Signal(str)            # settled question to display
    sig_hotkey = Signal(str)              # hotkey name

    def __init__(self, settings: Settings, *, config_path: Optional[str] = None, mock: bool = False, demo: bool = False):
        super().__init__()
        self.settings = settings
        self.config_path = config_path
        self.mock = mock or demo or settings.asr.provider == "mock"
        self.demo = demo
        self._closed = False
        self._session_started = False

        # runtime state (GUI thread)
        self.paused = False
        self.auto_answer = bool(settings.detection.auto_answer)
        self.transcript_lines: List[str] = []
        self.qa_history: List[Tuple[str, str]] = []
        self.current_question = ""
        self.current_answer = ""
        self._answer_kind = "qa"  # qa | screenshot
        self._answer_gen = 0
        self._cancel: Optional[threading.Event] = None
        self._click_through = False
        self._last_question_answered = ""

        # components
        self.detector = QuestionDetector(
            settle_ms=settings.detection.settle_ms,
            min_chars=settings.detection.min_chars,
            max_question_chars=settings.detection.max_question_chars,
        )
        self.llm = FakeLLM() if self.demo else LLMClient(settings.llm)
        self.overlay = OverlayWindow(settings.ui, on_moved=self._on_overlay_moved)
        self.hotkeys = HotkeyManager()
        self._asr_interviewer: Optional[StreamingASR] = None
        self._asr_candidate: Optional[StreamingASR] = None
        self._all_asr: List[StreamingASR] = []
        self._captures: list = []
        self._selector: Optional[RegionSelector] = None
        self._timer: Optional[QTimer] = None

        self._wire_signals()

    # ------------------------------------------------------------------
    # Wiring
    # ------------------------------------------------------------------
    def _wire_signals(self) -> None:
        self.sig_partial.connect(self._disp_partial)
        self.sig_final.connect(self._disp_final)
        self.sig_status.connect(self._disp_status)
        self.sig_answer_begin.connect(self._disp_answer_begin)
        self.sig_answer_delta.connect(self._disp_answer_delta)
        self.sig_answer_done.connect(self._disp_answer_done)
        self.sig_answer_error.connect(self._disp_answer_error)
        self.sig_state.connect(self._disp_state)
        self.sig_flash.connect(self._disp_flash)
        self.sig_question.connect(self.overlay.set_question)
        self.sig_hotkey.connect(self._on_hotkey)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self.demo:
            if not self.settings.context.resume_text:
                self.settings.context.resume_text = DEMO_RESUME
            self.overlay.set_mode_text("演示模式（Mock）")
        self.overlay.show()
        QApplication.processEvents()
        self._register_hotkeys()
        self._start_session()
        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        self._disp_state("listening" if not self.mock else "listening")
        self.overlay.set_mode_text(f"自动回答: {'开' if self.auto_answer else '关'}")
        if self.demo:
            self.sig_flash.emit("演示模式：Mock ASR + 本地假回答（无需 API Key）")
        else:
            self.sig_flash.emit("已启动 · Ctrl+Shift+I 填写简历 · Ctrl+Shift+C 截图解题")

    def quit(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.overlay.remember_geometry()
            save_settings(self.settings, self.config_path)
        except Exception:
            pass
        if self._cancel is not None:
            self._cancel.set()
        try:
            self.overlay.hide()
        except Exception:
            pass
        for asr in self._all_asr:
            try:
                asr.stop()
            except Exception:
                pass
        for cap in self._captures:
            try:
                cap.stop()
            except Exception:
                pass
        try:
            self.hotkeys.stop()
        except Exception:
            pass
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def summary(self) -> dict:
        return {
            "transcript_lines": len(self.transcript_lines),
            "qa_answers": len(self.qa_history),
            "qa_questions": [q[:24] for q, _ in self.qa_history],
            "answer_len": len(self.current_answer),
            "current_question": self.current_question,
        }

    # ------------------------------------------------------------------
    # Session: audio + ASR
    # ------------------------------------------------------------------
    def _on_asr_status(self, text: str) -> None:
        self.sig_status.emit(text)

    def _start_session(self) -> None:
        if self._session_started:
            return
        self._session_started = True
        provider = (self.settings.asr.provider or "dashscope").lower()

        if provider == "mock" or self.demo:
            script = DEMO_SCRIPT if self.demo else []
            asr = MockASR(
                self.settings.asr,
                script=script,
                on_partial=lambda t: self.sig_partial.emit("面试官", t),
                on_final=lambda t: self.sig_final.emit("面试官", t),
                on_status=self._on_asr_status,
                speaker="面试官",
            )
            self._asr_interviewer = asr
            self._all_asr.append(asr)
            asr.start()
            return

        if not self.settings.asr.api_key:
            self._disp_state("error")
            self.sig_flash.emit("缺少 ASR API Key：请在 config.json / 环境变量中配置")
            return

        try:
            asr = create_asr(
                self.settings.asr,
                on_partial=lambda t: self.sig_partial.emit("面试官", t),
                on_final=lambda t: self.sig_final.emit("面试官", t),
                on_status=self._on_asr_status,
                speaker="面试官",
            )
        except Exception as exc:
            self._disp_state("error")
            self.sig_flash.emit(f"ASR 初始化失败: {exc}")
            return
        self._asr_interviewer = asr
        self._all_asr.append(asr)
        asr.start()

        loopback = SystemLoopbackCapture(
            self._feed_interviewer,
            on_status=lambda s: self.sig_status.emit(s),
        )
        self._captures.append(loopback)
        loopback.start()

        if self.settings.capture_mic:
            try:
                asr2 = create_asr(
                    self.settings.asr,
                    on_partial=lambda t: self.sig_partial.emit("候选人", t),
                    on_final=lambda t: self.sig_final.emit("候选人", t),
                    on_status=lambda s: self.sig_status.emit("候选人 ASR: " + s),
                    speaker="候选人",
                )
                self._asr_candidate = asr2
                self._all_asr.append(asr2)
                asr2.start()
                mic = MicCapture(self._feed_candidate, on_status=lambda s: self.sig_status.emit(s))
                self._captures.append(mic)
                mic.start()
            except Exception as exc:
                self.sig_flash.emit(f"麦克风通道启动失败: {exc}")

    def _feed_interviewer(self, pcm: bytes) -> None:
        if self.paused or self._closed:
            return
        if self._asr_interviewer is not None:
            self._asr_interviewer.feed(pcm)

    def _feed_candidate(self, pcm: bytes) -> None:
        if self.paused or self._closed:
            return
        if self._asr_candidate is not None:
            self._asr_candidate.feed(pcm)

    # ------------------------------------------------------------------
    # Display handlers (GUI thread)
    # ------------------------------------------------------------------
    def _disp_partial(self, speaker: str, text: str) -> None:
        if speaker != "面试官":
            return
        if not self.settings.ui.show_partial:
            return
        self.overlay.set_partial(text)

    def _disp_final(self, speaker: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.overlay.set_partial("")
        self.transcript_lines.append(f"{speaker}: {text}")
        if len(self.transcript_lines) > 120:
            self.transcript_lines = self.transcript_lines[-80:]
        if speaker == "面试官" and not self.paused:
            self.detector.observe(text, time.monotonic())

    def _disp_status(self, text: str) -> None:
        self.sig_flash.emit(str(text)[:110])
        low = str(text).lower()
        if "失败" in low or "error" in low:
            self._disp_state("error")

    def _disp_state(self, state: str, extra: str = "") -> None:
        self.overlay.set_state(state, extra)

    def _disp_flash(self, text: str) -> None:
        # flash() has its own default duration; ignore when overlay hidden.
        try:
            self.overlay.flash(text)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Question polling / answer generation
    # ------------------------------------------------------------------
    def _poll(self) -> None:
        if self._closed:
            return
        q = self.detector.poll(time.monotonic())
        if q and self.auto_answer and not self.paused:
            self._trigger_answer(q, kind="qa")

    def _new_generation(self) -> Tuple[int, threading.Event]:
        if self._cancel is not None:
            self._cancel.set()
        self._answer_gen += 1
        self._cancel = threading.Event()
        return self._answer_gen, self._cancel

    def _trigger_answer(self, question: str, *, kind: str = "qa", retry: bool = False) -> None:
        question = (question or "").strip()
        if not question:
            self.sig_flash.emit("没有识别到可回答的问题")
            return
        if kind == "qa":
            self.detector.reset()
            self.current_question = question
            self._last_question_answered = question
        self._answer_kind = kind
        gen, cancel = self._new_generation()

        header = "【重新回答】\n" if retry else "【回答】\n"
        self.sig_answer_begin.emit(gen, header)
        self.sig_question.emit(question)

        transcript_snapshot = "\n".join(self.transcript_lines[-40:])
        qa_snapshot = list(self.qa_history[-6:])
        worker = threading.Thread(
            target=self._answer_worker,
            args=(gen, cancel, question, transcript_snapshot, qa_snapshot, retry),
            name="llm-answer",
            daemon=True,
        )
        worker.start()

    def _answer_worker(
        self,
        gen: int,
        cancel: threading.Event,
        question: str,
        transcript_snapshot: str,
        qa_snapshot: List[Tuple[str, str]],
        retry: bool,
    ) -> None:
        ctx = AnswerContext(
            question=question,
            resume_text=self.settings.context.resume_text,
            jd_text=self.settings.context.jd_text,
            interview_transcript=transcript_snapshot,
            qa_history=qa_snapshot,
            language_mode="auto",
            custom_prompt=self.settings.context.custom_prompt,
            retry=retry,
            candidate_name=self.settings.context.candidate_name,
        )
        full = ""
        try:
            for delta in self.llm.stream_answer(ctx, cancel_event=cancel):
                if cancel.is_set():
                    return
                full += delta
                self.sig_answer_delta.emit(gen, delta)
            if cancel.is_set():
                return
            self.sig_answer_done.emit(gen, full)
        except Exception as exc:  # noqa: BLE001
            if not cancel.is_set():
                self.sig_answer_error.emit(gen, str(exc))

    # ------------------------------------------------------------------
    # Answer signal handlers
    # ------------------------------------------------------------------
    def _disp_answer_begin(self, gen: int, header: str) -> None:
        if gen != self._answer_gen:
            return
        self.current_answer = ""
        self.overlay.begin_answer(header)
        self.overlay.set_state("answering")

    def _disp_answer_delta(self, gen: int, delta: str) -> None:
        if gen != self._answer_gen:
            return
        self.current_answer += delta
        self.overlay.append_answer(delta)

    def _disp_answer_done(self, gen: int, full: str) -> None:
        if gen != self._answer_gen:
            return
        full = (full or "").strip()
        self.overlay.set_state("listening")
        if not full or is_skip_answer(full) or full.startswith("[[SKIP"):
            self.overlay.set_answer("")
            self.overlay.set_question("")
            self.sig_flash.emit("识别为流程/设备闲聊，未作答")
            return
        self.current_answer = full
        self.overlay.set_answer(full)
        if self._answer_kind == "qa" and self.current_question:
            self.qa_history.append((self.current_question, full))
            self.qa_history = self.qa_history[-8:]

    def _disp_answer_error(self, gen: int, message: str) -> None:
        if gen != self._answer_gen:
            return
        self.overlay.set_state("error")
        short = (message or "未知错误").strip()
        self.overlay.set_answer("⚠ " + short)
        self.sig_flash.emit("生成失败: " + short[:90])

    # ------------------------------------------------------------------
    # Screenshot solving
    # ------------------------------------------------------------------
    def _on_hotkey_capture(self) -> None:
        if self._selector is not None:
            return
        self.overlay.hide()
        QApplication.processEvents()
        sel = RegionSelector()
        sel.selected.connect(self._on_region_selected)
        sel.cancelled.connect(self._on_region_cancelled)
        self._selector = sel
        self.sig_state.emit("capturing")
        sel.start()

    def _on_region_cancelled(self) -> None:
        self._selector = None
        self.overlay.show()
        self.sig_state.emit("listening")

    def _on_region_selected(self, pix) -> None:
        self._selector = None
        self.overlay.show()
        try:
            png = pixmap_to_png_bytes(pix)
        except Exception as exc:
            self.sig_flash.emit(f"截图失败: {exc}")
            return
        if not png:
            self.sig_flash.emit("截图失败：空图像")
            return

        self._answer_kind = "screenshot"
        gen, cancel = self._new_generation()
        self.current_question = "（截图题目）"
        self.sig_answer_begin.emit(gen, "【截图解题】\n")
        self.sig_question.emit("截图解题")
        worker = threading.Thread(
            target=self._screenshot_worker,
            args=(gen, cancel, png),
            name="llm-screenshot",
            daemon=True,
        )
        worker.start()

    def _screenshot_worker(self, gen: int, cancel: threading.Event, png: bytes) -> None:
        full = ""
        try:
            for delta in self.llm.stream_screenshot_solution(
                png,
                resume_text=self.settings.context.resume_text,
                jd_text=self.settings.context.jd_text,
                language_mode="auto",
                cancel_event=cancel,
            ):
                if cancel.is_set():
                    return
                full += delta
                self.sig_answer_delta.emit(gen, delta)
            if cancel.is_set():
                return
            self.sig_answer_done.emit(gen, full)
        except Exception as exc:  # noqa: BLE001
            if not cancel.is_set():
                self.sig_answer_error.emit(gen, str(exc))

    # ------------------------------------------------------------------
    # Context dialog
    # ------------------------------------------------------------------
    def _on_hotkey_open_context(self) -> None:
        dlg = ContextDialog(self.settings.context, None)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        if accepted:
            resume, jd, custom = dlg.values()
            self.settings.context.resume_text = resume
            self.settings.context.jd_text = jd
            self.settings.context.custom_prompt = custom
            try:
                save_settings(self.settings, self.config_path)
            except Exception as exc:
                self.sig_flash.emit(f"保存配置失败: {exc}")
            self.sig_flash.emit("简历 / JD 已保存")
        dlg.deleteLater()

    # ------------------------------------------------------------------
    # Hotkeys
    # ------------------------------------------------------------------
    def _register_hotkeys(self) -> None:
        mapping = {name: (lambda n=name: self.sig_hotkey.emit(n)) for name in self.settings.hotkeys}
        failed = self.hotkeys.register_many(self.settings.hotkeys, mapping)
        if failed:
            self.sig_flash.emit("热键注册失败: " + ", ".join(failed))
        if not self.hotkeys.available and not self.mock:
            # Not fatal: all features still reachable via a manual call.
            pass

    def _on_hotkey(self, name: str) -> None:
        if self._closed:
            return
        handler = getattr(self, f"_hk_{name}", None)
        if handler is not None:
            try:
                handler()
            except Exception as exc:  # noqa: BLE001
                self.sig_flash.emit(f"热键 {name} 执行失败: {exc}")

    def _hk_toggle_window(self) -> None:
        if self.overlay.isVisible():
            self.overlay.hide()
        else:
            self.overlay.show()
            self.overlay.raise_()

    def _hk_answer_now(self) -> None:
        q = self.detector.force()
        if not q and self._last_question_answered:
            q = self._last_question_answered
        self._trigger_answer(q, kind="qa")

    def _hk_retry(self) -> None:
        q = self.current_question if self._answer_kind == "qa" else ""
        if not q:
            self.sig_flash.emit("没有可重试的问题")
            return
        self._trigger_answer(q, kind="qa", retry=True)

    def _hk_capture(self) -> None:
        self._on_hotkey_capture()

    def _hk_toggle_pause(self) -> None:
        self.paused = not self.paused
        for cap in self._captures:
            if self.paused:
                cap.paused.set()
            else:
                cap.paused.clear()
        if self.paused:
            self.detector.reset()
            self.sig_state.emit("paused")
            self.sig_flash.emit("已暂停采集（Ctrl+Shift+P 恢复）")
        else:
            self.sig_state.emit("listening")
            self.sig_flash.emit("已恢复采集")

    def _hk_toggle_auto(self) -> None:
        self.auto_answer = not self.auto_answer
        self.overlay.set_mode_text(f"自动回答: {'开' if self.auto_answer else '关'}")
        self.sig_flash.emit("自动回答已开启" if self.auto_answer else "自动回答已关闭（Ctrl+Enter 手动回答）")

    def _hk_toggle_click_through(self) -> None:
        self._click_through = not self._click_through
        try:
            self.overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, self._click_through)
        except Exception:
            pass
        win_ok = self.overlay.set_click_through(self._click_through)
        if self._click_through:
            self.sig_flash.emit("点击穿透: 开（Ctrl+Shift+T 恢复鼠标）")
        else:
            self.sig_flash.emit("点击穿透: 关")
        _ = win_ok

    def _hk_open_context(self) -> None:
        self._on_hotkey_open_context()

    def _hk_scroll_up(self) -> None:
        self.overlay.scroll_answer(-140)

    def _hk_scroll_down(self) -> None:
        self.overlay.scroll_answer(140)

    def _hk_end_session(self) -> None:
        self.quit()

    # ------------------------------------------------------------------
    def _on_overlay_moved(self, x: int, y: int) -> None:
        self.settings.ui.x = x
        self.settings.ui.y = y


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(
    *,
    mock: bool = False,
    demo: bool = False,
    config: Optional[str] = None,
    smoke_seconds: Optional[float] = None,
) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("LiveCopilot")
    app.setQuitOnLastWindowClosed(False)

    settings = load_settings(config)
    if mock or demo:
        settings.asr.provider = "mock"

    controller = Controller(settings, config_path=config, mock=mock, demo=demo)
    app.aboutToQuit.connect(controller.quit)
    controller.start()

    if smoke_seconds:
        def _smoke_done() -> None:
            stats = controller.summary()
            print("SMOKE_SUMMARY", stats, flush=True)
            controller.quit()

        QTimer.singleShot(int(smoke_seconds * 1000), _smoke_done)

    rc = app.exec()
    if smoke_seconds:
        print("SMOKE_EXIT", controller.summary(), flush=True)
    return int(rc)
