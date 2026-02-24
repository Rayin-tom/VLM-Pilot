"""Graph data models - Screen, Element, Edge, DataSlot."""

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class Element:
    """A UI element on a screen with coordinates."""
    element_id: str
    screen_id: str
    name: str
    type: str = "button"  # button|input|tab|list_item|icon|toggle|slider|scroll_area
    x: int = 0
    y: int = 0
    width: Optional[int] = None
    height: Optional[int] = None
    description: str = ""
    confidence: float = 0.8
    explored: bool = False
    order: Optional[int] = None

    def to_dict(self) -> dict:
        d = {
            "element_id": self.element_id,
            "screen_id": self.screen_id,
            "name": self.name,
            "type": self.type,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "description": self.description,
            "confidence": self.confidence,
            "explored": self.explored,
        }
        if self.order is not None:
            d["order"] = self.order
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Element":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class DataSlot:
    """Dynamic data visible on a screen."""
    slot_id: str
    screen_id: str
    name: str
    data_type: str = "dynamic_number"  # dynamic_number|dynamic_timer|dynamic_fraction|dynamic_text|dynamic_list
    region: str = "center"
    description: str = ""

    def to_dict(self) -> dict:
        return {
            "slot_id": self.slot_id,
            "screen_id": self.screen_id,
            "name": self.name,
            "data_type": self.data_type,
            "region": self.region,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DataSlot":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class Screen:
    """A GUI screen node in the UI graph."""
    screen_id: str
    name: str
    description: str = ""
    elements: list[Element] = field(default_factory=list)
    visible_data: list[DataSlot] = field(default_factory=list)
    reference_screenshot: str = ""
    confidence: float = 0.8
    discovered_at: str = ""  # ISO 8601
    last_verified: str = ""  # ISO 8601
    discovered_by: str = "executor"  # executor|explorer|teaching
    scrollable: bool = False

    def __post_init__(self):
        now = datetime.now().isoformat()
        if not self.discovered_at:
            self.discovered_at = now
        if not self.last_verified:
            self.last_verified = now

    def elements_json(self) -> str:
        return json.dumps([e.to_dict() for e in self.elements], ensure_ascii=False)

    def visible_data_json(self) -> str:
        return json.dumps([d.to_dict() for d in self.visible_data], ensure_ascii=False)

    @staticmethod
    def elements_from_json(s: str) -> list[Element]:
        return [Element.from_dict(d) for d in json.loads(s)] if s else []

    @staticmethod
    def visible_data_from_json(s: str) -> list[DataSlot]:
        return [DataSlot.from_dict(d) for d in json.loads(s)] if s else []


@dataclass
class Edge:
    """A directed edge between two screens (navigation action)."""
    edge_id: str
    from_screen: str
    to_screen: str
    action_description: str = ""
    trigger_element: str = ""
    coordinates: tuple[int, int] = (0, 0)
    confidence: float = 0.8
    use_count: int = 0
    success_count: int = 0
    fail_count: int = 0
    last_used: str = ""  # ISO 8601
    discovered_at: str = ""  # ISO 8601

    def __post_init__(self):
        if not self.discovered_at:
            self.discovered_at = datetime.now().isoformat()

    def coordinates_json(self) -> str:
        return json.dumps({"x": self.coordinates[0], "y": self.coordinates[1]})

    @staticmethod
    def coordinates_from_json(s: str) -> tuple[int, int]:
        d = json.loads(s) if s else {}
        return (d.get("x", 0), d.get("y", 0))
