"""自定义动作/识别的统一注册表：MFA 通过 AgentServer 注册，本地调试脚本直接注册到 Resource。"""

from cooking import CookDaily, MillDaily
from farm import AddSeeds, FeedCanteen, SellRising
from workshop import WorkshopDaily
from dungeon import EquipDungeons
from close_game import CloseGame
from orders import OrderBoard
from facility import FindFacility
from scheduler import Scheduler

CUSTOM_ACTIONS = {
    "MillDaily": MillDaily,
    "CookDaily": CookDaily,
    "AddSeeds": AddSeeds,
    "FeedCanteen": FeedCanteen,
    "SellRising": SellRising,
    "WorkshopDaily": WorkshopDaily,
    "EquipDungeons": EquipDungeons,
    "CloseGame": CloseGame,
    "OrderBoard": OrderBoard,
    "FindFacility": FindFacility,
    "Scheduler": Scheduler,
}

CUSTOM_RECOGNITIONS: dict = {}


def register_to_agent_server() -> None:
    from maa.agent.agent_server import AgentServer

    for name, cls in CUSTOM_ACTIONS.items():
        AgentServer.register_custom_action(name, cls())
    for name, cls in CUSTOM_RECOGNITIONS.items():
        AgentServer.register_custom_recognition(name, cls())


def register_to_resource(resource) -> None:
    for name, cls in CUSTOM_ACTIONS.items():
        resource.register_custom_action(name, cls())
    for name, cls in CUSTOM_RECOGNITIONS.items():
        resource.register_custom_recognition(name, cls())
