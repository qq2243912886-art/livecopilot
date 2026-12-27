# HireMe AI 0.3.51 逆向分析报告（Windows 安装包）

> 样本：`HireMe.AI-Setup-0.3.51.exe`（137,137,835 bytes）
> 下载地址：`https://interviewasssistant.com/releases/HireMe.AI-Setup-0.3.51.exe`
> 安装包解包后的原始文件位于 `../extracted/`，反混淆脚本见 `tools/deob_js_strings.js`。

## 1. 样本获取与解包

| 步骤 | 结果 |
|---|---|
| `file` / PE 头 | `MZ`，PE 头偏移 `0xD8`；manifest 为 `Nullsoft.NSIS.exehead`（**NSIS 3.04**），`asInvoker` |
| `7z x HireMe.AI-Setup-0.3.51.exe` | 内部 `$PLUGINSDIR/app-64.7z`（136 MB）+ NSIS 插件（`nsis7z.dll`、`nsExec.dll`、`UAC.dll` 等） |
| `7z x app-64.7z` | Electron 应用：`Electron.exe`（205 MB）、`resources/app.asar`（75 MB）、`resources/app.asar.unpacked`、`resources/speaker/` |
| `asar extract` | 7,356 个条目：`out/main/index.js`（2.27 MB，混淆）、`out/main/region-capture.js`、`out/main/worker.js`、`out/preload/index.js`、`out/renderer/assets/*`、`src/main/m-solve.html`、`src/main/mobile-page.html` |
| 其他 | `resources/app-update.yml`（electron-updater）、`resources/speaker/campplus_zh_en.onnx`（28 MB）+ `ort-wasm-simd-threaded.{mjs,wasm}` |

`package.json` 关键依赖（版本见原始文件）：

- `audiotee ^0.0.7`、`native-audio-node ^0.3.5` —— 原生音频捕获（系统输出回环 / 麦克风）
- `@deepgram/sdk ^4.11.3` —— Deepgram 流式识别
- `openai ^6.18.0`、`@anthropic-ai/sdk ^0.78.0` —— 流式 LLM
- `koffi ^2.15.2` —— FFI，直接调用 Win32 API
- `onnxruntime-web 1.24.3` —— 声纹 / VAD（worker 线程）
- `pdfjs-dist`、`mammoth`、`docx` —— 简历解析 / 导出
- `electron-updater`、`ws`、`https-proxy-agent`、`socks-proxy-agent`

混淆方式：javascript-obfuscator（字符串数组 + 自定义 base64/URI 解码器 + 数组轮转）。
`tools/deob_js_strings.js` 的方法是从每个 bundle 中提取「字符串数组函数 + 解码函数 + 轮转 IIFE」，
在 `vm` 沙箱里还原，再把 `_0xDEC(n)` 调用替换成字面量。main bundle 还原了 2,456 处调用。

## 2. 核心机制（代码证据）

### 2.1 窗口「共享屏幕不可见」

`out/main/index.js`（反混淆后）中直接可见一组 Win32 常量与调用：

```js
const WDA_EXCLUDEFROMCAPTURE = 17,      // 0x11
      GWL_EXSTYLE = -20,
      WS_EX_NOACTIVATE = 134217728,     // 0x08000000
      WS_EX_TOOLWINDOW = 128,           // 0x80
      WS_EX_APPWINDOW = 262144,         // 0x40000
      SWP_NOMOVE = 2, SWP_NOSIZE = 1, SWP_NOZORDER = 4, SWP_FRAMECHANGED = 32;
```

窗口处理流程：

1. `SetWindowLongPtr(hwnd, GWL_EXSTYLE, ...)` 设置 `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`，去掉 `WS_EX_APPWINDOW`；
2. `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE /*17*/)`（通过 **koffi FFI**；失败时回退 PowerShell `Add-Type` 内联 C# 调用）；
3. 调用 `GetWindowDisplayAffinity(hwnd, &aff)` 回读校验 `aff === 17`，日志前缀 `[WinStealt...]`；
4. 浮窗是独立 `BrowserWindow`（`#/overlay`、`#/notes`、`#/opacity-preview`），透明背景，`data-window="overlay"`。

> 效果：Windows 10 2004（build 19041）及以上，`WDA_EXCLUDEFROMCAPTURE` 使窗口不出现在
> BitBlt / PrintWindow / DXGI Desktop Duplication / Windows Graphics Capture 的捕获结果里，
> 因此对 Zoom、Teams、Meet、腾讯会议、OBS、Electron `desktopCapturer` 的共享屏幕都不可见。

