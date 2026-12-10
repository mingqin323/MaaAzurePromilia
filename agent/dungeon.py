"""刷体力：デイリー依頼「装備獲得」里的指定副本（已 3 星），按 F1 自动战斗。

流程（每次）：选副本 → 难度 V → シングル挑戦 → 依頼を開始 → 进本后按 F1（自动战斗）
→ 等「BATTLE RESULTS」→ 戻る（回到デイリー依頼，副本保持选中）。

体力分配（用户规则：各打一半）：领取奖励时游戏自动按最高倍率扣体力（最多 3 倍 = 120），
每局消耗不固定；所以每局开打前读实际体力（不足 cost 就停），并选累计消耗最少的副本。
"""

from __future__ import annotations

import json
import re
import time

from maa.context import Context
from maa.custom_action import CustomAction

from game import Game, log

STAMINA_ROI = [1095, 15, 110, 30]
TAB_EQUIP = (897, 683)
CARD_NAME_ROI = [100, 380, 690, 140]
PANEL_TITLE_ROI = [960, 190, 240, 40]
DIFF_ROI = [930, 244, 300, 32]
SINGLE_BTN = (1162, 526)
START_BTN = (1050, 628)
F1 = 112
BACK_BTN = (855, 629)   # 结算画面「戻る」


class EquipDungeons(CustomAction):
    """custom_action_param:
    {"quests": ["烈炎の加護", "厚岩の重盾"], "cost": 40, "battle_timeout": 420, "dry_run": false}"""

    def __init__(self):
        super().__init__()
        self.g: Game | None = None

    # ---------- 读取 ----------
    def stamina(self) -> int | None:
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
        quests = [q.strip() for q in param.get("quests", ["烈炎の加護", "厚岩の重盾"]) if q and q.strip()]   # 选项留空的不打
        cost = int(param.get("cost", 40))
        timeout = int(param.get("battle_timeout", 420))
        dry = bool(param.get("dry_run", False))
        self.g = g = Game(context)
        if not quests:
            log("没有设置要打的副本")
            return True

        g.click(*TAB_EQUIP, wait=2.0)
        start = self.stamina()
        if start is None:
            log("读不出体力")
            return False
        log(f"体力 {start}，副本 {quests}（各打一半）")
        if start < cost:
            log("体力不足，不刷")
            return True
        # 领取奖励时游戏会自动按最高倍率扣体力（最多 3 倍 = 120），每局消耗不固定，
        # 所以按实际消耗平衡：每局都选目前消耗最少的副本
        spent = {q: 0 for q in quests}
        failed: set[str] = set()
        current = None
        runs = 0
        while not g.stopping():
            s = self.stamina()
            if s is None or s < cost:
                break
            candidates = [q for q in quests if q not in failed]
            if not candidates:
                break
            name = min(candidates, key=lambda q: (spent[q], quests.index(q)))
            if name != current:
                if not self.select(name):
                    failed.add(name)
                    continue
                self.ensure_hardest()
                current = name
            if dry:
                log(f"[dry_run] 会打 {name}（体力 {s}）")
                spent[name] += cost
                if all(spent[q] for q in candidates):
                    break
                continue
            log(f"开打 {name}（体力 {s}）")
            if not self.run_once(name, timeout):
                return False
            after = self.stamina()
            used = s - after if after is not None else cost
            spent[name] += max(used, cost)
            runs += 1
            log(f"{name} 消耗 {used} 体力（累计 {spent[name]}）")
        log(f"刷体力结束：共打 {runs} 次，各本消耗 {spent}，剩余体力 {self.stamina()}")
        return True
