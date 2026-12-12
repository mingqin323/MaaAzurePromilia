"""agent 通用的界面操作封装：截图、点击、OCR、滑动、输入。坐标均为 1280×720。"""

from __future__ import annotations

import colorsys
import re
import time
from dataclasses import dataclass

import numpy as np

from maa.context import Context

OCR_NODE = "Agent_OCR"
MATCH_NODE = "Agent_Match"

# 物品详情弹窗右上角的 X 按钮。不用左上角「所持数」判断：灰色小字，OCR 会随持有数不同而漏检
DETAIL_X = "common/detail_close.png"
DETAIL_X_ROI = [1025, 210, 57, 50]


@dataclass
class Text:
    text: str
    x: int
    y: int
    w: int
    h: int

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2


def log(msg: str) -> None:
    print(f"[agent] {msg}", flush=True)


class Game:
    def __init__(self, context: Context):
        self.context = context
        self.ctrl = context.tasker.controller

    # ---------- 基础 ----------
    def shot(self) -> np.ndarray:
        return self.ctrl.post_screencap().wait().get()

    def click(self, x: int, y: int, wait: float = 1.0) -> None:
        self.ctrl.post_click(int(x), int(y)).wait()
        time.sleep(wait)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int = 600, wait: float = 1.0) -> None:
        self.ctrl.post_swipe(int(x1), int(y1), int(x2), int(y2), duration).wait()
        time.sleep(wait)

    def key(self, vk: int, wait: float = 0.3) -> None:
        self.ctrl.post_click_key(vk).wait()
        time.sleep(wait)

    def input_text(self, text: str, wait: float = 0.8) -> None:
        self.ctrl.post_input_text(text).wait()
        time.sleep(wait)

    def stopping(self) -> bool:
        return self.context.tasker.stopping

    # ---------- OCR ----------
    def ocr(self, roi: list[int], image: np.ndarray | None = None, expected: str = ".*",
            only_rec: bool = False) -> list[Text]:
        """only_rec=True 跳过文字检测、把整个 roi 当作一行识别（检测漏掉小字时用）。"""
        img = self.shot() if image is None else image
        detail = self.context.run_recognition(
            OCR_NODE,
            img,
            {OCR_NODE: {"recognition": "OCR", "roi": roi, "expected": expected, "only_rec": only_rec}},
        )
        if detail is None or not detail.hit:
            return []
        out = []
        for r in detail.filtered_results or []:
            x, y, w, h = r.box
            out.append(Text(r.text, x, y, w, h))
        return out

    def match(self, template: str, roi: list[int], image: np.ndarray | None = None,
              threshold: float = 0.8) -> list[tuple[int, int, int, int]]:
        """模板匹配，返回所有命中框（已按 MaaFramework 的 NMS 去重）。"""
        img = self.shot() if image is None else image
        detail = self.context.run_recognition(
            MATCH_NODE,
            img,
            {MATCH_NODE: {"recognition": "TemplateMatch", "template": template,
                          "roi": roi, "threshold": threshold}},
        )
        if detail is None or not detail.hit:
            return []
        return [tuple(r.box) for r in detail.filtered_results or []]

    def find_text(self, pattern: str, roi: list[int], image: np.ndarray | None = None) -> Text | None:
        rx = re.compile(pattern)
        for t in self.ocr(roi, image):
            if rx.search(t.text):
                return t
        return None

    def wait_text(self, pattern: str, roi: list[int], timeout: float = 15.0) -> Text | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.stopping():
            t = self.find_text(pattern, roi)
            if t:
                return t
            time.sleep(0.8)
        return None

    # ---------- 物品详情弹窗 ----------
    def detail_open(self) -> bool:
        return bool(self.match(DETAIL_X, DETAIL_X_ROI, threshold=0.7))

    def wait_detail(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.stopping():
            if self.detail_open():
                return True
            time.sleep(0.4)
        return False

    # ---------- 颜色 ----------
    @staticmethod
    def hsv_at(image: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> tuple[float, float, float]:
        """区域平均颜色的 HSV（h 为 0~360）。image 为 BGR。"""
        patch = image[y0:y1, x0:x1].reshape(-1, 3).astype(float)
        b, g, r = patch.mean(axis=0)
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        return h * 360, s, v

    @staticmethod
    def count_color(image: np.ndarray, roi: list[int], h_range: tuple[float, float],
                    s_min: float, v_min: float) -> int:
        x, y, w, h = roi
        patch = image[y:y + h, x:x + w].astype(float) / 255
        b, g, r = patch[..., 0], patch[..., 1], patch[..., 2]
        mx = np.max(patch, axis=2)
        mn = np.min(patch, axis=2)
        d = mx - mn + 1e-9
        hue = np.where(mx == r, (g - b) / d % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60
        sat = np.where(mx > 0, d / (mx + 1e-9), 0)
        mask = (hue >= h_range[0]) & (hue <= h_range[1]) & (sat >= s_min) & (mx >= v_min)
        return int(mask.sum())


def parse_amount(s: str) -> float | None:
    """「587」「1.9K」「2K」→ 数值。"""
    m = re.fullmatch(r"([\d.]+)\s*([KkMm]?)", s.strip())
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    unit = m.group(2).upper()
    if unit == "K":
        v *= 1000
    elif unit == "M":
        v *= 1_000_000
    return v