### 2.2 系统音频回环 + 麦克风

- 系统音频：`audiotee`（原生可执行文件，`path.join(process.resourcesPath, "audiotee")`），
  以子进程方式启动，`new AudioTee({ sampleRate: 16000, ... })`，拿到 16 kHz PCM 后喂给 ASR；
  错误文案：`系统音频捕获不可用（audiotee 未加载）`。
- 麦克风：`native-audio-node`，`new NativeAudio({ sampleRate: 16000, frameSize: 128, ... })`。
- 说话人区分：`SpeakerSeparator` / `SpeakerEngine` + `worker.js`（onnxruntime-web）加载
  `resources/speaker/campplus_zh_en.onnx`，维护 PCM ring / utterance marks / labeler / prefetch，
  用声纹 embedding 给「面试官 / 候选人」打标签；另有正则过滤器
  `ZH_NEUTRAL`、`ZH_LOGISTICS`、`EN_LEAD/EN_TAIL` 等，把设备/流程用语（“能听到吗”“共享一下屏幕”“稍等”）
  判为 `SKIP`，不进入回答流程。

### 2.3 流式语音识别（ASR）

main bundle 中的配置字符串：

```js
const ASR_MODEL = "qwen3-asr-flash-realtime";
const DASHSCOPE_REALTIME_URL =
  "wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=" + ASR_MODEL;
const AI_PROXY_URL = process.env.AI_PROXY_URL || "https://47.115.41.141/ai";
const PROXY_WS_URL = AI_PROXY_URL.replace("http://","ws://").replace("https://","wss://") + "/ws/asr";
```

- 主用 **阿里云 DashScope Qwen3-ASR-Flash-Realtime**（或自建代理 `/ws/asr`），备用 **Deepgram**；
- `QwenASRManager`：断线重连（最多 15 次、指数退避）、离线缓冲 192 KB、10 s keepalive、
  静音门控（`clientVadEnabled`、`vadEnergyThreshold=0.012`、2 帧起 / 8 帧停）、
  主链路卡顿探测与切换（`PRIMARY_STALL_*`）、会话结束 `session.finish`；
- 服务端事件（Qwen-ASR-Realtime）：`conversation.item.input_audio_transcription.text`（增量，`text+stash`）、
  `...completed`（最终 `transcript`）、`input_audio_buffer.speech_started/stopped`、`error`。

### 2.4 回答生成（流式 LLM）

- main 进程直接使用 OpenAI / Anthropic SDK 进行 SSE 流式生成；带 `StreamStallError`、
  `streamFallback`、`prompt_tokens/completion_tokens/total_tokens` 统计。
- 提示词（反混淆后可见的原文片段，复刻时保留其行为）：
  - 语言规则：`语言:默认【按本题问题本身的语言……英文题干用英文答…】`，
    例外：`「请用英文回答」「用英文自我介绍」`；
  - 简历优先：`……简历一律以上方简历为准`、`本节内容若与简历冲…`；
  - 上下文拼装：`候选人整场说的话`、`Q{n}: … \n A{n}: …`、`面试官/候选人` 对话记录；
  - 跳过闲聊：`……忽略,绝不要去回答它`、`不要替候选人反问`；
  - 语音截断判断器：`你是面试场景的语音截断判断器…`，判断 `INCOMPLETE / CONTINUE`，
    `有语气词/填充词（嗯、呃、那个），回答 INCOMPLETE`。
- 直接可见的后端端点：`/api/copilot/sessions`、`/api/asr-token`（`/api/asr-t...`）、
  `/api/auth/web-handoff`、`/api/analytics/event`、`/api/mock/...`、`/api/relay`、`/api/status`、`/api/version`；
  代理地址 `47.115.41.141`，证书名 `ai.interviewasssistant.com`
  （`LEGACY` 表对 `ai_proxy / asr_proxy / asr_bridge / solver / relay` 跳过证书校验或自定义 `checkServerIdentity`）。

### 2.5 截屏解题 / 区域选择

`out/main/region-capture.js`：

- 在 `data:text/html;charset=utf-8` 页面中弹出全屏选区（`crosshair`、`#selection`、`#hint`、`#thumbnail`）；
- 使用 Electron `desktopCapturer.getSources({ types: ['screen'] })` 取屏幕缩略图，
  `canvas` 上 `drawImage` → `ctx.getImageData` / `fillRect` → `toDataURL('image/png')`；
