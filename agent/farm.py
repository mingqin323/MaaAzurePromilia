"""农园：种子管理（补种缺的作物）、キボの食堂（投喂非金色食物）。"""

from __future__ import annotations

import json
import re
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


SLOT_X = [377, 482, 587, 690, 795, 899]
SLOT_Y = [300, 408]
SLOTS = [(x, y) for y in SLOT_Y for x in SLOT_X]   # 種倉庫 12 格，按种植顺序


def read_slot(g: Game, i: int) -> str:
    """点开第 i 格的详情弹窗读名字，再点一次关掉。"""
    x, y = SLOTS[i]
    name = ""
    for _ in range(2):   # 别的弹窗还开着时第一次点击只会把它关掉
        g.click(x, y, wait=1.0)
        # 只要短的种子名；上方说明文字「…小屋内の種の順番…」也含「の種」
        hit = g.find_text(r"^.{1,16}の種$", [150, 150, 1110, 200])   # 最右列的弹窗在右侧（到 x≈1210）
        if hit:
            name = hit.text
            break
    if name:
        g.click(x, y, wait=0.8)
    return name


def swap_slots(g: Game, a: int, b: int) -> None:
    """把第 a 格拖到第 b 格（两格交换）。
    实测：只用真实鼠标或只用 Seize 都拖不动；先用 Seize 长按把种子「拿起来」，
    再用真实鼠标快速拖过去才会生效。"""
    import realmouse

    (x1, y1), (x2, y2) = SLOTS[a], SLOTS[b]
    g.ctrl.post_touch_down(x1, y1).wait()
    time.sleep(0.8)
    for k in range(1, 11):
        g.ctrl.post_touch_move(x1 + (x2 - x1) * k // 10, y1 + (y2 - y1) * k // 10).wait()
        time.sleep(0.06)
    time.sleep(0.2)
    g.ctrl.post_touch_up().wait()
    time.sleep(1.0)
    hwnd = realmouse.find_game_hwnd()
    if hwnd:
        realmouse.drag(hwnd, x1, y1, x2, y2, hold_ms=100, move_ms=1000)
    time.sleep(1.5)


def reorder_seeds(g: Game, crops: list[str], dry: bool) -> list[str]:
    """把種倉庫里名字含 crops 的种子依次换到最前面。返回调整后的格子名字。"""
    names = [read_slot(g, i) for i in range(len(SLOTS))]
    log(f"種倉庫顺序: {names}")
    want = [i for i, n in enumerate(names) if n and any(c in n for c in crops)]
    for k in range(len(want)):
        j = next((i for i in range(k, len(names)) if names[i] and any(c in names[i] for c in crops)), None)
        if j is None:
            break
        if j == k:
            continue
        if dry:
            log(f"[dry_run] 第 {j + 1} 格 {names[j]} ↔ 第 {k + 1} 格 {names[k]}")
        else:
            for attempt in range(2):
                swap_slots(g, j, k)
                if read_slot(g, k) == names[j]:
                    break
                log(f"拖动没生效，重试（{names[j]} → 第 {k + 1} 格）")
            else:
                log(f"没能把 {names[j]} 挪到第 {k + 1} 格，停止调整顺序")
                return names
            log(f"{names[j]} 挪到第 {k + 1} 格")
        names[j], names[k] = names[k], names[j]
    return names


class AddSeeds(CustomAction):
    """在「種の管理」里补种缺料作物：
    1. 把種倉庫里这些作物的种子换到最前面（奇波按種倉庫顺序种植）；
    2. 再尝试把物品栏里这些作物的种子全部收进種倉庫（倉庫 12 格满了就停）。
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
        # 先把種倉庫里已有的缺料作物种子挪到最前面（奇波按種倉庫顺序种植）
        reorder_seeds(g, crops, dry)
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


class SellRising(CustomAction):
    """商品の売却：卖掉右下角带「↑xx%」涨价标记的物品（全部数量）。

    1. 筛选只留指定的种类和稀有度（每次进来筛选会重置，按标签底色判断勾选与否再点）；
    2. 打开「上昇率順に並べ替え」，带标记的排在最前；
    3. 「最大モード」下逐张点带标记的卡片放进出售栏，点「売却」并确认。
    custom_action_param: {"categories": ["料理"], "rarities": ["金色"], "dry_run": false}"""

    FILTER_BTN = (451, 605)
    FILTER_ROI = [300, 230, 690, 265]   # 只看完整显示的标签（上下边缘的会被渐隐，底色判断不准）
    SORT_ON = (787, 609)
    CARD_X = [(437, 650), (657, 870)]
    CARD_TOP = [176, 261, 346, 431]
    CARD_H = 77
    SELL_BTN = (1055, 583)
    INCOME_ROI = [1150, 120, 60, 40]

    @staticmethod
    def pill_checked(image, t) -> bool:
        """勾选的标签是深色底，未勾选是白底（取文字右侧的标签底色）。"""
        x = t.x + t.w + 15
        _, _, v = Game.hsv_at(image, x, t.cy - 3, x + 10, t.cy + 3)
        return v < 0.5

    def set_filter(self, g: Game, keep: tuple[str, ...]) -> bool:
        g.click(*self.FILTER_BTN, wait=1.5)
        if not g.wait_text("フィルター", [190, 170, 120, 28], timeout=5):
            log("筛选窗口没打开")
            return False
        seen: set[str] = set()
        for _ in range(3):   # 列表分两屏
            image = g.shot()
            for t in g.ocr(self.FILTER_ROI, image):
                label = re.sub(r"^[\W_]+", "", t.text.strip())   # 去掉标签前的装饰符号「+.」
                if len(label) < 2 or label in seen or label.startswith("種類") or "レアリティ" in label:
                    continue
                seen.add(label)
                want = label in keep
                if self.pill_checked(image, t) != want:
                    g.click(616 if t.cx < 640 else 951, t.cy, wait=0.4)   # 标签右端的勾选框
            g.swipe(640, 480, 640, 300, 600, wait=1.0)
        log(f"筛选：只留 {keep}（看到的标签 {sorted(seen)}）")
        g.click(957, 583, wait=2.0)   # 確認
        return True

    def ensure_sort(self, g: Game) -> None:
        image = g.shot()
        _, _, v_on = Game.hsv_at(image, 779, 606, 795, 612)
        _, _, v_off = Game.hsv_at(image, 830, 606, 850, 612)
        if v_on <= v_off:   # 选中的那一半是白底：「ON」比「閉じる」亮表示已开启
            g.click(*self.SORT_ON, wait=1.5)
            log("打开「上昇率順に並べ替え」")

    @staticmethod
    def has_badge(image, x0: int, x1: int, top: int) -> bool:
        """卡片右下角的青绿色涨价标记。标记的青绿色亮度约 0.6；
        绿色稀有度卡片的薄荷绿底色更亮（约 0.85），用亮度区间排除。"""
        reg = image[top + 35:top + 77, x1 - 48:x1 - 2, ::-1].astype(float) / 255   # BGR → RGB
        mx, mn = reg.max(axis=2), reg.min(axis=2)
        s = (mx - mn) / np.maximum(mx, 1e-6)
        green = (reg[:, :, 1] > reg[:, :, 0] + 0.08) & (reg[:, :, 1] >= reg[:, :, 2] - 0.02) \
            & (s > 0.3) & (mx > 0.45) & (mx < 0.72)
        return int(green.sum()) > 200

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        dry = bool(param.get("dry_run", False))
        keep = tuple(param.get("categories", ["料理"])) + tuple(param.get("rarities", ["金色"]))
        g = Game(context)
        if not self.set_filter(g, keep):
            return True
        self.ensure_sort(g)
        from orders import current_needs, name_key
        reserved = {name_key(n) for n in current_needs()}   # 订单板还需要的物品不卖
        image = g.shot()
        picked = []
        for top in self.CARD_TOP:
            for x0, x1 in self.CARD_X:
                name = "".join(t.text for t in g.ocr([x0 + 5, top + 5, x1 - x0 - 60, 24], image))
                if not name:
                    continue
                if not self.has_badge(image, x0, x1, top):
                    continue
                if name_key(name) in reserved:
                    log(f"{name} 是订单要的，不卖")
                    continue
                picked.append(name)
                if not dry:
                    g.click((x0 + x1) // 2 - 40, top + 45, wait=0.8)   # 最大モード：整组放进出售栏
        if not picked:
            log("没有带涨价标记的物品，不出售")
            return True
        if dry:
            log(f"[dry_run] 会出售: {picked}")
            return True
        log(f"放进出售栏: {picked}")
        g.click(*self.SELL_BTN, wait=2.0)
        # 可能弹出确认框
        ok = g.find_text(r"^(確認|売却する|はい|OK)$", [300, 380, 700, 240])
        if ok:
            g.click(ok.cx, ok.cy, wait=2.0)
        for _ in range(3):
            if g.find_text("タップして閉じる|獲得", [400, 150, 480, 500]):
                g.click(640, 650, wait=1.5)
        log(f"出售完成: {picked}")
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
