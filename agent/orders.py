"""オーダーボード（订单板）：材料够的订单交付；不够、且缺的是工作工房商品的，记下来交给工作工房去做。

用户规则：交付 + 缺料去工房做（不刷新订单）。
记下的需求放在进程内的 NEEDS 里（agent 是同一个进程），工作工房任务读取它：
- WorkshopDaily：先做订单要的商品（数量 = 还差多少）
- SellRising：出售时跳过订单要的物品
"""

from __future__ import annotations

import json
import re
import time

from maa.context import Context
from maa.custom_action import CustomAction

from game import Game, log

BOARD_ROI = [400, 100, 860, 560]
COUNT_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")

# {物品名: 还差多少}；记录时间超过 TTL 就当作过期（避免用到前一天的数据）
NEEDS: dict[str, int] = {}
_NEEDS_AT = 0.0
TTL = 3 * 3600


def current_needs() -> dict[str, int]:
    if time.time() - _NEEDS_AT > TTL:
        return {}
    return dict(NEEDS)


def name_key(name: str) -> str:
    """名字前 4 个字作为匹配键（格子里的名字会被换行截断）。"""
    return re.sub(r"\s", "", name)[:4]


class OrderBoard(CustomAction):
    """custom_action_param: {"dry_run": false}"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        global _NEEDS_AT
        param = json.loads(argv.custom_action_param or "{}") or {}
        dry = bool(param.get("dry_run", False))
        g = Game(context)
        NEEDS.clear()
        _NEEDS_AT = time.time()

        handled: set[tuple[int, int]] = set()
        for _ in range(20):
            if g.stopping():
                break
            counts = [t for t in g.ocr(BOARD_ROI) if COUNT_RE.match(t.text.replace(" ", ""))]
            todo = [t for t in counts if (t.cx // 20, t.cy // 20) not in handled]
            if not todo:
                break
            t = todo[0]
            handled.add((t.cx // 20, t.cy // 20))
            have, need = map(int, COUNT_RE.match(t.text.replace(" ", "")).groups())
            if have >= need:
                self.deliver(g, t, dry)
                handled.clear()   # 交付后卡片会变化，重新扫描
                continue
            # 不够：点物品图标看是什么、从哪来
            g.click(t.cx, t.y - 28, wait=1.5)
            if not g.wait_text("所持", [255, 222, 70, 22], timeout=4):
                log(f"订单 {have}/{need}：打不开物品详情")
                continue
            name = "".join(x.text for x in g.ocr([545, 240, 440, 34])).strip()
            sources = [x.text for x in g.ocr([545, 355, 440, 120])]
            g.click(1052, 235, wait=1.2)   # 关闭详情
            if any("工作工房" in s for s in sources):
                NEEDS[name] = NEEDS.get(name, 0) + (need - have)
                log(f"订单缺 {name} ×{need - have}（{have}/{need}），交给工作工房去做")
            else:
                log(f"订单缺 {name}（{have}/{need}），来源 {sources}，不自动处理")
        log(f"订单板处理完毕；工作工房待做: {NEEDS or '无'}")
        return True

    @staticmethod
    def deliver(g: Game, t, dry: bool) -> None:
        btn = (t.cx, t.y + 58)
        label = "".join(x.text for x in g.ocr([t.cx - 95, t.y + 40, 190, 36]))
        if dry:
            log(f"[dry_run] 会交付订单（按钮「{label}」）")
            return
        log(f"交付订单（按钮「{label}」）")
        g.click(*btn, wait=2.0)
        # 可能的确认框 / 奖励弹窗
        for _ in range(3):
            ok = g.find_text(r"^(確認|はい|OK|渡す|納品する|交付する)$", [300, 380, 700, 260])
            if ok:
                g.click(ok.cx, ok.cy, wait=2.0)
                continue
            tap = g.find_text("タップ.*閉じる", [300, 500, 700, 200])
            if tap:
                g.click(tap.cx, tap.cy, wait=1.5)
                continue
            break
