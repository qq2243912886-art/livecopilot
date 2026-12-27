"""Scripted ASR transcript + fake streaming LLM for local demos/smoke tests."""
from __future__ import annotations

import threading
import time
from typing import Iterator, List, Tuple

from .prompts import AnswerContext

# (delay_seconds, kind, text) consumed by MockASR
DEMO_SCRIPT: List[Tuple[float, str, str]] = [
    (2.5, "final", "你好，能听到我说话吗？"),
    (4.5, "final", "好的，那我们开始今天的面试。"),
    (5.5, "final", "请先做一个简单的自我介绍。"),
    (10.0, "partial", "那你提到负责了推荐系统的召回链"),
    (11.5, "final", "那你提到负责了推荐系统的召回链路，能具体说说你在里面做了什么吗？"),
    (16.0, "partial", "那如果线上召回延迟突然升高，你会怎么"),
    (18.0, "final", "那如果线上召回延迟突然升高，你会怎么排查？"),
]

DEMO_RESUME = """张三 | 后端 / 推荐系统工程师
3 年经验，擅长 Go / Python，负责过亿级请求的推荐召回服务。
- 主导召回链路重构：QPS 8000，P99 从 120ms 降到 45ms，服务器成本下降 30%。
- 搭建特征实时更新管道（Kafka + Flink），特征延迟从 5 分钟降到 3 秒。
- 熟练使用 Redis、MySQL、Kafka、Kubernetes；有 A/B 实验与全链路压测经验。"""


class FakeLLM:
    """Streams canned answers with a small delay — no network, no API key."""

    def __init__(self, delay: float = 0.012):
        self.delay = delay

    def _chunks(self, text: str, cancel_event: threading.Event | None) -> Iterator[str]:
        for i in range(0, len(text), 3):
            if cancel_event is not None and cancel_event.is_set():
                return
            yield text[i:i + 3]
            time.sleep(self.delay)

    def stream_answer(self, ctx: AnswerContext, *, cancel_event=None, model=None) -> Iterator[str]:
        q = (ctx.question or "").strip()
        if "自我介绍" in q:
            text = (
                "核心要点\n"
                "- 3 年推荐系统后端经验，主语言 Go/Python\n"
                "- 主导召回链路重构，P99 120ms→45ms，成本降 30%\n"
                "- 熟悉 Kafka/Flink/Redis/K8s 与 A/B 实验\n\n"
                "参考回答\n"
                "面试官您好，我是张三，有 3 年后端与推荐系统经验，主要做推荐召回服务。"
                "我主导过召回链路重构，把核心接口 QPS 做到 8000，P99 延迟从 120 毫秒降到 45 毫秒，"
                "服务器成本下降 30%。同时我搭建了基于 Kafka 和 Flink 的实时特征管道，把特征延迟从 5 分钟降到 3 秒。"
                "技术上我常用 Go、Python，也熟悉 Redis、MySQL、Kubernetes 和 A/B 实验，"
                "比较擅长在性能和稳定性之间做权衡。"
            )
        elif "排查" in q or "延迟" in q:
            text = (
                "核心要点\n"
                "- 先看监控大盘：分位延迟、错误率、流量是否突增\n"
                "- 定位链路：入口→召回→特征→排序，逐段看耗时\n"
                "- 检查依赖：Redis/数据库/Kafka 与下游超时\n"
                "- 止损：限流、降级、切备份链路，再定位根因\n\n"
                "参考回答\n"
                "我会先看监控，确认是全局延迟升高还是局部实例，重点看 P99、错误率和 QPS 是否突增。"
                "然后按入口、召回、特征、排序逐段排查耗时，判断是计算变慢还是依赖抖动，比如 Redis 命中率下降、"
                "数据库慢查询或者下游超时。同时我会先做止损，比如限流、降级到兜底召回或切到备份链路，"
                "等大盘恢复后再结合链路追踪、日志和变更记录定位根因。"
            )
        elif "召回" in q or "项目" in q:
            text = (
                "核心要点\n"
                "- 负责召回服务的性能与稳定性，QPS 8000\n"
                "- 重构召回链路：缓存 + 并发请求 + 超时治理，P99 降 62%\n"
                "- 建实时特征管道，延迟 5 分钟→3 秒\n\n"
                "参考回答\n"
                "我在这个项目里主要负责召回服务的性能和稳定性。原来的链路是串行请求多个召回源，"
                "高峰期 P99 会超过 120 毫秒。我做了三件事：第一是把多路召回改成并发并加了超时与降级，"
                "第二是给热点请求加本地缓存，第三是搭了一套 Kafka 加 Flink 的实时特征管道，"
                "把特征延迟从 5 分钟降到 3 秒。最后接口 QPS 稳定在 8000，P99 降到 45 毫秒，"
                "服务器成本也下降了 30%。"
            )
        else:
            text = (
                "核心要点\n"
                "- 结合简历中的项目经历作答\n"
                "- 先讲背景与目标，再讲做法与结果\n\n"
                "参考回答\n"
                "这个问题我会结合我在推荐系统召回服务上的经历来回答。"
                "当时的核心目标是同时降低延迟和成本，我负责链路重构和实时特征管道建设，"
                "最终把 P99 延迟降到 45 毫秒、成本下降 30%。"
            )
        yield from self._chunks(text, cancel_event)

    def stream_screenshot_solution(
        self,
        png_bytes: bytes,
        *,
        resume_text: str = "",
        jd_text: str = "",
        hint: str = "",
        language_mode: str = "auto",
        cancel_event=None,
    ) -> Iterator[str]:
        text = (
            "题目：实现 LRU 缓存（示例演示答案）\n"
            "思路：哈希表 + 双向链表，get/put 均为 O(1)。\n\n"
            "```python\n"
            "class LRUCache:\n"
            "    def __init__(self, capacity: int):\n"
            "        ...\n"
            "```\n"
            "复杂度：时间 O(1)，空间 O(capacity)。"
        )
        yield from self._chunks(text, cancel_event)
