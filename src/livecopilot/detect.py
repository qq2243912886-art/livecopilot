"""Question detection for streaming interview transcripts.

Strategy (kept deliberately lightweight and deterministic so it runs with no
extra model call):

* An utterance is a *candidate question* when it ends in a question mark, or
  contains an interrogative / imperative-ask pattern in Chinese or English.
* Fragments are coalesced: after a fragment arrives we arm a deadline
  (``settle_ms``).  When the deadline passes without new fragments and the
  accumulated text is still a question, it fires.
* Logistics chatter ("can you hear me", "share your screen", "稍等一下") and
  pure backchannel ("嗯", "ok", "好的") never fire.
"""
from __future__ import annotations

import re
import time
from typing import List, Optional

_NEUTRAL = re.compile(
    r"^(?:好|好的|嗯|嗯嗯|呃|啊|哦|ok|okay|对|对的|行|可以|没问题|你好|您好|哈喽|"
    r"那个|谢谢|抱歉|不好意思|是|是的|明白|知道了|收到|好的呀|好嘞)+[\s。.!！,，~]*$",
    re.I,
)

_ZH_LOGISTICS = re.compile(
    r"(能听到(我)?(说话|声音)?吗|听得见吗|声音(可以|清楚|正常)吗|"
    r"(共享|分享|投)(一下)?(你的)?屏幕|能看到(我的)?屏幕吗|看一下屏幕|"
    r"稍等(一下|一下下|片刻)?|等一下|等会儿|"
    r"麦克风|摄像头|掉线|卡了|卡顿|网络(不好|卡)|"
    r"我们(开始|继续)吧|可以开始了|准备好了吗)"
)
_EN_LOGISTICS = re.compile(
    r"(can you hear me|do you hear me|am i audible|can you see my screen|"
    r"share (your|the) screen|give me (a|one) (second|moment|minute)|"
    r"hold on|one moment|let'?s (start|begin)|are you ready)",
    re.I,
)

# Interrogatives in Chinese.
_ZH_QUESTION = re.compile(
    r"(什么|啥|怎么|怎样|为什么|为何|如何|哪|谁|几[个位种年]|多少|多久|多大|"
    r"能不能|能否|可不可以|是否|有没有|是不是|对不对|"
    r"请问|请问一下|"
    r"吗[？?]?$|呢[？?]?$|"
    r"有哪些|哪方面|哪些方面|区别|异同|优缺点|利弊|哪种|哪个|"
    r"谈谈|说一说|说说|讲讲|聊一聊|聊聊|自我介绍|介绍一下|介绍下|介绍一下自己|"
    r"举个例子|举例说明|描述一下|解释一下|说明一下|分析一下)"
)

# Imperative asks that are questions even without a question word.
# Not anchored: transcripts often arrive with a lead-in fragment in front
# ("好的，那我们开始今天的面试。 请先做一个简单的自我介绍。").
_ZH_IMPERATIVE_ASK = re.compile(
    r"(?:请(?:你)?|麻烦(?:你)?|你能不能|你可不可以|你可以|能否|能不能|可不可以|可以|你来说说|你说说|"
    r"帮我|给大家|向我们|我们|咱们)"
    r"[^。！？!?\n]{0,14}?"
    r"(?:介绍|说说|讲讲|谈谈|聊|描述|解释|说明|分析|设计|写|手写|实现|举例|举一个|讲一下|说一下|"
    r"做一下|做个|回答|分享)"
)

_EN_QUESTION = re.compile(
    r"(\?|？)\s*$|"
    r"^(what|why|how|when|where|who|which|whose|whom|do you|did you|have you|has you|"
    r"are you|is your|was your|would you|could you|can you|will you|tell me|"
    r"describe|explain|walk me through|give me|share|talk about|"
    r"what's|what is|what are|what was|how do|how would|why do|why did|"
    r"tell us|talk us)", re.I | re.M
)

