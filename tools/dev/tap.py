"""开发用：在游戏窗口点击（或只截图），等待后截图，用于探索界面。

用法:
    python tools/dev/tap.py 640 360 --wait 2 --out debug/tap.png   # 点击 (640, 360)
    python tools/dev/tap.py --out debug/now.png                    # 只截图
    python tools/dev/tap.py 640 500 --to 640 200 --out debug/swipe.png  # 滑动
坐标为 1280×720 下的坐标。需要以管理员身份运行。
"""

import argparse
import re
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

from maa.controller import Win32Controller
from maa.define import MaaWin32InputMethodEnum as Input
from maa.define import MaaWin32ScreencapMethodEnum as Screencap
from maa.toolkit import Toolkit


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("x", type=int, nargs="?")
    p.add_argument("y", type=int, nargs="?")
    p.add_argument("--to", type=int, nargs=2, metavar=("X2", "Y2"), help="滑动终点")
    p.add_argument("--duration", type=int, default=500, help="滑动时长 ms")
    p.add_argument("--hold", type=int, default=0, help="长按 ms 后再拖动（配合 --to）")
    p.add_argument("--key", type=int, help="先按一个虚拟键码（如 27=ESC），用 --keyboard 指定方式")
    p.add_argument("--mouse", default="PostMessageWithCursorPos", help="鼠标方式，如 Seize（前台）")
    p.add_argument("--keyboard", default="Seize", help="键盘方式（游戏只认前台 Seize）")
    p.add_argument("--wait", type=float, default=2.0)
    p.add_argument("--out", default="debug/tap.png")
    p.add_argument("--title", default=r"^AzurPromiliaJP$")
    p.add_argument("--class", dest="cls", default=r"^UnityWndClass$")
    a = p.parse_args()

    w = next((w for w in Toolkit.find_desktop_windows()
              if re.search(a.title, w.window_name) and re.search(a.cls, w.class_name)), None)
    if w is None:
        print("没有找到游戏窗口")
        return 1

    ctrl = Win32Controller(w.hwnd, screencap_method=Screencap.PrintWindow,
                           mouse_method=getattr(Input, a.mouse),
                           keyboard_method=getattr(Input, a.keyboard))
    ctrl.post_connection().wait()
    ctrl.post_screencap().wait()  # 先截一次，确定缩放比例

    if a.key is not None:
        ctrl.post_click_key(a.key).wait()
        time.sleep(a.wait)

    if a.x is not None and a.y is not None:
        if a.to and a.hold:
            # 长按拖动：按下 → 停留 → 分步移动 → 抬起
            ctrl.post_touch_down(a.x, a.y).wait()
            time.sleep(a.hold / 1000)
            steps = 20
            for i in range(1, steps + 1):
                x = a.x + (a.to[0] - a.x) * i // steps
                y = a.y + (a.to[1] - a.y) * i // steps
                ctrl.post_touch_move(x, y).wait()
                time.sleep(a.duration / 1000 / steps)
            time.sleep(0.2)
            ctrl.post_touch_up().wait()
        elif a.to:
            ctrl.post_swipe(a.x, a.y, a.to[0], a.to[1], a.duration).wait()
        else:
            ctrl.post_click(a.x, a.y).wait()
        time.sleep(a.wait)

    img = ctrl.post_screencap().wait().get()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.ascontiguousarray(img[:, :, ::-1])).save(out)
    print(f"saved {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
