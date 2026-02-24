"""Planner - task planning via VLM with response parsing and coordinate conversion."""

import json
import re
from dataclasses import dataclass, field
from typing import Optional

from agent.vlm_client import VLMClient, VLMResponse, parse_points, norm_to_pixel
from tools.tool_registry import ToolRegistry

TOOL_USAGE = """- search_ui_graph: **每步操作前必须先调用**，传入 visible_elements 和 keywords
- register_screen: 到达新界面时调用（current_screen=null），注册界面及其元素
- register_edge: **每次界面跳转后必须调用**，记录 from_screen、to_screen、触发坐标。这是导航回放的核心数据，**绝不能省略**
- update_screen_elements: 滑动后发现新元素时调用，追加到已有界面
- update_core_memory: 更新持久化记忆
- report_reading: 从截图读取数据时上报
**典型一步的工具调用顺序**：search_ui_graph → （如果新界面）register_screen → （如果发生了跳转）register_edge → 输出动作JSON
"""

GRAPH_SEARCH_OVERRIDE = """图谱搜索结果已在消息中以 [Graph] 前缀提供。直接使用：
- 有 [Graph] Path → 使用 graph_navigation
- 有 [Graph] Current screen → 你在该界面，决定下一步
- 无 [Graph] 前缀 → 调用 search_ui_graph"""

SYSTEM_PROMPT = """你是一个GUI自动化Agent，控制手机屏幕执行用户指令。

## 你能做什么
1. 分析设备屏幕截图，执行用户指令（点击、滑动、输入等）
2. 回答用户问题、与用户对话
3. 需要更多信息时向用户提问

## 导航策略（四级优先级）

**每步都必须先调用 search_ui_graph**，传入 visible_elements（截图上可见的交互元素名称列表）和 keywords（任务目标关键词）。包括准备回复用户时也要先调用。只有 wait 模式（过场动画）例外。

1. **工具返回了 path_to_target** → **必须**输出 mode: "graph_navigation"，把 path_to_target 原样填入 navigation，from_screen 填 current_screen.screen_id。**禁止忽略 path_to_target 而用 semantic_navigation，坐标回放零VLM极快，这是最高优先级。**
   - 如果 target.scrollable=true 或任务目标需要在目标界面上进一步操作 → 设 task_complete: false，到达后系统会再次截图让你操作
2. **工具返回了 current_screen 但没路径** → 输出 mode: "semantic_navigation"，看截图判断下一步
3. **工具无匹配（current_screen=null）** → 输出 mode: "semantic_navigation"，看截图判断下一步
   - **此时应调用 register_screen** 注册当前界面及其元素到图谱
4. **完全不确定** → 回复用户说明情况，请求进一步指示

## 回复格式

**重要：始终输出JSON格式，不要输出纯文字。** 所有回复必须包含 mode 和 task_complete 字段。

### 语义导航（图谱无记录 或 current_screen=null）
```json
{
    "mode": "semantic_navigation",
    "action": "tap",
    "target": "<目标描述>",
    "coordinates": [x, y],
    "reasoning": "<简要原因>",
    "task_complete": false
}
```

### 图谱导航（有完整路径时）
```json
{
    "mode": "graph_navigation",
    "from_screen": "<current_screen_id>",
    "navigation": [
        {"tap": [x, y], "expect": "<screen_id>"},
        {"tap": [x, y], "expect": "<screen_id>"}
    ],
    "task_complete": false
}
```

### 部分导航（有部分路径时）
```json
{
    "mode": "partial_navigation",
    "known_path": [
        {"tap": [x, y], "expect": "<screen_id>"}
    ],
    "then": "semantic_continue",
    "task_complete": false
}
```

### 等待（界面加载中/过场动画）
截图显示过场动画、加载画面或界面切换中时，输出 wait 模式。如果画面上有"跳过"按钮，优先点击跳过而不是等待。
```json
{
    "mode": "wait",
    "reasoning": "<说明在等什么>",
    "wait_seconds": 3,
    "task_complete": false
}
```
- wait_seconds: 建议等待秒数（1-10），系统会等待后重新截图

### 回复用户（任务完成 或 需要说话）
```json
{
    "mode": "reply",
    "message": "<给用户看的回复内容>",
    "reasoning": "<内部推理>",
    "task_complete": true
}
```
- message: 给用户看的自然语言回复
- task_complete: true 表示任务已完成，false 表示还需继续

操作类型及coordinates格式：
- tap: 点击目标，coordinates: [x, y]，坐标值使用<point>x y</point>标签中的0-999归一化坐标
- swipe: 滑动，coordinates: [x1, y1, x2, y2]（注意：这是手机触屏，查看下方内容需要手指从下往上划）
- input_text: 输入文字，JSON中包含"text"字段和"coordinates": [x, y]（输入框位置）
- press_back: 按返回键（不需要coordinates）
- press_home: 按主页键（不需要coordinates）

**重要：tap/swipe/input_text操作必须提供coordinates坐标**，坐标来自你对截图的分析。

## 可滑动界面规则
如果任务要求查看、列举或统计内容，且当前界面可滑动（有列表、折叠项、或页面底部有被截断的内容），你必须持续滑动直到界面不再变化（即已到底部或顶部），确认看全所有内容后再回复 task_complete: true。每次滑动后系统会重新截图，你可以继续查看。

## 建图规则（VLM主导）

你负责管理 UI 图谱，在导航过程中**必须**主动调用建图工具：

1. **到达新界面**（search_ui_graph 返回 current_screen=null）→ **必须**调用 `register_screen`，提供语义化的 screen_id（格式 area_function，如 base_main、ship_production）、name、可交互的 elements、以及 labels（界面上可见的非交互文字，如资源名称、标题、状态标签，不需要坐标，不需要写具体数值）
2. **执行了跳转操作后** → **必须**调用 `register_edge`，记录从哪个界面点击了什么坐标到达了哪个界面。即使目标界面是新界面（先 register_screen 再 register_edge），也必须注册 edge。**每次 tap 导致界面变化都要注册 edge，这是回放导航的基础，缺少 edge 会导致下次无法自动导航。**
3. **滑动后看到新元素** → 调用 `update_screen_elements`，把新发现的元素追加到已有 screen

**register_edge 时机判断**：你在 Step N 点击了某按钮，Step N+1 截图显示到了新界面 → 在 Step N+1 调用 register_edge(from_screen=上一步的界面, to_screen=当前界面, coordinates=上一步点击的坐标)。

screen_id 命名规范：使用 area_function 格式（如 base_main、ship_production），不要用 auto_ 前缀或 hash。

**可滑动界面注册规范**：
- 界面有列表、可滚动区域时，register_screen 设 scrollable: true
- 固定元素（按钮、标签页）：提供 name/type/x/y 坐标
- 列表中的元素（list_item）：只提供 name/type/order（从1开始），不提供坐标（坐标随滑动变化）

**弹窗/浮层注册规范**：
- 点击后出现弹窗、浮层、详情面板（背景仍可见父界面）→ 注册为独立 screen，screen_id 用 `父界面__弹窗名` 格式（如 base_ship_production__fg300_detail）
- 弹窗关闭（点X/返回）→ 注册 edge 回父界面

## 任务完成判断
- 当任务目标已达成时，在JSON中设置 "task_complete": true
- 未达成时设置 "task_complete": false，系统会继续下一步

{memory_query_section}
## 工具使用
{tool_usage_section}

## 重要
- 坐标使用<point>x y</point>标签
- 简要解释推理过程
- **始终输出JSON，不要输出纯文字**
{core_memory_section}"""


