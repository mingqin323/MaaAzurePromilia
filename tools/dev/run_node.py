"""开发用：连接 Win32 窗口，加载 assets/resource，运行指定节点（pipeline 入口）。

用法:
    python tools/dev/run_node.py --title "アズールプロミリア" --class "UnityWndClass" --entry StartUp
    python tools/dev/run_node.py ... --entry Foo --override '{"Foo": {"recognition": "OCR", "expected": "スタート", "action": "Click"}}'

需要以管理员身份运行。
"""

import argparse
import json
import re
import sys
from pathlib import Path

from maa.controller import Win32Controller
from maa.define import MaaWin32InputMethodEnum as Input
from maa.define import MaaWin32ScreencapMethodEnum as Screencap
from maa.resource import Resource
from maa.tasker import Tasker
from maa.toolkit import Toolkit

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--title", default=".*")
    p.add_argument("--class", dest="cls", default=".*")
    p.add_argument("--screencap", default="PrintWindow")
    p.add_argument("--mouse", default="Seize")
    p.add_argument("--keyboard", default="Seize")
    p.add_argument("--entry", required=True)
    p.add_argument("--override", default="{}")
    a = p.parse_args()

    Toolkit.init_option(str(ROOT / "debug"))

    win = next(
        (w for w in Toolkit.find_desktop_windows()
         if re.search(a.title, w.window_name) and re.search(a.cls, w.class_name)),
        None,
    )
    if win is None:
        print("没有找到匹配的窗口")
        return 1
    print(f"窗口: hwnd={hex(win.hwnd)} class={win.class_name!r} title={win.window_name!r}")

    res = Resource()
    res.post_bundle(ROOT / "assets" / "resource").wait()

    # 直接在本进程注册 agent 里的自定义动作（不走 AgentServer）
    sys.path.insert(0, str(ROOT / "agent"))
    import registry  # noqa: E402

    registry.register_to_resource(res)

    ctrl = Win32Controller(
        win.hwnd,
        screencap_method=getattr(Screencap, a.screencap),
        mouse_method=getattr(Input, a.mouse),
        keyboard_method=getattr(Input, a.keyboard),
    )
    ctrl.post_connection().wait()

    tasker = Tasker()
    tasker.bind(res, ctrl)
    if not tasker.inited:
        print("Tasker 初始化失败")
        return 1

    # --override 可以是 JSON 字符串，也可以是 JSON 文件路径（PowerShell 5.1 传参会吃掉双引号）
    override_path = Path(a.override)
    override = json.loads(
        override_path.read_text(encoding="utf-8-sig") if override_path.is_file() else a.override
    )
    detail = tasker.post_task(a.entry, override).wait().get()
    if detail is None:
        print("任务没有返回结果")
        return 1
    for node in detail.nodes:
        reco = node.recognition
        box = reco.box if reco else None
        hit = reco.hit if reco else None
        print(f"  {node.name}: hit={hit} box={box} action_ok={node.completed}")
    print("状态:", detail.status)
    return 0 if detail.status.succeeded else 2


if __name__ == "__main__":
    sys.exit(main())
