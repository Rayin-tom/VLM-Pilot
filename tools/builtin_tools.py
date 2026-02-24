"""Builtin tools - Phase 2 tool set with graph operations."""

import json

from tools.tool_registry import ToolRegistry


async def search_ui_graph_core(ui_graph, visible_elements: list, keywords: str) -> dict:
    """Core graph search logic usable from both tool handler and code-level pre-search.

    Args:
        ui_graph: UIGraph instance.
        visible_elements: Element names visible on screen.
        keywords: Target search keywords.

    Returns:
        {current_screen, target, candidates, path_to_target, reason}
    """
    result = {
        "current_screen": None,
        "target": None,
        "candidates": [],
        "path_to_target": None,
        "reason": "",
    }

    if not ui_graph:
        result["reason"] = "UI graph not initialized"
        return result

    # 1. Match current screen by visible element names
    current = await ui_graph.match_screen_by_elements(visible_elements)
    if current:
        result["current_screen"] = {"screen_id": current.screen_id, "name": current.name, "scrollable": current.scrollable}

    # 2. Search for target by keywords (FTS + element name search)
    target_screen = None
    if keywords:
        fts_hits = await ui_graph.search_screens(keywords)

        import re
        search_tokens = set()
        for kw in keywords.split():
            if kw:
                search_tokens.add(kw)
                ascii_parts = re.findall(r'[A-Za-z0-9]+', kw)
                for ap in ascii_parts:
                    if len(ap) >= 2:
                        search_tokens.add(ap)
                cjk_only = re.sub(r'[A-Za-z0-9]+', '', kw)
                if len(cjk_only) >= 2:
                    search_tokens.add(cjk_only)
                    if len(cjk_only) > 2:
                        for i in range(len(cjk_only) - 1):
                            search_tokens.add(cjk_only[i:i+2])

        screen_hit_count = {}
        for token in search_tokens:
            elem_results = await ui_graph.search_elements_by_name(token)
            for sid, _ in elem_results:
                screen_hit_count[sid] = screen_hit_count.get(sid, 0) + 1

        candidate_ids = set()
        for s in fts_hits:
            candidate_ids.add(s.screen_id)
            screen_hit_count[s.screen_id] = screen_hit_count.get(s.screen_id, 0) + 1
        for sid in screen_hit_count:
            candidate_ids.add(sid)
        sorted_ids = sorted(candidate_ids, key=lambda sid: screen_hit_count.get(sid, 0), reverse=True)

        candidates = []
        for sid in sorted_ids:
            if current and sid == current.screen_id:
                continue
            s = next((s for s in fts_hits if s.screen_id == sid), None)
            if not s:
                s = await ui_graph.get_screen(sid)
            if s:
                candidates.append({"screen_id": s.screen_id, "name": s.name, "scrollable": s.scrollable})
                if not target_screen:
                    target_screen = s

        result["candidates"] = candidates[:5]

        if not target_screen and candidate_ids and current:
            if all(sid == current.screen_id for sid in candidate_ids):
                result["reason"] = "Target matches current screen"
                return result

    if target_screen:
        result["target"] = {"screen_id": target_screen.screen_id, "name": target_screen.name, "scrollable": target_screen.scrollable}

        # 3. Try BFS path from current to target
        if current and current.screen_id != target_screen.screen_id:
            from graph.path_utils import find_path
            path = await find_path(ui_graph, current.screen_id, target_screen.screen_id)
            if path:
                result["path_to_target"] = [
                    {"tap": list(e.coordinates), "expect": e.to_screen}
                    for e in path
                ]

    if not result["current_screen"] and not result["target"]:
        # Check if graph is empty to give actionable guidance
        all_ids = await ui_graph.get_all_screen_ids() if ui_graph else []
        if not all_ids:
            result["reason"] = (
                "Graph is empty (no screens registered yet). "
                "Register the current screen with register_screen, "
                "then navigate by tapping the element you see on screen."
            )
        else:
            result["reason"] = (
                "No matching screens found in graph. "
                "This may be a new screen — consider register_screen, "
                "then navigate visually."
            )

    return result


