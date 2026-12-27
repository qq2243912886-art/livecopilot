# LiveCopilot（Windows）— 实时面试 AI 辅助复刻版

基于对 HireMe AI 0.3.51（Electron）安装包的逆向分析，复刻其核心链路：

- **系统音频回环捕获**：WASAPI loopback（`PyAudioWPatch`），抓面试官的声音，不依赖虚拟声卡
- **实时语音转写**：DashScope `qwen3-asr-flash-realtime` / OpenAI Realtime / Deepgram / Mock
- **实时识别作答**：问题检测（问号、疑问词、祈使请求、静音合并）+ 流式 LLM 回答
- **流式回答**：OpenAI 兼容 `/chat/completions` SSE，逐字上屏
- **截屏解题**：`Ctrl+Shift+C` 全屏框选 → 视觉模型解题（选择题 / 编程题 / 问答题）
- **共享屏幕不可见浮窗**：`SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE=0x11)` + `WS_EX_TOOLWINDOW/NOACTIVATE`
- **简历 / JD 上下文**：`Ctrl+Shift+I` 粘贴简历与岗位 JD，回答优先引用简历事实

逆向细节见 [`docs/RE_HireMe_AI.md`](docs/RE_HireMe_AI.md)。

---

## 1. 运行环境

| 项 | 要求 |
|---|---|
| 系统 | Windows 10 **2004（build 19041）及以上** / Windows 11（`WDA_EXCLUDEFROMCAPTURE` 需要此版本） |
| Python | 3.10 – 3.12（64 位） |
| 麦克风（可选） | 仅开启候选人声道时需要 |
| 输出设备 | 扬声器/耳机（loopback 从默认输出设备抓声音；面试时声音要从扬声器/耳机正常播放） |

## 2. 安装

```bat
cd livecopilot
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

> `pyaudiowpatch` 与 `keyboard` 只在 Windows 上安装（`requirements.txt` 已带平台条件）。

## 3. 配置

配置目录：`%APPDATA%\LiveCopilot\config.json`（首次运行会自动写出默认配置；也可用 `--config path` 指定）。
优先级：环境变量 > `config.json` > 默认值。

最常用的环境变量：

| 环境变量 | 说明 |
|---|---|
| `DASHSCOPE_API_KEY` | DashScope 密钥（默认识别 provider = `dashscope`） |
| `LLM_BASE_URL` | OpenAI 兼容接口，例如 `https://api.deepseek.com/v1`、`https://api.openai.com/v1`、`http://localhost:11434/v1` |
| `LLM_API_KEY` | LLM 密钥（也可用 `OPENAI_API_KEY`） |
| `LLM_MODEL` | 回答模型，例如 `deepseek-chat`、`gpt-4o-mini`、`qwen-plus` |
| `VISION_MODEL` | 截图解题模型（留空则复用 `LLM_MODEL`） |
| `ASR_PROVIDER` | `dashscope` / `openai` / `deepgram` / `mock` |
| `DEEPGRAM_API_KEY` / `OPENAI_API_KEY` | 对应 provider 的密钥 |

`config.json` 关键字段（默认值）：

```jsonc
{
  "llm": {
    "base_url": "https://api.openai.com/v1",
    "api_key": "",
    "model": "gpt-4o-mini",
    "vision_model": "",
    "temperature": 0.6,
    "max_tokens": 900
  },
  "asr": {
    "provider": "dashscope",                       // dashscope | openai | deepgram | mock
    "api_key": "",
    "dashscope_url": "wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime",
    "language": "zh",                              // zh | en | ""
    "vad_silence_ms": 500
  },
  "detection": { "auto_answer": true, "settle_ms": 650, "min_chars": 6 },
  "context": { "resume_text": "", "jd_text": "", "custom_prompt": "" },
  "capture_mic": false,                            // true: 额外抓麦克风，作为“候选人”声道显示
  "hotkeys": {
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
    "end_session": "ctrl+shift+q"
  }
}
```

## 4. 启动

```bat
.venv\Scripts\activate
python -m livecopilot
```

- 填简历：`Ctrl+Shift+I`（弹窗里粘贴简历 / JD / 自定义提示词 → 保存）
- 开始面试：确认扬声器有声音，浮窗状态显示「监听中 · 系统音频捕获中」
- 自动回答：识别到面试官提问并停顿约 0.65 秒后自动流式作答
- 手动回答：`Ctrl+Enter`（对最近识别到的文本立即作答）
- 截图解题：`Ctrl+Shift+C` → 拖拽框选题目 → 视觉模型流式解答
- 结束：`Ctrl+Shift+Q`

（也可用 `python run_livecopilot.py` 启动，等价于 `python -m livecopilot`。）

### 热键速查

