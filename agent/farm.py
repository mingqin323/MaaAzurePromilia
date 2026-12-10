"""农园：种子管理（补种缺的作物）、キボの食堂（投喂非金色食物）。"""

from __future__ import annotations

import json
import time

import numpy as np
from maa.context import Context
from maa.custom_action import CustomAction

from game import Game, log

# 底部物品栏（種の管理 / キボの食堂 共用同一种卡片列表）
LIST_Y_BAR = 676          # 卡片底部深色数量条
LIST_X0, LIST_X1 = 190, 1065
LIST_LINE_Y = 662         # 数量条上方的彩色线：金色料理为橙色


def find_cards(image) -> list[tuple[int, int]]:
    """按底部深色数量条找出完整可见的卡片，返回 [(x0, x1)]。"""
    row = image[LIST_Y_BAR, LIST_X0:LIST_X1].astype(int)
    dark = list(row.max(axis=1) < 90)
    # 数量条中间的白色数字会把深色条截断：补上 12px 以内两侧都是深色的空隙（卡片间距约 20px）
    i = 0
    while i < len(dark):
        if not dark[i] and i > 0 and dark[i - 1]:
            j = i
            while j < len(dark) and not dark[j]:
                j += 1
            if j < len(dark) and j - i <= 12:
                for k in range(i, j):
                    dark[k] = True
            i = j
        else:
            i += 1
    cards, start = [], None
    for i, d in enumerate(list(dark) + [False]):
        if d and start is None:
            start = i
        elif not d and start is not None:
            w = i - start
            if 60 <= w <= 90:
                cards.append((LIST_X0 + start, LIST_X0 + i))
            start = None
    return cards


def is_gold_card(image, x0: int, x1: int) -> bool:
    h, s, _ = Game.hsv_at(image, x0 + 10, LIST_LINE_Y - 1, x1 - 10, LIST_LINE_Y + 2)
    return 20 <= h <= 50 and s >= 0.45


def same_list(a, b) -> bool:
    if a is None or b is None:
        return False
    return abs(a[590:690, LIST_X0:LIST_X1].astype(int) - b[590:690, LIST_X0:LIST_X1].astype(int)).mean() < 4


class AddSeeds(CustomAction):
    """在「種の管理」里把名字含指定作物的种子全部收进種倉庫。
    custom_action_param: {"crops": ["シンゲツイモ", ...], "dry_run": false}"""

    # 详情弹窗跟随被点的卡片水平居中：名字 / MAX / 収納する 都按卡片中心 cx 偏移
    @staticmethod
    def close_popup(g: Game) -> None:
        """详情弹窗开着时，再点一次它对应的卡片（弹窗中心 = 「収納する」的 x）把它关掉。"""
        for _ in range(2):
            btn = g.find_text("収納する", [100, 540, 1080, 36])
            if not btn:
                return
            g.click(btn.cx, 630, wait=1.0)

    @staticmethod
    def name_roi(cx: int) -> list[int]:
        return [max(0, cx - 112), 312, 250, 26]

    @staticmethod
    def max_btn(cx: int) -> tuple[int, int]:
        return cx + 100, 519

    @staticmethod
    def store_btn(cx: int) -> tuple[int, int]:
        return cx, 558

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        crops = [c for c in param.get("crops", []) if c]
        dry = bool(param.get("dry_run", False))
        if not crops:
            log("没有需要补种的作物")
            return True
        g = Game(context)
        self.close_popup(g)
        for _ in range(4):  # 先滑回最左边（弹窗开着时滑不动）
            g.swipe(500, 645, 1000, 645, 300, wait=0.8)   # 要快：慢速按住卡片会变成长按拖拽
        time.sleep(0.8)
        stored: list[str] = []
        last = None
        for _ in range(12):  # 逐屏向右翻
            if g.stopping():
                break
            image = g.shot()
            if same_list(image, last):
                break
            last = image
            i = 0
            while True:
                cards = find_cards(g.shot())
                if i >= len(cards):
                    break
                x0, x1 = cards[i]
                cx = (x0 + x1) // 2
                name = ""
                for _ in range(2):  # 上一张的弹窗还开着时，第一次点击只会把它关掉
                    g.click(cx, 630, wait=1.2)
                    name = "".join(t.text for t in g.ocr(self.name_roi(cx)))
                    if name:
                        break
                if dry:
                    log(f"[dry_run] 种子卡片 x={cx}: {name}")
                if any(c in name for c in crops) and name not in stored:
                    if dry:
                        log(f"[dry_run] 收纳种子 {name}")
                        i += 1
                        continue
                    g.click(*self.max_btn(cx), wait=0.6)
                    g.click(*self.store_btn(cx), wait=1.8)
                    if g.find_text("いっぱい", [400, 330, 480, 60]):
                        # 種倉庫最多 12 种种子；不同品质算不同种类
                        g.click(950, 286, wait=1.2)
                        log(f"種倉庫已满，{name} 放不进去；停止补种")
                        return True
                    stored.append(name)
                    log(f"收纳种子 {name}（全部）")
                    continue  # 卡片被移走，同一位置换成下一张
                i += 1
            self.close_popup(g)
            g.swipe(900, 640, 450, 640, 800, wait=1.2)   # 翻页距离小于可见宽度，避免惯性滑过头漏卡
        missing = [c for c in crops if not any(c in s for s in stored)]
        if missing and not dry:
            log(f"物品栏里没有这些作物的种子: {missing}")
        return True


class FeedCanteen(CustomAction):
    """キボの食堂：只要还有「未配置」的空盘，就点击非金色的食物卡片放进去。"""

    PLATES_ROI = [460, 440, 470, 70]

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        dry = bool(param.get("dry_run", False))
        g = Game(context)
        swiped = 0
        for _ in range(20):
            if g.stopping():
                break
            image = g.shot()
            empty = len([t for t in g.ocr(self.PLATES_ROI, image) if "未配置" in t.text])
            if empty == 0:
                log("盘子已放满")
                break
            cards = [c for c in find_cards(image) if not is_gold_card(image, *c)]
            if not cards:
                if swiped >= 3:
                    log("没有可投喂的非金色食物了")
                    break
                g.swipe(900, 640, 350, 640, 800, wait=1.2)
                swiped += 1
                continue
            x0, x1 = cards[0]
            if dry:
                log(f"[dry_run] 投喂卡片 x={x0}-{x1}（空盘 {empty}）")
                break
            g.click((x0 + x1) // 2, 630, wait=1.8)
            log(f"投喂一组食物（剩余空盘 {empty - 1}）")
        return True
