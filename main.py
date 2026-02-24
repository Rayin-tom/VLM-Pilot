"""VLM-Pilot main entry point - CLI single-shot, multi-step task, and Feishu bot modes."""

import asyncio
import sys
from pathlib import Path


async def _execute_action(plan_result, adb, humanizer) -> None:
    """Execute a parsed PlanResult action (legacy single-step)."""
    action = plan_result.action
    print(f"[Main] Action: {action} | target: {plan_result.target} | reasoning: {plan_result.reasoning}")

    if action == "tap":
        if plan_result.x is None or plan_result.y is None:
            print("[Main] Error: tap action missing coordinates")
            return
        x, y = humanizer.randomize_coordinates(plan_result.x, plan_result.y)
        await humanizer.random_delay()
        success = await adb.tap(x, y)
        if success:
            await asyncio.sleep(1)
            verify_path = await adb.screenshot()
            print(f"[Main] Tap ({x}, {y}) executed. Verification: {verify_path}")

    elif action == "swipe":
        if plan_result.x is None or plan_result.y is None or plan_result.x2 is None or plan_result.y2 is None:
            print("[Main] Error: swipe action missing coordinates")
            return
        sx1, sy1 = humanizer.randomize_coordinates(plan_result.x, plan_result.y)
        sx2, sy2 = humanizer.randomize_coordinates(plan_result.x2, plan_result.y2)
        await humanizer.random_delay()
        success = await adb.swipe(sx1, sy1, sx2, sy2)
        if success:
            await asyncio.sleep(1)
            await adb.screenshot()

    elif action == "input_text":
        if not plan_result.text:
            print("[Main] Error: input_text action missing text")
            return
        if plan_result.x is not None and plan_result.y is not None:
            x, y = humanizer.randomize_coordinates(plan_result.x, plan_result.y)
            await humanizer.random_delay()
            await adb.tap(x, y)
            await asyncio.sleep(0.5)
        await adb.input_text(plan_result.text)

    elif action == "press_back":
        await adb.press_back()

    elif action == "press_home":
        await adb.press_home()

    elif action == "reply":
        reply_text = plan_result.message or plan_result.reasoning
        print(f"[Main] VLM reply: {reply_text[:200]}")

    elif action in ("unknown", "error"):
        print(f"[Main] Cannot execute: {plan_result.reasoning}")

    else:
        print(f"[Main] Unrecognized action: {action}")


async def run_once(instruction: str) -> None:
    """Execute a single instruction: screenshot -> VLM -> action -> verify (legacy Phase 1 mode)."""
    from config import load_config
    from device import ADBController, Humanizer
    from tools import ToolRegistry, register_builtin_tools
    from agent import VLMClient, Planner

    config = load_config()
    config["_project_root"] = str(Path(__file__).parent)

    adb = ADBController(config)
    if not await adb.connect():
        print("[Main] Failed to connect to ADB device. Exiting.")
        return

    humanizer = Humanizer()
    registry = ToolRegistry()
    register_builtin_tools(registry, config=config)
    vlm = VLMClient(config, tool_registry=registry)
    vlm_level = config.get("vlm", {}).get("default_model", "planner")
    planner = Planner(vlm, registry,
                      screen_width=adb.screen_width, screen_height=adb.screen_height,
                      model_level=vlm_level)

    try:
        print(f"\n[Main] Instruction: {instruction} (model: {vlm_level})")
        screenshot_path = await adb.screenshot()

        print("[Main] Calling VLM...")
        plan_result = await planner.plan(instruction, screenshot_path)

        resp = plan_result.raw_response
        if resp:
            print(f"[Main] VLM text: {resp.text[:300]}")
            print(f"[Main] Tokens: {resp.usage.total_tokens}")

        await _execute_action(plan_result, adb, humanizer)

    finally:
        await vlm.close()


async def run_task(instruction: str) -> None:
    """Execute a multi-step task using TaskExecutor with graph + memory."""
    sys.stdout.reconfigure(line_buffering=True)

    from config import load_config
    from device import ADBController, Humanizer
    from tools import ToolRegistry, register_builtin_tools
    from agent import VLMClient, Planner
    from graph.ui_graph import UIGraph
    from memory.core_memory import CoreMemory
    from memory.recall_memory import RecallMemory
    from orchestrator.task_executor import TaskExecutor

    config = load_config()
    project_root = Path(__file__).parent
    config["_project_root"] = str(project_root)
    features = config.get("features", {})

    # Initialize device
    adb = ADBController(config)
    if not await adb.connect():
        print("[Main] Failed to connect to ADB device. Exiting.")
        return

    # Initialize graph and memory
    db_path = str(project_root / "data" / "db" / "ui_graph.db")
    ui_graph = UIGraph(db_path)
    await ui_graph.initialize()

    core_memory = CoreMemory(ui_graph._db)
    await core_memory.initialize()

    recall = RecallMemory(str(project_root / "data" / "logs" / "recall.jsonl"))

    # Initialize tools with graph/memory context
    humanizer = Humanizer()
    registry = ToolRegistry()
    register_builtin_tools(registry, config=config)
    registry.context = {
        "ui_graph": ui_graph,
        "core_memory": core_memory,
        "screen_width": adb.screen_width,
        "screen_height": adb.screen_height,
    }

    vlm_level = config.get("vlm", {}).get("default_model", "planner")
    vlm = VLMClient(config, tool_registry=registry)
    planner = Planner(vlm, registry,
                      screen_width=adb.screen_width, screen_height=adb.screen_height,
                      core_memory=core_memory, model_level=vlm_level,
                      features=features)

    action_delay = config.get("device", {}).get("action_delay", 2)
    executor = TaskExecutor(
        planner=planner,
        adb=adb,
        humanizer=humanizer,
        recall=recall,
        ui_graph=ui_graph,
        action_delay=action_delay,
        features=features,
    )

    try:
        print(f"\n[Main] Task: {instruction} (model: {vlm_level})")
        result = await executor.execute_task(instruction)

        # Summary banner
        status = "Success" if result.success else "Failed"
        sep = "=" * 50
        print(f"\n{sep}")
        print(f"  Task:   {instruction}")
        print(f"  Result: {status}")
        print(f"  Steps:  {result.steps_taken}")
        print(f"  Time:   {result.execution_time:.1f}s")
        print(f"  Tokens: {result.total_tokens:,}")
        print(sep)
        if not result.success and result.reason:
            print(f"  Reason: {result.reason}")

        # Detailed per-step breakdown
        if result.step_details:
            print(f"\n  {'Step':<6} {'Mode':<22} {'Action':<15} {'Tokens':>8} {'Time':>7} {'FC':>3}")
            print(f"  {'-'*6} {'-'*22} {'-'*15} {'-'*8} {'-'*7} {'-'*3}")
            for sd in result.step_details:
                print(f"  {sd.step_num:<6} {sd.mode:<22} {sd.action:<15} {sd.tokens:>8,} {sd.time_seconds:>6.1f}s {sd.fc_rounds:>3}")
    finally:
        await vlm.close()
        await ui_graph.close()


def main():
    """CLI entry point."""
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python main.py <instruction>       # Multi-step task mode")
        print("  python main.py --once <instruction> # Single-shot mode (legacy)")
        sys.exit(1)

    if sys.argv[1] == "--once":
        if len(sys.argv) < 3:
            print("Usage: python main.py --once <instruction>")
            sys.exit(1)
        instruction = " ".join(sys.argv[2:])
        asyncio.run(run_once(instruction))
    else:
        instruction = " ".join(sys.argv[1:])
        asyncio.run(run_task(instruction))


if __name__ == "__main__":
    main()
