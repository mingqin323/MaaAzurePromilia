"""收尾：关闭游戏和启动器。

先向游戏窗口发 WM_CLOSE 让它正常退出，等一会儿还没退出就强制结束进程；
启动器（Electron）直接结束进程。MFA 以管理员身份运行，agent 也是管理员，能结束提权的游戏进程。
"""

from __future__ import annotations

import ctypes
import json
import subprocess
import time

from maa.context import Context
from maa.custom_action import CustomAction

from game import log

user32 = ctypes.WinDLL("user32", use_last_error=True)
WM_CLOSE = 0x0010
GAME_EXE = "AzurPromiliaJP.exe"
LAUNCHER_EXE = "AZUPRO_JP_Gamelauncher.exe"


def running(exe: str) -> bool:
    # 默认表格格式会把超过 25 个字符的进程名截断（AZUPRO_JP_Gamelauncher.exe 是 26 个），用 CSV
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, creationflags=0x08000000).stdout
    return f'"{exe.lower()}"' in out.lower()


def kill(exe: str) -> None:
    subprocess.run(["taskkill", "/IM", exe, "/T", "/F"], capture_output=True, creationflags=0x08000000)


class CloseGame(CustomAction):
    """custom_action_param: {"graceful_seconds": 30, "close_launcher": true}"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        wait_s = int(param.get("graceful_seconds", 30))
        hwnd = user32.FindWindowW("UnityWndClass", "AzurPromiliaJP")
        if hwnd:
            log("向游戏窗口发送关闭消息")
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            end = time.time() + wait_s
            while time.time() < end and running(GAME_EXE):
                time.sleep(2)
        if running(GAME_EXE):
            log(f"游戏 {wait_s} 秒内没有退出，强制结束")
            kill(GAME_EXE)
        if param.get("close_launcher", True) and running(LAUNCHER_EXE):
            log("关闭启动器")
            kill(LAUNCHER_EXE)
        time.sleep(2)
        ok = not running(GAME_EXE)
        log("游戏已关闭" if ok else "游戏进程仍在运行")
        return ok