- 另有 `src/main/m-solve.html`、`mobile-page.html`（手机第二屏看答案，扫码同步）。

### 2.6 默认快捷键（Windows）

| 功能 | 快捷键 |
|---|---|
| 显隐浮窗 `toggleWindow` | Ctrl+Shift+H |
| 立即回答 `answerNow` | Ctrl+Enter |
| 重试 `retry` | Ctrl+Backspace |
| 截图解题 `capture` | Ctrl+Shift+C |
| 暂停/恢复 `togglePause` | Ctrl+Shift+P |
| 切换 Solver `toggleSolver` | Ctrl+Shift+S |
| 追加截图 `appendShot` | Ctrl+Shift+E |
| 切换回答模式 `toggleAnswerMode` | Ctrl+Shift+A |
| 聚焦输入 `focusInput` | Ctrl+Shift+I |
| 主窗口 `showMain` | Ctrl+Shift+M |
| 手机同步 `phoneSync` | Ctrl+Shift+L |
| 结束 `endSession` | Ctrl+Shift+Q |
| 移动浮窗 | Ctrl+Alt+方向键 |
| 滚动 | Ctrl+↑ / Ctrl+↓ |

## 3. 其他样本的获取情况

| 产品 | 下载地址 | 结果 |
|---|---|---|
| HireMe AI（即答侠） | `interviewasssistant.com/releases/HireMe.AI-Setup-0.3.51.exe` | ✅ 已下载并完整解包分析 |
| RealtimeCopilot | `realtimecopilots-1302030108.cos.ap-guangzhou.myqcloud.com/desktop/RealtimeCopilot-Setup-latest.exe` | ❌ 连接超时（本网络不可达 COS） |
| 面灵 AI | `api.mianlingai.com/mobile/download` → APK（70 KB） | ✅ 拉到的是 Android 安装器壳，桌面端安装包需登录后获取 |
| 面试猫 / 多面鹅 / Cuemate | 官网需登录/客户端下载 | 站点直连超时，未拿到安装包 |

因此本复刻以 HireMe AI 0.3.51 的架构与行为为蓝本，其余产品的公开功能页作为功能对齐参考。

## 4. 复刻映射表（HireMe → LiveCopilot）

| HireMe AI 机制 | LiveCopilot 实现 |
|---|---|
| `audiotee` WASAPI 回环（16 kHz PCM） | `audio.SystemLoopbackCapture`（PyAudioWPatch loopback，重采样 16 kHz 单声道） |
| `native-audio-node` 麦克风 | `audio.MicCapture` |
| `SpeakerSeparator` + `campplus_zh_en.onnx` 声纹分离 | 双通道区分（回环=面试官，麦克风=候选人），不做声纹 |
| Qwen3-ASR-Flash-Realtime / `/api/asr-token` | `asr.DashScopeRealtimeASR`（直连，用户自带 API Key） |
| Deepgram SDK | `asr.DeepgramASR` |
| `QwenASRManager` 断线重连 / 192 KB 缓冲 | `StreamingASR._run / feed`（最多 15 次退避重连，192 KB 待发缓冲） |
| `ZH_NEUTRAL / ZH_LOGISTICS` 过滤 | `detect.is_logistics / is_question` |
| 语音截断判断器 + 静音等待 | `detect.QuestionDetector`（问题词/问号 + `settle_ms` 合并碎片） |
| 系统提示词（语言/简历优先/要点+参考回答） | `prompts.SYSTEM_PROMPT` / `build_answer_messages` |
| SSE 流式回答 | `llm.LLMClient.stream_chat`（OpenAI 兼容 `/chat/completions`） |
| `SetWindowDisplayAffinity(17)` + `WS_EX_TOOLWINDOW/NOACTIVATE` | `win_native.set_display_affinity / set_tool_window`（失败回退 `WDA_MONITOR=0x01`） |
| `region-capture.js` + `desktopCapturer` | `region.RegionSelector`（QScreen.grabWindow 合成 → 拖拽裁剪 → PNG） |
| `globalShortcut` | `hotkeys.HotkeyManager`（`keyboard` 库） |
| Electron 浮窗 `#/overlay` | `overlay.OverlayWindow`（PySide6 无边框透明置顶窗口） |

## 5. 未复刻部分与说明

- 不依赖 HireMe 的后端与代理：所有请求直连用户自己配置的 LLM / ASR 服务商。
- 声纹说话人分离、手机第二屏（`mobile-page.html`）、简历 ATS 解析、模拟面试、题库、
  自动更新、支付/额度系统不在本次最小可用版本内。