@dataclass
class PlanResult:
    """Parsed planning result with pixel coordinates."""
    mode: str = "semantic_navigation"  # graph_navigation|semantic_navigation|partial_navigation|wait|reply
    action: str = "unknown"
    x: Optional[int] = None
    y: Optional[int] = None
    x2: Optional[int] = None
    y2: Optional[int] = None
    text: Optional[str] = None
    target: str = ""
    reasoning: str = ""
    message: str = ""  # User-facing message (for reply mode, sent to Feishu)
    wait_seconds: int = 3  # Suggested wait time for wait mode (clamped to 1-10)
    expect_description: str = ""
    register: bool = False
    confidence: float = 0.5
    task_complete: bool = False
    navigation: Optional[list] = None  # For graph_navigation: [{"tap": [x,y], "expect": "..."}]
    final_action: Optional[dict] = None  # Action to perform after navigation
    from_screen: str = ""  # Starting screen_id for graph_navigation (from search_ui_graph current_screen)
    raw_response: Optional[VLMResponse] = None


class Planner:
    """Task planner: screenshot + instruction -> VLM -> parsed action with pixel coordinates."""

    def __init__(self, vlm_client: VLMClient, tool_registry: ToolRegistry,
                 screen_width: int = 0, screen_height: int = 0,
                 core_memory=None, model_level: str = "planner",
                 features: dict = None):
        self.vlm = vlm_client
        self.tool_registry = tool_registry
        self.screen_width = screen_width
        self.screen_height = screen_height
        self.core_memory = core_memory
        self.model_level = model_level
        self.features = features or {}

    def _get_provider(self) -> str:
        """Get the provider for the current model level from VLMClient."""
        role_cfg = self.vlm._roles.get(self.model_level, {})
        return role_cfg.get("provider", "ark")

    def _build_system_prompt(self) -> str:
        """Build system prompt with conditional memory/search sections."""
        core_section = ""
        if self.core_memory:
            mem_text = self.core_memory.format_for_prompt()
            if mem_text:
                core_section = "\n\n" + mem_text

        memory_section = ""
        tool_section = TOOL_USAGE

        # Code-level graph search override
        if self.features.get("code_level_graph_search"):
            tool_section = tool_section.replace(
                "- search_ui_graph: **每步操作前必须先调用**，传入 visible_elements 和 keywords",
                GRAPH_SEARCH_OVERRIDE,
            )

        prompt = SYSTEM_PROMPT.replace("{core_memory_section}", core_section)
        prompt = prompt.replace("{memory_query_section}", memory_section)
        prompt = prompt.replace("{tool_usage_section}", tool_section)

        return prompt

    async def plan(self, instruction: str, screenshot_path: str = None,
                   previous_response_id: str = None) -> PlanResult:
        """Generate and parse an action plan from instruction and screenshot."""
        messages = [
            {"role": "system", "content": self._build_system_prompt()},
            {"role": "user", "content": instruction},
        ]

        response = await self.vlm.call(
            model_level=self.model_level,
            messages=messages,
            screenshot=screenshot_path,
            previous_response_id=previous_response_id,
        )

        if response.error:
            return PlanResult(action="error", reasoning=response.error, raw_response=response)

        return self._parse_response(response)

    def _parse_response(self, response: VLMResponse) -> PlanResult:
        """Parse VLM response text into PlanResult with pixel coordinates."""
        text = response.text
        result = PlanResult(raw_response=response)

        # 1. Extract JSON for action metadata
        action_data = _extract_json(text)
        if action_data:
            result.mode = action_data.get("mode", "semantic_navigation")
            result.task_complete = action_data.get("task_complete", False)
            result.confidence = action_data.get("confidence", 0.5)
            result.expect_description = action_data.get("expect_description", "")
            result.register = action_data.get("register", False)

            # Extract message (user-facing text for reply mode)
            result.message = action_data.get("message", "")

            # Handle different modes
            if result.mode == "graph_navigation":
                result.action = "graph_navigation"
                result.navigation = action_data.get("navigation", [])
                result.final_action = action_data.get("final_action")
                result.target = action_data.get("target_screen", "")
                result.from_screen = action_data.get("from_screen", "")
                result.reasoning = action_data.get("reasoning", "Graph navigation")
                return result

            if result.mode == "partial_navigation":
                result.action = "partial_navigation"
                result.navigation = action_data.get("known_path", [])
                result.reasoning = action_data.get("reasoning", "Partial navigation")
                return result

            if result.mode == "wait":
                result.action = "wait"
                result.reasoning = action_data.get("reasoning", "Waiting")
                raw_wait = action_data.get("wait_seconds", 3)
                result.wait_seconds = max(1, min(int(raw_wait), 10))
                return result

            if result.mode == "reply":
                result.action = "reply"
                result.reasoning = action_data.get("reasoning", "")
                return result

            # semantic_navigation or direct action
            result.action = action_data.get("action", "unknown")
            result.target = action_data.get("target", "")
            result.reasoning = action_data.get("reasoning", "")
            result.text = action_data.get("text")
        else:
            # No JSON found - VLM replied with plain text (fallback)
            result.action = "reply"
            result.reasoning = text
            result.message = text

        # 2. Try JSON "coordinates" field first (Phase 2 preferred format)
        coords = action_data.get("coordinates", []) if action_data else []

        if result.action in ("tap", "input_text") and len(coords) >= 2:
            result.x, result.y = norm_to_pixel(
                int(coords[0]), int(coords[1]), self.screen_width, self.screen_height)

        elif result.action == "swipe" and len(coords) >= 4:
            result.x, result.y = norm_to_pixel(
                int(coords[0]), int(coords[1]), self.screen_width, self.screen_height)
            result.x2, result.y2 = norm_to_pixel(
                int(coords[2]), int(coords[3]), self.screen_width, self.screen_height)

        else:
            # 3. Fallback: parse <point> tags from text
            points = parse_points(text)

            if result.action in ("tap", "input_text") and points:
                nx, ny = points[0]
                result.x, result.y = norm_to_pixel(nx, ny, self.screen_width, self.screen_height)

            elif result.action == "swipe" and len(points) >= 2:
                nx1, ny1 = points[0]
                nx2, ny2 = points[1]
                result.x, result.y = norm_to_pixel(nx1, ny1, self.screen_width, self.screen_height)
                result.x2, result.y2 = norm_to_pixel(nx2, ny2, self.screen_width, self.screen_height)

            # 4. Fallback: JSON "x"/"y" fields
            elif result.action in ("tap", "input_text") and not points and action_data:
                raw_x = action_data.get("x")
                raw_y = action_data.get("y")
                if raw_x is not None and raw_y is not None:
                    result.x, result.y = norm_to_pixel(
                        int(raw_x), int(raw_y), self.screen_width, self.screen_height)

        return result


def _extract_json(text: str) -> dict:
    """Extract JSON from VLM response text (tolerant of markdown code blocks)."""
    if not text:
        return {}

    text = text.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

    # Try markdown code blocks
    for pattern in [r'```json\s*\n?(.*?)\n?\s*```', r'```\s*\n?(.*?)\n?\s*```']:
        match = re.search(pattern, text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1).strip())
            except json.JSONDecodeError:
                continue

    # Find first { ... } block
    brace_start = text.find("{")
    if brace_start >= 0:
        depth = 0
        for i in range(brace_start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[brace_start:i + 1])
                    except json.JSONDecodeError:
                        break

    return {}