| 热键 | 功能 |
|---|---|
| `Ctrl+Shift+H` | 显示/隐藏浮窗 |
| `Ctrl+Enter` | 立即回答（用最近识别到的问题） |
| `Ctrl+Backspace` | 重试上一题 |
| `Ctrl+Shift+C` | 截屏解题（区域框选） |
| `Ctrl+Shift+P` | 暂停 / 恢复采集（暂停时不喂 ASR） |
| `Ctrl+Shift+A` | 自动回答 开 / 关 |
| `Ctrl+Shift+T` | 浮窗点击穿透 开 / 关 |
| `Ctrl+Shift+I` | 简历 / JD / 自定义提示词 |
| `Ctrl+↑` / `Ctrl+↓` | 滚动答案 |
| `Ctrl+Shift+Q` | 结束会话并退出 |

## 5. 「共享屏幕不可见」是怎么实现的

`overlay.py` 的 `showEvent` 调用 `win_native.apply_stealth(hwnd)`：

```python
# win_native.py
WDA_EXCLUDEFROMCAPTURE = 0x11   # Windows 10 2004+，值为 17（与 HireMe 0.3.51 一致）
WDA_MONITOR = 0x01              # 旧系统回退：捕获时显示黑块

SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)  # 失败再试 WDA_MONITOR
SetWindowLongPtr(hwnd, GWL_EXSTYLE, WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)  # 不进任务栏/Alt-Tab
```

效果与边界：

- 生效于 Windows 10 2004+：BitBlt、PrintWindow、DXGI Desktop Duplication、Windows Graphics Capture
  都拿不到该窗口 → Zoom / Teams / Google Meet / 腾讯会议 / 飞书 / OBS / Electron `desktopCapturer` 共享屏幕时不可见；
- 其实现与逆向得到的 HireMe AI 做法一致（`WDA_EXCLUDEFROMCAPTURE = 17` + `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`）；
- 我们自己的截图解题使用 `QScreen.grabWindow`，在 Windows 上同样不会把浮窗本身拍进去；
  Linux/macOS 开发模式下不调用该 API（`--demo` 仅用于界面/逻辑调试）。

## 6. 无 Windows 环境下的开发与验证

Linux/macOS 上无法捕获 WASAPI 与调用 `SetWindowDisplayAffinity`，但核心逻辑可完整跑通：

```bash
python -m pytest -q                       # 24 个单元测试：检测/提示词/SSE/ASR 事件/配置
QT_QPA_PLATFORM=offscreen PYTHONPATH=src python -m livecopilot --demo --smoke 24
# 演示模式：Mock ASR 脚本 + 本地假回答
# 输出 SMOKE_SUMMARY {'transcript_lines': 5, 'qa_answers': 3, ...}
```

`--demo` 走的是完整的真实链路（MockASR → QuestionDetector → 流式输出 → 浮窗控件），只是
ASR 文本与 LLM 回答是脚本化的；`--mock` 同理但不带示例简历与脚本问题。

## 7. 打包为 Windows 单文件 exe

在 Windows 上执行：

```bat
build_windows.bat
```

脚本会创建 venv、安装依赖与 PyInstaller，并产出 `dist\LiveCopilot.exe`
（`--onefile --windowed`，隐藏控制台）。若需调试可用 `--mock` / `--demo` 参数直接运行 exe。

## 8. 目录结构

```
livecopilot/
├── build_windows.bat          # PyInstaller 打包脚本
├── run_livecopilot.py         # 打包入口 / python run_livecopilot.py
├── requirements.txt
├── pyproject.toml
├── docs/
│   └── RE_HireMe_AI.md        # 安装包逆向分析报告
├── tools/
│   └── deob_js_strings.js     # HireMe 混淆字符串还原脚本
├── src/livecopilot/
│   ├── __main__.py            # CLI 入口
│   ├── app.py                 # 控制器：音频→ASR→检测→LLM→浮窗
│   ├── audio.py               # WASAPI loopback / 麦克风采集（16 kHz PCM）
│   ├── asr.py                 # DashScope / OpenAI / Deepgram / Mock 流式识别
│   ├── detect.py              # 问题检测 + 碎片合并 + 静默结算
│   ├── prompts.py             # 系统提示词 / 简历优先 / 语言跟随
│   ├── llm.py                 # OpenAI 兼容 SSE 流式客户端 + 截图解题
│   ├── overlay.py             # PySide6 透明置顶浮窗
│   ├── region.py              # 全屏框选截屏（Ctrl+Shift+C）
│   ├── win_native.py          # SetWindowDisplayAffinity 等 Win32 封装
│   ├── hotkeys.py             # 全局热键
│   ├── context_dialog.py      # 简历 / JD 编辑弹窗
│   └── demo.py                # Mock 脚本与假 LLM（演示/冒烟）
└── tests/                     # pytest 单元测试
```

## 9. 已知边界

- ASR 服务商协议以各官方文档为准；DashScope 需自行开通并获取 API Key（复刻版不依赖 HireMe 的后端/代理）。
- 声纹说话人分离（HireMe 的 `campplus_zh_en.onnx`）未复刻：本版用「回环=面试官、麦克风=候选人」双声道区分，默认只抓回环。
- 截图解题需要 `vision_model`（或 `model`）支持图片输入；纯文本模型会返回 400。
- 答案质量取决于所选 LLM；提示词已按 HireMe 的行为对齐（语言跟随提问、先要点后参考回答、简历优先、流程闲聊返回 `[[SKIP]]`）。
