"""用系统级真实鼠标（SendInput）在游戏窗口里长按拖拽，坐标为 1280×720 基准。

用法: python tools/dev/drag.py x1 y1 x2 y2 [--hold 800] [--duration 800]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from realmouse import drag, find_game_hwnd  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("coords", type=int, nargs=4)
    p.add_argument("--hold", type=int, default=800)
    p.add_argument("--duration", type=int, default=800)
    a = p.parse_args()
    hwnd = find_game_hwnd()
    if not hwnd:
        print("没有找到游戏窗口")
        return 1
    drag(hwnd, *a.coords, hold_ms=a.hold, move_ms=a.duration)
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
