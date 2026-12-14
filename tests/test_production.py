"""离线回归测试，不连接游戏。"""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
from cooking import Dish, Kitchen, QTY_MAX, START_BTN
from game import Text
from workshop import WorkshopDaily


class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.game = Mock()
        self.game.stopping.return_value = False
        self.k = Kitchen(self.game)

    def test_search_stops_at_repeated_page_without_switching_quality(self):
        self.game.shot.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.k.scroll_top = Mock()
        self.k.scroll_page = Mock()
        self.k.badges = Mock(return_value=[(731, 290)])
        self.k.panel_name = Mock(return_value="極上の俊足焼き")
        dish = Dish("普通の俊足焼き", "blue", False, 0, (731, 330))
        self.assertFalse(self.k.select(dish))
        self.k.scroll_page.assert_called_once()

    def test_timer_with_icon(self):
        self.game.find_text.return_value = Text("© 1時間02分03秒", 0, 0, 0, 0)
        self.assertEqual(self.k.time_seconds(), 3723)

    def test_max_batch_keeps_selected_quantity(self):
        self.game.find_text.side_effect = [Text(n, 970, 543, 20, 20) for n in ("1", "100", "100")]
        self.k.free_slots = Mock(side_effect=[4, 4, 3])
        self.k.time_seconds = Mock(return_value=100)
        self.assertEqual(self.k.queue_material("製粉所", 9999), 100)
        self.assertEqual(self.game.click.call_args_list, [
            call(QTY_MAX[0], 553, wait=0.6), call(*START_BTN, wait=2.0)])

    def test_dry_run_does_not_start_a_batch(self):
        self.k.dry_run = True
        self.k.max_qty = Mock(return_value=500)
        self.k.time_seconds = Mock(return_value=2000)
        self.assertEqual(self.k.queue_material("精錬所", 9999), 500)
        self.game.click.assert_not_called()

    def test_delayed_queue_update_does_not_click_twice(self):
        self.k.free_slots = Mock(side_effect=[2, 2, 1])
        self.k.set_qty = Mock(return_value=True)
        with patch("cooking.time.sleep"):
            self.assertTrue(self.k.start(50))
        self.game.click.assert_called_once_with(*START_BTN, wait=2.0)

    def test_missing_slot_is_not_a_confirmation(self):
        self.game.ocr.return_value = [Text(s, 0, 0, 0, 0) for s in ("16/50", "0/36", "待機中")]
        with patch("cooking.time.sleep"):
            self.assertIsNone(self.k.free_slots())

    def test_unchanged_queue_fails_without_reclick(self):
        self.k.free_slots = Mock(return_value=2)
        self.k.max_qty = Mock(return_value=50)
        self.k.set_qty = Mock(return_value=True)
        with patch("cooking.time.sleep"):
            self.assertFalse(self.k.produce(214, 9999, 0))
        self.game.click.assert_called_once_with(*START_BTN, wait=2.0)

    def test_batch_limit_and_reserved_slot(self):
        self.k.free_slots = Mock(side_effect=[3, 2, 1])
        self.k.max_qty = Mock(return_value=50)
        self.k.start = Mock(return_value=True)
        self.assertTrue(self.k.produce(120, 9999, 1))
        self.assertEqual(self.k.start.call_args_list, [call(50), call(50)])

    @patch("cooking.time.monotonic")
    def test_material_wait_accounts_for_queue_and_elapsed_time(self, clock):
        self.k.free_slots = Mock(return_value=3)
        self.k.max_qty = Mock(return_value=100)
        self.k.start = Mock(return_value=True)
        self.k.time_seconds = Mock(side_effect=[100, 60, 39, 100, 200])
        clock.side_effect = [0, 11, 22, 33, 40, 40, 40]
        for _ in range(4):
            self.k.queue_material("製粉所", 9999)
        self.k.queue_material("精錬所", 9999)
        self.assertEqual(self.k.material_wait_ms(300), 264000)
        self.assertEqual(self.k.material_wait_ms(120), 120000)

    def test_failed_material_batch_does_not_add_wait(self):
        self.k.free_slots = Mock(return_value=2)
        self.k.max_qty = Mock(return_value=500)
        self.k.time_seconds = Mock(return_value=2000)
        self.k.start = Mock(return_value=False)
        self.assertIsNone(self.k.queue_material("精錬所", 9999))
        self.assertEqual(self.k.material_wait_ms(300), 0)

    def test_workshop_order_reports_production_failure(self):
        self.k.free_slots = Mock(return_value=2)
        self.k.select = Mock(return_value=True)
        self.k.possible = Mock(return_value=(42, []))
        self.k.produce = Mock(return_value=False)
        order = Dish("鉄製の花園の彫像", "order", False, 0, (0, 0), 42)
        self.assertFalse(WorkshopDaily().craft(self.k, [], 9999, [(order, 36)]))
        self.k.produce.assert_called_once_with(36, 9999, 0)
