"""pretask：在连接游戏窗口之前，确保游戏已经启动。

流程：
1. 游戏窗口（UnityWndClass / AzurPromiliaJP）已存在 -> 直接退出 0
2. 找到启动器 exe（参数 > 注册表 > 默认路径），未运行则启动
3. 在启动器窗口上运行 pipeline 节点 Launcher_Start（OCR 点「スタート」）
4. 等待游戏窗口出现后退出 0；任何一步失败退出非 0

MFA 以 interface.json 所在目录为工作目录运行本脚本，资源路径为 ./resource。
用法: python agent/launch_game.py ['{"launcher_path": "..."}']
"""

import json
import os
import re
import sys
import time
import winreg
from pathlib import Path

from maa.controller import Win32Controller
from maa.define import MaaWin32InputMethodEnum as Input
from maa.define import MaaWin32ScreencapMethodEnum as Screencap
from maa.resource import Resource
from maa.tasker import Tasker
from maa.toolkit import Toolkit

GAME_CLASS = r"^UnityWndClass$"
GAME_TITLE = r"^AzurPromiliaJP$"
LAUNCHER_CLASS = r"^Chrome_WidgetWin_1$"
LAUNCHER_TITLE = r"^アズールプロミリア$"
LAUNCHER_DISPLAY_NAME = "アズールプロミリア"
DEFAULT_LAUNCHER = r"D:\YostarGames\AZUPRO_JP_Gamelauncher\AZUPRO_JP_Gamelauncher.exe"

LAUNCHER_WINDOW_TIMEOUT = 60
GAME_WINDOW_TIMEOUT = 60  # 每次点击后等待游戏窗口的时间
START_ATTEMPTS = 3


def log(msg: str) -> None:
    print(f"[launch_game] {msg}", flush=True)


def find_window(cls: str, title: str):
    for w in Toolkit.find_desktop_windows():
        if re.search(cls, w.class_name) and re.search(title, w.window_name):
            return w
    return None


def wait_window(cls: str, title: str, timeout: float):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        w = find_window(cls, title)
        if w is not None:
            return w
        time.sleep(1)
    return None


def launcher_from_registry() -> str | None:
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, path in roots:
        try:
            with winreg.OpenKey(hive, path) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                            name = winreg.QueryValueEx(k, "DisplayName")[0]
                            if name != LAUNCHER_DISPLAY_NAME:
                                continue
                            icon = winreg.QueryValueEx(k, "DisplayIcon")[0]
                            exe = icon.split(",")[0].strip('"')
                            if exe.lower().endswith(".exe") and Path(exe).is_file():
                                return exe
                    except OSError:
                        continue
        except OSError:
            continue
    return None


def resolve_launcher(params: dict) -> str | None:
    for candidate in (params.get("launcher_path"), launcher_from_registry(), DEFAULT_LAUNCHER):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def click_start(launcher_hwnd) -> bool:
    res = Resource()
    if not res.post_bundle(Path("resource").resolve()).wait().succeeded:
        log("加载 ./resource 失败")
        return False

    ctrl = Win32Controller(
        launcher_hwnd,
        screencap_method=Screencap.PrintWindow,
        mouse_method=Input.PostMessage,
        keyboard_method=Input.PostMessage,
    )
    if not ctrl.post_connection().wait().succeeded:
        log("连接启动器窗口失败")
        return False

    tasker = Tasker()
    tasker.bind(res, ctrl)
    if not tasker.inited:
        log("Tasker 初始化失败")
        return False

    return tasker.post_task("Launcher_Start").wait().succeeded


def main() -> int:
    params: dict = {}
    if len(sys.argv) > 1:
        try:
            params = json.loads(sys.argv[-1])
        except json.JSONDecodeError:
            pass

    Toolkit.init_option("./")

    if find_window(GAME_CLASS, GAME_TITLE):
        log("游戏已在运行，跳过启动")
        return 0

    launcher = find_window(LAUNCHER_CLASS, LAUNCHER_TITLE)
    if launcher is None:
        exe = resolve_launcher(params)
        if exe is None:
            log("找不到启动器 AZUPRO_JP_Gamelauncher.exe")
            return 1
        log(f"启动启动器: {exe}")
        # ShellExecute：启动器要求管理员权限，未提权时会弹 UAC
        os.startfile(exe)
        launcher = wait_window(LAUNCHER_CLASS, LAUNCHER_TITLE, LAUNCHER_WINDOW_TIMEOUT)
        if launcher is None:
            log("等待启动器窗口超时")
            return 1

    # 启动器刚打开时按钮文字已经渲染但还不响应点击，所以点完没反应就重试
    for attempt in range(1, START_ATTEMPTS + 1):
        log(f"点击「スタート」（第 {attempt} 次）")
        if not click_start(launcher.hwnd):
            log("没有找到或点不到「スタート」，启动器可能在更新或需要登录")
            return 1
        if wait_window(GAME_CLASS, GAME_TITLE, GAME_WINDOW_TIMEOUT) is not None:
            break
        log("游戏窗口没有出现")
    else:
        log("多次点击「スタート」后游戏仍未启动")
        return 1

    # 窗口刚创建时还在初始化，留一点时间再交给控制器连接
    time.sleep(5)
    log("游戏窗口已出现")
    return 0


if __name__ == "__main__":
    sys.exit(main())
