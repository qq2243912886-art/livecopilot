"""Streaming speech-to-text providers (16 kHz, mono, PCM16).

All providers expose the same tiny interface::

    asr = DashScopeRealtimeASR(settings, on_partial=..., on_final=..., on_status=...)
    asr.start()
    asr.feed(pcm_bytes)   # any chunk size; audio is queued while reconnecting
    asr.stop()

Providers implemented:
  * dashscope — Alibaba Qwen3-ASR-Flash-Realtime (same model HireMe AI uses)
  * openai    — OpenAI Realtime transcription (gpt-4o-transcribe …)
  * deepgram  — Deepgram streaming (nova-3)
  * mock      — scripted provider for local demos / tests
"""
from __future__ import annotations

import base64
import collections
import json
import queue
import threading
import time
import uuid
from typing import Callable, Deque, Iterable, List, Optional, Tuple
from urllib.parse import urlencode, urlparse, parse_qsl, urlunparse

from .config import ASRSettings

try:  # websocket-client
    import websocket  # type: ignore
except Exception:  # pragma: no cover - only hit in stripped environments
    websocket = None  # type: ignore

MAX_PENDING_BYTES = 192_000  # ~6 s of 16 kHz PCM16 while disconnected
MAX_SEND_QUEUE = 300  # 50 ms chunks -> ~15 s


def _evt_id(prefix: str = "evt") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _lang_for(settings: ASRSettings, mapping: dict) -> str:
    lang = (settings.language or "").strip().lower()
    return mapping.get(lang, "")


def _set_query(url: str, extra: dict) -> str:
    parts = urlparse(url)
    q = dict(parse_qsl(parts.query, keep_blank_values=True))
    for k, v in extra.items():
        if v is not None and v != "":
            q[k] = str(v)
    return urlunparse(parts._replace(query=urlencode(q)))


