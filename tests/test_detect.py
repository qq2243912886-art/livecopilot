from livecopilot.detect import QuestionDetector, is_logistics, is_question


def test_is_question_cases():
    assert is_question("请先做一个简单的自我介绍。")
    assert is_question("那你提到负责了推荐系统的召回链路，能具体说说你在里面做了什么吗？")
    assert is_question("Why do you want to leave your current job?")
    assert is_question("Describe a time you led a cross-functional team.")
    assert not is_question("你好，能听到我说话吗？")
    assert not is_question("好的，那我们开始今天的面试。")
    assert not is_question("嗯")
    assert not is_question("稍等一下")
    assert not is_question("共享一下屏幕")
    assert not is_question("我们公司位于杭州。")


def test_logistics():
    assert is_logistics("能听到我说话吗？")
    assert is_logistics("Can you hear me?")
    assert not is_logistics("请介绍一下你最有成就感的项目")


def test_detector_coalesces_fragments_and_settle():
    d = QuestionDetector(settle_ms=500, min_chars=6)
    d.observe("那我们聊一个项目问题", now=100.0)
    assert d.poll(100.1) is None
    d.observe("请介绍一下你负责的召回链路", now=100.2)
    # deadline armed at 100.2 + 0.5
    assert d.poll(100.5) is None
    q = d.poll(100.8)
    assert q is not None and "召回链路" in q and "项目问题" in q
    # consumed
    assert d.poll(101.0) is None


def test_detector_ignores_logistics_and_neutral():
    d = QuestionDetector(settle_ms=200)
    d.observe("能听到我说话吗？", now=1.0)
    d.observe("嗯", now=1.1)
    assert d.poll(5.0) is None


def test_detector_force_and_reset():
    d = QuestionDetector(settle_ms=300)
    d.observe("请说说你的项目", now=1.0)
    q = d.force()
    assert q == "请说说你的项目"
    assert d.poll(99.0) is None
    d.observe("请说说你的项目", now=2.0)
    d.reset()
    assert d.poll(99.0) is None


def test_question_with_leadin_fragment():
    # "好的，那我们开始今天的面试。" arrives as its own fragment before the ask.
    combined = "好的，那我们开始今天的面试。 请先做一个简单的自我介绍。"
    assert is_question(combined)
    d = QuestionDetector(settle_ms=500)
    d.observe("好的，那我们开始今天的面试。", now=4.5)
    d.observe("请先做一个简单的自我介绍。", now=5.5)
    assert d.poll(5.9) is None
    q = d.poll(6.05)
    assert q and "自我介绍" in q
