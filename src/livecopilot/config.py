"""Configuration loading/saving for LiveCopilot.

Values are resolved in this order (first hit wins):
  1. explicit overrides passed by the caller
  2. environment variables (see ``_ENV_MAP``)
  3. ``config.json`` in the app config directory
  4. built-in defaults

The config directory is ``%APPDATA%/LiveCopilot`` on Windows and
``~/.config/LiveCopilot`` elsewhere (override with ``LIVECOPILOT_HOME``).
"""
from __future__ import annotations

import copy
import json
import os
import sys
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, Dict, Optional

APP_NAME = "LiveCopilot"


def config_dir() -> Path:
    override = os.environ.get("LIVECOPILOT_HOME")
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / APP_NAME
    return Path.home() / ".config" / APP_NAME


def config_path() -> Path:
    return config_dir() / "config.json"


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

DEFAULT_HOTKEYS: Dict[str, str] = {
    "toggle_window": "ctrl+shift+h",
    "answer_now": "ctrl+enter",
    "retry": "ctrl+backspace",
    "capture": "ctrl+shift+c",
    "toggle_pause": "ctrl+shift+p",
    "toggle_auto": "ctrl+shift+a",
    "toggle_click_through": "ctrl+shift+t",
    "open_context": "ctrl+shift+i",
    "scroll_up": "ctrl+up",
    "scroll_down": "ctrl+down",
    "end_session": "ctrl+shift+q",
}

# Human readable labels shown in the overlay footer.
HOTKEY_LABELS: Dict[str, str] = {
    "toggle_window": "Ctrl+Shift+H",
    "answer_now": "Ctrl+Enter",
    "retry": "Ctrl+Backspace",
    "capture": "Ctrl+Shift+C",
    "toggle_pause": "Ctrl+Shift+P",
    "toggle_auto": "Ctrl+Shift+A",
    "toggle_click_through": "Ctrl+Shift+T",
    "open_context": "Ctrl+Shift+I",
    "scroll_up": "Ctrl+Up",
    "scroll_down": "Ctrl+Down",
    "end_session": "Ctrl+Shift+Q",
}


@dataclass
class LLMSettings:
    # OpenAI-compatible endpoint. Works with OpenAI, DeepSeek, Qwen compatible
    # mode, OpenRouter, Ollama, vLLM, ...
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o-mini"
    # Vision model used for screenshot / coding-question solving.
    # Empty -> falls back to ``model``.
    vision_model: str = ""
    temperature: float = 0.6
    max_tokens: int = 900
    timeout_s: float = 60.0
    connect_timeout_s: float = 10.0
    extra_headers: Dict[str, str] = field(default_factory=dict)


@dataclass
class ASRSettings:
    # dashscope | openai | deepgram | mock
    provider: str = "dashscope"
    api_key: str = ""
    # DashScope Qwen3-ASR-Flash-Realtime (same model HireMe AI 0.3.51 uses).
    dashscope_url: str = (
        "wss://dashscope.aliyuncs.com/api-ws/v1/realtime"
        "?model=qwen3-asr-flash-realtime"
    )
    dashscope_model: str = "qwen3-asr-flash-realtime"
    # OpenAI Realtime transcription
    openai_url: str = "wss://api.openai.com/v1/realtime?intent=transcription"
    openai_model: str = "gpt-4o-transcribe"
    # Deepgram streaming
    deepgram_url: str = "wss://api.deepgram.com/v1/listen"
    deepgram_model: str = "nova-3"
    # Session language sent to the STT provider ("zh", "en" or "" for auto)
    language: str = "zh"
    sample_rate: int = 16000
    # Server VAD / end-of-utterance tuning forwarded to the provider.
    vad_silence_ms: int = 500
    vad_threshold: float = 0.2


@dataclass
class DetectionSettings:
    # Automatically answer when a question is detected.
    auto_answer: bool = True
    # Wait this long after the last transcript fragment before firing, so
    # multi-fragment questions are coalesced into one.
    settle_ms: int = 650
    min_chars: int = 6
    max_question_chars: int = 800
    # Hard cap on how much transcript history is sent to the model.
    transcript_chars: int = 1800


@dataclass
class ContextSettings:
    resume_text: str = ""
    jd_text: str = ""
    custom_prompt: str = ""
    candidate_name: str = "候选人"