_EN_IMPERATIVE_ASK = re.compile(
    r"\b(please|kindly)\b.{0,30}\b(describe|explain|tell|walk|give|share|talk|write|design|implement|solve)\b|"
    r"^(describe|explain|tell me|walk me through|give me|share|talk about|write|design|implement|solve)\b",
    re.I,
)

_SENTENCE_END = re.compile(r"[.。!！?？]$")


def is_logistics(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return True
    if len(t) <= 40 and _ZH_LOGISTICS.search(t):
        return True
    if len(t) <= 80 and _EN_LOGISTICS.search(t):
        return True
    # "能听到吗？请介绍一下你自己" -> the second half is a real question.
    # Only treat as logistics when there is no other interrogative content.
    rest = _ZH_LOGISTICS.sub("", t)
    rest = _EN_LOGISTICS.sub("", rest)
    return bool(_NEUTRAL.match(rest))


def is_question(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if _NEUTRAL.match(t):
        return False
    if is_logistics(t):
        return False
    if t.endswith(("?", "？")):
        return True
    if _ZH_QUESTION.search(t) or _ZH_IMPERATIVE_ASK.search(t):
        return True
    if _EN_QUESTION.search(t) or _EN_IMPERATIVE_ASK.search(t):
        return True
    return False


class QuestionDetector:
    """Coalesces transcript fragments and decides when to fire an answer."""

    def __init__(self, settle_ms: int = 650, min_chars: int = 6, max_question_chars: int = 800):
        self.settle_s = max(0.05, settle_ms / 1000.0)
        self.min_chars = max(1, min_chars)
        self.max_question_chars = max(20, max_question_chars)
        self._pending: List[str] = []
        self._deadline: Optional[float] = None
        self._armed_for: str = ""
        self.last_final: str = ""

    # ------------------------------------------------------------------
    def observe(self, text: str, now: Optional[float] = None) -> None:
        """Feed one final transcript fragment from the interviewer channel."""
        now = time.monotonic() if now is None else now
        t = (text or "").strip()
        if not t:
            return
        self.last_final = t
        if _NEUTRAL.match(t):
            return
        if is_logistics(t) and not (t.endswith(("?", "？")) and len(t) > 40):
            # Pure logistics / backchannel: not a question, clear nothing.
            return

        self._pending.append(t)
        combined = self.combined()
        if len(combined) > self.max_question_chars:
            # keep the tail, where the actual question usually is
            self._pending = [combined[-self.max_question_chars:]]

        combined = self.combined()
        if is_question(combined):
            self._deadline = now + self.settle_s
            self._armed_for = combined
        else:
            # Not (yet) a question; if it is a long statement, wait a little
            # so a following question fragment can join, but do not fire.
            self._deadline = None
            self._armed_for = ""

    # ------------------------------------------------------------------
    def combined(self) -> str:
        return " ".join(x.strip() for x in self._pending if x.strip()).strip()

    def poll(self, now: Optional[float] = None) -> Optional[str]:
        """Return the settled question text once the deadline passes."""
        now = time.monotonic() if now is None else now
        if self._deadline is None or now < self._deadline:
            return None
        combined = self.combined()
        self._deadline = None
        self._armed_for = ""
        if len(combined) < self.min_chars or not is_question(combined):
            return None
        self._pending = []
        return combined

    def force(self, text: Optional[str] = None) -> str:
        """Manual answer (Ctrl+Enter) — use the given text or the latest one."""
        if text is not None and text.strip():
            q = text.strip()
        else:
            q = self.combined() or self.last_final
        self._pending = []
        self._deadline = None
        self._armed_for = ""
        return q.strip()[: self.max_question_chars]

    def peek(self) -> str:
        return self._armed_for or self.combined()

    def reset(self) -> None:
        self._pending = []
        self._deadline = None
        self._armed_for = ""
        self.last_final = ""
