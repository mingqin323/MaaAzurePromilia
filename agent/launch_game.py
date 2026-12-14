"""pretask：在连接游戏窗口之前，确保游戏已经启动。

流程：
1. 游戏窗口（UnityWndClass / AzurPromiliaJP）已存在 -> 直接退出 0
2. 找到启动器 exe（参数 > 注册表 > 默认路径），未运行则启动
3. 每隔几秒在启动器窗口上运行 Launcher_Step：
   「スタート」→ 点击并等游戏窗口；「アップデート」→ 点击后等下载安装；
   「リトライ」「簡易修復」「確認しました」「はい（重启启动器）」→ 点击；下载 / 安装中 → 等待。
   启动器自我更新重启后窗口消失 → 重新打开启动器。
4. 游戏窗口出现后退出 0；超时（默认 60 分钟）或长时间认不出状态则退出非 0

MFA 以 interface.json 所在目录为工作目录运行本脚本，资源路径为 ./resource。
用法: python agent/launch_game.py ['{"launcher_path": "..."}']
"""

import ctypes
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
UPDATE_TIMEOUT_MIN = 60   # 总时限（分钟）：包括游戏 / 启动器更新的下载时间
STEP_INTERVAL = 5         # 每隔几秒看一次启动器
IDLE_TIMEOUT = 180        # 连续这么多秒认不出任何状态就放弃


def log(msg: str) -> None:
    print(f"[launch_game] {msg}", flush=True)


def wake_display() -> None:
    """点亮显示器，并在本进程退出前不让它再关。

    显示器因闲置关闭后，启动器（Electron）停止绘制，截图全黑，什么按钮都认不出来。
    SetThreadExecutionState 只能防止关闭，叫不醒已经关掉的显示器，所以再让鼠标来回动 1 像素。
    """
    ES_CONTINUOUS, ES_DISPLAY_REQUIRED, ES_SYSTEM_REQUIRED = 0x80000000, 0x2, 0x1
    ctypes.windll.kernel32.SetThreadExecutionState(
        ctypes.c_uint(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED))
    MOUSEEVENTF_MOVE = 0x1
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_MOVE, 1, 1, 0, 0)
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_MOVE, -1, -1, 0, 0)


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


class LauncherDriver:
    """在启动器窗口上反复执行 Launcher_Step：点スタート / アップデート / リトライ 等，下载中就等。"""

    def __init__(self, res: Resource):
        self.res = res
        self.hwnd = None
        self.tasker = None

    def bind(self, hwnd) -> bool:
        if self.tasker is not None and hwnd == self.hwnd:
            return True
        ctrl = Win32Controller(
            hwnd,
            screencap_method=Screencap.PrintWindow,
            mouse_method=Input.PostMessage,
            keyboard_method=Input.PostMessage,
        )
        if not ctrl.post_connection().wait().succeeded:
            log("连接启动器窗口失败")
            return False
        tasker = Tasker()
        tasker.bind(self.res, ctrl)
        if not tasker.inited:
            log("Tasker 初始化失败")
            return False
        self.hwnd, self.tasker, self._ctrl = hwnd, tasker, ctrl
        return True

    def step(self) -> str | None:
        """执行一步，返回命中的节点名（没命中返回 None）。"""
        detail = self.tasker.post_task("Launcher_Step").wait().get()
        if detail is None:
            return None
        hits = [n.name for n in detail.nodes if n.name and n.name != "Launcher_Step"]
        return hits[-1] if hits else None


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

    wake_display()
    exe = resolve_launcher(params)
    res = Resource()
    if not res.post_bundle(Path("resource").resolve()).wait().succeeded:
        log("加载 ./resource 失败")
        return 1
    driver = LauncherDriver(res)

    # 总时限：游戏 / 启动器更新可能要下载很久
    deadline = time.monotonic() + float(params.get("timeout_minutes", UPDATE_TIMEOUT_MIN)) * 60
    starts = 0
    idle = 0
    last_state = None
    while time.monotonic() < deadline:
        if find_window(GAME_CLASS, GAME_TITLE):
            # 窗口刚创建时还在初始化，留一点时间再交给控制器连接
            time.sleep(5)
            log("游戏窗口已出现")
            return 0

        launcher = find_window(LAUNCHER_CLASS, LAUNCHER_TITLE)
        if launcher is None:
            # 没开，或者启动器自我更新后重启中
            if exe is None:
                log("找不到启动器 AZUPRO_JP_Gamelauncher.exe")
                return 1
            log(f"启动启动器: {exe}")
            # ShellExecute：启动器要求管理员权限，未提权时会弹 UAC
            os.startfile(exe)
            if wait_window(LAUNCHER_CLASS, LAUNCHER_TITLE, LAUNCHER_WINDOW_TIMEOUT) is None:
                log("等待启动器窗口超时")
            continue
        if not driver.bind(launcher.hwnd):
            return 1

        state = driver.step()
        if state != last_state:
            log({"Launcher_Start": "点击「スタート」",
                 "Launcher_Update": "检测到新版本，点击「アップデート」",
                 "Launcher_RestartYes": "启动器更新完成，点「はい」重启",
                 "Launcher_Retry": "出错了，点「リトライ」",
                 "Launcher_Repair": "游戏文件损坏，点「簡易修復」",
                 "Launcher_Notice": "关闭公告「確認しました」",
                 "Launcher_Busy": "正在下载 / 安装 / 校验，等待中",
                 None: "启动器上没认出可操作的按钮，等待"}.get(state, state))
            last_state = state
        if state == "Launcher_Start":
            # 启动器刚打开时按钮文字已经渲染但还不响应点击，所以点完没反应就再点
            starts += 1
            if wait_window(GAME_CLASS, GAME_TITLE, GAME_WINDOW_TIMEOUT) is None:
                log(f"点了「スタート」但游戏窗口没有出现（第 {starts} 次）")
                if starts >= START_ATTEMPTS:
                    log("多次点击「スタート」后游戏仍未启动")
                    return 1
            continue
        idle = idle + 1 if state is None else 0
        if idle * STEP_INTERVAL > IDLE_TIMEOUT:
            log(f"{IDLE_TIMEOUT} 秒内启动器上都没有可识别的状态，放弃（可能需要登录或有未知弹窗）")
            return 1
        time.sleep(STEP_INTERVAL)

    log("等待游戏启动超时（更新可能还没下载完）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