@dataclass
class UISettings:
    x: int = -1  # -1 -> auto place at right side of primary screen
    y: int = -1
    width: int = 560
    height: int = 420
    opacity: float = 0.90
    font_size: int = 14
    theme: str = "dark"
    click_through: bool = False
    show_partial: bool = True


@dataclass
class Settings:
    llm: LLMSettings = field(default_factory=LLMSettings)
    asr: ASRSettings = field(default_factory=ASRSettings)
    detection: DetectionSettings = field(default_factory=DetectionSettings)
    context: ContextSettings = field(default_factory=ContextSettings)
    ui: UISettings = field(default_factory=UISettings)
    hotkeys: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_HOTKEYS))
    # Capture the candidate's own microphone as a second transcript channel.
    capture_mic: bool = False

    # ------------------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return _asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "Settings":
        obj = cls()
        if not data:
            return obj
        _merge(obj, data)
        # Drop unknown hotkey names (keep defaults for known ones).
        merged_keys = dict(DEFAULT_HOTKEYS)
        merged_keys.update({k: v for k, v in (data.get("hotkeys") or {}).items() if k in DEFAULT_HOTKEYS})
        obj.hotkeys = merged_keys
        return obj


# ---------------------------------------------------------------------------
# Tiny dataclass <-> dict helpers (no external dependency)
# ---------------------------------------------------------------------------

def _asdict(obj: Any) -> Any:
    if is_dataclass(obj):
        return {f.name: _asdict(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, dict):
        return {k: _asdict(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_asdict(v) for v in obj]
    return obj


def _merge(target: Any, data: Dict[str, Any]) -> None:
    for f in fields(target):
        if f.name not in data:
            continue
        value = data[f.name]
        current = getattr(target, f.name)
        if is_dataclass(current) and isinstance(value, dict):
            _merge(current, value)
        elif isinstance(current, dict) and isinstance(value, dict):
            current.update(value)
        else:
            setattr(target, f.name, value)


# ---------------------------------------------------------------------------
# Env overrides
# ---------------------------------------------------------------------------

_ENV_MAP = {
    ("llm", "base_url"): ("LIVECOPILOT_LLM_BASE_URL", "LLM_BASE_URL"),
    ("llm", "api_key"): ("LIVECOPILOT_LLM_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY"),
    ("llm", "model"): ("LIVECOPILOT_LLM_MODEL", "LLM_MODEL"),
    ("llm", "vision_model"): ("LIVECOPILOT_VISION_MODEL", "VISION_MODEL"),
    ("asr", "provider"): ("LIVECOPILOT_ASR_PROVIDER", "ASR_PROVIDER"),
    ("asr", "api_key"): (
        "LIVECOPILOT_ASR_API_KEY",
        "DASHSCOPE_API_KEY",
        "ASR_API_KEY",
    ),
    ("asr", "language"): ("LIVECOPILOT_ASR_LANGUAGE", "ASR_LANGUAGE"),
}

_PROVIDER_KEY_ENV = {
    "openai": ("OPENAI_API_KEY",),
    "deepgram": ("DEEPGRAM_API_KEY",),
    "dashscope": ("DASHSCOPE_API_KEY",),
}


def _apply_env(settings: Settings) -> None:
    for (section, key), env_names in _ENV_MAP.items():
        for name in env_names:
            val = os.environ.get(name)
            if val:
                setattr(getattr(settings, section), key, val)
                break
    # Provider specific key fallback if the generic ASR key is unset.
    if not settings.asr.api_key:
        for name in _PROVIDER_KEY_ENV.get(settings.asr.provider, ()):
            val = os.environ.get(name)
            if val:
                settings.asr.api_key = val
                break


# ---------------------------------------------------------------------------
# Load / save
# ---------------------------------------------------------------------------

def load_settings(path: Optional[str | Path] = None, *, apply_env: bool = True) -> Settings:
    p = Path(path) if path else config_path()
    data: Dict[str, Any] = {}
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    settings = Settings.from_dict(data)
    if apply_env:
        _apply_env(settings)
    return settings


def save_settings(settings: Settings, path: Optional[str | Path] = None) -> Path:
    p = Path(path) if path else config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(
        json.dumps(settings.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(p)
    return p


def clone_defaults() -> Settings:
    return copy.deepcopy(Settings())
