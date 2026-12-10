"""系统级真实鼠标拖拽（SendInput）。

种倉庫的「长按拖拽排序」只认真实光标：MaaFramework 的 Seize 鼠标能把卡片「拿起来」，
但移动时卡片不跟随。这里直接移动系统光标、按下 / 抬起左键。坐标以 1280×720 为基准，
按游戏窗口客户区实际大小缩放。运行期间会占用鼠标。
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
INPUT_MOUSE = 0

BASE_W, BASE_H = 1280, 720


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _button(flag: int) -> None:
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(0, 0, 0, flag, 0, None)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def find_game_hwnd(title: str = "AzurPromiliaJP", cls: str = "UnityWndClass") -> int:
    return user32.FindWindowW(cls, title) or 0


def to_screen(hwnd: int, x: int, y: int) -> tuple[int, int]:
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    pt = wintypes.POINT(int(x * w / BASE_W), int(y * h / BASE_H))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000


def _move(hwnd: int, x: int, y: int) -> None:
    """用 SendInput 绝对移动（会产生原始输入事件；SetCursorPos 不会，Unity 可能感知不到拖动）。"""
    sx, sy = to_screen(hwnd, x, y)
    vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)   # 虚拟桌面左上角
    vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(int((sx - vx) * 65535 / max(vw - 1, 1)), int((sy - vy) * 65535 / max(vh - 1, 1)),
                          0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, None)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def drag(hwnd: int, x1: int, y1: int, x2: int, y2: int,
         hold_ms: int = 800, move_ms: int = 800, steps: int = 30) -> None:
    """按下 → 长按 hold_ms → 分步移动到终点 → 停一下 → 抬起。"""
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.3)
    _move(hwnd, x1, y1)
    time.sleep(0.15)
    _button(MOUSEEVENTF_LEFTDOWN)
    time.sleep(hold_ms / 1000)
    for i in range(1, steps + 1):
        _move(hwnd, x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
        time.sleep(move_ms / 1000 / steps)
    time.sleep(0.3)
    _button(MOUSEEVENTF_LEFTUP)
    time.sleep(0.3)
