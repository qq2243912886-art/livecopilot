from __future__ import annotations

import argparse
import sys


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="livecopilot",
        description="实时面试辅助：系统音频转写 + 流式回答 + 截屏解题 + 共享屏幕不可见浮窗",
    )
    parser.add_argument("--config", default=None, help="config.json 路径（默认 %%APPDATA%%/LiveCopilot/config.json）")
    parser.add_argument("--mock", action="store_true", help="使用 Mock ASR（无需音频/API Key）")
    parser.add_argument("--demo", action="store_true", help="演示模式：Mock ASR + 脚本化回答 + 示例简历")
    parser.add_argument("--smoke", type=float, default=None, help="N 秒后自动退出并打印摘要（测试用）")
    parser.add_argument("--list-audio", action="store_true", help="列出 Windows WASAPI 回环/麦克风设备")
    args = parser.parse_args(argv)

    if args.list_audio:
        from .audio import list_audio_devices

        print("\n".join(list_audio_devices()))
        return 0

    from .app import run

    return run(
        mock=args.mock,
        demo=args.demo,
        config=args.config,
        smoke_seconds=args.smoke,
    )


if __name__ == "__main__":
    sys.exit(main())