class StreamingASR:
    """Base class: owns the websocket thread, reconnect logic and queues."""

    name = "base"
    speaker = "面试官"

    def __init__(
        self,
        settings: ASRSettings,
        *,
        on_partial: Optional[Callable[[str], None]] = None,
        on_final: Optional[Callable[[str], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        speaker: str = "面试官",
    ):
        self.settings = settings
        self.on_partial = on_partial or (lambda _t: None)
        self.on_final = on_final or (lambda _t: None)
        self.on_status = on_status or (lambda _s: None)
        self.speaker = speaker
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._out_q: "queue.Queue[Optional[bytes]]" = queue.Queue(maxsize=MAX_SEND_QUEUE)
        self._pending: Deque[bytes] = collections.deque()
        self._pending_bytes = 0
        self._lock = threading.Lock()
        self._ws = None

    # -- public API -----------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"asr-{self.name}", daemon=True)
        self._thread.start()

    def feed(self, pcm: bytes) -> None:
        if not pcm or self._stop.is_set():
            return
        if self._ready.is_set():
            self._enqueue_out(pcm)
        else:
            with self._lock:
                self._pending.append(pcm)
                self._pending_bytes += len(pcm)
                while self._pending_bytes > MAX_PENDING_BYTES and self._pending:
                    dropped = self._pending.popleft()
                    self._pending_bytes -= len(dropped)

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        self._ready.clear()
        try:
            self._out_q.put_nowait(None)
        except queue.Full:
            pass
        ws = self._ws
        if ws is not None:
            try:
                self._graceful_close(ws)
            except Exception:
                pass
            try:
                ws.close()
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    # -- internals ------------------------------------------------------
    def _enqueue_out(self, pcm: bytes) -> None:
        try:
            self._out_q.put_nowait(pcm)
        except queue.Full:
            try:
                self._out_q.get_nowait()
            except queue.Empty:
                pass
            try:
                self._out_q.put_nowait(pcm)
            except queue.Full:
                pass

    def _flush_pending(self) -> None:
        with self._lock:
            pending = list(self._pending)
            self._pending.clear()
            self._pending_bytes = 0
        for pcm in pending:
            self._enqueue_out(pcm)

    def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            try:
                ws = self._connect()
                if ws is None:
                    raise RuntimeError("websocket-client 未安装")
                self._ws = ws
                self._ready.set()
                self._on_open(ws)
                self._flush_pending()
                self._loop_io(ws)
                attempt = 0
            except Exception as exc:  # noqa: BLE001 - report and reconnect
                if not self._stop.is_set():
                    self.on_status(f"ASR 连接中断，正在重连: {exc}")
            finally:
                self._ready.clear()
                ws = self._ws
                self._ws = None
                if ws is not None:
                    try:
                        ws.close()
                    except Exception:
                        pass
            if self._stop.is_set():
                break
            attempt += 1
            if attempt > 15:
                self.on_status("ASR 重连失败次数过多，已停止")
                break
            time.sleep(min(10.0, 0.6 * (1.6 ** min(attempt, 5))))

    def _loop_io(self, ws) -> None:
        ws.settimeout(0.1)
        while not self._stop.is_set():
            self._drain_send_queue(ws)
            try:
                msg = ws.recv()
            except Exception as exc:  # timeout is expected; real errors bubble up
                if exc.__class__.__name__ in ("WebSocketTimeoutException", "timeout", "TimeoutError"):
                    continue
                raise
            if msg is None or msg == "":
                continue
            try:
                self._on_message(ws, msg)
            except Exception as exc:  # malformed event shouldn't kill the stream
                self.on_status(f"ASR 事件解析错误: {exc}")

    def _drain_send_queue(self, ws) -> None:
        while not self._stop.is_set():
            try:
                item = self._out_q.get_nowait()
            except queue.Empty:
                break
            if item is None:
                continue
            try:
                self._send_audio(ws, item)
            except Exception:
                # put it back at the front-ish and let reconnect handle it
                self._enqueue_out(item)
                raise

    # -- provider hooks -------------------------------------------------
    def _connect(self):  # pragma: no cover - overridden
        raise NotImplementedError

    def _on_open(self, ws) -> None:
        raise NotImplementedError

    def _send_audio(self, ws, pcm: bytes) -> None:
        raise NotImplementedError

    def _on_message(self, ws, raw) -> None:
        raise NotImplementedError

    def _graceful_close(self, ws) -> None:
        pass


# ---------------------------------------------------------------------------
# DashScope — Qwen3-ASR-Flash-Realtime
# ---------------------------------------------------------------------------


class DashScopeRealtimeASR(StreamingASR):
    name = "dashscope"

    def _connect(self):
        if websocket is None:
            return None
        key = self.settings.api_key
        if not key:
            raise RuntimeError("DASHSCOPE_API_KEY / asr.api_key 未配置")
        url = self.settings.dashscope_url
        headers = [
            f"Authorization: Bearer {key}",
            "OpenAI-Beta: realtime=v1",
        ]
        return websocket.create_connection(url, header=headers, timeout=10.0)

    def _on_open(self, ws) -> None:
        msg = {
            "event_id": _evt_id(),
            "type": "session.update",
            "session": {
                "modalities": ["text"],
                "input_audio_format": "pcm",
                "sample_rate": int(self.settings.sample_rate),
                "turn_detection": {
                    "type": "server_vad",
                    "threshold": float(self.settings.vad_threshold),
                    "silence_duration_ms": int(self.settings.vad_silence_ms),
                },
            },
        }
        ws.send(json.dumps(msg, ensure_ascii=False))
        self.on_status("ASR 已连接（Qwen3-ASR-Flash-Realtime）")

    def _send_audio(self, ws, pcm: bytes) -> None:
        msg = {
            "event_id": _evt_id("audio"),
            "type": "input_audio_buffer.append",
            "audio": base64.b64encode(pcm).decode("ascii"),
        }
        ws.send(json.dumps(msg))

    def _on_message(self, ws, raw) -> None:
        ev = json.loads(raw)
        etype = ev.get("type", "")
        if etype == "conversation.item.input_audio_transcription.text":
            text = ev.get("text") or ""
            stash = ev.get("stash") or ""
            self.on_partial((text + stash).strip())
        elif etype == "conversation.item.input_audio_transcription.completed":
            transcript = (ev.get("transcript") or "").strip()
            self.on_partial("")
            if transcript:
                self.on_final(transcript)
        elif etype == "conversation.item.input_audio_transcription.failed":
            self.on_status(f"ASR 识别失败: {ev.get('error') or ev}")
        elif etype == "error":
            err = ev.get("error") or ev
            self.on_status(f"ASR 错误: {err}")
        elif etype in ("session.updated", "session.created"):
            pass

    def _graceful_close(self, ws) -> None:
        try:
            ws.send(json.dumps({"type": "session.finish"}))
        except Exception:
            pass


# ---------------------------------------------------------------------------
# OpenAI Realtime transcription
# ---------------------------------------------------------------------------


class OpenAIRealtimeASR(StreamingASR):
    name = "openai"

    def _connect(self):
        if websocket is None:
            return None
        key = self.settings.api_key
        if not key:
            raise RuntimeError("OPENAI_API_KEY / asr.api_key 未配置")
        headers = [
            f"Authorization: Bearer {key}",
            "OpenAI-Beta: realtime=v1",
        ]
        return websocket.create_connection(self.settings.openai_url, header=headers, timeout=10.0)

    def _on_open(self, ws) -> None:
        transcription: dict = {"model": self.settings.openai_model}
        lang = (self.settings.language or "").strip().lower()
        if lang in ("zh", "en", "ja", "ko"):
            transcription["language"] = {"zh": "zh", "en": "en", "ja": "ja", "ko": "ko"}[lang]
        session = {
            "input_audio_format": "pcm16",
            "input_audio_transcription": transcription,
            "turn_detection": {
                "type": "server_vad",
                "threshold": float(self.settings.vad_threshold),
                "prefix_padding_ms": 300,
                "silence_duration_ms": int(self.settings.vad_silence_ms),
            },
            "input_audio_noise_reduction": {"type": "near_field"},
        }
        ws.send(json.dumps({"type": "transcription_session.update", "session": session}))
        self.on_status("ASR 已连接（OpenAI Realtime）")

    def _send_audio(self, ws, pcm: bytes) -> None:
        ws.send(
            json.dumps(
                {
                    "type": "input_audio_buffer.append",
                    "audio": base64.b64encode(pcm).decode("ascii"),
                }
            )
        )

    def _on_message(self, ws, raw) -> None:
        ev = json.loads(raw)
        etype = ev.get("type", "")
        if etype == "conversation.item.input_audio_transcription.delta":
            delta = ev.get("delta") or ""
            if delta:
                self.on_partial(delta)
        elif etype == "conversation.item.input_audio_transcription.completed":
            transcript = (ev.get("transcript") or "").strip()
            self.on_partial("")
            if transcript:
                self.on_final(transcript)
        elif etype == "input_audio_buffer.speech_started":
            self.on_partial("")
        elif etype == "error":
            self.on_status(f"ASR 错误: {ev.get('error') or ev}")

    def _graceful_close(self, ws) -> None:
        try:
            ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Deepgram
# ---------------------------------------------------------------------------


class DeepgramASR(StreamingASR):
    name = "deepgram"

    def _connect(self):
        if websocket is None:
            return None
        key = self.settings.api_key
        if not key:
            raise RuntimeError("DEEPGRAM_API_KEY / asr.api_key 未配置")
        lang = (self.settings.language or "").strip().lower()
        lang_map = {"zh": "zh-CN", "en": "en", "ja": "ja", "ko": "ko"}
        params = {
            "model": self.settings.deepgram_model,
            "language": lang_map.get(lang, lang or "zh-CN"),
            "smart_format": "true",
            "punctuate": "true",
            "interim_results": "true",
            "encoding": "linear16",
            "sample_rate": str(int(self.settings.sample_rate)),
            "channels": "1",
            "endpointing": "300",
            "utterance_end_ms": "1000",
        }
        url = _set_query(self.settings.deepgram_url, params)
        headers = [f"Authorization: Token {key}"]
        return websocket.create_connection(url, header=headers, timeout=10.0)

    def _on_open(self, ws) -> None:
        self.on_status("ASR 已连接（Deepgram）")

    def _send_audio(self, ws, pcm: bytes) -> None:
        ws.send(pcm, opcode=websocket.ABNF.OPCODE_BINARY)

    def _on_message(self, ws, raw) -> None:
        if isinstance(raw, (bytes, bytearray)):
            return
        ev = json.loads(raw)
        if ev.get("type") != "Results":
            return
        try:
            transcript = ev["channel"]["alternatives"][0]["transcript"]
        except (KeyError, IndexError, TypeError):
            transcript = ""
        if not transcript:
            return
        if ev.get("is_final"):
            self.on_partial("")
            self.on_final(transcript.strip())
        else:
            self.on_partial(transcript.strip())

    def _graceful_close(self, ws) -> None:
        try:
            ws.send(json.dumps({"type": "CloseStream"}))
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Mock provider — scripted transcripts for demos and tests
# ---------------------------------------------------------------------------


class MockASR(StreamingASR):
    name = "mock"

    def __init__(
        self,
        settings: Optional[ASRSettings] = None,
        *,
        script: Optional[Iterable[Tuple[float, str, str]]] = None,
        **kwargs,
    ):
        super().__init__(settings or ASRSettings(), **kwargs)
        # script entries: (delay_seconds, kind, text); kind in {"partial","final","question"}
        self.script: List[Tuple[float, str, str]] = list(script or [])
        self._queue: "queue.Queue[Tuple[str, str]]" = queue.Queue()

    def push(self, text: str, *, final: bool = True) -> None:
        """Inject a transcript line (called by tests / demo mode)."""
        self._queue.put(("final" if final else "partial", text))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="asr-mock", daemon=True)
        self._thread.start()

    def feed(self, pcm: bytes) -> None:  # audio is ignored in mock mode
        pass

    def _run(self) -> None:
        self._ready.set()
        t0 = time.monotonic()
        script = list(self.script)
        while not self._stop.is_set():
            # scripted items
            while script and time.monotonic() - t0 >= script[0][0]:
                _, kind, text = script.pop(0)
                if kind == "partial":
                    self.on_partial(text)
                elif kind == "final":
                    self.on_partial("")
                    self.on_final(text)
                elif kind == "question":
                    self.on_partial("")
                    self.on_final(text)
            try:
                kind, text = self._queue.get(timeout=0.05)
                if kind == "partial":
                    self.on_partial(text)
                else:
                    self.on_partial("")
                    self.on_final(text)
            except queue.Empty:
                pass
        self._ready.clear()


# ---------------------------------------------------------------------------


PROVIDERS = {
    "dashscope": DashScopeRealtimeASR,
    "openai": OpenAIRealtimeASR,
    "deepgram": DeepgramASR,
    "mock": MockASR,
}


def create_asr(settings: ASRSettings, **kwargs) -> StreamingASR:
    provider = (settings.provider or "dashscope").strip().lower()
    cls = PROVIDERS.get(provider)
    if cls is None:
        raise ValueError(f"未知的 ASR provider: {provider!r}（可选: {', '.join(PROVIDERS)}）")
    return cls(settings, **kwargs)
