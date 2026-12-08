"""Offline demonstration using fictional identifiers; no messages are sent."""

import tempfile
from pathlib import Path

from support import Intake


def main():
    with tempfile.TemporaryDirectory() as folder:
        intake = Intake(Path(folder) / "demo.sqlite")
        examples = [
            ("V9礼包怎么领取", []),
            ("游戏id：1001000001", []),
            ("", [{"url": "https://example.invalid/vip-screenshot.png"}]),
            ("谢谢", []),
        ]
        print("本地模拟对话；不连接 QQ，不发送消息。")
        for number, (text, attachments) in enumerate(examples, 1):
            print("\n玩家：", text or "[模拟图片]")
            reply = intake.process("fictional-user", str(number), text, attachments)
            print("程序：", reply or "[不回复]")


if __name__ == "__main__":
    main()
