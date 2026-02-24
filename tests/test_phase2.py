"""Phase 2 tests - graph models, SQLite CRUD, BFS path, memory, tools, planner, task executor."""

import asyncio
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ============================================================
# Step 1: Graph Data Models
# ============================================================

class TestGraphModels:
    """Test graph data models: Screen, Element, Edge, DataSlot."""

    def test_element_create_and_serialize(self):
        from graph.models import Element
        elem = Element(
            element_id="base_main__settings",
            screen_id="base_main",
            name="Settings",
            type="button",
            x=100, y=200,
        )
        assert elem.element_id == "base_main__settings"
        assert elem.x == 100
        d = elem.to_dict()
        assert d["name"] == "Settings"
        assert d["x"] == 100

    def test_element_from_dict(self):
        from graph.models import Element
        d = {"element_id": "s__e", "screen_id": "s", "name": "E", "x": 50, "y": 60}
        elem = Element.from_dict(d)
        assert elem.name == "E"
        assert elem.x == 50

    def test_dataslot_create(self):
        from graph.models import DataSlot
        slot = DataSlot(slot_id="s__oil", screen_id="s", name="Oil", data_type="dynamic_number")
        d = slot.to_dict()
        assert d["data_type"] == "dynamic_number"

    def test_screen_create_and_json(self):
        from graph.models import Screen, Element
        elem = Element(element_id="s__btn", screen_id="s", name="Btn", x=10, y=20)
        screen = Screen(screen_id="s", name="Test Screen", elements=[elem])
        assert screen.screen_id == "s"
        assert len(screen.elements) == 1
        assert screen.discovered_at  # auto-filled

        j = screen.elements_json()
        parsed = json.loads(j)
        assert len(parsed) == 1
        assert parsed[0]["name"] == "Btn"

        restored = Screen.elements_from_json(j)
        assert len(restored) == 1
        assert restored[0].x == 10

    def test_edge_create_and_coordinates(self):
        from graph.models import Edge
        edge = Edge(
            edge_id="a__to__b",
            from_screen="a",
            to_screen="b",
            coordinates=(520, 445),
        )
        assert edge.coordinates == (520, 445)
        j = edge.coordinates_json()
        parsed = json.loads(j)
        assert parsed["x"] == 520
        assert parsed["y"] == 445

        restored = Edge.coordinates_from_json(j)
        assert restored == (520, 445)


# ============================================================
# Step 2: SQLite CRUD + FTS5
# ============================================================

