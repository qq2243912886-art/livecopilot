import json

from livecopilot.config import (
    DEFAULT_HOTKEYS,
    LLMSettings,
    Settings,
    load_settings,
    save_settings,
)


def test_defaults_and_roundtrip(tmp_path):
    s = Settings()
    assert s.llm.base_url.startswith("https://")
    assert s.asr.provider == "dashscope"
    assert s.hotkeys["capture"] == "ctrl+shift+c"

    s.llm.api_key = "sk-test"
    s.context.resume_text = "三年后端经验"
    p = tmp_path / "config.json"
    save_settings(s, p)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["context"]["resume_text"] == "三年后端经验"

    loaded = load_settings(p, apply_env=False)
    assert loaded.llm.api_key == "sk-test"
    assert loaded.context.resume_text == "三年后端经验"


def test_from_dict_merges_partial_and_filters_hotkeys():
    s = Settings.from_dict({
        "llm": {"model": "deepseek-chat"},
        "hotkeys": {"capture": "ctrl+alt+x", "bogus": "ctrl+z"},
    })
    assert s.llm.model == "deepseek-chat"
    assert s.llm.base_url == LLMSettings().base_url  # untouched default
    assert s.hotkeys["capture"] == "ctrl+alt+x"
    assert "bogus" not in s.hotkeys
    assert set(s.hotkeys) == set(DEFAULT_HOTKEYS)


def test_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("LIVECOPILOT_HOME", str(tmp_path))
    monkeypatch.setenv("LIVECOPILOT_LLM_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("LIVECOPILOT_LLM_MODEL", "qwen2.5")
    monkeypatch.setenv("LIVECOPILOT_ASR_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    s = load_settings(tmp_path / "missing.json")
    assert s.llm.base_url == "http://localhost:11434/v1"
    assert s.llm.model == "qwen2.5"
    assert s.asr.provider == "openai"
    assert s.asr.api_key == "sk-env"
