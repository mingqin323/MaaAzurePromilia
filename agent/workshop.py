"""工作工房（NO.23）「商品」页：做所有加星（★リスト内）的商品，金色优先，能做多少做多少。

缺材料时：木炭 → 溶鉱炉，金属材料 → 精錬所（在详情弹窗的入手方法里跳转过去，做一批 ≤50）。
布局和調理場基本一致（同一种「★リスト内」标签、右侧配方面板、左侧排队槽），
所以直接复用 cooking.Kitchen，只改标签页位置和稀有度取色位置。
"""

from __future__ import annotations

import json
import re

from maa.context import Context
from maa.custom_action import CustomAction

from cooking import GRID_ROI, Dish, Kitchen
from game import Game, log
from orders import current_needs, name_key

TAB_GOODS = (610, 132)
GRID_COLS = [393, 478, 563, 648, 733]   # 「商品」页 5 列格子的中心 x
BACK_TO_SHOP = (1195, 135)   # 从材料设施返回时，右侧路径的第一个图标
RARITY_ORDER = ("gold", "purple", "blue", "green", "unknown")


class Workshop(Kitchen):
    def to_all_tab(self) -> None:
        self.g.click(*TAB_GOODS, wait=1.5)

    @staticmethod
    def classify(image, cx: int, top: int) -> str:
        """取卡片纸张左侧、标签下方的颜色（避开橙色的「★リスト内」标签）。"""
        best_s, best_h = 0.0, 0.0
        for dx in range(-40, -23, 2):
            for dy in (51, 61, 69):
                h, s, _ = Game.hsv_at(image, cx + dx, top + dy - 2, cx + dx + 2, top + dy + 3)
                if s > best_s:
                    best_s, best_h = s, h
        if best_s >= 0.4 and 20 <= best_h <= 55:
            return "gold"
        if best_s >= 0.15 and 180 <= best_h <= 225:
            return "blue"
        if best_s >= 0.15 and 230 <= best_h <= 290:
            return "purple"
        if best_s >= 0.1 and 70 <= best_h <= 170:
            return "green"
        return "unknown"

    def select(self, dish: Dish) -> bool:
        if dish.rarity == "order":   # 订单要的商品不一定加星，只能按名字找
            return self.find_by_name(dish.name) is not None
        return super().select(dish)

    def find_by_name(self, name: str) -> Dish | None:
        """在「商品」页按名字找商品：格子下方的名字会换行，用名字前 4 个字匹配，点开后核对右侧全名。"""
        for attempt in range(2):
            got = self._find_by_name(name)
            if got is not None:
                return got
        log(f"「商品」页里找不到 {name}")
        return None

    def _find_by_name(self, name: str) -> Dish | None:
        key = name_key(name)
        self.to_all_tab()
        self.scroll_top()
        last = None
        for page in range(10):
            image = self.g.shot()
            if self.same_grid(image, last):
                break
            last = image
            for t in self.g.ocr(GRID_ROI, image):
                text = re.sub(r"\s", "", t.text)
                idx = text.find(key)
                if idx < 0:
                    continue
                # OCR 会把同一行几个商品名合成一个长文本框：按名字在文本里的位置估算横坐标，再对齐到格子列
                x = t.x + t.w * (idx + len(key) / 2) / max(len(text), 1)
                col = min(GRID_COLS, key=lambda c: abs(c - x))
                pos = (col, t.y - 41)   # 名字上方是商品图标
                self.g.click(*pos, wait=1.3)
                got = self.panel_name()
                if name_key(got) == key:
                    return Dish(got, "order", False, page, pos)
            self.scroll_page()
        return None

    def back_to_shop(self) -> bool:
        self.g.click(*BACK_TO_SHOP, wait=2.5)
        if self.g.find_text("^工作工房$", [60, 112, 120, 30]):
            return True
        log("没能从材料设施返回工作工房")
        return False


def material_facility(item: str) -> str:
    """用户规则：木炭去溶鉱炉，其余（金属材料）去精錬所。"""
    return "溶鉱炉" if "木炭" in item else "精錬所"


