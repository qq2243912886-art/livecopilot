import json
import threading
import time

from livecopilot.asr import (
    DashScopeRealtimeASR,
    DeepgramASR,
    MockASR,
    OpenAIRealtimeASR,
    create_asr,
)
from livecopilot.config import ASRSettings


def _collector():
    got = {"partial": [], "final": []}

    def on_partial(t):
        got["partial"].append(t)

    def on_final(t):
        got["final"].append(t)

    return got, on_partial, on_final


def test_dashscope_events():
    got, on_partial, on_final = _collector()
    asr = DashScopeRealtimeASR(ASRSettings(api_key="k"), on_partial=on_partial, on_final=on_final)
    asr._on_message(None, json.dumps({"type": "conversation.item.input_audio_transcription.text", "text": "请介", "stash": "绍"}, ensure_ascii=False))
    assert got["partial"][-1] == "请介绍"
    asr._on_message(None, json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "请介绍一下你自己。"}, ensure_ascii=False))
    assert got["final"] == ["请介绍一下你自己。"]
    assert got["partial"][-1] == ""  # cleared before final


def test_openai_events():
    got, on_partial, on_final = _collector()
    asr = OpenAIRealtimeASR(ASRSettings(api_key="k"), on_partial=on_partial, on_final=on_final)
    asr._on_message(None, json.dumps({"type": "conversation.item.input_audio_transcription.delta", "delta": "What is "}))
    assert got["partial"][-1] == "What is "
    asr._on_message(None, json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "What is a mutex?"}))
    assert got["final"] == ["What is a mutex?"]


def test_deepgram_events():
    got, on_partial, on_final = _collector()
    asr = DeepgramASR(ASRSettings(api_key="k"), on_partial=on_partial, on_final=on_final)
    interim = {"type": "Results", "is_final": False, "channel": {"alternatives": [{"transcript": "tell me about"}]}}
    final = {"type": "Results", "is_final": True, "channel": {"alternatives": [{"transcript": "tell me about your project"}]}}
    asr._on_message(None, json.dumps(interim))
    assert got["partial"][-1] == "tell me about"
    asr._on_message(None, json.dumps(final))
    assert got["final"] == ["tell me about your project"]


def test_factory():
    for name, cls in [("dashscope", DashScopeRealtimeASR), ("openai", OpenAIRealtimeASR), ("deepgram", DeepgramASR), ("mock", MockASR)]:
        asr = create_asr(ASRSettings(provider=name), on_partial=lambda t: None, on_final=lambda t: None)
        assert isinstance(asr, cls)
    try:
        create_asr(ASRSettings(provider="nope"))
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")


def test_mock_asr_push():
    got, on_partial, on_final = _collector()
    asr = MockASR(ASRSettings(), on_partial=on_partial, on_final=on_final)
    asr.start()
    asr.push("请先做一个自我介绍。")
    deadline = time.time() + 2
    while not got["final"] and time.time() < deadline:
        time.sleep(0.02)
    asr.stop()
    assert got["final"] == ["请先做一个自我介绍。"]
