"""常驻调度：一直挂着，每隔一段时间、并且你没在用电脑时，自动跑一轮日常。

为什么要自己建 Tasker：
MFA 的控制器在开始任务时就绑定了游戏窗口句柄，游戏闪退 / 维护后重开，句柄就变了，MFA 那边无法重连。
所以调度器自己加载资源、自己连窗口：游戏没了就重新拉起启动器，再连新的窗口。

为什么要开子进程：
agent 进程加载的是 MaaAgentServer，不支持创建 Resource / Tasker（MaaResourceCreate 未实现），
所以 agent 里的 Scheduler 动作只负责启动本文件作子进程、转发日志和「停止」；Runner 在子进程里跑主循环。
子进程的 stdin 连着 agent：agent 关闭它（停止）或 agent 自己退出，子进程都会停下。

MFA 任务里的选项（製粉所跳过、出售开关、要刷的副本等）会改写若干节点；
Scheduler 动作从 MFA 的上下文读出这些节点的当前内容，原样交给子进程的 Tasker，所以选项照样生效。

一轮的内容由开关节点 SCH_<入口名> 决定（MFA 选项「常驻调度：每轮要做的」打开）。
"""

from __future__ import annotations

import ctypes
import json
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path

from maa.context import Context
from maa.controller import Win32Controller
from maa.custom_action import CustomAction
from maa.define import MaaWin32InputMethodEnum as Input
from maa.define import MaaWin32ScreencapMethodEnum as Screencap
from maa.resource import Resource
from maa.tasker import Tasker
from maa.toolkit import Toolkit

from game import log

ROOT = Path(__file__).resolve().parents[1]
GAME_CLASS = r"^UnityWndClass$"
GAME_TITLE = r"^AzurPromiliaJP$"

# 每轮依次执行的入口（顺序固定：先生产，再刷体力，最后领奖励把前面完成的活躍任务一起领掉）
JOBS = [("Cook", "农园烹饪"), ("Workshop", "工作工房"), ("Dungeon", "刷体力"), ("Reward", "领取奖励")]

RETRY_MINUTES = 10   # 启动游戏失败等情况，过这么久再试

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds() -> float:
    """距离最后一次键盘 / 鼠标操作过了多少秒（整个会话的输入，含本程序自己发的）。"""
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    now = kernel32.GetTickCount() & 0xFFFFFFFF
    return ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0


def session_locked() -> bool:
    """锁屏（或 UAC 安全桌面）时前台输入和截图都会失效。"""
    DESKTOP_SWITCHDESKTOP = 0x0100
    h = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not h:
        return True
    try:
        return not user32.SwitchDesktop(h)
    finally:
        user32.CloseDesktop(h)


def find_game():
    for w in Toolkit.find_desktop_windows():
        if re.search(GAME_CLASS, w.class_name) and re.search(GAME_TITLE, w.window_name):
            return w
    return None


def resource_dir() -> Path:
    # 安装目录：<root>/resource；开发目录：<root>/assets/resource
    for p in (ROOT / "resource", ROOT / "assets" / "resource"):
        if (p / "pipeline").is_dir():
            return p
    raise FileNotFoundError("找不到 resource 目录")


def strip_jsonc(text: str) -> str:
    """去掉 // 和 /* */ 注释（跳过字符串里的内容，比如 https://）。"""
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def option_nodes() -> set[str]:
    """interface.json 里所有选项会改写的节点名。"""
    for p in (ROOT / "interface.json", ROOT / "assets" / "interface.json"):
        if p.is_file():
            data = json.loads(strip_jsonc(p.read_text(encoding="utf-8-sig")))
            break
    else:
        return set()
    names: set[str] = set()
    for opt in (data.get("option") or {}).values():
        names.update((opt.get("pipeline_override") or {}).keys())
        for case in opt.get("cases") or []:
            names.update((case.get("pipeline_override") or {}).keys())
    return names