class WorkshopDaily(CustomAction):
    """custom_action_param:
    {"phase": "materials" | "craft", "batch_max": 50, "max_wait": 300, "dry_run": false}

    materials：对做不了的加星商品追溯红字材料，木炭去溶鉱炉、金属去精錬所各做一批，
               把等待秒数写进 WS_MatWait（有生产就退出等待、领取后再回来）。
    craft    ：金色优先，所有加星商品能做多少做多少。
    """

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        phase = str(param.get("phase", "craft"))
        k = Workshop(Game(context))
        k.dry_run = bool(param.get("dry_run", False))
        batch_max = int(param.get("batch_max", 50))

        # 订单板要的商品（由 OrderBoard 记下）：最先做，数量 = 还差多少
        orders: list[tuple[Dish, int]] = []
        needs = current_needs()
        needs.update(param.get("orders", {}) or {})   # 调试用：直接指定订单需求
        for name, need in needs.items():
            d = k.find_by_name(name)
            if d is None:
                continue
            d.possible, _ = k.possible()
            orders.append((d, need))
            log(f"订单商品: {d.name} 还差 {need}，可做 {d.possible}")

        items = k.scan()
        order_names = {d.name for d, _ in orders}
        items = [d for d in items if d.name not in order_names]
        items.sort(key=lambda d: RARITY_ORDER.index(d.rarity) if d.rarity in RARITY_ORDER else 9)
        if items:
            log("加星商品: " + "、".join(f"{d.name}[{d.rarity}] 可做{d.possible}" for d in items))
        elif not orders:
            log("工作工房「商品」页没有加星商品，也没有订单要做")
            return True

        if phase == "materials":
            # 订单商品：只要不够订单数量就按缺口补材料；加星商品：做不了才补
            missing = [d for d, need in orders if d.possible < need] + [d for d in items if d.possible == 0]
            targets = {d.name: need for d, need in orders}
            return self.materials(context, k, missing, batch_max, int(param.get("max_wait", 300)), targets)
        return self.craft(k, items, batch_max, orders)

    def materials(self, context: Context, k: Workshop, missing: list[Dish], batch_max: int, max_wait: int,
                  targets: dict[str, int] | None = None) -> bool:
        targets = targets or {}
        wait_s = 0
        tried: set[str] = set()
        for d in missing:
            if k.g.stopping():
                break
            if not k.select(d):
                continue
            _, ing = k.possible()   # 刷新 red_texts / ing_texts
            need = targets.get(d.name)
            if need:
                # 订单商品：按「订单还差多少」算每种材料的缺口
                short = [t for t, (h, n, _) in zip(k.ing_texts, ing) if h is not None and n and h < need * n]
            else:
                short = list(k.red_texts)
            for t in short:
                item, sources = k.open_source(t)
                if not item or item in tried:
                    if not item:
                        log(f"{d.name}: 读不出缺的材料，跳过")
                    k.close_source_popups()
                    continue
                tried.add(item)
                want = material_facility(item)
                src = next((s for s in sources if re.search(rf"農園[-－ー]\s*{want}", s.text)), None)
                log(f"{d.name} 缺 {item}，入手方法 {[s.text for s in sources]}，按规则去 {want}")
                if src is None:
                    log(f"{item} 的入手方法里没有 {want}，跳过")
                    k.close_source_popups()
                    continue
                k.g.click(952, src.cy, wait=3.0)   # 跳转到该设施（会自动选中这个材料）
                can, _ = k.possible()
                if can > 0:
                    n = min(can, batch_max, k.max_qty() or batch_max)
                    if k.set_qty(n):
                        wait_s = max(wait_s, k.time_seconds())
                        if k.dry_run:
                            log(f"[dry_run] {want} 生产 {item} ×{n}")
                        elif k.start(n):
                            log(f"{want} 生产 {item} ×{n}")
                else:
                    log(f"{want} 里 {item} 也做不了（可做 {can}），原料不足")
                if not k.back_to_shop():
                    return False
                if not k.select(d):
                    break
                k.possible()

        wait_ms = min(wait_s + 5, max_wait) * 1000 if wait_s else 0
        log(f"材料等待 {wait_ms // 1000}s")
        context.override_pipeline({
            "WS_MatWait": {
                "pre_delay": wait_ms,
                "next": ["[JumpBack]Common_Reconnect", "[JumpBack]Common_CloseItemDetail",
                         "[JumpBack]Common_CloseMaterialPicker", "WS_ReExit" if wait_ms else "WS_Craft"],
            },
        })
        return True

    def craft(self, k: Workshop, items: list[Dish], batch_max: int,
              orders: list[tuple[Dish, int]] | None = None) -> bool:
        for d, need in orders or []:
            if d.possible <= 0:
                log(f"订单商品 {d.name} 材料不足，这次做不了")
                continue
            if k.free_slots() == 0:
                log("排队槽已满，订单商品留到下次")
                return True
            if not k.select(d):
                continue
            can, _ = k.possible()
            n = min(can, need)
            log(f"订单商品 {d.name}: 还差 {need}，可做 {can}，做 {n}")
            if n > 0:
                k.produce(n, batch_max, 0)
        for d in items:
            if d.possible <= 0:
                continue
            if k.free_slots() == 0:
                log("排队槽已满，剩下的商品留到下次")
                break
            if not k.select(d):
                continue
            can, _ = k.possible()
            log(f"{d.name} [{d.rarity}]: 可做 {can}")
            if can > 0:
                k.produce(can, batch_max, 0)
        return True
