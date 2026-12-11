"""刷体力：デイリー依頼「基本素材 / ボス挑戦 / 装備獲得」里勾选的副本，按 F1 自动战斗。

流程（每次）：选副本 → 难度 V → シングル挑戦 → 依頼を開始 → 进本后按 F1（自动战斗）
→ 等「BATTLE RESULTS」→ 戻る（回到デイリー依頼，副本保持选中）。

体力分配：勾选的副本之间平均分（用户规则：原来两本各打一半）。领取奖励时游戏自动按最高倍率扣体力，
每局消耗不固定；所以每局开打前读实际体力，选累计消耗最少、且体力够打的副本。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
import re
import time

from maa.context import Context
from maa.custom_action import CustomAction

from game import Game, log

STAMINA_ROI = [1095, 15, 110, 30]
TABS = {"基本素材": (400, 683), "ボス挑戦": (650, 683), "装備獲得": (897, 683)}
CARD_NAME_ROI = [100, 380, 690, 140]
PANEL_TITLE_ROI = [960, 190, 240, 40]
DIFF_ROI = [930, 244, 300, 32]
SINGLE_BTN = (1162, 526)
START_BTN = (1050, 628)
F1 = 112
BACK_BTN = (855, 629)   # 结算画面「戻る」


@dataclass
class Quest:
    tab: str
    name: str
    cost: int   # 领取奖励最少消耗的体力（游戏会按最高倍率自动多扣）


CATALOG = (
    [Quest("基本素材", n, 30) for n in ("銀の輝き", "結晶抽出", "千錘百錬")]
    + [Quest("ボス挑戦", n, 30) for n in ("恐れなき戦場", "穏やかな雷鳴", "森に舞う幻夢", "凋落の挽歌",
                                         "深巣の悪夢", "貪食の深淵", "灼熱の領域")]
    + [Quest("装備獲得", n, 40) for n in ("蒼雷の防護", "烈炎の加護", "常青の庇護", "急流の守護", "丘陵の境界",
                                         "大気の抱擁", "厚岩の重盾", "厳寒の防壁", "陽月の防衛", "急熾の障壁")]
)


def flag_node(name: str) -> str:
    return f"DGQ_{name}"


class EquipDungeons(CustomAction):
    """custom_action_param: {"battle_timeout": 420, "dry_run": false}
    要打的副本由 MFA 选项打开的开关节点 DGQ_<副本名> 决定（见 CATALOG）。"""

    def __init__(self):
        super().__init__()
        self.g: Game | None = None

    # ---------- 读取 ----------
    assume_stamina: int | None = None   # 调试：dry_run 时假装有这么多体力

    def stamina(self) -> int | None:
        if self.assume_stamina is not None:
            return self.assume_stamina
        t = self.g.find_text(r"^\d+\s*/\s*\d+$", STAMINA_ROI)
        if not t:
            return None
        return int(re.match(r"(\d+)", t.text).group(1))

    def panel_title(self) -> str:
        return "".join(t.text for t in self.g.ocr(PANEL_TITLE_ROI))

    # ---------- 选副本 ----------
    def select(self, name: str) -> bool:
        g = self.g
        if name in self.panel_title():
            return True
        # 先往左翻（看后面的副本），找不到再往右翻回来
        for direction in [(-1)] * 3 + [1] * 6:
            hit = next((t for t in g.ocr(CARD_NAME_ROI) if name in t.text), None)
            if hit:
                g.click(hit.cx, hit.cy - 100, wait=1.5)
                if name in self.panel_title():
                    return True
            if direction < 0:
                g.swipe(640, 450, 200, 450, 600, wait=1.5)
            else:
                g.swipe(200, 450, 640, 450, 600, wait=1.5)
        log(f"找不到副本 {name}")
        return False

    def ensure_hardest(self) -> None:
        """难度选最右边的（V）。"""
        nums = [t for t in self.g.ocr(DIFF_ROI) if re.fullmatch(r"[IVⅠⅡⅢⅣⅤ]+", t.text)]
        if nums:
            right = max(nums, key=lambda t: t.cx)
            self.g.click(right.cx, right.cy, wait=1.0)

    # ---------- 打一次 ----------
    def run_once(self, name: str, timeout: int) -> bool:
        g = self.g
        g.click(*SINGLE_BTN, wait=2.0)
        if not g.wait_text("依頼を開始", [960, 610, 200, 36], timeout=15):
            log("没进到编队界面")
            return False
        g.click(*START_BTN, wait=3.0)
        if not g.wait_text("挑戦目標", [15, 58, 120, 26], timeout=90):
            log("没进到副本")
            return False
        time.sleep(2)
        g.key(F1, wait=3.0)
        if not g.find_text("自動戦闘", [540, 570, 200, 40]):
            time.sleep(3)
            if not g.find_text("自動戦闘", [540, 570, 200, 40]):
                log("没看到「自動戦闘中」，再按一次 F1")
                g.key(F1, wait=3.0)
        end = time.time() + timeout
        while time.time() < end:
            if g.stopping():
                return False
            if g.find_text("BATTLE|RESULTS|^戻る$", [730, 80, 420, 60]) or \
                    g.find_text("^戻る$", [780, 612, 150, 34]):
                break
            if g.find_text("接続が切れました", [400, 300, 480, 120]):
                g.click(830, 440, wait=3.0)
            time.sleep(5)
        else:
            log(f"{name}: {timeout}s 内没打完")
            return False
        time.sleep(2)
        for _ in range(3):
            g.click(*BACK_BTN, wait=5.0)
            if g.wait_text("^デイリー依頼$", [55, 18, 140, 28], timeout=20):
                return True
        log("结算后没回到デイリー依頼")
        return False

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        param = json.loads(argv.custom_action_param or "{}") or {}
        timeout = int(param.get("battle_timeout", 420))
        dry = bool(param.get("dry_run", False))
        self.g = g = Game(context)
        self.assume_stamina = param.get("assume_stamina") if dry else None

        # 要打哪些：MFA 里勾上的副本会把对应的开关节点 DGQ_<副本名> 设为 enabled
        # （调试时也可以直接在参数里给 "quests": ["副本名", ...]）
        names = [q.strip() for q in param.get("quests", []) if q and q.strip()]
        if not names:
            names = [q.name for q in CATALOG if (context.get_node_data(flag_node(q.name)) or {}).get("enabled")]
        quests = [q for q in CATALOG if q.name in names]
        quests.sort(key=lambda q: names.index(q.name))
        if not quests:
            log("没有勾选要打的副本")
            return True
        min_cost = min(q.cost for q in quests)

        start = self.stamina()
        if start is None:
            log("读不出体力")
            return False
        log(f"体力 {start}，副本 {[f'{q.tab}/{q.name}' for q in quests]}（体力平均分）")
        if start < min_cost:
            log("体力不足，不刷")
            return True
        # 领取奖励时游戏会自动按最高倍率扣体力（最多 3 倍），每局消耗不固定，
        # 所以按实际消耗平衡：每局都选累计消耗最少、且体力够打的副本
        spent = {q.name: 0 for q in quests}
        failed: set[str] = set()
        current = None
        runs = 0
        while not g.stopping():
            s = self.stamina()
            if s is None:
                break
            candidates = [q for q in quests if q.name not in failed and q.cost <= s]
            if not candidates:
                break
            q = min(candidates, key=lambda x: (spent[x.name], quests.index(x)))
            if q.name != current:
                g.click(*TABS[q.tab], wait=2.0)
                if not self.select(q.name):
                    failed.add(q.name)
                    continue
                self.ensure_hardest()
                current = q.name
            if dry:
                log(f"[dry_run] 会打 {q.tab}/{q.name}（体力 {s}，每次至少 {q.cost}）")
                spent[q.name] += q.cost
                if all(spent[x.name] for x in quests if x.name not in failed):
                    break
                continue
            log(f"开打 {q.tab}/{q.name}（体力 {s}）")
            if not self.run_once(q.name, timeout):
                return False
            after = self.stamina()
            used = s - after if after is not None else q.cost
            spent[q.name] += max(used, q.cost)
            runs += 1
            log(f"{q.name} 消耗 {used} 体力（累计 {spent[q.name]}）")
        log(f"刷体力结束：共打 {runs} 次，各本消耗 {spent}，剩余体力 {self.stamina()}")
        return True