class Scheduler(CustomAction):
    """agent 里的入口：把参数和选项节点交给子进程，转发它的日志，MFA 点「停止」时让它停下。

    custom_action_param:
    {"interval_minutes": 120,   # 两轮开始时间的间隔
     "idle_minutes": 10,        # 键鼠闲置这么久才开始一轮（0 = 不检测，专用机器用）
     "max_cycles": 0}           # 调试用：跑满几轮就结束（0 = 一直跑）
    """

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        nodes = {}
        for n in option_nodes():
            data = context.get_node_data(n)
            if data:
                nodes[n] = data
        job = {"param": json.loads(argv.custom_action_param or "{}") or {}, "nodes": nodes}

        proc = subprocess.Popen(
            [sys.executable, "-u", str(Path(__file__).resolve())], cwd=str(resource_dir().parent),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", creationflags=0x08000000)

        def forward():
            for line in proc.stdout:
                print(line.rstrip(), flush=True)

        reader = threading.Thread(target=forward, daemon=True)
        reader.start()
        try:
            proc.stdin.write(json.dumps(job) + "\n")
            proc.stdin.flush()
        except OSError:
            pass   # 子进程已退出，原因在它的输出里
        while proc.poll() is None and not context.tasker.stopping:
            time.sleep(0.5)
        try:
            proc.stdin.close()   # 通知子进程停止
        except OSError:
            pass
        try:
            code = proc.wait(30)
        except subprocess.TimeoutExpired:
            log("调度器子进程 30 秒内没有停下，强制结束")
            proc.kill()
            code = proc.wait()
        reader.join(5)
        if code != 0:
            log(f"调度器异常退出（{code}）")
        return code == 0


class Runner:
    """子进程里的主循环。"""

    def __init__(self, param: dict, nodes: dict, stop: threading.Event):
        self.param = param
        self.nodes = nodes
        self.stop = stop
        self.res: Resource | None = None
        self.tasker: Tasker | None = None
        self.hwnd = None

    # ---------- 基础 ----------
    def stopping(self) -> bool:
        return self.stop.is_set()

    def sleep(self, seconds: float) -> bool:
        """可被 MFA「停止」打断的等待；被打断返回 False。"""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.stopping():
                return False
            time.sleep(min(2.0, max(0.0, end - time.monotonic())))
        return not self.stopping()

    def flag(self, node: str) -> bool:
        return bool(self.nodes.get(node, {}).get("enabled", False))

    # ---------- 游戏与连接 ----------
    def load_resource(self) -> bool:
        if self.res is not None:
            return True
        import registry  # 放在这里，避免和 registry 互相导入

        res = Resource()
        if not res.post_bundle(resource_dir()).wait().succeeded:
            log("调度器加载资源失败")
            return False
        registry.register_to_resource(res)
        self.res = res
        return True

    def launch_game(self) -> bool:
        log("游戏没有运行，启动游戏")
        script = ROOT / "agent" / "launch_game.py"
        proc = subprocess.Popen(
            [sys.executable, "-u", str(script)], cwd=str(resource_dir().parent),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace", creationflags=0x08000000)
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                print(line, flush=True)
            if self.stopping():
                proc.kill()
                return False
        return proc.wait() == 0

    def connect(self) -> bool:
        """确保游戏在运行、并且自己的 Tasker 连着当前的游戏窗口。返回是否刚刚重新启动了游戏。"""
        win = find_game()
        launched = False
        if win is None:
            if not self.launch_game():
                return False
            win = find_game()
            if win is None:
                return False
            launched = True
        if self.tasker is None or win.hwnd != self.hwnd:
            ctrl = Win32Controller(win.hwnd, screencap_method=Screencap.PrintWindow,
                                   mouse_method=Input.Seize, keyboard_method=Input.Seize)
            if not ctrl.post_connection().wait().succeeded:
                log("连接游戏窗口失败")
                return False
            tasker = Tasker()
            tasker.bind(self.res, ctrl)
            if not tasker.inited:
                log("调度器 Tasker 初始化失败")
                return False
            self.tasker, self.hwnd, self._ctrl = tasker, win.hwnd, ctrl
            launched = True   # 新窗口：先跑一遍 StartUp 进到野外
        if launched:
            return self.run_entry("StartUp", "启动游戏")
        return True

    def run_entry(self, entry: str, label: str) -> bool:
        log(f"—— {label} 开始")
        t0 = time.monotonic()
        job = self.tasker.post_task(entry, self.nodes)
        while not job.done:
            if self.stopping():
                self.tasker.post_stop()
                job.wait()
                log(f"—— {label} 已停止")
                return False
            time.sleep(1)
        ok = job.succeeded
        log(f"—— {label} {'完成' if ok else '失败'}（{int(time.monotonic() - t0)} 秒）")
        return ok

    # ---------- 一轮 ----------
    def run_cycle(self) -> bool:
        if not self.connect():
            return False
        jobs = [(e, l) for e, l in JOBS if self.flag(f"SCH_{e}")]
        if not jobs:
            log("「每轮要做的」一个都没勾，本轮跳过")
        failed = []
        for entry, label in jobs:
            if self.stopping():
                return False
            if find_game() is None or find_game().hwnd != self.hwnd:
                log("游戏窗口不见了（闪退或被关掉），重新启动")
                if not self.connect():
                    return False
            if not self.run_entry(entry, label):
                failed.append(label)
        if failed:
            log(f"本轮失败的任务：{'、'.join(failed)}")
        if self.flag("SCH_CloseAfter") and not self.stopping():
            self.run_entry("CloseGame", "关闭游戏")
        return True

    # ---------- 主循环 ----------
    def run(self) -> bool:
        p = self.param
        interval = max(10.0, float(p.get("interval_minutes", 120))) * 60
        idle_need = max(0.0, float(p.get("idle_minutes", 10))) * 60
        max_cycles = int(p.get("max_cycles", 0))
        if not self.load_resource():
            return False
        names = "、".join(l for e, l in JOBS if self.flag(f"SCH_{e}")) or "（无）"
        log(f"常驻调度开始：每 {interval / 60:.0f} 分钟一轮，键鼠闲置 {idle_need / 60:.0f} 分钟后才开始；每轮：{names}")

        next_run = datetime.now()
        cycles = 0
        waiting_msg = None
        while not self.stopping():
            now = datetime.now()
            msg = None
            if now < next_run:
                msg = f"下一轮：{next_run:%m-%d %H:%M}"
            elif session_locked():
                msg = "屏幕已锁定，解锁后再跑（锁屏时无法截图和点击）"
            elif idle_seconds() < idle_need:
                msg = f"你正在用电脑，等键鼠闲置 {idle_need / 60:.0f} 分钟后再跑"
            if msg:
                if msg != waiting_msg:
                    log(msg)
                    waiting_msg = msg
                if not self.sleep(15):
                    break
                continue
            waiting_msg = None

            start = datetime.now()
            log(f"========== 第 {cycles + 1} 轮开始 {start:%H:%M} ==========")
            ok = self.run_cycle()
            cycles += 1
            if self.stopping():
                break
            if max_cycles and cycles >= max_cycles:
                log(f"已跑满 {max_cycles} 轮，结束")
                return True
            if ok:
                next_run = max(start + timedelta(seconds=interval), datetime.now() + timedelta(minutes=5))
            else:
                next_run = datetime.now() + timedelta(minutes=RETRY_MINUTES)
                log(f"本轮没能开始（游戏启动或连接失败），{RETRY_MINUTES} 分钟后再试")
        if self.tasker is not None and self.tasker.running:
            self.tasker.post_stop()
        log("常驻调度已停止")
        return True


def main() -> int:
    for s in (sys.stdin, sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    job = json.loads(sys.stdin.readline())
    stop = threading.Event()

    def watch_stdin():
        sys.stdin.read()   # 一直等到 agent 关闭管道（停止）或 agent 退出
        stop.set()

    threading.Thread(target=watch_stdin, daemon=True).start()
    Toolkit.init_option("./")
    return 0 if Runner(job["param"], job["nodes"], stop).run() else 1


if __name__ == "__main__":
    sys.exit(main())