async def _search_ui_graph(params: dict, context: dict = None) -> dict:
    """Search UI graph: match current screen by visible elements, find target by keywords."""
    visible_elements = params.get("visible_elements", [])
    keywords = params.get("keywords", "")
    context = context or {}
    ui_graph = context.get("ui_graph")

    result = await search_ui_graph_core(ui_graph, visible_elements, keywords)

    # Logging
    if result["current_screen"]:
        print(f"[Tool] search_ui_graph: current='{result['current_screen']['screen_id']}' ({result['current_screen']['name']})")
    if result["target"]:
        print(f"[Tool] search_ui_graph: target='{result['target']['screen_id']}' ({result['target']['name']}), {len(result['candidates'])} candidates")
    if result["path_to_target"]:
        # Cache path for code-level forced replay
        context["_last_path"] = {
            "from_screen": result["current_screen"]["screen_id"],
            "navigation": result["path_to_target"],
        }
        print(f"[Tool] search_ui_graph: path found ({len(result['path_to_target'])} steps)")
    if not result["current_screen"] and not result["target"]:
        print(f"[Tool] search_ui_graph(visible={visible_elements[:3]}, kw='{keywords}') -> no matches")

    return result


async def _register_screen(params: dict, context: dict = None) -> dict:
    """Register a new screen node in the UI graph."""
    context = context or {}
    ui_graph = context.get("ui_graph")
    if not ui_graph:
        return {"status": "error", "message": "UI graph not initialized"}

    from graph.models import Screen, Element, DataSlot

    screen_id = params.get("screen_id", "")
    name = params.get("name", "")
    if not screen_id or not name:
        return {"status": "error", "message": "screen_id and name are required"}

    # Parse elements from params
    elements = []
    for e in params.get("elements", []):
        elem_id = e.get("element_id", f"{screen_id}__{e.get('name', 'unknown')}")
        elements.append(Element(
            element_id=elem_id,
            screen_id=screen_id,
            name=e.get("name", ""),
            type=e.get("type", "button"),
            x=int(e.get("x", 0)),
            y=int(e.get("y", 0)),
            width=e.get("width"),
            height=e.get("height"),
            description=e.get("description", ""),
            order=e.get("order"),
        ))

    # Parse labels (non-interactive visible elements, no coordinates)
    for label_name in params.get("labels", []):
        if label_name:
            elem_id = f"{screen_id}__label__{label_name}"
            elements.append(Element(
                element_id=elem_id,
                screen_id=screen_id,
                name=label_name,
                type="label",
                x=0, y=0,
            ))

    # Check if screen already exists — reject duplicate registration
    existing = await ui_graph.get_screen(screen_id)
    if existing:
        print(f"[Tool] register_screen: '{screen_id}' already exists, skipped")
        return {
            "status": "already_exists",
            "screen_id": screen_id,
            "message": f"Screen '{screen_id}' is already registered. "
                       "Do NOT register it again. Proceed to output your action JSON.",
        }

    # New screen — full insert
    # Parse visible_data
    visible_data = []
    for d in params.get("visible_data", []):
        slot_id = d.get("slot_id", f"{screen_id}__{d.get('name', 'unknown')}")
        visible_data.append(DataSlot(
            slot_id=slot_id,
            screen_id=screen_id,
            name=d.get("name", ""),
            data_type=d.get("data_type", "dynamic_number"),
            region=d.get("region", "center"),
            description=d.get("description", ""),
        ))

    screen = Screen(
        screen_id=screen_id,
        name=name,
        description=params.get("description", ""),
        elements=elements,
        visible_data=visible_data,
        reference_screenshot=context.get("screenshot_path", ""),
        discovered_by=params.get("discovered_by", "executor"),
        scrollable=params.get("scrollable", False),
    )

    await ui_graph.add_screen(screen)
    print(f"[Tool] register_screen: {screen_id} ({name}), {len(elements)} elements")
    return {"status": "registered", "screen_id": screen_id, "element_count": len(elements)}


