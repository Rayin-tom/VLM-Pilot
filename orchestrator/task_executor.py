"""Task Executor - multi-step plan-execute-verify loop. VLM drives graph building via tool calls."""

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Optional

from agent.planner import Planner, PlanResult
from device.adb_controller import ADBController
from device.humanizer import Humanizer
from memory.recall_memory import RecallMemory


@dataclass
class StepDetail:
    """Per-step metrics for detailed output."""
    step_num: int = 0
    mode: str = ""
    action: str = ""
    tokens: int = 0
    time_seconds: float = 0.0
    fc_rounds: int = 0


@dataclass
class TaskResult:
    """Result of a complete task execution."""
    success: bool = False
    steps_taken: int = 0
    total_tokens: int = 0
    final_screenshot: str = ""
    reason: str = ""
    execution_time: float = 0.0
    step_details: list = field(default_factory=list)


class TaskExecutor:
    """Execute multi-step tasks via plan->execute->verify loop.

    Core loop logic:
    1. Screenshot → VLM plan (with search_ui_graph FC)
    2. If graph has path to target → coordinate replay (zero VLM)
    3. Else → VLM semantic navigation one step
    4. VLM builds graph via register_screen/register_edge/update_screen_elements tool calls
    5. Repeat until task_complete or MAX_STEPS
    """

    MAX_STEPS = 15
    MAX_CONSECUTIVE_WAITS = 5

    def __init__(
        self,
        planner: Planner,
        adb: ADBController,
        humanizer: Humanizer,
        recall: Optional[RecallMemory] = None,
        ui_graph=None,
        action_delay: float = 2,
        features: dict = None,
    ):
        self.planner = planner
        self.adb = adb
        self.humanizer = humanizer
        self.recall = recall
        self.ui_graph = ui_graph
        self.action_delay = action_delay
        self.features = features or {}
        self._last_known_screen_id: Optional[str] = None

    async def execute_task(self, instruction: str, chat_id: str = None) -> TaskResult:
        """Execute a task instruction through multi-step loop."""
        result = TaskResult()
        total_tokens = 0
        previous_response_id = None
        t0 = time.time()

        print(f"\n[TaskExecutor] Starting task: {instruction}")

        consecutive_waits = 0
        # Deferred recall triple: log previous step using current screenshot as screenshot_after
        _pending_triple = None  # (screenshot_before, action_dict, step_ok, task_id, step_num)

        for step in range(self.MAX_STEPS):
            step_t0 = time.time()
            print(f"\n[TaskExecutor] Step {step + 1}/{self.MAX_STEPS}")

            # Screenshot
            screenshot_path = await self.adb.screenshot()

            # Flush deferred recall triple from previous step
            if self.recall and _pending_triple:
                pt = _pending_triple
                await self.recall.log_triple(
                    screenshot_before=pt[0], action=pt[1],
                    screenshot_after=screenshot_path,
                    success=pt[2], task_id=pt[3], step=pt[4],
                )
                _pending_triple = None

            # Code-level pre-search: skip VLM entirely when graph has a path
            if self.features.get("code_level_graph_search") and self.ui_graph and self._last_known_screen_id:
                from tools.builtin_tools import search_ui_graph_core
                # Get elements from last known screen as proxy for visible_elements
                last_screen = await self.ui_graph.get_screen(self._last_known_screen_id)
                proxy_elements = [e.name for e in (last_screen.elements if last_screen else [])]
                pre_result = await search_ui_graph_core(self.ui_graph, proxy_elements, instruction)

                if pre_result.get("path_to_target"):
                    # Full path found — skip VLM entirely
                    nav = pre_result["path_to_target"]
                    from_screen = pre_result["current_screen"]["screen_id"]
                    print(f"[TaskExecutor] Code-level graph replay: {len(nav)} steps (from {from_screen}), tokens=0")
                    plan = PlanResult(
                        mode="graph_navigation", action="graph_navigation",
                        navigation=nav, from_screen=from_screen,
                        task_complete=False,
                    )
                    plan_tokens = 0
                    plan_fc_rounds = 0

                    # Update last known screen
                    self._last_known_screen_id = nav[-1].get("expect", self._last_known_screen_id)

                    result.steps_taken = step + 1
                    result.step_details.append(StepDetail(
                        step_num=step + 1, mode="graph_navigation", action="graph_navigation(code)",
                        tokens=0, time_seconds=time.time() - step_t0, fc_rounds=0))

                    step_ok = await self._execute_graph_navigation(plan)
                    if not step_ok:
                        print("[TaskExecutor] Code-level graph navigation failed, falling back to VLM")
                    else:
                        # Defer triple log
                        if self.recall:
                            _pending_triple = (
                                screenshot_path,
                                {"mode": "graph_navigation", "action": "graph_navigation",
                                 "target": "", "x": None, "y": None, "x2": None, "y2": None, "text": None},
                                step_ok, chat_id or instruction[:50], step + 1,
                            )
                        continue

                elif pre_result.get("current_screen"):
                    # Has current screen but no path — inject context into instruction
                    cs = pre_result["current_screen"]
                    graph_hint = f"[Graph] Current screen: {cs['screen_id']} ({cs['name']})"
                    if pre_result.get("target"):
                        t = pre_result["target"]
                        graph_hint += f", Target: {t['screen_id']} ({t['name']}) — no path in graph"
                    instruction_with_hint = graph_hint + "\n" + instruction
                    print(f"[TaskExecutor] Code-level hint injected: {graph_hint}")
                else:
                    instruction_with_hint = instruction
            else:
                instruction_with_hint = instruction

            # Plan via VLM (with previous_response_id for context continuity)
            plan = await self.planner.plan(
                instruction_with_hint, screenshot_path,
                previous_response_id=previous_response_id,
            )

            # Track response_id for next step's context
            if plan.raw_response and plan.raw_response.response_id:
                previous_response_id = plan.raw_response.response_id

            # Track tokens
            plan_tokens = 0
            plan_fc_rounds = 0
            if plan.raw_response:
                plan_tokens = plan.raw_response.usage.total_tokens
                plan_fc_rounds = plan.raw_response.fc_rounds
                total_tokens += plan_tokens
                if plan.raw_response.text:
                    print(f"[TaskExecutor] VLM text: {plan.raw_response.text[:200]}")
                fc_time_str = "+".join(f"{t:.1f}s" for t in plan.raw_response.fc_times) if plan.raw_response.fc_times else ""
                print(f"[TaskExecutor] Plan tokens: {plan_tokens} (in={plan.raw_response.usage.input_tokens}, out={plan.raw_response.usage.output_tokens}, fc={plan_fc_rounds} [{fc_time_str}])")

            # Code-level forced graph replay: if search_ui_graph found a path, use it directly
            _cached_path = None
            try:
                reg = getattr(getattr(self.planner, 'vlm', None), 'tool_registry', None)
                if reg:
                    ctx = getattr(reg, 'context', None)
                    if isinstance(ctx, dict) and "_last_path" in ctx:
                        _cached_path = ctx.pop("_last_path")
            except Exception:
                pass
            if isinstance(_cached_path, dict) and _cached_path.get("navigation"):
                nav = _cached_path["navigation"]
                from_screen = _cached_path.get("from_screen", "")
                print(f"[TaskExecutor] Forced graph replay: {len(nav)} steps (from {from_screen})")
                # Override plan to graph_navigation
                plan.action = "graph_navigation"
                plan.mode = "graph_navigation"
                plan.navigation = nav
                plan.from_screen = from_screen
                plan.task_complete = False

            # Error
            if plan.action == "error":
                result.reason = f"VLM error: {plan.reasoning}"
                print(f"[TaskExecutor] Error: {plan.reasoning}")
                result.step_details.append(StepDetail(
                    step_num=step + 1, mode="error", action="error",
                    tokens=plan_tokens, time_seconds=time.time() - step_t0, fc_rounds=plan_fc_rounds))
                break

            # Wait mode: loading/animation, sleep then retry
            if plan.action == "wait":
                consecutive_waits += 1
                if consecutive_waits > self.MAX_CONSECUTIVE_WAITS:
                    result.reason = f"Too many consecutive waits ({self.MAX_CONSECUTIVE_WAITS})"
                    print(f"[TaskExecutor] {result.reason}")
                    break
                print(f"[TaskExecutor] Waiting {plan.wait_seconds}s ({consecutive_waits}/{self.MAX_CONSECUTIVE_WAITS}): {plan.reasoning[:100]}")
                await asyncio.sleep(plan.wait_seconds)
                result.step_details.append(StepDetail(
                    step_num=step + 1, mode="wait", action="wait",
                    tokens=plan_tokens, time_seconds=time.time() - step_t0, fc_rounds=plan_fc_rounds))
                continue

            # Reply mode: check task_complete before deciding
            if plan.action == "reply":
                consecutive_waits = 0  # Reset wait counter
                if plan.task_complete:
                    print(f"[TaskExecutor] Task complete (reply): {(plan.message or plan.reasoning)[:200]}")
                    result.success = True
                    result.reason = plan.message or plan.reasoning
                    result.step_details.append(StepDetail(
                        step_num=step + 1, mode="reply", action="reply",
                        tokens=plan_tokens, time_seconds=time.time() - step_t0, fc_rounds=plan_fc_rounds))
                    break
                else:
                    # VLM said something but task not done, continue
                    print(f"[TaskExecutor] VLM reply (continuing): {(plan.message or plan.reasoning)[:200]}")
                    result.step_details.append(StepDetail(
                        step_num=step + 1, mode="reply", action="reply(continue)",
                        tokens=plan_tokens, time_seconds=time.time() - step_t0, fc_rounds=plan_fc_rounds))
                    continue

            # Reset consecutive wait counter on any action
            consecutive_waits = 0

            # Execute based on mode
            if plan.action == "graph_navigation":
                step_ok = await self._execute_graph_navigation(plan)
                if not step_ok:
                    print("[TaskExecutor] Graph navigation failed, will retry with semantic")
                elif plan.navigation:
                    self._last_known_screen_id = plan.navigation[-1].get("expect", self._last_known_screen_id)

            elif plan.action == "partial_navigation":
                step_ok = await self._execute_partial_navigation(plan)
                if not step_ok:
                    print("[TaskExecutor] Partial navigation failed")
                elif plan.navigation:
                    self._last_known_screen_id = plan.navigation[-1].get("expect", self._last_known_screen_id)

            else:
                # semantic_navigation
                step_ok = await self._execute_semantic_step(plan)

            # Defer triple log: will use next step's screenshot as screenshot_after
            if self.recall:
                _pending_triple = (
                    screenshot_path,
                    {"mode": plan.mode, "action": plan.action, "target": plan.target,
                     "x": plan.x, "y": plan.y, "x2": plan.x2, "y2": plan.y2, "text": plan.text},
                    step_ok, chat_id or instruction[:50], step + 1,
                )

            result.steps_taken = step + 1
            result.step_details.append(StepDetail(
                step_num=step + 1, mode=plan.mode, action=plan.action,
                tokens=plan_tokens, time_seconds=time.time() - step_t0, fc_rounds=plan_fc_rounds))

            # Task complete check AFTER action
            if plan.task_complete:
                print(f"[TaskExecutor] Task complete: {(plan.message or plan.reasoning or 'Task completed')[:200]}")
                result.success = True
                result.reason = plan.message or plan.reasoning or "Task completed"
                break

        else:
            result.reason = f"Max steps ({self.MAX_STEPS}) exceeded"
            print(f"[TaskExecutor] {result.reason}")

        result.final_screenshot = await self.adb.screenshot()
        # Flush last pending triple using final_screenshot
        if self.recall and _pending_triple:
            pt = _pending_triple
            await self.recall.log_triple(
                screenshot_before=pt[0], action=pt[1],
                screenshot_after=result.final_screenshot,
                success=pt[2], task_id=pt[3], step=pt[4],
            )
        result.total_tokens = total_tokens
        result.execution_time = time.time() - t0
        print(f"[TaskExecutor] Done: success={result.success}, steps={result.steps_taken}, tokens={total_tokens}")
        return result

    # ---- Action executors ----

    async def _execute_semantic_step(self, plan: PlanResult) -> bool:
        """Execute a single semantic navigation step."""
        action = plan.action
        print(f"[TaskExecutor] Semantic: {action} | {plan.target} | {plan.reasoning[:80]}")

        if action == "tap":
            if plan.x is None or plan.y is None:
                print("[TaskExecutor] Error: tap missing coordinates")
                return False
            x, y = self.humanizer.randomize_coordinates(plan.x, plan.y)
            await self.humanizer.random_delay()
            success = await self.adb.tap(x, y)
            if success:
                await asyncio.sleep(self.action_delay)
            return success

        elif action == "swipe":
            if plan.x is None or plan.y is None or plan.x2 is None or plan.y2 is None:
                print("[TaskExecutor] Error: swipe missing coordinates")
                return False
            sx1, sy1 = self.humanizer.randomize_coordinates(plan.x, plan.y)
            sx2, sy2 = self.humanizer.randomize_coordinates(plan.x2, plan.y2)
            await self.humanizer.random_delay()
            success = await self.adb.swipe(sx1, sy1, sx2, sy2)
            if success:
                await asyncio.sleep(self.action_delay)
            return success

        elif action == "input_text":
            if not plan.text:
                print("[TaskExecutor] Error: input_text missing text")
                return False
            if plan.x is not None and plan.y is not None:
                x, y = self.humanizer.randomize_coordinates(plan.x, plan.y)
                await self.humanizer.random_delay()
                await self.adb.tap(x, y)
                await asyncio.sleep(self.action_delay / 2)
            await self.adb.input_text(plan.text)
            return True

        elif action == "press_back":
            return await self.adb.press_back()

        elif action == "press_home":
            return await self.adb.press_home()

        else:
            print(f"[TaskExecutor] Unknown action: {action}")
            return False

    async def _execute_graph_navigation(self, plan: PlanResult) -> bool:
        """Execute multi-step coordinate replay (zero VLM)."""
        if not plan.navigation:
            return False

        print(f"[TaskExecutor] Graph replay: {len(plan.navigation)} steps")

        for i, nav_step in enumerate(plan.navigation):
            coords = nav_step.get("tap", [])
            if len(coords) < 2:
                print(f"[TaskExecutor] Invalid coords at step {i+1}")
                return False

            x, y = int(coords[0]), int(coords[1])
            x, y = self.humanizer.randomize_coordinates(x, y)
            await self.humanizer.random_delay()
            success = await self.adb.tap(x, y)
            if not success:
                return False

            expect = nav_step.get("expect", "")
            print(f"[TaskExecutor] Replay {i+1}: tap ({coords[0]},{coords[1]}) -> '{expect}'")
            await asyncio.sleep(2)

            # Update edge stats
            if self.ui_graph and expect:
                from_id = plan.navigation[i - 1].get("expect", "") if i > 0 else plan.from_screen
                if from_id:
                    try:
                        await self.ui_graph.update_edge_stats(f"{from_id}__to__{expect}", True)
                    except Exception:
                        pass

        # Final action after navigation
        if plan.final_action:
            fa = plan.final_action
            fa_coords = fa.get("tap", [])
            if fa.get("action") == "tap" and len(fa_coords) >= 2:
                x, y = self.humanizer.randomize_coordinates(int(fa_coords[0]), int(fa_coords[1]))
                await self.humanizer.random_delay()
                await self.adb.tap(x, y)
                print(f"[TaskExecutor] Final action: tap ({fa_coords[0]},{fa_coords[1]})")
                await asyncio.sleep(self.action_delay)

        return True

    async def _execute_partial_navigation(self, plan: PlanResult) -> bool:
        """Execute known path then let loop continue semantically."""
        known = plan.navigation or []
        if not known:
            return True

        print(f"[TaskExecutor] Partial replay: {len(known)} known steps")
        for i, nav_step in enumerate(known):
            coords = nav_step.get("tap", [])
            if len(coords) < 2:
                continue
            x, y = self.humanizer.randomize_coordinates(int(coords[0]), int(coords[1]))
            await self.humanizer.random_delay()
            if not await self.adb.tap(x, y):
                return False
            print(f"[TaskExecutor] Partial {i+1}: tap ({coords[0]},{coords[1]})")
            await asyncio.sleep(0.5)

        return True

