"""烹饪：在 NO.29 調理場「すべて」页里，按规则排产。

规则（来自用户）：
- 带「★リスト内」的料理才做；金色料理拿去卖，蓝色料理喂奇波
- 金色优先做右上角带绿色上升箭头的；能做多少做多少（gold_ratio 默认 1.0）
- 剩下的排队槽做加星的非金色料理，单批上限以游戏 MAX 为准

调用前提：已在調理場界面。
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass

import numpy as np
from maa.context import Context
from maa.custom_action import CustomAction

from game import Game, log, parse_amount

GRID_ROI = [330, 165, 475, 460]
GRID_TOP, GRID_BOTTOM = 165, 625
TAB_ALL = (468, 130)
BADGE_TEMPLATE = "cook/star_badge.png"
RECIPE_NAME_ROI = [840, 135, 170, 25]
INGREDIENT_ROI = [828, 200, 300, 180]   # 食材最多 4 个，分布在成品图左侧和下方
FIRST_COUNT_ROI = [836, 258, 60, 22]    # 第一个食材（成品图左侧）下方的数量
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
        self.ready_at: dict[str, float] = {}

    # ---------- 列表 ----------
    def to_all_tab(self) -> None:
        self.g.click(*TAB_ALL, wait=1.5)

    def scroll_top(self) -> None:
        for _ in range(4):
            if self.g.stopping():
                return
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
        for x, y, w, h in self.g.match(BADGE_TEMPLATE, GRID_ROI, image, threshold=0.6):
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
        diff = np.abs(np.subtract(a[y:y + h, x:x + w], b[y:y + h, x:x + w], dtype=np.int16)).mean()
        return diff < 4

    def pages(self, max_pages: int = 15):
        """从顶部逐页读取，列表不再移动时停止。"""
        self.scroll_top()
        last_image = None
        for page in range(max_pages):
            if self.g.stopping():
                return
            image = self.g.shot()
            if self.same_grid(image, last_image):
                return
            last_image = image
            yield page, image
            if page + 1 < max_pages and not self.g.stopping():
                self.scroll_page()

    def scan(self, max_pages: int = 15) -> list[Dish]:
        """从顶部逐页扫描加星料理：点开每张卡片读名字、可做数量。"""
        self.to_all_tab()
        found: dict[str, Dish] = {}
        for page, image in self.pages(max_pages):
            cards = self.badges(image)
            log(f"第 {page} 页加星卡片位置: {cards}")
            if DEBUG_DIR:
                from PIL import Image
                Image.fromarray(image[:, :, ::-1]).save(f"{DEBUG_DIR}/cook_page_{page}.png")
            for cx, top in cards:
                if self.g.stopping():
                    return []
                rarity = self.classify(image, cx, top)
                arrow = self.has_arrow(image, cx, top)
                self.g.click(cx, top + 40, wait=1.3)
                name = self.panel_name()
                if not name or name in found:
                    continue
                can, ing = self.possible()
                found[name] = Dish(name, rarity, arrow, page, (cx, top + 40), can)
                log(f"加星料理: {name} [{rarity}]{' ↑' if arrow else ''} 可做 {can} 食材 {ing}")
        return list(found.values())

    def select(self, dish: Dish) -> bool:
        """回到扫描时记录的位置点开它，核对右侧名字；不对就整表找一遍。"""
        self.to_all_tab()   # 从别的设施返回后可能停在其它标签页
        self.scroll_top()
        for _ in range(dish.page):
            if self.g.stopping():
                return False
            self.scroll_page()
        if self.g.stopping():
            return False
        self.g.click(*dish.pos, wait=1.3)
        got = self.panel_name()
        if got == dish.name:
            return True
        log(f"按记录位置点到的是「{got}」，不是「{dish.name}」，整表重新找")
        if not self.g.find_text(r"^.{2,5}(所|場|房|炉)$", [60, 112, 120, 30]):
            log("当前已不在设施界面（可能被网络重载甩回野外）")
            return False
        for page, image in self.pages():
            for cx, top in self.badges(image):
                if self.g.stopping():
                    return False
                self.g.click(cx, top + 40, wait=1.3)
                if self.panel_name() == dish.name:
                    dish.page, dish.pos = page, (cx, top + 40)
                    return True
        log(f"找不到 {dish.name}")
        return False

    # ---------- 右侧配方面板 ----------
    # 数量那一行在不同设施里 y 不一样（調理場 543、製粉所 553）
    qty_y = 543

    def locate_qty_row(self) -> int | None:
        """数量数字在 MIN/MAX 之间；按数字所在行定位（「MAX」小字 OCR 读不出来）。"""
        t = self.g.find_text(r"^\d+$", [920, 522, 120, 48])
        if t:
            self.qty_y = t.cy
            return int(t.text)
        return None

    def _qty(self, x: int) -> tuple[int, int]:
        return x, self.qty_y

    def read_qty(self) -> int | None:
        got = self.g.find_text(r"^\d+$", [900, self.qty_y - 13, 160, 26])
        return int(got.text) if got else None

    def tap_times(self, pos: tuple[int, int], times: int) -> None:
        for _ in range(times):
            if self.g.stopping():
                return
            self.g.click(*pos, wait=0.12)
        time.sleep(0.6)

    def set_qty(self, n: int) -> bool:
        """用 MIN / MAX / − / ＋ 按钮把数量调到 n（直接在输入框里编辑不可靠）。"""
        if n < 1 or self.g.stopping():
            return False
        if self.locate_qty_row() == n:
            return True
        self.g.click(*self._qty(QTY_MIN[0]), wait=0.6)
        cur = self.read_qty()
        if n == 1 and cur == 1:
            return True
        self.g.click(*self._qty(QTY_MAX[0]), wait=0.6)
        top = self.read_qty()
        if top is None or n > top:
            log(f"数量设成 {n} 失败：最大只能 {top}")
            return False
        if top == n:
            return True
        if top - n <= n - 1:
            self.tap_times(self._qty(QTY_MINUS[0]), top - n)
        else:
            self.g.click(*self._qty(QTY_MIN[0]), wait=0.4)
            self.tap_times(self._qty(QTY_PLUS[0]), n - 1)
        for _ in range(3):
            cur = self.read_qty()
            if cur == n:
                return True
            if cur is None:
                break
            self.tap_times(self._qty((QTY_PLUS if cur < n else QTY_MINUS)[0]), abs(n - cur))
        log(f"数量设成 {n} 失败，读到 {cur}")
        return False

    @staticmethod
    def parse_count(text: str) -> tuple[float, int] | None:
        """「232/4」「1K/6」；OCR 常把「/」认成「7」：「374」=3/4，「2K71」=2K/1。"""
        s = text.replace(" ", "")
        m = AMOUNT_RE.match(s)
        if not m and "/" not in s:
            # 取最后一个后面跟 1~2 位数字的「7」当作斜杠
            m2 = re.fullmatch(r"([\d.]+[KkMm]?)7(\d{1,2})", s)
            if m2:
                m = AMOUNT_RE.match(f"{m2.group(1)}/{m2.group(2)}")
        if not m:
            return None
        have = parse_amount(m.group(1))
        need = int(m.group(2))
        if have is None or need <= 0:
            return None
        return have, need

    def read_ingredients(self) -> list[tuple[float | None, int | None, bool]]:
        """数量为 1 时读取每种食材的（拥有数, 单份需求, 是否红字不足）。
        红字食材的文字位置存在 self.red_texts，供追溯来源时点击。"""
        image = self.g.shot()
        out = []
        self.red_texts = []
        self.ing_texts = []   # 与返回值一一对应的文字位置（订单商品按缺口追溯材料时用）
        texts = self.g.ocr(INGREDIENT_ROI, image)
        if not any(re.search(r"\d", t.text) for t in texts):
            # 很短的「3/3」这类小字，文字检测会漏掉：直接识别第一个食材的数量位置
            texts = self.g.ocr(FIRST_COUNT_ROI, image, only_rec=True)
        for t in texts:
            if not re.search(r"\d", t.text) or re.search(r"[^\dKkMm./ ]", t.text):
                continue  # 只要纯数量文本
            red = Game.count_color(image, [t.x, t.y, t.w, t.h], (0, 15), 0.45, 0.45) \
                + Game.count_color(image, [t.x, t.y, t.w, t.h], (345, 360), 0.45, 0.45) > 8
            if red:
                self.red_texts.append(t)
            self.ing_texts.append(t)
            parsed = self.parse_count(t.text)
            out.append((parsed[0], parsed[1], red) if parsed else (None, None, red))
        return out

    # ---------- 缺料追溯 ----------
    def open_source(self, t) -> tuple[str, list]:
        """点食材图标 → 素材选择弹窗 → 放大镜 → 详情弹窗。返回（食材名, 来源文字列表）。"""
        self.g.click(t.cx, t.y - 30, wait=1.5)
        # 没有品质之分的材料（如工作工房的インゴット）会直接弹出详情窗口
        if self.g.wait_detail(2):
            title = "".join(x.text for x in self.g.ocr([545, 240, 440, 34]))
            return norm(title), self.g.ocr([545, 375, 440, 100])
        if not self.g.wait_text("使用する素材", [255, 185, 320, 32], timeout=5):
            log("点材料图标后既没有素材选择窗口，也没有详情窗口")
            return "", []
        name = next((x for x in self.g.ocr([400, 340, 340, 36]) if "の" in x.text or len(x.text) >= 3), None)
        if name is None:
            return "", []
        # 名字右边的放大镜 → 详情弹窗；点击偶尔会丢，校验后重试
        mx = self.find_magnifier(name)
        for _ in range(3):
            self.g.click(mx, name.cy, wait=1.5)
            if self.g.wait_detail(3):
                break
        else:
            log(f"打不开 {name.text} 的详情")
            return "", []
        title = "".join(x.text for x in self.g.ocr([545, 240, 440, 34]))
        sources = self.g.ocr([545, 375, 440, 100])
        return norm(title), sources

    def find_magnifier(self, name) -> int:
        """放大镜是名字右侧的灰色圆形图标；OCR 的名字框有时会把它框进去，所以按颜色找。"""
        image = self.g.shot()
        y = name.cy
        x_from, x_to = name.x + name.w - 40, min(name.x + name.w + 60, 1270)
        band = image[y - 3:y + 4, x_from:x_to].astype(float) / 255
        mx_, mn_ = band.max(axis=2), band.min(axis=2)
        grey = ((mx_ - mn_) < 0.1) & (mx_ > 0.35) & (mx_ < 0.65)
        cols = np.where(grey.mean(axis=0) > 0.25)[0]
        if len(cols):
            # 连续灰色段（允许中间有 ≤3px 的缺口：图标中心是白色放大镜图形）
            runs, start = [], cols[0]
            for a, b in zip(cols, list(cols[1:]) + [None]):
                if b is None or b - a > 4:
                    runs.append((start, a))
                    start = b
            good = [(s, e) for s, e in runs if 12 <= e - s <= 26]
            if good:
                s, e = max(good, key=lambda r: r[0])
                return x_from + (s + e) // 2
        return name.x + name.w - 11

    def close_source_popups(self) -> None:
        for _ in range(3):
            if self.g.detail_open():
                self.g.click(1052, 235, wait=1.0)   # 详情弹窗 X
            elif self.g.find_text("使用する素材", [255, 185, 320, 32]):
                self.g.click(1052, 190, wait=1.0)   # 素材选择弹窗 X
            else:
                return

    @staticmethod
    def crop_name(item: str) -> str:
        """「普通のシンゲツイモ」→「シンゲツイモ」。"""
        return re.sub(r"^(普通|上質|良質|極上|高級|最高級|特上)[のな]", "", item)

    def time_seconds(self) -> int:
        """读生产按钮左侧的耗时（如「3分20秒」「48秒」）。"""
        t = self.g.find_text(r"\d+\s*(?:時間|分|秒)", [850, 585, 120, 26])
        if not t:
            return 0
        units = {"時間": 3600, "分": 60, "秒": 1}
        return sum(int(n) * units[unit] for n, unit in re.findall(r"(\d+)\s*(時間|分|秒)", t.text))

    def back_to_kitchen(self) -> None:
        self.g.click(1195, 135, wait=2.5)   # 右侧路径的第一个图标 = 料理
        if not self.g.find_text("^調理場$", [60, 112, 100, 30]):
            log("没能从设施返回調理場")

    def possible(self) -> tuple[int, list]:
        """返回 (可做数量, 食材)；读取失败时可做数量为 -1（不能当成缺料）。
        有任何红字（不足）的食材 → 0；数量解析不出来时退而读 MAX。"""
        self.red_texts, self.ing_texts = [], []
        if not self.set_qty(1):
            log("possible: 数量没能设成 1")
            return -1, []
        ing = self.read_ingredients()
        if not ing:
            log(f"possible: 没读到食材数量（OCR: {[t.text for t in self.g.ocr(INGREDIENT_ROI)]}）")
            return -1, []
        if any(red for _, _, red in ing):
            return 0, ing
        if all(h is not None for h, _, _ in ing):
            return int(min(h // n for h, n, _ in ing)), ing
        top = self.max_qty()
        self.g.click(*self._qty(QTY_MIN[0]), wait=0.4)
        return (top if top is not None else -1), ing

    def max_qty(self) -> int | None:
        """点 MAX 读出当前能排的最大数量，保留选中值供排产时复核。"""
        self.locate_qty_row()
        top = None
        for wait in (0.6, 1.2):   # 刚进设施时第一次点 MAX 偶尔没生效（读到 1），再点一次
            if self.g.stopping():
                return None
            self.g.click(*self._qty(QTY_MAX[0]), wait=wait)
            top = self.read_qty()
            if top is not None and top > 1:
                break
        return top

    def free_slots(self) -> int | None:
        # 每个槽位要么显示「待機中」，要么显示生产进度（如 0/100）。
        for attempt in range(2):
            if attempt:
                time.sleep(0.4)
            texts = [t.text for t in self.g.ocr(QUEUE_ROI)]
            free = sum("待機中" in t for t in texts)
            busy = sum(bool(re.search(r"\d+\s*/\s*\d+", t)) for t in texts)
            if free + busy == 4:
                return free
        return None

    def start(self, n: int) -> bool:
        before = self.free_slots()
        if not before:
            log("排队槽已满" if before == 0 else "读不出生产队列")
            return False
        if not self.set_qty(n) or self.g.stopping():
            return False
        self.g.click(*START_BTN, wait=2.0)
        for attempt in range(3):
            if self.g.stopping():
                return False
            if attempt:
                time.sleep(0.8)
            after = self.free_slots()
            if after == before - 1:
                log(f"开始生产 ×{n}（剩余空槽 {after}）")
                return True
        log(f"无法确认生产 ×{n}（空槽 {before} → {after}），不重复点击")
        return False

    def queue_material(self, facility: str, limit: int) -> int | None:
        """同设施的原料依次生产，不同设施并行。只记录已确认排队的批次。"""
        if not self.dry_run:
            slots = self.free_slots()
            if slots is None:
                log(f"{facility} 读不出生产队列")
                return None
            if slots == 0:
                log(f"{facility} 排队槽已满，留到下次")
                return 0
        top = self.max_qty()
        if not top:
            log(f"{facility} 读不出 MAX 数量")
            return None
        n = min(limit, top)
        if n != top and not self.set_qty(n):
            return None
        duration = self.time_seconds()
        if self.dry_run:
            log(f"[dry_run] {facility} 计划生产 ×{n}")
        elif not self.start(n):
            return None
        self.ready_at[facility] = max(time.monotonic(), self.ready_at.get(facility, 0)) + duration
        return n

    def material_wait_ms(self, max_wait: int) -> int:
        if not self.ready_at:
            return 0
        remaining = max(0, math.ceil(max(self.ready_at.values()) - time.monotonic()))
        return min(remaining + 5, max_wait) * 1000

    def produce(self, total: int, batch_max: int, keep_slots: int) -> bool:
        """分批生产，槽位用完属正常结束，无法确认排产则返回失败。"""
        if self.dry_run:
            log(f"[dry_run] 计划生产 ×{total}（单批 ≤{batch_max}，保留 {keep_slots} 个空槽，"
                f"当前空槽 {self.free_slots()}）")
            return True
        done = 0
        while done < total and not self.g.stopping():
            slots = self.free_slots()
            if slots is None:
                log("读不出生产队列")
                return False
            if slots <= keep_slots:
                break
            top = self.max_qty()
            if not top:
                log("读不出 MAX 数量")
                return False
            n = min(batch_max, top, total - done)
            if not self.start(n):
                return False
            done += n
        return not self.g.stopping()



MILL_GRID_ROI = [335, 170, 450, 460]
KANA_KANJI = re.compile(r"[ぁ-んァ-ヶー一-龥]")


class MillDaily(CustomAction):
    """製粉所：除 skip 里的（塩 / 金麦粉，已经溢出）以外，能做的都做一批；
    做不了的（灰色卡片）追溯红字原料，缺的作物交给 Cook_AddSeeds 补种。

    custom_action_param:
    {"skip": ["塩"], "per_item": 9999, "max_wait": 300, "dry_run": false}

    生产耗时写进 Cook_MillWait 的 pre_delay，等完再「一括受け取り」后去調理場。
    调用前提：已在製粉所界面。
    """

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        skip_raw = param.get("skip", ["塩"])
        if isinstance(skip_raw, str):   # MFA 选项里填的是「塩,金麦粉」这样的字符串
            skip_raw = re.split(r"[,，、\s]+", skip_raw)
        skip = [norm(s) for s in skip_raw if s and s.strip()]
        per_item = int(param.get("per_item", 9999))   # 默认不限，一批按 MAX
        max_wait = int(param.get("max_wait", 300))
        k = Kitchen(Game(context))
        k.dry_run = bool(param.get("dry_run", False))

        cards = [t for t in k.g.ocr(MILL_GRID_ROI)
                 if KANA_KANJI.search(t.text) and t.h >= 12]
        cards.sort(key=lambda t: (t.cy // 40, t.cx))
        log(f"製粉所配方: {[t.text for t in cards]}")
        if not cards:
            return False

        crops: list[str] = []
        done: set[str] = set()
        leftover: dict[str, str] = {}   # 卡片文字 → 全名：做了一批后还能继续做的
        for _ in range(len(cards) + 3):
            if k.g.stopping():
                break
            # 开始生产后卡片会重新排序（能做的排前面），所以每次都重新识别、按名字跳过已处理的
            fresh = [c for c in k.g.ocr(MILL_GRID_ROI) if KANA_KANJI.search(c.text) and c.h >= 12]
            fresh.sort(key=lambda c: (c.cy // 40, c.cx))
            t = next((c for c in fresh if c.text not in done), None)
            if t is None:
                break
            done.add(t.text)
            k.g.click(t.cx, t.cy, wait=1.3)
            name = k.panel_name()
            short = k.crop_name(name)
            if not name or short in skip or name in skip:
                log(f"跳过 {name or t.text}")
                continue
            can, _ = k.possible()
            if can < 0:
                log(f"读不出 {name} 的可做数量，跳过")
                continue
            if can > 0:
                n = k.queue_material("製粉所", min(can, per_item))
                if n is None:
                    log(f"{name} 排产失败")
                    return False
                log(f"{name}: 可做 {can}，本批 {n}")
                if 0 < n < can:
                    leftover[t.text] = name
                continue
            # 灰色：原料不足 → 找出是哪种作物
            for red in list(k.red_texts):
                raw, sources = k.open_source(red)
                src = [s.text for s in sources]
                if raw and any("栽培" in s for s in src):
                    crops.append(k.crop_name(raw))
                    log(f"{name} 缺原料 {raw}（栽培）→ 补种")
                else:
                    log(f"{name} 缺原料 {raw or '?'}，来源 {src}，无法自动处理")
                k.close_source_popups()

        # 还有空槽：给还能继续做的配方再加批（每批仍按 MAX）
        for _ in range(4):
            if not leftover or k.dry_run or k.free_slots() == 0 or k.g.stopping():
                break
            text, name = next(iter(leftover.items()))
            card = next((c for c in k.g.ocr(MILL_GRID_ROI) if c.text == text), None)
            if card is None:
                leftover.pop(text)
                continue
            k.g.click(card.cx, card.cy, wait=1.3)
            can, _ = k.possible()
            if can <= 0 or k.panel_name() != name:
                leftover.pop(text)
                continue
            n = k.queue_material("製粉所", min(can, per_item))
            if n is None:
                return False
            if n == 0:
                break
            log(f"{name}: 空槽加批 ×{n}")
            if can <= n:
                leftover.pop(text)

        crops = sorted(set(c for c in crops if c))
        wait_ms = k.material_wait_ms(max_wait)
        log(f"製粉所等待 {wait_ms // 1000}s；需要补种: {crops or '无'}")
        context.override_pipeline({
            "Cook_MillWait": {"pre_delay": wait_ms},
            "Cook_AddSeeds": {"custom_action_param": {"crops": crops, "dry_run": k.dry_run}},
        })
        return True


class CookDaily(CustomAction):
    """custom_action_param:
    {"gold_ratio": 1.0, "batch_max": 50, "keep_slots_for_satiety": 1, "dry_run": false}

    先做加星金色料理（能做多少做多少），再做加星的非金色（饱食度）料理。调用前提：已在調理場界面。
    """

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        k = Kitchen(Game(context))
        k.dry_run = bool(param.get("dry_run", False))
        batch_max = int(param.get("batch_max", 50))

        dishes = k.scan()
        if not dishes:
            log("没有找到加星料理")
            return False
        unreadable = [d.name for d in dishes if d.possible < 0]
        if unreadable:
            log(f"读不出可做数量: {'、'.join(unreadable)}，为避免做错料理，停止本次烹饪")
            return False
        golds = sorted([d for d in dishes if d.rarity == "gold"], key=lambda d: not d.arrow)
        return self.cook(k, dishes, golds, param, batch_max)

    # ---------- cook ----------
    def cook(self, k: Kitchen, dishes: list[Dish], golds: list[Dish], param: dict, batch_max: int) -> bool:
        """先做加星金色料理（能做多少做多少），再用剩下的排队槽做加星的非金色（饱食度）料理。"""
        ratio = float(param.get("gold_ratio", 1.0))
        # 有能做的饱食度料理时，给它们留 keep 个排队槽
        others = [d for d in dishes if d.rarity in ("blue", "green", "purple")]
        others.sort(key=lambda d: ("blue", "green", "purple").index(d.rarity))
        keep = int(param.get("keep_slots_for_satiety", 1)) if any(d.possible > 0 for d in others) else 0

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
            log(f"{d.name}: 可做 {can}，做 {target}")
            if target and not k.produce(target, batch_max, keep):
                log(f"{d.name} 排产失败（不是缺料），为避免做错料理，停止本次烹饪")
                return False

        for d in others:
            if d.possible == 0:
                continue
            if k.free_slots() == 0:
                log("排队槽已满，剩下的饱食度料理留到下次")
                break
            if not k.select(d):
                continue
            can, _ = k.possible()
            log(f"{d.name} [{d.rarity}]: 可做 {can}")
            if can < 0 or (can > 0 and not k.produce(can, batch_max, 0)):
                return False

        missing = [d.name for d in golds if d.possible == 0]
        if missing:
            log("缺料的金色料理: " + "、".join(missing))
        return True
