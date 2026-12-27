"""Windows audio capture: WASAPI loopback (the interviewer's voice) + mic.

Uses PyAudioWPatch (a PyAudio fork that exposes WASAPI loopback devices), the
same approach as the ``audiotee`` native module in HireMe AI.  Audio is
converted to 16 kHz mono PCM16 and pushed to a callback as raw bytes.
"""
from __future__ import annotations

import sys
import threading
import time
from typing import Callable, List, Optional

try:  # numpy is a hard requirement for resampling
    import numpy as np
except Exception:  # pragma: no cover
    np = None  # type: ignore

TARGET_RATE = 16000


def _resample_int16_to_16k(data: bytes, channels: int, rate: int, target_rate: int = TARGET_RATE) -> bytes:
    """Downmix to mono, resample to 16 kHz, return PCM16 bytes."""
    if np is None or not data:
        return b""
    arr = np.frombuffer(data, dtype=np.int16)
    if channels > 1:
        usable = (len(arr) // channels) * channels
        arr = arr[:usable].reshape(-1, channels).astype(np.float32).mean(axis=1)
    else:
        arr = arr.astype(np.float32)
    if rate != target_rate and len(arr) > 1:
        n_out = int(round(len(arr) * target_rate / float(rate)))
        if n_out <= 0:
            return b""
        x_old = np.arange(len(arr), dtype=np.float32)
        x_new = np.linspace(0.0, len(arr) - 1.0, n_out, dtype=np.float32)
        arr = np.interp(x_new, x_old, arr)
    return np.clip(arr, -32768, 32767).astype(np.int16).tobytes()


class _BaseCapture(threading.Thread):
    """Base class; subclasses implement ``_open`` and ``_read``."""

    def __init__(
        self,
        on_pcm: Callable[[bytes], None],
        *,
        on_status: Optional[Callable[[str], None]] = None,
        frame_ms: int = 50,
        target_rate: int = TARGET_RATE,
        name: str = "audio",
    ):
        super().__init__(name=name, daemon=True)
        self.on_pcm = on_pcm
        self.on_status = on_status or (lambda _m: None)
        self.frame_ms = max(10, frame_ms)
        self.target_rate = target_rate
        self.paused = threading.Event()
        self._stop = threading.Event()
        self._pa = None
        self._stream = None

    # -- lifecycle ------------------------------------------------------
    def stop(self) -> None:
        self._stop.set()
        stream, pa = self._stream, self._pa
        try:
            if stream is not None:
                stream.stop_stream()
                stream.close()
        except Exception:
            pass
        try:
            if pa is not None:
                pa.terminate()
        except Exception:
            pass
        if self.is_alive():
            self.join(timeout=2.0)

    def run(self) -> None:  # noqa: D401
        try:
            pyaudio = self._import_pyaudio()
        except Exception as exc:
            self.on_status(f"音频捕获不可用: {exc}")
            return
        try:
            pa = pyaudio.PyAudio()
            self._pa = pa
            stream, channels, rate = self._open(pa, pyaudio)
            self._stream = stream
            self.on_status(self._ready_message(channels, rate))
            frames = max(1, int(rate * self.frame_ms / 1000))
            while not self._stop.is_set():
                try:
                    data = stream.read(frames, exception_on_overflow=False)
                except Exception as exc:  # device hiccup: keep going
                    if self._stop.is_set():
                        break
                    self.on_status(f"音频读取错误: {exc}")
                    time.sleep(0.2)
                    continue
                if not data or self.paused.is_set():
                    continue
                pcm = _resample_int16_to_16k(data, channels, rate, self.target_rate)
                if pcm:
                    self.on_pcm(pcm)
        except Exception as exc:
            if not self._stop.is_set():
                self.on_status(f"音频捕获失败: {exc}")
        finally:
            try:
                if self._stream is not None:
                    self._stream.stop_stream()
                    self._stream.close()
            except Exception:
                pass
            try:
                if self._pa is not None:
                    self._pa.terminate()
            except Exception:
                pass

    # -- hooks ----------------------------------------------------------
    def _import_pyaudio(self):
        if sys.platform != "win32":
            raise RuntimeError("系统音频回环捕获仅支持 Windows（Linux/macOS 下请用 --mock 调试）")
        import pyaudiowpatch as pyaudio  # type: ignore

        return pyaudio

    def _open(self, pa, pyaudio):  # pragma: no cover - overridden
        raise NotImplementedError

    def _ready_message(self, channels: int, rate: int) -> str:
        return f"音频捕获已启动: {rate} Hz / {channels} ch → {self.target_rate} Hz"


class SystemLoopbackCapture(_BaseCapture):
    """Captures whatever the system is playing (the interviewer's voice)."""

    def __init__(self, on_pcm, *, device_name: Optional[str] = None, **kwargs):
        super().__init__(on_pcm, name="audio-loopback", **kwargs)
        self.device_name = device_name

    def _pick_device(self, pa, pyaudio):
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        default_out = None
        try:
            default_out = pa.get_device_info_by_index(int(wasapi["defaultOutputDevice"]))
        except Exception:
            default_out = None

        candidates = list(pa.get_loopback_device_info_generator())
        if self.device_name:
            for dev in candidates:
                if self.device_name.lower() in str(dev.get("name", "")).lower():
                    return dev
        if default_out and default_out.get("isLoopbackDevice"):
            return default_out
        if default_out:
            out_name = str(default_out.get("name", ""))
            for dev in candidates:
                if out_name and out_name in str(dev.get("name", "")):
                    return dev
        if candidates:
            return candidates[0]
        raise RuntimeError("找不到可用的 WASAPI 回环设备（请确认有正在工作的扬声器/耳机）")

    def _open(self, pa, pyaudio):
        dev = self._pick_device(pa, pyaudio)
        channels = max(1, min(2, int(dev.get("maxInputChannels", 2))))
        rate = int(round(float(dev.get("defaultSampleRate", 48000))))
        frames = max(1, int(rate * self.frame_ms / 1000))
        stream = pa.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            input=True,
            input_device_index=int(dev["index"]),
            frames_per_buffer=frames,
        )
        self.device_name_actual = str(dev.get("name", ""))
        return stream, channels, rate

    def _ready_message(self, channels: int, rate: int) -> str:
        return f"系统音频捕获中: {getattr(self, 'device_name_actual', '')} ({rate} Hz) → 16 kHz"


