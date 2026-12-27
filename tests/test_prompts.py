from livecopilot.prompts import (
    AnswerContext,
    build_answer_messages,
    build_screenshot_messages,
    detect_language,
    is_skip_answer,
)


def test_detect_language():
    assert detect_language("请介绍一下你的项目经历") == "zh"
    assert detect_language("Tell me about your most challenging project.") == "en"
    assert detect_language("What is the difference between HashMap and ConcurrentHashMap?") == "en"
    assert detect_language("说说 JVM 的 Garbage Collection 机制") == "zh"


def test_build_answer_messages_contains_context():
    ctx = AnswerContext(
        question="请介绍一下你的项目经历",
        resume_text="主导召回链路重构，P99 120ms→45ms",
        jd_text="高级后端工程师",
        interview_transcript="面试官: 请先做个自我介绍",
        qa_history=[("你好", "面试官您好")],
        custom_prompt="控制在 150 字内",
    )
    msgs = build_answer_messages(ctx)
    assert msgs[0]["role"] == "system"
    user = msgs[-1]["content"]
    assert "主导召回链路重构" in user
    assert "高级后端工程师" in user
    assert "请介绍一下你的项目经历" in user
    assert "控制在 150 字内" in user
    assert "【输出语言】中文" in user


def test_language_follows_question():
    ctx = AnswerContext(question="Tell me about your project.", resume_text="resume")
    msgs = build_answer_messages(ctx)
    assert "English" in msgs[-1]["content"]

    # Chinese question but explicit "answer in English" -> still follow question
    # language; only the prompt instruction tells the model about the exception.
    ctx2 = AnswerContext(question="请用英文做一个自我介绍")
    text = build_answer_messages(ctx2)[-1]["content"]
    assert "【输出语言】中文" in text
    assert "请用英文" in text


def test_screenshot_messages_are_multimodal():
    msgs = build_screenshot_messages("data:image/png;base64,AAAA", resume_text="resume")
    assert msgs[0]["role"] == "system"
    content = msgs[1]["content"]
    assert content[0]["type"] == "text"
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_skip_marker():
    assert is_skip_answer("[[SKIP]]")
    assert is_skip_answer("  [[SKIP]]  ")
    assert not is_skip_answer("正常回答")