async def _register_edge(params: dict, context: dict = None) -> dict:
    """Register a new edge (navigation action) between two screens."""
    context = context or {}
    ui_graph = context.get("ui_graph")
    if not ui_graph:
        return {"status": "error", "message": "UI graph not initialized"}

    from graph.models import Edge

    from_screen = params.get("from_screen", "")
    to_screen = params.get("to_screen", "")
    if not from_screen or not to_screen:
        return {"status": "error", "message": "from_screen and to_screen are required"}

    # Reject if to_screen doesn't exist yet (prevent imaginary edges)
    to_exists = await ui_graph.get_screen(to_screen)
    if not to_exists:
        print(f"[Tool] register_edge: to_screen '{to_screen}' not registered, rejected")
        return {
            "status": "rejected",
            "message": f"Screen '{to_screen}' does not exist in the graph yet. "
                       "You can only register edges to screens you have already visited and registered. "
                       "Navigate there first, then register the edge.",
        }

    edge_id = params.get("edge_id", f"{from_screen}__to__{to_screen}")
    coords = params.get("coordinates", {})
    x = int(coords.get("x", 0)) if isinstance(coords, dict) else 0
    y = int(coords.get("y", 0)) if isinstance(coords, dict) else 0

    # Convert VLM normalized coordinates (0-999) to pixel coordinates for replay
    from agent.vlm_client import norm_to_pixel
    screen_w = context.get("screen_width", 1280)
    screen_h = context.get("screen_height", 720)
    x, y = norm_to_pixel(x, y, screen_w, screen_h)

    edge = Edge(
        edge_id=edge_id,
        from_screen=from_screen,
        to_screen=to_screen,
        action_description=params.get("action_description", ""),
        trigger_element=params.get("trigger_element", ""),
        coordinates=(x, y),
    )

    await ui_graph.add_edge(edge)
    print(f"[Tool] register_edge: {from_screen} -> {to_screen} at ({x}, {y})")
    return {"status": "registered", "edge_id": edge_id}


async def _update_screen_elements(params: dict, context: dict = None) -> dict:
    """Add new elements to an existing screen (e.g. after scrolling reveals more items)."""
    context = context or {}
    ui_graph = context.get("ui_graph")
    if not ui_graph:
        return {"status": "error", "message": "UI graph not initialized"}

    from graph.models import Element

    screen_id = params.get("screen_id", "")
    new_elements = params.get("new_elements", [])
    if not screen_id:
        return {"status": "error", "message": "screen_id is required"}
    if not new_elements:
        return {"status": "error", "message": "new_elements is required"}

    # Check screen exists
    screen = await ui_graph.get_screen(screen_id)
    if not screen:
        return {"status": "error", "message": f"Screen '{screen_id}' not found"}

    elements = []
    for e in new_elements:
        name = e.get("name", "")
        if not name:
            continue
        elem_id = e.get("element_id", f"{screen_id}__{name}")
        elements.append(Element(
            element_id=elem_id,
            screen_id=screen_id,
            name=name,
            type=e.get("type", "button"),
            x=int(e.get("x", 0)),
            y=int(e.get("y", 0)),
            order=e.get("order"),
            description=e.get("description", ""),
        ))

    count = await ui_graph.add_elements(screen_id, elements)
    print(f"[Tool] update_screen_elements: {screen_id} +{count} elements")
    return {"status": "updated", "screen_id": screen_id, "elements_added": count}


async def _update_core_memory(params: dict, context: dict = None) -> dict:
    """Update a core memory block."""
    context = context or {}
    core_memory = context.get("core_memory")
    if not core_memory:
        return {"status": "error", "message": "Core memory not initialized"}

    block_name = params.get("block_name", "")
    content = params.get("content", "")
    if not block_name:
        return {"status": "error", "message": "block_name is required"}

    await core_memory.update(block_name, content)
    return {"status": "updated", "block_name": block_name}


async def _report_reading(params: dict, context: dict = None) -> dict:
    """Report dynamic readings from screenshot."""
    data_type = params.get("data_type", "unknown")
    values = params.get("values", {})
    print(f"[Tool] report_reading: type={data_type}, values={json.dumps(values, ensure_ascii=False)}")
    return {"status": "reported", "data_type": data_type}