class MicCapture(_BaseCapture):
    """Optional second channel: the candidate's own microphone."""

    def __init__(self, on_pcm, *, device_name: Optional[str] = None, **kwargs):
        super().__init__(on_pcm, name="audio-mic", **kwargs)
        self.device_name = device_name

    def _open(self, pa, pyaudio):
        dev = None
        if self.device_name:
            try:
                for i in range(pa.get_device_count()):
                    d = pa.get_device_info_by_index(i)
                    if int(d.get("maxInputChannels", 0)) > 0 and self.device_name.lower() in str(d.get("name", "")).lower():
                        dev = d
                        break
            except Exception:
                dev = None
        if dev is None:
            dev = pa.get_default_input_device_info()
        channels = 1
        rate = int(round(float(dev.get("defaultSampleRate", 48000))))
        frames = max(1, int(rate * self.frame_ms / 1000))
        stream = pa.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            input=True,
            input_device_index=int(dev["index"]),
            frames_per_buffer=frames,
        )
        self.device_name_actual = str(dev.get("name", ""))
        return stream, channels, rate

    def _ready_message(self, channels: int, rate: int) -> str:
        return f"麦克风捕获中: {getattr(self, 'device_name_actual', '')} ({rate} Hz) → 16 kHz"


def list_audio_devices() -> List[str]:
    """Debug helper: print WASAPI loopback + input devices."""
    if sys.platform != "win32":
        return ["仅 Windows 支持 WASAPI 设备枚举"]
    try:
        import pyaudiowpatch as pyaudio  # type: ignore

        pa = pyaudio.PyAudio()
        lines: List[str] = []
        try:
            for dev in pa.get_loopback_device_info_generator():
                lines.append(f"[loopback] {dev['index']}: {dev['name']} ({int(dev['defaultSampleRate'])} Hz)")
            default_in = pa.get_default_input_device_info()
            lines.append(f"[default mic] {default_in['index']}: {default_in['name']}")
        finally:
            pa.terminate()
        return lines
    except Exception as exc:
        return [f"设备枚举失败: {exc}"]