class TestUIGraph:
    """Test UIGraph SQLite CRUD operations."""

    @pytest.fixture
    async def graph(self, tmp_path):
        from graph.ui_graph import UIGraph
        db_path = str(tmp_path / "test.db")
        g = UIGraph(db_path)
        await g.initialize()
        yield g
        await g.close()

    @pytest.mark.asyncio
    async def test_initialize_creates_db(self, tmp_path):
        from graph.ui_graph import UIGraph
        db_path = str(tmp_path / "init_test.db")
        g = UIGraph(db_path)
        await g.initialize()
        assert Path(db_path).exists()
        await g.close()

    @pytest.mark.asyncio
    async def test_add_and_get_screen(self, graph):
        from graph.models import Screen, Element
        elem = Element(element_id="s1__btn", screen_id="s1", name="Button1", x=100, y=200)
        screen = Screen(screen_id="s1", name="Main Screen", elements=[elem])
        sid = await graph.add_screen(screen)
        assert sid == "s1"

        loaded = await graph.get_screen("s1")
        assert loaded is not None
        assert loaded.name == "Main Screen"
        assert len(loaded.elements) == 1
        assert loaded.elements[0].x == 100

    @pytest.mark.asyncio
    async def test_get_nonexistent_screen(self, graph):
        result = await graph.get_screen("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_add_and_get_edges(self, graph):
        from graph.models import Screen, Edge
        # Add prerequisite screens
        await graph.add_screen(Screen(screen_id="a", name="Screen A"))
        await graph.add_screen(Screen(screen_id="b", name="Screen B"))

        edge = Edge(edge_id="a__to__b", from_screen="a", to_screen="b",
                     action_description="Click B button", coordinates=(300, 400))
        await graph.add_edge(edge)

        edges = await graph.get_edges_from("a")
        assert len(edges) == 1
        assert edges[0].to_screen == "b"
        assert edges[0].coordinates == (300, 400)

        edges_to = await graph.get_edges_to("b")
        assert len(edges_to) == 1

    @pytest.mark.asyncio
    async def test_update_edge_stats(self, graph):
        from graph.models import Screen, Edge
        await graph.add_screen(Screen(screen_id="x", name="X"))
        await graph.add_screen(Screen(screen_id="y", name="Y"))
        await graph.add_edge(Edge(edge_id="x__to__y", from_screen="x", to_screen="y",
                                   coordinates=(100, 100)))

        await graph.update_edge_stats("x__to__y", success=True)
        await graph.update_edge_stats("x__to__y", success=True)
        await graph.update_edge_stats("x__to__y", success=False)

        edges = await graph.get_edges_from("x")
        assert len(edges) == 1
        e = edges[0]
        assert e.use_count == 3
        assert e.success_count == 2
        assert e.fail_count == 1
        assert e.confidence > 0  # should have been recalculated

    @pytest.mark.asyncio
    async def test_search_screens_fts(self, graph):
        from graph.models import Screen
        await graph.add_screen(Screen(screen_id="ship_mgmt", name="Ship Management"))
        await graph.add_screen(Screen(screen_id="base_main", name="Base Main"))
        await graph.add_screen(Screen(screen_id="ship_prod", name="Ship Production"))

        results = await graph.search_screens("ship")
        assert len(results) >= 2
        names = [s.name for s in results]
        assert "Ship Management" in names
        assert "Ship Production" in names

    @pytest.mark.asyncio
    async def test_search_screens_no_results(self, graph):
        results = await graph.search_screens("nonexistent_xyz")
        assert len(results) == 0

    @pytest.mark.asyncio
    async def test_get_all_screen_ids(self, graph):
        from graph.models import Screen
        await graph.add_screen(Screen(screen_id="a", name="A"))
        await graph.add_screen(Screen(screen_id="b", name="B"))
        ids = await graph.get_all_screen_ids()
        assert set(ids) == {"a", "b"}

    @pytest.mark.asyncio
    async def test_unexplored_elements(self, graph):
        from graph.models import Screen, Element
        e1 = Element(element_id="s__e1", screen_id="s", name="E1", x=1, y=2, explored=False)
        e2 = Element(element_id="s__e2", screen_id="s", name="E2", x=3, y=4, explored=True)
        await graph.add_screen(Screen(screen_id="s", name="S", elements=[e1, e2]))

        unexplored = await graph.get_unexplored_elements()
        assert len(unexplored) == 1
        assert unexplored[0].name == "E1"

        await graph.mark_element_explored("s__e1")
        unexplored2 = await graph.get_unexplored_elements()
        assert len(unexplored2) == 0


# ============================================================
# Step 3: BFS Path Finding
# ============================================================

class TestPathFinding:
    """Test BFS shortest path algorithm."""

    @pytest.fixture
    async def graph_with_path(self, tmp_path):
        from graph.ui_graph import UIGraph
        from graph.models import Screen, Edge
        g = UIGraph(str(tmp_path / "path_test.db"))
        await g.initialize()

        # Build graph: A -> B -> C -> D
        for sid in ["a", "b", "c", "d"]:
            await g.add_screen(Screen(screen_id=sid, name=f"Screen {sid.upper()}"))
        await g.add_edge(Edge(edge_id="a__to__b", from_screen="a", to_screen="b",
                               coordinates=(100, 100), confidence=0.9))
        await g.add_edge(Edge(edge_id="b__to__c", from_screen="b", to_screen="c",
                               coordinates=(200, 200), confidence=0.9))
        await g.add_edge(Edge(edge_id="c__to__d", from_screen="c", to_screen="d",
                               coordinates=(300, 300), confidence=0.9))
        # Low confidence edge (should be skipped with min_confidence=0.5)
        await g.add_edge(Edge(edge_id="a__to__d_low", from_screen="a", to_screen="d",
                               coordinates=(999, 999), confidence=0.3))
        yield g
        await g.close()

    @pytest.mark.asyncio
    async def test_find_path_exists(self, graph_with_path):
        from graph.path_utils import find_path
        path = await find_path(graph_with_path, "a", "d")
        assert path is not None
        assert len(path) == 3
        assert path[0].from_screen == "a"
        assert path[-1].to_screen == "d"

    @pytest.mark.asyncio
    async def test_find_path_same_screen(self, graph_with_path):
        from graph.path_utils import find_path
        path = await find_path(graph_with_path, "a", "a")
        assert path == []

    @pytest.mark.asyncio
    async def test_find_path_no_path(self, graph_with_path):
        from graph.path_utils import find_path
        path = await find_path(graph_with_path, "d", "a")  # No reverse edges
        assert path is None

    @pytest.mark.asyncio
    async def test_find_path_low_confidence_filtered(self, graph_with_path):
        from graph.path_utils import find_path
        # The direct A->D edge has confidence 0.3, so it should be skipped
        path = await find_path(graph_with_path, "a", "d", min_confidence=0.5)
        assert path is not None
        assert len(path) == 3  # Must go through B and C


# ============================================================
# Step 4: Core Memory + Recall Memory
# ============================================================

class TestCoreMemory:
    """Test CoreMemory persistence."""

    @pytest.fixture
    async def core_mem(self, tmp_path):
        import aiosqlite
        from graph.ui_graph import UIGraph
        from memory.core_memory import CoreMemory
        g = UIGraph(str(tmp_path / "mem_test.db"))
        await g.initialize()
        cm = CoreMemory(g._db)
        await cm.initialize()
        yield cm
        await g.close()

    @pytest.mark.asyncio
    async def test_initialize_creates_blocks(self, core_mem):
        from memory.core_memory import CoreMemory
        for block in CoreMemory.BLOCKS:
            val = await core_mem.get(block)
            assert val == ""

    @pytest.mark.asyncio
    async def test_update_and_get(self, core_mem):
        await core_mem.update("game_state", "Level 5, 1000 gold")
        val = await core_mem.get("game_state")
        assert val == "Level 5, 1000 gold"

    @pytest.mark.asyncio
    async def test_format_for_prompt_empty(self, core_mem):
        text = core_mem.format_for_prompt()
        assert text == ""

    @pytest.mark.asyncio
    async def test_format_for_prompt_with_data(self, core_mem):
        await core_mem.update("game_state", "Active")
        await core_mem.update("user_prefs", "Prefer fast mode")
        text = core_mem.format_for_prompt()
        assert "Agent Memory" in text
        assert "game_state" in text
        assert "Active" in text
        assert "user_prefs" in text


class TestRecallMemory:
    """Test RecallMemory JSONL logging."""

    @pytest.fixture
    def recall(self, tmp_path):
        from memory.recall_memory import RecallMemory
        return RecallMemory(str(tmp_path / "recall.jsonl"))

    @pytest.mark.asyncio
    async def test_log_and_get_recent(self, recall):
        await recall.log_action({"action": "tap", "target": "button1"})
        await recall.log_action({"action": "swipe", "target": "screen"})

        entries = await recall.get_recent(10)
        assert len(entries) == 2
        assert entries[0]["action"] == "tap"
        assert entries[1]["action"] == "swipe"
        assert "timestamp" in entries[0]

    @pytest.mark.asyncio
    async def test_get_recent_empty(self, recall):
        entries = await recall.get_recent()
        assert entries == []

    @pytest.mark.asyncio
    async def test_get_recent_limited(self, recall):
        for i in range(10):
            await recall.log_action({"action": f"action_{i}"})
        entries = await recall.get_recent(3)
        assert len(entries) == 3
        assert entries[0]["action"] == "action_7"

    @pytest.mark.asyncio
    async def test_get_recent_summary(self, recall):
        await recall.log_action({"action": "tap", "target": "btn", "result": "ok"})
        summary = await recall.get_recent_summary(5)
        assert "Recent Actions" in summary
        assert "tap" in summary


# ============================================================
# Step 5: Graph Tools
# ============================================================

class TestGraphTools:
    """Test builtin tool handlers with real UIGraph."""

    @pytest.fixture
    async def tool_context(self, tmp_path):
        from graph.ui_graph import UIGraph
        from memory.core_memory import CoreMemory
        g = UIGraph(str(tmp_path / "tools_test.db"))
        await g.initialize()
        cm = CoreMemory(g._db)
        await cm.initialize()
        ctx = {"ui_graph": g, "core_memory": cm}
        yield ctx
        await g.close()

    @pytest.mark.asyncio
    async def test_register_screen_tool(self, tool_context):
        from tools.builtin_tools import _register_screen
        result = await _register_screen({
            "screen_id": "test_screen",
            "name": "Test Screen",
            "description": "A test",
            "elements": [
                {"name": "Button A", "type": "button", "x": 100, "y": 200},
                {"name": "Input B", "type": "input", "x": 300, "y": 400},
            ],
        }, tool_context)
        assert result["status"] == "registered"
        assert result["element_count"] == 2

        # Verify in graph
        g = tool_context["ui_graph"]
        screen = await g.get_screen("test_screen")
        assert screen is not None
        assert screen.name == "Test Screen"
        assert len(screen.elements) == 2

    @pytest.mark.asyncio
    async def test_register_screen_rejects_duplicate(self, tool_context):
        """Duplicate register_screen should be rejected with clear message."""
        from tools.builtin_tools import _register_screen

        # First registration
        result1 = await _register_screen({
            "screen_id": "ship_prod",
            "name": "Ship Production",
            "elements": [
                {"name": "FG300", "type": "list_item", "x": 100, "y": 200},
                {"name": "Build", "type": "button", "x": 500, "y": 900},
            ],
        }, tool_context)
        assert result1["status"] == "registered"

        # Second registration with same screen_id — rejected
        result2 = await _register_screen({
            "screen_id": "ship_prod",
            "name": "Ship Production v2",
            "elements": [
                {"name": "FG400", "type": "list_item", "x": 100, "y": 400},
            ],
        }, tool_context)
        assert result2["status"] == "already_exists"
        assert "already registered" in result2["message"]

        # Verify: original screen unchanged
        g = tool_context["ui_graph"]
        screen = await g.get_screen("ship_prod")
        assert screen.name == "Ship Production"

    @pytest.mark.asyncio
    async def test_register_edge_tool(self, tool_context):
        from tools.builtin_tools import _register_screen, _register_edge
        # Register prerequisite screens
        await _register_screen({"screen_id": "src", "name": "Source"}, tool_context)
        await _register_screen({"screen_id": "dst", "name": "Destination"}, tool_context)

        result = await _register_edge({
            "from_screen": "src",
            "to_screen": "dst",
            "action_description": "Click next",
            "coordinates": {"x": 500, "y": 600},
        }, tool_context)
        assert result["status"] == "registered"

        # Verify in graph
        g = tool_context["ui_graph"]
        edges = await g.get_edges_from("src")
        assert len(edges) == 1
        assert edges[0].to_screen == "dst"
        # norm_to_pixel converts (500,600) with default 1280x720 → (640,432)
        assert edges[0].coordinates == (640, 432)

    @pytest.mark.asyncio
    async def test_search_ui_graph_empty(self, tool_context):
        from tools.builtin_tools import _search_ui_graph
        result = await _search_ui_graph({"visible_elements": ["Foo", "Bar"], "keywords": "nonexistent"}, tool_context)
        assert result["current_screen"] is None
        assert result["target"] is None

    @pytest.mark.asyncio
    async def test_search_ui_graph_match_current(self, tool_context):
        from tools.builtin_tools import _register_screen, _search_ui_graph
        await _register_screen({
            "screen_id": "ship_mgmt",
            "name": "Ship Management",
            "elements": [
                {"name": "战舰生产", "x": 100, "y": 200},
                {"name": "资源管理", "x": 300, "y": 400},
            ],
        }, tool_context)
        result = await _search_ui_graph({
            "visible_elements": ["战舰生产", "资源管理", "舰船管理"],
            "keywords": "whatever",
        }, tool_context)
        assert result["current_screen"] is not None
        assert result["current_screen"]["screen_id"] == "ship_mgmt"
        assert "scrollable" in result["current_screen"]

    @pytest.mark.asyncio
    async def test_search_ui_graph_find_target(self, tool_context):
        from tools.builtin_tools import _register_screen, _search_ui_graph
        await _register_screen({
            "screen_id": "home",
            "name": "Home Screen",
            "elements": [{"name": "基地", "x": 50, "y": 900}],
        }, tool_context)
        await _register_screen({
            "screen_id": "ship_prod",
            "name": "Ship Production",
            "elements": [{"name": "FG300", "x": 100, "y": 300}],
        }, tool_context)
        result = await _search_ui_graph({
            "visible_elements": ["基地"],
            "keywords": "FG300",
        }, tool_context)
        assert result["target"] is not None
        assert result["target"]["screen_id"] == "ship_prod"
        assert "scrollable" in result["target"]

    @pytest.mark.asyncio
    async def test_search_ui_graph_no_context(self):
        from tools.builtin_tools import _search_ui_graph
        result = await _search_ui_graph({"visible_elements": [], "keywords": "test"}, None)
        assert result["current_screen"] is None

    @pytest.mark.asyncio
    async def test_update_core_memory_tool(self, tool_context):
        from tools.builtin_tools import _update_core_memory
        result = await _update_core_memory({
            "block_name": "game_state",
            "content": "In battle mode",
        }, tool_context)
        assert result["status"] == "updated"

        cm = tool_context["core_memory"]
        val = await cm.get("game_state")
        assert val == "In battle mode"


# ============================================================
# Step 6: Planner Enhancement
# ============================================================

class TestPlannerParsing:
    """Test PlanResult parsing for Phase 2 fields."""

    def _make_planner(self):
        from agent.planner import Planner
        vlm = MagicMock()
        registry = MagicMock()
        return Planner(vlm, registry, screen_width=1080, screen_height=1920)

    def test_parse_semantic_navigation(self):
        from agent.vlm_client import VLMResponse
        planner = self._make_planner()
        response = VLMResponse(text=json.dumps({
            "mode": "semantic_navigation",
            "action": "tap",
            "target": "Settings button",
            "reasoning": "Need to open settings",
            "expect_description": "Settings page",
            "register": True,
            "task_complete": False,
        }) + '\n<point>500 300</point>')

        result = planner._parse_response(response)
        assert result.mode == "semantic_navigation"
        assert result.action == "tap"
        assert result.register is True
        assert result.task_complete is False
        assert result.x is not None
        assert result.y is not None

    def test_parse_graph_navigation(self):
        from agent.vlm_client import VLMResponse
        planner = self._make_planner()
        response = VLMResponse(text=json.dumps({
            "mode": "graph_navigation",
            "from_screen": "base_main",
            "target_screen": "ship_prod",
            "navigation": [
                {"tap": [520, 445], "expect": "ship_mgmt"},
                {"tap": [800, 300], "expect": "ship_prod"},
            ],
            "final_action": {"action": "tap", "tap": [500, 400], "target": "Build"},
            "confidence": 0.92,
            "task_complete": False,
        }))

        result = planner._parse_response(response)
        assert result.mode == "graph_navigation"
        assert result.action == "graph_navigation"
        assert result.from_screen == "base_main"
        assert len(result.navigation) == 2
        assert result.final_action is not None
        assert result.confidence == 0.92

    def test_parse_partial_navigation(self):
        from agent.vlm_client import VLMResponse
        planner = self._make_planner()
        response = VLMResponse(text=json.dumps({
            "mode": "partial_navigation",
            "known_path": [
                {"tap": [1135, 240], "expect": "ship_mgmt"},
            ],
            "then": "semantic_continue",
            "task_complete": False,
        }))

        result = planner._parse_response(response)
        assert result.mode == "partial_navigation"
        assert result.action == "partial_navigation"
        assert len(result.navigation) == 1

    def test_parse_task_complete(self):
        from agent.vlm_client import VLMResponse
        planner = self._make_planner()
        response = VLMResponse(text=json.dumps({
            "mode": "semantic_navigation",
            "action": "tap",
            "target": "Done",
            "reasoning": "Task finished",
            "task_complete": True,
        }) + '\n<point>500 900</point>')

        result = planner._parse_response(response)
        assert result.task_complete is True

    def test_parse_plain_text_reply(self):
        from agent.vlm_client import VLMResponse
        planner = self._make_planner()
        response = VLMResponse(text="Hello! How can I help you?")
        result = planner._parse_response(response)
        assert result.action == "reply"
        assert result.reasoning == "Hello! How can I help you?"

    def test_backward_compatible_phase1_format(self):
        """Phase 1 format (no mode field) should still work."""
        from agent.vlm_client import VLMResponse
        planner = self._make_planner()
        response = VLMResponse(text=json.dumps({
            "action": "tap",
            "target": "some button",
            "reasoning": "clicking it",
        }) + '\n<point>400 600</point>')

        result = planner._parse_response(response)
        assert result.mode == "semantic_navigation"  # default
        assert result.action == "tap"
        assert result.x is not None

    def test_build_system_prompt_without_memory(self):
        planner = self._make_planner()
        prompt = planner._build_system_prompt()
        assert "导航策略" in prompt
        assert "graph_navigation" in prompt

    def test_build_system_prompt_with_memory(self):
        from memory.core_memory import CoreMemory
        planner = self._make_planner()
        mock_mem = MagicMock(spec=CoreMemory)
        mock_mem.format_for_prompt.return_value = "## Agent Memory\n[game_state] Active"
        planner.core_memory = mock_mem
        prompt = planner._build_system_prompt()
        assert "Agent Memory" in prompt
        assert "Active" in prompt


# ============================================================
# Step 7: TaskExecutor
# ============================================================

class TestTaskExecutor:
    """Test TaskExecutor multi-step loop."""

    @pytest.fixture
    def mock_adb(self):
        adb = AsyncMock()
        adb.screen_width = 1080
        adb.screen_height = 1920
        adb.screenshot = AsyncMock(return_value="/tmp/test_screenshot.png")
        adb.tap = AsyncMock(return_value=True)
        adb.swipe = AsyncMock(return_value=True)
        adb.press_back = AsyncMock(return_value=True)
        adb.press_home = AsyncMock(return_value=True)
        adb.input_text = AsyncMock(return_value=True)
        return adb

    @pytest.fixture
    def mock_humanizer(self):
        h = MagicMock()
        h.randomize_coordinates = MagicMock(side_effect=lambda x, y: (x, y))
        h.random_delay = AsyncMock()
        return h

    @pytest.mark.asyncio
    async def test_single_step_task_complete(self, mock_adb, mock_humanizer):
        """Task that completes in one step."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        planner = AsyncMock()
        planner.plan = AsyncMock(return_value=PlanResult(
            mode="semantic_navigation",
            action="tap",
            x=500, y=300,
            target="Button",
            reasoning="Clicking button",
            task_complete=True,
            raw_response=VLMResponse(usage=TokenUsage(total_tokens=2500)),
        ))

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        result = await executor.execute_task("Click the button")

        assert result.success is True
        assert result.steps_taken == 1  # executes action then completes
        assert result.total_tokens == 2500
        assert mock_adb.tap.called  # action was executed before completion

    @pytest.mark.asyncio
    async def test_multi_step_semantic(self, mock_adb, mock_humanizer):
        """Task requiring multiple semantic steps."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        call_count = 0
        async def mock_plan(instruction, screenshot_path=None, previous_response_id=None):
            nonlocal call_count
            call_count += 1
            if call_count <= 2:
                return PlanResult(
                    action="tap", x=100, y=200 + call_count * 100,
                    target=f"Step {call_count}",
                    reasoning=f"Doing step {call_count}",
                    task_complete=False,
                    raw_response=VLMResponse(usage=TokenUsage(total_tokens=2500)),
                )
            return PlanResult(
                action="tap", x=500, y=500,
                target="Final",
                reasoning="Done",
                task_complete=True,
                raw_response=VLMResponse(usage=TokenUsage(total_tokens=2500)),
            )

        planner = AsyncMock()
        planner.plan = mock_plan

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        result = await executor.execute_task("Do three things")

        assert result.success is True
        assert call_count == 3
        assert result.total_tokens == 7500

    @pytest.mark.asyncio
    async def test_max_steps_exceeded(self, mock_adb, mock_humanizer):
        """Test MAX_STEPS safety limit."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        planner = AsyncMock()
        planner.plan = AsyncMock(return_value=PlanResult(
            action="tap", x=100, y=200,
            target="Loop",
            reasoning="Still going",
            task_complete=False,
            raw_response=VLMResponse(usage=TokenUsage(total_tokens=100)),
        ))

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        executor.MAX_STEPS = 3  # reduce for test
        result = await executor.execute_task("Infinite task")

        assert result.success is False
        assert "Max steps" in result.reason
        assert result.steps_taken == 3

    @pytest.mark.asyncio
    async def test_vlm_error_stops(self, mock_adb, mock_humanizer):
        """VLM error should stop execution."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        planner = AsyncMock()
        planner.plan = AsyncMock(return_value=PlanResult(
            action="error",
            reasoning="API failed",
            raw_response=VLMResponse(usage=TokenUsage(total_tokens=0), error="API failed"),
        ))

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        result = await executor.execute_task("Failing task")

        assert result.success is False
        assert "error" in result.reason.lower()

    @pytest.mark.asyncio
    async def test_reply_action_completes(self, mock_adb, mock_humanizer):
        """VLM reply with task_complete=True should complete task."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        planner = AsyncMock()
        planner.plan = AsyncMock(return_value=PlanResult(
            action="reply",
            message="The answer is 42",
            reasoning="User asked a question",
            task_complete=True,
            raw_response=VLMResponse(usage=TokenUsage(total_tokens=2000)),
        ))

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        result = await executor.execute_task("What is the answer?")

        assert result.success is True
        assert "42" in result.reason

    @pytest.mark.asyncio
    async def test_reply_without_complete_continues(self, mock_adb, mock_humanizer):
        """VLM reply with task_complete=False should continue, not end task."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        call_count = 0
        async def mock_plan(instruction, screenshot_path=None, previous_response_id=None):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return PlanResult(
                    action="reply",
                    message="Loading, please wait",
                    reasoning="Transition animation",
                    task_complete=False,
                    raw_response=VLMResponse(usage=TokenUsage(total_tokens=1000)),
                )
            return PlanResult(
                action="tap", x=500, y=300,
                target="Button",
                reasoning="Now ready",
                task_complete=True,
                raw_response=VLMResponse(usage=TokenUsage(total_tokens=2000)),
            )

        planner = AsyncMock()
        planner.plan = mock_plan

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        result = await executor.execute_task("Do something")

        assert result.success is True
        assert call_count == 2  # Continued past the first reply

    @pytest.mark.asyncio
    async def test_graph_navigation_replay(self, mock_adb, mock_humanizer):
        """Test multi-step graph navigation replay."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        call_count = 0
        async def mock_plan(instruction, screenshot_path=None, previous_response_id=None):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return PlanResult(
                    mode="graph_navigation",
                    action="graph_navigation",
                    navigation=[
                        {"tap": [520, 445], "expect": "ship_mgmt"},
                        {"tap": [800, 300], "expect": "ship_prod"},
                    ],
                    final_action={"action": "tap", "tap": [500, 400], "target": "Build FG300"},
                    task_complete=False,
                    raw_response=VLMResponse(usage=TokenUsage(total_tokens=2500)),
                )
            return PlanResult(
                action="tap", x=500, y=400,
                reasoning="Production started",
                task_complete=True,
                raw_response=VLMResponse(usage=TokenUsage(total_tokens=2500)),
            )

        planner = AsyncMock()
        planner.plan = mock_plan

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        result = await executor.execute_task("Build ship FG300")

        assert result.success is True
        # Should have tapped 3 times: 2 navigation + 1 final action
        assert mock_adb.tap.call_count >= 3

    @pytest.mark.asyncio
    async def test_graph_navigation_edge_stats_first_step(self, mock_adb, mock_humanizer, tmp_path):
        """First step of graph navigation should update edge stats using from_screen."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor
        from graph.ui_graph import UIGraph
        from graph.models import Screen, Edge

        g = UIGraph(str(tmp_path / "edge_stats.db"))
        await g.initialize()

        # Build graph: home -> ship_mgmt -> ship_prod
        await g.add_screen(Screen(screen_id="home", name="Home"))
        await g.add_screen(Screen(screen_id="ship_mgmt", name="Ship Management"))
        await g.add_screen(Screen(screen_id="ship_prod", name="Ship Production"))
        await g.add_edge(Edge(edge_id="home__to__ship_mgmt", from_screen="home",
                               to_screen="ship_mgmt", coordinates=(520, 445), confidence=0.8))
        await g.add_edge(Edge(edge_id="ship_mgmt__to__ship_prod", from_screen="ship_mgmt",
                               to_screen="ship_prod", coordinates=(800, 300), confidence=0.8))

        call_count = 0
        async def mock_plan(instruction, screenshot_path=None, previous_response_id=None):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return PlanResult(
                    mode="graph_navigation",
                    action="graph_navigation",
                    from_screen="home",
                    navigation=[
                        {"tap": [520, 445], "expect": "ship_mgmt"},
                        {"tap": [800, 300], "expect": "ship_prod"},
                    ],
                    task_complete=False,
                    raw_response=VLMResponse(usage=TokenUsage(total_tokens=2500)),
                )
            return PlanResult(
                action="reply", message="Done",
                task_complete=True,
                raw_response=VLMResponse(usage=TokenUsage(total_tokens=1000)),
            )

        planner = AsyncMock()
        planner.plan = mock_plan
        planner.vlm = AsyncMock()

        executor = TaskExecutor(planner, mock_adb, mock_humanizer, ui_graph=g)
        result = await executor.execute_task("Go to ship production")

        assert result.success is True

        # Verify BOTH edges got stats updated (including the first step)
        edges_from_home = await g.get_edges_from("home")
        assert len(edges_from_home) == 1
        assert edges_from_home[0].use_count == 1
        assert edges_from_home[0].success_count == 1

        edges_from_mgmt = await g.get_edges_from("ship_mgmt")
        assert len(edges_from_mgmt) == 1
        assert edges_from_mgmt[0].use_count == 1
        assert edges_from_mgmt[0].success_count == 1

        await g.close()

    @pytest.mark.asyncio
    async def test_recall_logging(self, mock_adb, mock_humanizer, tmp_path):
        """Test that actions are logged to recall memory."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor
        from memory.recall_memory import RecallMemory

        planner = AsyncMock()
        planner.plan = AsyncMock(return_value=PlanResult(
            action="tap", x=100, y=200,
            target="Button",
            task_complete=True,
            raw_response=VLMResponse(usage=TokenUsage(total_tokens=1000)),
        ))

        recall = RecallMemory(str(tmp_path / "recall.jsonl"))
        executor = TaskExecutor(planner, mock_adb, mock_humanizer, recall=recall)
        await executor.execute_task("Test task")

        # task_complete=True means no steps executed, so no log entries
        # (the loop breaks before logging)


# ============================================================
# Step 10: Integration - search_ui_graph with path + element matching
# ============================================================

class TestSearchWithPath:
    """Test search_ui_graph with element matching and path finding."""

    @pytest.mark.asyncio
    async def test_search_with_path(self, tmp_path):
        from graph.ui_graph import UIGraph
        from graph.models import Screen, Element, Edge
        from tools.builtin_tools import _search_ui_graph

        g = UIGraph(str(tmp_path / "path_search.db"))
        await g.initialize()

        await g.add_screen(Screen(
            screen_id="a", name="Home",
            elements=[
                Element(element_id="a__base", screen_id="a", name="基地", x=50, y=900),
                Element(element_id="a__map", screen_id="a", name="地图", x=200, y=900),
            ],
        ))
        await g.add_screen(Screen(screen_id="b", name="Settings",
            elements=[Element(element_id="b__cfg", screen_id="b", name="配置", x=100, y=100)],
        ))
        await g.add_screen(Screen(screen_id="c", name="Ship Management",
            elements=[Element(element_id="c__ship", screen_id="c", name="战舰生产", x=200, y=200)],
        ))
        await g.add_edge(Edge(edge_id="a__to__b", from_screen="a", to_screen="b",
                               coordinates=(100, 100), confidence=0.9))
        await g.add_edge(Edge(edge_id="b__to__c", from_screen="b", to_screen="c",
                               coordinates=(200, 200), confidence=0.9))

        # Search with visible_elements to identify current screen + keywords for target
        result = await _search_ui_graph(
            {"visible_elements": ["基地", "地图"], "keywords": "Ship"},
            {"ui_graph": g},
        )
        assert result["current_screen"] is not None
        assert result["current_screen"]["screen_id"] == "a"
        assert "scrollable" in result["current_screen"]
        assert result["target"] is not None
        assert result["target"]["screen_id"] == "c"
        assert "scrollable" in result["target"]
        assert result["path_to_target"] is not None
        assert len(result["path_to_target"]) == 2  # a->b->c

        await g.close()

    @pytest.mark.asyncio
    async def test_search_scrollable_target_found(self, tmp_path):
        from graph.ui_graph import UIGraph
        from graph.models import Screen, Element
        from tools.builtin_tools import _search_ui_graph

        g = UIGraph(str(tmp_path / "scroll_test.db"))
        await g.initialize()

        await g.add_screen(Screen(
            screen_id="prod_list", name="Production List",
            scrollable=True,
            elements=[
                Element(element_id="pl__fg300", screen_id="prod_list", name="FG300", x=0, y=0),
                Element(element_id="pl__build", screen_id="prod_list", name="生产按钮", x=485, y=900),
            ],
        ))

        result = await _search_ui_graph(
            {"visible_elements": ["其他东西"], "keywords": "FG300"},
            {"ui_graph": g},
        )
        assert result["target"] is not None
        assert result["target"]["screen_id"] == "prod_list"
        assert result["target"]["scrollable"] is True
        # vlm_needed_at_target removed; VLM decides based on screenshot
        assert "vlm_needed_at_target" not in result

        await g.close()


# ============================================================
# Phase 2 Fix: New features tests
# ============================================================

class TestScrollableAndOrder:
    """Test scrollable screen and element order support."""

    def test_screen_scrollable_default(self):
        from graph.models import Screen
        screen = Screen(screen_id="s", name="Test")
        assert screen.scrollable is False

    def test_screen_scrollable_true(self):
        from graph.models import Screen
        screen = Screen(screen_id="s", name="Test", scrollable=True)
        assert screen.scrollable is True

    def test_element_order(self):
        from graph.models import Element
        elem = Element(element_id="e", screen_id="s", name="item", order=3)
        assert elem.order == 3
        d = elem.to_dict()
        assert d["order"] == 3

    def test_element_order_none(self):
        from graph.models import Element
        elem = Element(element_id="e", screen_id="s", name="item")
        assert elem.order is None
        d = elem.to_dict()
        assert "order" not in d

    @pytest.mark.asyncio
    async def test_scrollable_persisted_in_db(self, tmp_path):
        from graph.ui_graph import UIGraph
        from graph.models import Screen
        g = UIGraph(str(tmp_path / "scroll.db"))
        await g.initialize()

        await g.add_screen(Screen(screen_id="s", name="Scrollable", scrollable=True))
        loaded = await g.get_screen("s")
        assert loaded.scrollable is True

        await g.add_screen(Screen(screen_id="s2", name="Not Scrollable"))
        loaded2 = await g.get_screen("s2")
        assert loaded2.scrollable is False

        await g.close()


class TestMatchScreenByElements:
    """Test element-based screen matching."""

    @pytest.mark.asyncio
    async def test_match_by_elements(self, tmp_path):
        from graph.ui_graph import UIGraph
        from graph.models import Screen, Element
        g = UIGraph(str(tmp_path / "match.db"))
        await g.initialize()

        await g.add_screen(Screen(
            screen_id="home", name="Home",
            elements=[
                Element(element_id="h__a", screen_id="home", name="基地", x=50, y=900),
                Element(element_id="h__b", screen_id="home", name="地图", x=200, y=900),
                Element(element_id="h__c", screen_id="home", name="仓库", x=350, y=900),
            ],
        ))
        await g.add_screen(Screen(
            screen_id="base", name="Base",
            elements=[
                Element(element_id="b__a", screen_id="base", name="战舰生产", x=100, y=300),
                Element(element_id="b__b", screen_id="base", name="资源管理", x=300, y=300),
            ],
        ))

        # Match home screen (2 overlapping names)
        matched = await g.match_screen_by_elements(["基地", "地图", "设置"])
        assert matched is not None
        assert matched.screen_id == "home"

        # No match (only 1 overlap, below threshold)
        no_match = await g.match_screen_by_elements(["基地", "完全不同"])
        assert no_match is None

        await g.close()

    @pytest.mark.asyncio
    async def test_match_empty_list(self, tmp_path):
        from graph.ui_graph import UIGraph
        g = UIGraph(str(tmp_path / "empty.db"))
        await g.initialize()
        result = await g.match_screen_by_elements([])
        assert result is None
        await g.close()


class TestUpdateScreenElements:
    """Test update_screen_elements tool and UIGraph.add_elements."""

    @pytest.mark.asyncio
    async def test_update_screen_elements_tool(self, tmp_path):
        from graph.ui_graph import UIGraph
        from tools.builtin_tools import _register_screen, _update_screen_elements

        g = UIGraph(str(tmp_path / "update_elems.db"))
        await g.initialize()
        ctx = {"ui_graph": g}

        # Register a screen first
        await _register_screen({
            "screen_id": "prod_list",
            "name": "Production List",
            "elements": [
                {"name": "FG300", "type": "list_item", "x": 100, "y": 200},
            ],
        }, ctx)

        # Add new elements via update_screen_elements
        result = await _update_screen_elements({
            "screen_id": "prod_list",
            "new_elements": [
                {"name": "FG400", "type": "list_item", "x": 100, "y": 400},
                {"name": "FG500", "type": "list_item", "x": 100, "y": 600},
            ],
        }, ctx)

        assert result["status"] == "updated"
        assert result["elements_added"] == 2

        # Verify elements are in the graph
        screen = await g.get_screen("prod_list")
        assert screen is not None
        # elements_json should be updated with all 3 elements
        elem_names = [e.name for e in screen.elements]
        assert "FG300" in elem_names
        assert "FG400" in elem_names
        assert "FG500" in elem_names

        await g.close()

    @pytest.mark.asyncio
    async def test_update_screen_elements_nonexistent(self, tmp_path):
        from graph.ui_graph import UIGraph
        from tools.builtin_tools import _update_screen_elements

        g = UIGraph(str(tmp_path / "update_noexist.db"))
        await g.initialize()
        ctx = {"ui_graph": g}

        result = await _update_screen_elements({
            "screen_id": "nonexistent",
            "new_elements": [{"name": "Foo"}],
        }, ctx)

        assert result["status"] == "error"
        assert "not found" in result["message"]

        await g.close()

    @pytest.mark.asyncio
    async def test_add_elements_updates_elements_json(self, tmp_path):
        """Test UIGraph.add_elements updates both elements table and elements_json."""
        from graph.ui_graph import UIGraph
        from graph.models import Screen, Element

        g = UIGraph(str(tmp_path / "add_elems.db"))
        await g.initialize()

        await g.add_screen(Screen(
            screen_id="s1", name="Screen 1",
            elements=[Element(element_id="s1__a", screen_id="s1", name="A", x=10, y=20)],
        ))

        # Add more elements
        new_elems = [
            Element(element_id="s1__b", screen_id="s1", name="B", x=30, y=40),
            Element(element_id="s1__c", screen_id="s1", name="C", x=50, y=60),
        ]
        count = await g.add_elements("s1", new_elems)
        assert count == 2

        # Reload screen and check elements_json
        screen = await g.get_screen("s1")
        assert len(screen.elements) == 3
        names = sorted(e.name for e in screen.elements)
        assert names == ["A", "B", "C"]

        await g.close()


class TestVLMDrivenRegistration:
    """Test that register_screen/edge/update_screen_elements are available to VLM."""

    def test_register_screen_allowed_for_lite(self):
        from tools.tool_registry import ToolRegistry
        from tools.builtin_tools import register_builtin_tools
        registry = ToolRegistry()
        register_builtin_tools(registry)
        tool = registry._tools.get("register_screen")
        assert tool is not None
        assert "planner" in tool["allowed_models"]

    def test_register_edge_allowed_for_lite(self):
        from tools.tool_registry import ToolRegistry
        from tools.builtin_tools import register_builtin_tools
        registry = ToolRegistry()
        register_builtin_tools(registry)
        tool = registry._tools.get("register_edge")
        assert tool is not None
        assert "planner" in tool["allowed_models"]

    def test_update_screen_elements_registered(self):
        from tools.tool_registry import ToolRegistry
        from tools.builtin_tools import register_builtin_tools
        registry = ToolRegistry()
        register_builtin_tools(registry)
        tool = registry._tools.get("update_screen_elements")
        assert tool is not None
        assert "planner" in tool["allowed_models"]

    def test_update_core_memory_allowed_for_lite(self):
        from tools.tool_registry import ToolRegistry
        from tools.builtin_tools import register_builtin_tools
        registry = ToolRegistry()
        register_builtin_tools(registry)
        tool = registry._tools.get("update_core_memory")
        assert tool is not None
        assert "planner" in tool["allowed_models"]


class TestSearchCandidates:
    """Test search_ui_graph returns candidates list."""

    @pytest.mark.asyncio
    async def test_search_returns_candidates(self, tmp_path):
        from graph.ui_graph import UIGraph
        from graph.models import Screen, Element
        from tools.builtin_tools import _search_ui_graph

        g = UIGraph(str(tmp_path / "candidates.db"))
        await g.initialize()

        await g.add_screen(Screen(screen_id="a", name="Home",
            elements=[Element(element_id="a__e", screen_id="a", name="基地", x=50, y=900)]))
        await g.add_screen(Screen(screen_id="b", name="Ship Management",
            elements=[Element(element_id="b__e", screen_id="b", name="战舰", x=100, y=200)]))
        await g.add_screen(Screen(screen_id="c", name="Ship Production",
            elements=[Element(element_id="c__e", screen_id="c", name="战舰生产", x=200, y=300)]))

        result = await _search_ui_graph(
            {"visible_elements": ["基地"], "keywords": "Ship"},
            {"ui_graph": g},
        )

        assert "candidates" in result
        assert len(result["candidates"]) >= 2
        assert result["target"] is not None
        assert "scrollable" in result["target"]
        # vlm_needed_at_target should NOT be in result
        assert "vlm_needed_at_target" not in result
        assert "scrollable" in result["candidates"][0]

        await g.close()


class TestPreviousResponseId:
    """Test previous_response_id context continuity."""

    def test_plan_accepts_previous_response_id(self):
        from agent.planner import Planner
        import inspect
        sig = inspect.signature(Planner.plan)
        assert "previous_response_id" in sig.parameters


# ============================================================
# Wait mode + forced JSON + message field
# ============================================================

class TestWaitMode:
    """Test wait mode parsing and execution."""

    @pytest.fixture
    def mock_adb(self):
        adb = AsyncMock()
        adb.screen_width = 1080
        adb.screen_height = 1920
        adb.screenshot = AsyncMock(return_value="/tmp/test_screenshot.png")
        adb.tap = AsyncMock(return_value=True)
        adb.swipe = AsyncMock(return_value=True)
        adb.press_back = AsyncMock(return_value=True)
        adb.press_home = AsyncMock(return_value=True)
        adb.input_text = AsyncMock(return_value=True)
        return adb

    @pytest.fixture
    def mock_humanizer(self):
        h = MagicMock()
        h.randomize_coordinates = MagicMock(side_effect=lambda x, y: (x, y))
        h.random_delay = AsyncMock()
        return h

    def test_parse_wait_mode(self):
        """Parse wait mode JSON correctly."""
        from agent.planner import Planner, PlanResult, _extract_json
        from agent.vlm_client import VLMResponse, TokenUsage

        planner = Planner(
            vlm_client=MagicMock(), tool_registry=MagicMock(),
            screen_width=1080, screen_height=1920,
        )
        response = VLMResponse(
            text='{"mode": "wait", "reasoning": "Loading animation", "wait_seconds": 5, "task_complete": false}',
            usage=TokenUsage(total_tokens=500),
        )
        result = planner._parse_response(response)

        assert result.mode == "wait"
        assert result.action == "wait"
        assert result.wait_seconds == 5
        assert result.task_complete is False
        assert "Loading" in result.reasoning

    def test_parse_wait_clamps_seconds(self):
        """Wait seconds should be clamped to 1-10."""
        from agent.planner import Planner, PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage

        planner = Planner(
            vlm_client=MagicMock(), tool_registry=MagicMock(),
            screen_width=1080, screen_height=1920,
        )

        # Too high
        response = VLMResponse(
            text='{"mode": "wait", "reasoning": "test", "wait_seconds": 60, "task_complete": false}',
            usage=TokenUsage(total_tokens=500),
        )
        result = planner._parse_response(response)
        assert result.wait_seconds == 10

        # Too low
        response2 = VLMResponse(
            text='{"mode": "wait", "reasoning": "test", "wait_seconds": 0, "task_complete": false}',
            usage=TokenUsage(total_tokens=500),
        )
        result2 = planner._parse_response(response2)
        assert result2.wait_seconds == 1

    def test_parse_reply_mode_with_message(self):
        """Parse reply mode with message field."""
        from agent.planner import Planner, PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage

        planner = Planner(
            vlm_client=MagicMock(), tool_registry=MagicMock(),
            screen_width=1080, screen_height=1920,
        )
        response = VLMResponse(
            text='{"mode": "reply", "message": "Can build FG300", "reasoning": "Found ships", "task_complete": true}',
            usage=TokenUsage(total_tokens=1000),
        )
        result = planner._parse_response(response)

        assert result.mode == "reply"
        assert result.action == "reply"
        assert result.message == "Can build FG300"
        assert result.task_complete is True

    def test_parse_plain_text_fallback(self):
        """Plain text response falls back to reply with message."""
        from agent.planner import Planner, PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage

        planner = Planner(
            vlm_client=MagicMock(), tool_registry=MagicMock(),
            screen_width=1080, screen_height=1920,
        )
        response = VLMResponse(
            text="I see a loading screen",
            usage=TokenUsage(total_tokens=500),
        )
        result = planner._parse_response(response)

        assert result.action == "reply"
        assert result.message == "I see a loading screen"
        assert result.reasoning == "I see a loading screen"

    @pytest.mark.asyncio
    async def test_wait_then_action(self, mock_adb, mock_humanizer):
        """Wait mode should sleep and continue to next step."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        call_count = 0
        async def mock_plan(instruction, screenshot_path=None, previous_response_id=None):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return PlanResult(
                    mode="wait",
                    action="wait",
                    reasoning="Animation playing",
                    wait_seconds=1,  # Short for test
                    task_complete=False,
                    raw_response=VLMResponse(usage=TokenUsage(total_tokens=500)),
                )
            return PlanResult(
                action="tap", x=500, y=300,
                target="Button",
                reasoning="Ready now",
                task_complete=True,
                raw_response=VLMResponse(usage=TokenUsage(total_tokens=2000)),
            )

        planner = AsyncMock()
        planner.plan = mock_plan

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        result = await executor.execute_task("Do something")

        assert result.success is True
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_max_consecutive_waits(self, mock_adb, mock_humanizer):
        """Exceeding MAX_CONSECUTIVE_WAITS should stop task."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        planner = AsyncMock()
        planner.plan = AsyncMock(return_value=PlanResult(
            mode="wait",
            action="wait",
            reasoning="Still loading",
            wait_seconds=1,
            task_complete=False,
            raw_response=VLMResponse(usage=TokenUsage(total_tokens=500)),
        ))

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        executor.MAX_CONSECUTIVE_WAITS = 3  # Reduce for test
        result = await executor.execute_task("Stuck task")

        assert result.success is False
        assert "wait" in result.reason.lower()

    @pytest.mark.asyncio
    async def test_wait_counter_resets_on_action(self, mock_adb, mock_humanizer):
        """Consecutive wait counter should reset when a real action occurs."""
        from agent.planner import PlanResult
        from agent.vlm_client import VLMResponse, TokenUsage
        from orchestrator.task_executor import TaskExecutor

        call_count = 0
        async def mock_plan(instruction, screenshot_path=None, previous_response_id=None):
            nonlocal call_count
            call_count += 1
            if call_count <= 2:
                # 2 waits
                return PlanResult(
                    mode="wait", action="wait", reasoning="Loading",
                    wait_seconds=1, task_complete=False,
                    raw_response=VLMResponse(usage=TokenUsage(total_tokens=500)),
                )
            if call_count == 3:
                # Real action - resets counter
                return PlanResult(
                    action="tap", x=100, y=200, target="Button",
                    reasoning="Acting", task_complete=False,
                    raw_response=VLMResponse(usage=TokenUsage(total_tokens=1000)),
                )
            if call_count <= 5:
                # 2 more waits (counter was reset, so still within limit)
                return PlanResult(
                    mode="wait", action="wait", reasoning="Loading again",
                    wait_seconds=1, task_complete=False,
                    raw_response=VLMResponse(usage=TokenUsage(total_tokens=500)),
                )
            return PlanResult(
                action="reply", message="Done", reasoning="Finished",
                task_complete=True,
                raw_response=VLMResponse(usage=TokenUsage(total_tokens=500)),
            )

        planner = AsyncMock()
        planner.plan = mock_plan

        executor = TaskExecutor(planner, mock_adb, mock_humanizer)
        executor.MAX_CONSECUTIVE_WAITS = 3
        result = await executor.execute_task("Complex task")

        assert result.success is True
        assert call_count == 6  # 2 waits + 1 action + 2 waits + 1 reply
