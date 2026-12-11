"""設備管理里按编号找生产设施并点进去。

设施名字和「NO.xx」常被产出气泡挡住，所以不依赖目标本身的文字：
先滑到列表顶部，再逐页往下，只要屏幕上能认出任意一个「NO.k」，就按网格推算目标 NO.n 的位置。
网格：每行 4 个，横向间距 231、纵向间距 205；地块中心 = 「NO.」文字中心 + (35, 70)。
"""

from __future__ import annotations

import json
import re
import time

from maa.context import Context
from maa.custom_action import CustomAction

from game import Game, log

LIST_ROI = [100, 90, 920, 560]
NO_RE = re.compile(r"^N[O0]\.?(\d{1,2})$")
COL_W, ROW_H = 231, 205
TILE_DX, TILE_DY = 35, 70
VISIBLE_Y = (150, 600)   # 地块中心在这个范围内才点（太靠上 / 下会点到边缘或被裁掉）


def grid_pos(n: int) -> tuple[int, int]:
    return (n - 1) % 4, (n - 1) // 4


class FindFacility(CustomAction):
    """custom_action_param: {"no": 17, "name": "製粉所"}"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        target = int(param["no"])
        name = str(param.get("name", ""))
        g = Game(context)
        # 先回到顶部（列表位置会保留上一次的滚动）
        for _ in range(5):
            g.swipe(560, 200, 560, 620, 300, wait=0.4)
        time.sleep(1.0)
        tc, tr = grid_pos(target)
        for page in range(10):
            if g.stopping():
                return False
            texts = g.ocr(LIST_ROI)
            # 名字直接能认出就用名字（最准）
            if name:
                hit = next((t for t in texts if t.text == name), None)
                if hit and VISIBLE_Y[0] <= hit.cy + 40 <= VISIBLE_Y[1]:
                    log(f"找到 {name}（NO.{target}）")
                    g.click(hit.cx + 15, hit.cy + 55, wait=3.0)
                    return True
            anchors = []
            for t in texts:
                m = NO_RE.match(t.text.replace(" ", ""))
                if m:
                    anchors.append((int(m.group(1)), t))
            for k, t in anchors:
                kc, kr = grid_pos(k)
                x = t.cx + TILE_DX + (tc - kc) * COL_W
                y = t.cy + TILE_DY + (tr - kr) * ROW_H
                if VISIBLE_Y[0] <= y <= VISIBLE_Y[1] and 120 <= x <= 1000:
                    log(f"按 NO.{k} 推算 NO.{target}{name and '（' + name + '）'} 在 ({x}, {y})")
                    g.click(x, y, wait=3.0)
                    return True
            if anchors and max(k for k, _ in anchors) > target + 4:
                # 已经翻过头了（目标所在行在上方被裁掉）：往回翻一点
                g.swipe(560, 300, 560, 480, 800, wait=1.5)
                continue
            g.swipe(560, 560, 560, 360, 800, wait=1.5)
        log(f"找不到 NO.{target} {name}")
        return False
