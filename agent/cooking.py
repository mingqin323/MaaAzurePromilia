"""烹饪：在 NO.29 調理場「すべて」页里，按规则排产。

规则（来自用户）：
- 带「★リスト内」的料理才做；金色料理拿去卖，蓝色料理喂奇波
- 金色优先做右上角带绿色上升箭头的；每道金色料理用其可做数量的 gold_ratio（默认 70%）
- 剩下的材料做蓝色料理（每道做到能做的最大值）
- 金色料理都做不了时，改做兜底料理（默认クロディキャンディ）
- 单批最多 50 份；调理场有 4 个排队槽

调用前提：已在調理場界面。
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass

from maa.context import Context
from maa.custom_action import CustomAction

from game import Game, log, parse_amount

GRID_ROI = [330, 165, 475, 460]
GRID_TOP, GRID_BOTTOM = 165, 625
TAB_ALL = (468, 130)
BADGE_TEMPLATE = "cook/star_badge.png"
RECIPE_NAME_ROI = [840, 135, 170, 25]
INGREDIENT_ROI = [828, 200, 300, 180]   # 食材最多 4 个，分布在成品图左侧和下方
QTY_ROI = [900, 530, 160, 26]
QTY_MIN, QTY_MINUS = (850, 543), (877, 543)
QTY_PLUS, QTY_MAX = (1079, 543), (1106, 543)
START_BTN = (1050, 603)
QUEUE_ROI = [130, 370, 190, 262]
GRID_SWIPE_X = 560

AMOUNT_RE = re.compile(r"^([\d.]+\s*[KkMm]?)\s*/\s*(\d+)$")
DEBUG_DIR = os.environ.get("MAA_AZURE_DEBUG_DIR", "")


@dataclass
class Dish:
    name: str          # 右侧面板上的完整名字，如「普通の金麦とハムのサンド」
    rarity: str        # gold / blue / purple / green / unknown
    arrow: bool
    page: int          # 从顶部开始滑了几页
    pos: tuple[int, int]  # 卡片中心坐标
    possible: int = 0


def norm(name: str) -> str:
    """OCR 容错：统一常见的简繁/异体字，去掉空白。"""
    return name.replace("烧", "焼").replace(" ", "").replace("　", "")


class Kitchen:
    def __init__(self, game: Game):
        self.g = game
        self.dry_run = False

    # ---------- 列表 ----------
    def to_all_tab(self) -> None:
        self.g.click(*TAB_ALL, wait=1.5)

    def scroll_top(self) -> None:
        for _ in range(4):
            self.g.swipe(GRID_SWIPE_X, 260, GRID_SWIPE_X, 600, 400, wait=0.4)
        time.sleep(0.8)

    def scroll_page(self) -> None:
        # 慢速、短距离，避免惯性滑过头漏掉卡片（可见区域约 460px，卡片 + 名字约 105px）
        self.g.swipe(GRID_SWIPE_X, 520, GRID_SWIPE_X, 360, 1500, wait=1.5)

    @staticmethod
    def classify(image, cx: int, top: int) -> str:
        best_s, best_h = 0.0, 0.0
        for dx in range(-32, -21, 2):
            h, s, _ = Game.hsv_at(image, cx + dx, top + 25, cx + dx + 2, top + 60)
            if s > best_s:
                best_s, best_h = s, h
        if best_s >= 0.3 and 20 <= best_h <= 55:
            return "gold"
        if best_s >= 0.15 and 180 <= best_h <= 225:
            return "blue"
        if best_s >= 0.12 and 230 <= best_h <= 290:
            return "purple"
        if best_s >= 0.1 and 70 <= best_h <= 170:
            return "green"
        return "unknown"

    @staticmethod
    def has_arrow(image, cx: int, top: int) -> bool:
        roi = [cx + 18, max(0, top - 12), 32, 38]
        return Game.count_color(image, roi, (100, 160), 0.45, 0.4) > 30

    def badges(self, image) -> list[tuple[int, int]]:
        """当前页所有完整可见的加星卡片：返回 (卡片中心 x, 卡片顶部 y)。"""
        cards = []
        for x, y, w, h in self.g.match(BADGE_TEMPLATE, GRID_ROI, image, threshold=0.75):
            cx, top = x + 37, y - 10
            if top >= GRID_TOP and top + 75 <= GRID_BOTTOM:
                cards.append((cx, top))
        return sorted(cards, key=lambda c: (c[1], c[0]))

    def panel_name(self) -> str:
        return norm("".join(t.text for t in self.g.ocr(RECIPE_NAME_ROI)))

    @staticmethod
    def same_grid(a, b) -> bool:
        """两次截图的列表区域几乎一样 → 滑不动了。"""
        if a is None or b is None:
            return False
        x, y, w, h = GRID_ROI
        diff = abs(a[y:y + h, x:x + w].astype(int) - b[y:y + h, x:x + w].astype(int)).mean()
        return diff < 4

    def scan(self, max_pages: int = 15) -> list[Dish]:
        """从顶部逐页扫描加星料理：点开每张卡片读名字、可做数量。"""
        self.to_all_tab()
        self.scroll_top()
        found: dict[str, Dish] = {}
        last_image = None
        for page in range(max_pages):
            if self.g.stopping():
                break
            image = self.g.shot()
            if self.same_grid(image, last_image):
                break  # 滑不动了，到底
            last_image = image
            cards = self.badges(image)
            log(f"第 {page} 页加星卡片位置: {cards}")
            if DEBUG_DIR:
                from PIL import Image
                Image.fromarray(image[:, :, ::-1]).save(f"{DEBUG_DIR}/cook_page_{page}.png")
            for cx, top in cards:
                rarity = self.classify(image, cx, top)
                arrow = self.has_arrow(image, cx, top)
                self.g.click(cx, top + 40, wait=1.3)
                name = self.panel_name()
                if not name or name in found:
                    continue
                can, ing = self.possible()
                found[name] = Dish(name, rarity, arrow, page, (cx, top + 40), can)
                log(f"加星料理: {name} [{rarity}]{' ↑' if arrow else ''} 可做 {can} 食材 {ing}")
            self.scroll_page()
        return list(found.values())

    def select(self, dish: Dish) -> bool:
        """回到扫描时记录的位置点开它，核对右侧名字；不对就整表找一遍。"""
        self.scroll_top()
        for _ in range(dish.page):
            self.scroll_page()
        self.g.click(*dish.pos, wait=1.3)
        if self.panel_name() == dish.name:
            return True
        self.scroll_top()
        for _ in range(15):
            image = self.g.shot()
            for cx, top in self.badges(image):
                self.g.click(cx, top + 40, wait=1.3)
                if self.panel_name() == dish.name:
                    return True
            self.scroll_page()
        log(f"找不到 {dish.name}")
        return False

    # ---------- 右侧配方面板 ----------
    def read_qty(self) -> int | None:
        got = self.g.find_text(r"^\d+$", QTY_ROI)
        return int(got.text) if got else None

    def tap_times(self, pos: tuple[int, int], times: int) -> None:
        for _ in range(times):
            self.g.click(*pos, wait=0.12)
        time.sleep(0.6)

    def set_qty(self, n: int) -> bool:
        """用 MIN / MAX / − / ＋ 按钮把数量调到 n（直接在输入框里编辑不可靠）。"""
        self.g.click(*QTY_MIN, wait=0.6)
        cur = self.read_qty()
        if n == 1 and cur == 1:
            return True
        self.g.click(*QTY_MAX, wait=0.6)
        top = self.read_qty()
        if top is None or n > top:
            log(f"数量设成 {n} 失败：最大只能 {top}")
            return False
        if top - n <= n - 1:
            self.tap_times(QTY_MINUS, top - n)
        else:
            self.g.click(*QTY_MIN, wait=0.4)
            self.tap_times(QTY_PLUS, n - 1)
        for _ in range(3):
            cur = self.read_qty()
            if cur == n:
                return True
            if cur is None:
                break
            self.tap_times(QTY_PLUS if cur < n else QTY_MINUS, abs(n - cur))
        log(f"数量设成 {n} 失败，读到 {cur}")
        return False

    def read_ingredients(self) -> list[tuple[float, int]]:
        """数量为 1 时读取每种食材的（拥有数, 单份需求）。"""
        out = []
        for t in self.g.ocr(INGREDIENT_ROI):
            m = AMOUNT_RE.match(t.text.replace(" ", ""))
            if not m:
                continue
            have = parse_amount(m.group(1))
            need = int(m.group(2))
            if have is not None and need > 0:
                out.append((have, need))
        return out

    def possible(self) -> tuple[int, list[tuple[float, int]]]:
        """返回 (可做数量, 食材)；读取失败时可做数量为 -1（不能当成缺料）。"""
        if not self.set_qty(1):
            return -1, []
        ing = self.read_ingredients()
        if not ing:
            return -1, []
        return int(min(have // need for have, need in ing)), ing

    def free_slots(self) -> int:
        return len([t for t in self.g.ocr(QUEUE_ROI) if "待機中" in t.text])

    def start(self, n: int) -> bool:
        before = self.free_slots()
        if before == 0:
            log("排队槽已满")
            return False
        if not self.set_qty(n):
            return False
        self.g.click(*START_BTN, wait=2.0)
        after = self.free_slots()
        if after < before:
            log(f"开始生产 ×{n}（剩余空槽 {after}）")
            return True
        log(f"点了生産を開始但空槽没有减少（{before} → {after}）")
        return False

    def produce(self, total: int, batch_max: int, keep_slots: int) -> int:
        """分批生产 total 份，保留 keep_slots 个空槽。返回实际开始生产的份数。"""
        if self.dry_run:
            log(f"[dry_run] 计划生产 ×{total}（单批 ≤{batch_max}，保留 {keep_slots} 个空槽，"
                f"当前空槽 {self.free_slots()}）")
            return total
        done = 0
        while total - done > 0 and not self.g.stopping():
            if self.free_slots() <= keep_slots:
                break
            n = min(batch_max, total - done)
            if not self.start(n):
                break
            done += n
        return done


class CookDaily(CustomAction):
    """custom_action_param:
    {"gold_ratio": 0.7, "batch_max": 50, "fallback": "クロディ", "keep_slots_for_blue": 1, "dry_run": false}
    """

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        ratio = float(param.get("gold_ratio", 0.7))
        batch_max = int(param.get("batch_max", 50))
        fallback = str(param.get("fallback", "クロディ"))
        keep_for_blue = int(param.get("keep_slots_for_blue", 1))

        k = Kitchen(Game(context))
        k.dry_run = bool(param.get("dry_run", False))
        dishes = k.scan()
        if not dishes:
            log("没有找到加星料理")
            return False

        unreadable = [d.name for d in dishes if d.possible < 0]
        if unreadable:
            log(f"读不出可做数量: {'、'.join(unreadable)}，为避免做错料理，停止本次烹饪")
            return False

        golds = sorted([d for d in dishes if d.rarity == "gold"], key=lambda d: not d.arrow)
        blues = [d for d in dishes if d.rarity == "blue"]
        missing = [d for d in golds if d.possible == 0]

        for d in golds:
            if d.possible == 0:
                continue
            if not k.select(d):
                log(f"选不中 {d.name}，为避免做错料理，停止本次烹饪")
                return False
            can, _ = k.possible()
            if can < 0:
                log(f"读不出 {d.name} 的可做数量，停止本次烹饪")
                return False
            target = max(1, math.floor(can * ratio)) if can else 0
            log(f"{d.name}: 可做 {can}，按 {ratio:.0%} 做 {target}")
            if target and k.produce(target, batch_max, keep_for_blue if blues else 0) == 0 \
                    and k.free_slots() > (keep_for_blue if blues else 0):
                log(f"{d.name} 排产失败（不是缺料），为避免做错料理，停止本次烹饪")
                return False

        # 只有所有金色料理都确实缺料（可做数量为 0）时才做兜底料理
        if golds and all(d.possible == 0 for d in golds):
            fb = next((d for d in dishes if fallback in d.name), None)
            log(f"金色料理都做不了，做兜底料理 {fb.name if fb else fallback}")
            if fb and k.select(fb):
                can, _ = k.possible()
                if can:
                    k.produce(can, batch_max, 0)

        for d in blues:
            if not k.select(d):
                continue
            if k.free_slots() == 0:
                log("排队槽已满，蓝色料理留到下次")
                break
            can, _ = k.possible()
            log(f"{d.name}: 可做 {can}")
            if can > 0:
                k.produce(can, batch_max, 0)

        if missing:
            log("缺料的金色料理: " + "、".join(d.name for d in missing))
        return True