def register_builtin_tools(registry: ToolRegistry, config: dict = None) -> None:
    """Register all builtin tools."""
    features = config.get("features", {}) if config else {}

    registry.register(
        name="search_ui_graph",
        description="Search the UI graph by visible element names and keywords. Pass visible_elements (element names you see on screen) to identify current screen, and keywords to find the target screen. Returns current_screen, target (with scrollable flag), candidates (all matches with scrollable flag), and path_to_target (coordinate replay). ALWAYS call this first before any action.",
        schema={
            "type": "object",
            "properties": {
                "visible_elements": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Names of interactive elements visible on the current screen (e.g. ['基地','地图','仓库']). Used to match the current screen in the graph.",
                },
                "keywords": {
                    "type": "string",
                    "description": "Keywords describing the target (e.g. '战舰生产 FG300'). Used to search screen names, descriptions, and element names.",
                },
            },
            "required": ["visible_elements", "keywords"],
        },
        handler=_search_ui_graph,
        allowed_models=["planner", "verifier", "thinker"],
    )

    registry.register(
        name="register_screen",
        description="Register a new screen (GUI page) in the UI graph. Call this when you arrive at a screen that is NOT yet in the graph. Include all visible interactive elements with their coordinates.",
        schema={
            "type": "object",
            "properties": {
                "screen_id": {
                    "type": "string",
                    "description": "Unique ID for this screen, format: area_function, e.g. 'base_main', 'ship_production'",
                },
                "name": {
                    "type": "string",
                    "description": "Human-readable name for this screen, e.g. '基地主界面'",
                },
                "description": {
                    "type": "string",
                    "description": "Brief description of what this screen is for",
                },
                "elements": {
                    "type": "array",
                    "description": "List of interactive elements on this screen",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "type": {"type": "string", "enum": ["button", "input", "tab", "list_item", "icon", "toggle", "slider", "scroll_area"]},
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                            "order": {"type": "integer", "description": "Position in list for list_item elements"},
                            "description": {"type": "string"},
                        },
                        "required": ["name", "x", "y"],
                    },
                },
                "labels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Non-interactive visible text on screen (resource names, status labels, titles). No coordinates needed. E.g. ['石油', '钢铁', '舰队状态', '等级Lv.30']",
                },
                "scrollable": {
                    "type": "boolean",
                    "description": "Whether this screen is scrollable (has lists, expandable content)",
                },
                "visible_data": {
                    "type": "array",
                    "description": "Dynamic data visible on this screen",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "data_type": {"type": "string"},
                            "region": {"type": "string"},
                        },
                    },
                },
            },
            "required": ["screen_id", "name"],
        },
        handler=_register_screen,
        allowed_models=["planner", "verifier", "thinker"],
    )

    registry.register(
        name="register_edge",
        description="Register a navigation edge between two screens. Call this after you perform an action that navigates from one known screen to another.",
        schema={
            "type": "object",
            "properties": {
                "from_screen": {
                    "type": "string",
                    "description": "Source screen_id",
                },
                "to_screen": {
                    "type": "string",
                    "description": "Destination screen_id",
                },
                "action_description": {
                    "type": "string",
                    "description": "Description of the action, e.g. '点击舰船管理'",
                },
                "trigger_element": {
                    "type": "string",
                    "description": "Name of the element that triggers this navigation",
                },
                "coordinates": {
                    "type": "object",
                    "description": "Click coordinates {x, y}",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                    },
                },
            },
            "required": ["from_screen", "to_screen"],
        },
        handler=_register_edge,
        allowed_models=["planner", "verifier", "thinker"],
    )

    registry.register(
        name="update_core_memory",
        description="Update a core memory block. Use this to persist important state information across sessions.",
        schema={
            "type": "object",
            "properties": {
                "block_name": {
                    "type": "string",
                    "description": "Memory block name",
                    "enum": ["game_state", "current_plan", "user_prefs", "agent_persona"],
                },
                "content": {
                    "type": "string",
                    "description": "New content for the memory block",
                },
            },
            "required": ["block_name", "content"],
        },
        handler=_update_core_memory,
        allowed_models=["planner", "verifier", "thinker"],
    )

    registry.register(
        name="report_reading",
        description="Report dynamic data readings extracted from the current screenshot (e.g. resource counts, timers, status values).",
        schema={
            "type": "object",
            "properties": {
                "data_type": {
                    "type": "string",
                    "description": "Type of data being reported (e.g. 'resources', 'timer', 'status')",
                },
                "values": {
                    "type": "object",
                    "description": "Key-value pairs of the readings (e.g. {'oil': 5000, 'steel': 3000})",
                },
            },
            "required": ["data_type", "values"],
        },
        handler=_report_reading,
        allowed_models=["planner"],
    )

    registry.register(
        name="update_screen_elements",
        description="Add newly discovered elements to an existing screen. Call this after scrolling or expanding reveals new interactive elements that weren't visible before. Only add NEW elements not already registered.",
        schema={
            "type": "object",
            "properties": {
                "screen_id": {
                    "type": "string",
                    "description": "The screen_id of the existing screen to update",
                },
                "new_elements": {
                    "type": "array",
                    "description": "List of newly discovered elements",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "type": {"type": "string", "enum": ["button", "input", "tab", "list_item", "icon", "toggle", "slider", "scroll_area"]},
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                            "order": {"type": "integer"},
                            "description": {"type": "string"},
                        },
                        "required": ["name"],
                    },
                },
            },
            "required": ["screen_id", "new_elements"],
        },
        handler=_update_screen_elements,
        allowed_models=["planner", "verifier", "thinker"],
    )

