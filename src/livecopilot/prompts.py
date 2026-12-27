"""Prompt construction for the realtime answer engine.

The wording follows the behaviour observed in HireMe AI 0.3.51 (see
``docs/RE_HireMe_AI.md``): the answer language follows the language of the
question itself, resume facts win over model assumptions, and the answer is
split into bullet points plus a first-person script the candidate can read
aloud.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Sequence

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def detect_language(text: str) -> str:
    """Return ``"zh"`` or ``"en"`` based on the dominant script.

    Latin-only answers (algorithm terms, acronyms) fall back to English; a
    question that is mostly Chinese with English technical words is Chinese.
    """
    if not text:
        return "zh"
    cjk = len(_CJK_RE.findall(text))
    latin = len(_LATIN_RE.findall(text))
    if cjk == 0:
        return "en"
    if latin > cjk * 4:  # mostly Latin letters
        return "en"
    return "zh"


SYSTEM_PROMPT = """你是一名实时面试辅助助手。你的输出会直接显示在候选人的提词器上，候选人会照着你的要点作答。

严格遵守以下规则：
1. 作答语言：跟随【当前问题本身】的语言。中文问题用中文答，英文问题用英文答；如果题目明确要求「请用英文回答 / answer in English / 用英文自我介绍」，即使题干是中文也要用英文作答。不要受上一题语言影响。
2. 回答结构：
   - 先给 2–4 条「核心要点」，每条用一句话，不超过 24 个字，方便快速扫读；
   - 再给一段「参考回答」，用第一人称、口语化、可以直接照着念。中文约 150–260 字；英文约 70–120 words。
3. 内容必须落在候选人的真实简历上。简历里有的项目、数字、公司、技术栈要优先使用。简历没写、但问题需要的内容，用合理、通用的表述补充，不要编造具体公司名、具体数字或证书。
4. 如果听到的只是面试官的设备/流程闲聊或寒暄（例如「能听到吗」「声音可以吗」「稍等」「共享一下屏幕」「我们开始吧」），不要作答，只输出：[[SKIP]]。
5. 只回答被问到的那一个问题，不要替候选人反问面试官，不要寒暄，不要提及你是 AI、大模型、面试辅助工具或提词器。
6. 不要复述问题。不要输出 Markdown 代码围栏或大段标题；最多使用短横线列表。
7. 如果问题本身信息不完整（只听到半句），按最可能的完整问题作答，保持简洁。"""


SCREENSHOT_SYSTEM_PROMPT = """你是面试与在线笔试的解题助手。用户会给你一张屏幕截图（可能是在线笔试、LeetCode 题面、 Take-home 作业、系统设计题或面试官共享的代码）。
请完成：
1. 用一句话说明题目要求 / 题目类型；
2. 如果是选择题，直接给出正确选项与简要解析；
3. 如果是编程题，给出：解题思路、复杂度分析、可直接提交的完整代码（使用题目指定的语言；没指定时用 Python）；
4. 如果是系统设计 / 问答题，给出要点提纲 + 一段可照读的回答。
语言跟随题目语言。只输出对候选人真正有用的内容，不要废话，不要提及你看到的是截图。"""


@dataclass
class AnswerContext:
    question: str
    resume_text: str = ""
    jd_text: str = ""
    interview_transcript: str = ""
    qa_history: Sequence[tuple[str, str]] = ()
    language_mode: str = "auto"  # auto | zh | en
    custom_prompt: str = ""
    retry: bool = False
    candidate_name: str = "候选人"


def _language_instruction(language_mode: str, question: str) -> str:
    if language_mode == "zh":
        return "【输出语言】中文。"
    if language_mode == "en":
        return "【输出语言】English."
    lang = detect_language(question)
    if lang == "en":
        return "【输出语言】English（本题是英文问题）。"
    return "【输出语言】中文（本题是中文问题）。除非题干明确要求用英文回答，否则用中文。"


def _qa_history_text(qa_history: Sequence[tuple[str, str]]) -> str:
    if not qa_history:
        return ""
    lines = []
    for i, (q, a) in enumerate(qa_history[-6:], start=1):
        q = (q or "").strip().replace("\n", " ")[:300]
        a = (a or "").strip().replace("\n", " ")[:400]
        lines.append(f"Q{i}: {q}\nA{i}: {a}")
    return "\n\n".join(lines)


def build_answer_messages(ctx: AnswerContext) -> List[dict]:
    """Builds the chat message list for one answer generation."""
    parts: List[str] = []

    if ctx.resume_text.strip():
        resume = ctx.resume_text.strip()[:6000]
        parts.append(f"【候选人简历】\n{resume}")
    if ctx.jd_text.strip():
        jd = ctx.jd_text.strip()[:2000]
        parts.append(f"【目标岗位 JD】\n{jd}")
    if ctx.custom_prompt.strip():
        parts.append(f"【候选人自定义要求（优先遵守）】\n{ctx.custom_prompt.strip()[:500]}")

    history = _qa_history_text(ctx.qa_history)
    if history:
        parts.append(f"【此前问答（可作为上下文，不要重复）】\n{history}")

    transcript = (ctx.interview_transcript or "").strip()
    if transcript:
        parts.append(f"【本场面试最近对话记录】\n{transcript[-1800:]}")

    parts.append(_language_instruction(ctx.language_mode, ctx.question or ""))
    parts.append(f"【当前问题】\n{(ctx.question or '').strip()}")
    if ctx.retry:
        parts.append("【注意】上一次的回答候选人不满意，请换一个角度、更简洁地重新回答。")

    user_content = "\n\n".join(parts)

    messages: List[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    if ctx.qa_history:
        # Natural-language few-shot history is in the prompt already; keep
        # the actual message list short so small-context models work too.
        pass
    messages.append({"role": "user", "content": user_content})
    return messages


def build_screenshot_messages(
    image_data_url: str,
    *,
    resume_text: str = "",
    jd_text: str = "",
    hint: str = "",
    language_mode: str = "auto",
) -> List[dict]:
    """Builds the message list for screenshot solving (vision model)."""
    context_lines = []
    if resume_text.strip():
        context_lines.append("【候选人简历（仅作背景）】\n" + resume_text.strip()[:3000])
    if jd_text.strip():
        context_lines.append("【目标岗位 JD】\n" + jd_text.strip()[:1200])
    if hint.strip():
        context_lines.append("【补充说明】\n" + hint.strip()[:500])
    ctx = "\n\n".join(context_lines)
    text = "请解答这张截图里的题目。"
    if ctx:
        text += "\n\n" + ctx
    if language_mode == "zh":
        text += "\n\n【输出语言】中文。"
    elif language_mode == "en":
        text += "\n\n【输出语言】English."

    user_content = [
        {"type": "text", "text": text},
        {"type": "image_url", "image_url": {"url": image_data_url}},
    ]
    return [
        {"role": "system", "content": SCREENSHOT_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


SKIP_MARKER = "[[SKIP]]"


def is_skip_answer(text: str) -> bool:
    stripped = (text or "").strip()
    return stripped == SKIP_MARKER
