"""OpenAI-compatible streaming chat client (SSE) + screenshot solving."""
from __future__ import annotations

import base64
import json
import threading
from typing import Any, Dict, Iterator, List, Optional

import requests

from .config import LLMSettings
from .prompts import AnswerContext, build_answer_messages, build_screenshot_messages


class LLMError(RuntimeError):
    pass


def iter_sse_data(resp: requests.Response) -> Iterator[str]:
    """Yield the payload of each ``data:`` line from an SSE response body."""
    for raw in resp.iter_lines(decode_unicode=False):
        if raw is None:
            continue
        if isinstance(raw, (bytes, bytearray)):
            line = raw.decode("utf-8", errors="replace").strip()
        else:
            line = raw.strip()
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            continue
        payload = line[len("data:"):].strip()
        if payload:
            yield payload


def parse_chunk(payload: str) -> Optional[str]:
    """Extract the text delta from one SSE ``data:`` payload.

    Returns ``None`` for control payloads (``[DONE]``, usage-only chunks).
    """
    if payload.strip() == "[DONE]":
        return None
    try:
        obj = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if isinstance(obj, dict) and obj.get("error"):
        err = obj["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise LLMError(f"provider error: {msg}")
    choices = obj.get("choices") if isinstance(obj, dict) else None
    if not choices:
        return None
    first = choices[0] or {}
    delta = first.get("delta")
    if isinstance(delta, dict):
        content = delta.get("content")
    else:
        message = first.get("message") or {}
        content = message.get("content")
    if isinstance(content, str) and content:
        return content
    if isinstance(content, list):  # content parts
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(part.get("text") or "")
        joined = "".join(parts)
        return joined or None
    return None


class LLMClient:
    def __init__(self, settings: LLMSettings):
        self.settings = settings

    # ------------------------------------------------------------------
    def _endpoint(self) -> str:
        base = (self.settings.base_url or "").rstrip("/")
        if not base:
            raise LLMError("LLM base_url 未配置")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self.settings.api_key:
            headers["Authorization"] = f"Bearer {self.settings.api_key}"
        headers.update(self.settings.extra_headers or {})
        return headers

    # ------------------------------------------------------------------
    def stream_chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[str]:
        body: Dict[str, Any] = {
            "model": model or self.settings.model,
            "messages": messages,
            "stream": True,
            "temperature": self.settings.temperature if temperature is None else temperature,
            "max_tokens": self.settings.max_tokens if max_tokens is None else max_tokens,
        }
        timeout = (self.settings.connect_timeout_s, self.settings.timeout_s)
        try:
            resp = requests.post(
                self._endpoint(),
                headers=self._headers(),
                json=body,
                stream=True,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise LLMError(f"LLM 连接失败: {exc}") from exc

        try:
            if resp.status_code >= 400:
                detail = ""
                try:
                    detail = resp.text[:500]
                except Exception:
                    pass
                raise LLMError(f"LLM HTTP {resp.status_code}: {detail}")
            for payload in iter_sse_data(resp):
                if cancel_event is not None and cancel_event.is_set():
                    return
                if payload == "[DONE]":
                    break
                try:
                    delta = parse_chunk(payload)
                except LLMError:
                    raise
                if delta:
                    yield delta
        finally:
            try:
                resp.close()
            except Exception:
                pass

    # ------------------------------------------------------------------
    def stream_answer(
        self,
        ctx: AnswerContext,
        *,
        cancel_event: Optional[threading.Event] = None,
        model: Optional[str] = None,
    ) -> Iterator[str]:
        messages = build_answer_messages(ctx)
        yield from self.stream_chat(messages, model=model, cancel_event=cancel_event)

    # ------------------------------------------------------------------
    def stream_screenshot_solution(
        self,
        png_bytes: bytes,
        *,
        resume_text: str = "",
        jd_text: str = "",
        hint: str = "",
        language_mode: str = "auto",
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[str]:
        b64 = base64.b64encode(png_bytes).decode("ascii")
        data_url = f"data:image/png;base64,{b64}"
        messages = build_screenshot_messages(
            data_url,
            resume_text=resume_text,
            jd_text=jd_text,
            hint=hint,
            language_mode=language_mode,
        )
        model = (self.settings.vision_model or "").strip() or self.settings.model
        yield from self.stream_chat(messages, model=model, cancel_event=cancel_event)
