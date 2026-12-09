"""开发用：连接 Win32 窗口并截图，用于验证截图方式、采集素材。

用法:
    python tools/dev/snap.py --title "アズールプロミリア" --class "UnityWndClass" \
        --method PrintWindow --out debug/snap.png

--method 可取 MaaWin32ScreencapMethodEnum 的成员名，传 all 会把常用方式各截一张。
截图会被 MaaFramework 缩放到短边 720（与正式运行时一致）。需要以管理员身份运行。
"""

import argparse
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from maa.controller import Win32Controller
from maa.define import MaaWin32ScreencapMethodEnum as Screencap
from maa.toolkit import Toolkit

COMMON_METHODS = ["PrintWindow", "FramePool", "DXGI_DesktopDup_Window", "GDI", "ScreenDC"]


def find_window(title: str, cls: str):
    for w in Toolkit.find_desktop_windows():
        if re.search(title, w.window_name) and re.search(cls, w.class_name):
            return w
    return None


def snap(hwnd, method: str, out: Path) -> None:
    ctrl = Win32Controller(hwnd, screencap_method=getattr(Screencap, method))
    if not ctrl.post_connection().wait().succeeded:
        print(f"[{method}] 连接失败")
        return
    img = ctrl.post_screencap().wait().get()
    if img is None or img.size == 0:
        print(f"[{method}] 截图失败")
        return
    rgb = np.ascontiguousarray(img[:, :, ::-1])  # BGR -> RGB
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb).save(out)
    print(f"[{method}] {img.shape[1]}x{img.shape[0]} 平均亮度={img.mean():.1f} 方差={img.std():.1f} -> {out}")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--title", default=".*")
    p.add_argument("--class", dest="cls", default=".*")
    p.add_argument("--method", default="PrintWindow")
    p.add_argument("--out", default="debug/snap.png")
    a = p.parse_args()

    w = find_window(a.title, a.cls)
    if w is None:
        print("没有找到匹配的窗口")
        return 1
    print(f"窗口: hwnd={hex(w.hwnd)} class={w.class_name!r} title={w.window_name!r}")

    out = Path(a.out)
    if a.method.lower() == "all":
        for m in COMMON_METHODS:
            snap(w.hwnd, m, out.with_name(f"{out.stem}_{m}{out.suffix}"))
    else:
        snap(w.hwnd, a.method, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
