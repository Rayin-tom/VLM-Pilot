# VLM-Pilot

[中文](README_CN.md)

**Learn Once, Replay Forever** — A pure-vision, API-free GUI automation Agent. The VLM analyzes screenshots to operate interfaces and autonomously builds a UI navigation graph. Same paths replay via cached coordinates — **86% fewer tokens**.

> **First run (graph building): ¥0.14 → Subsequent runs (replay): ¥0.02** for the same 4-step navigation path. Longer paths save even more.

## The Problem

Many applications have no API. Especially in certain markets, plenty of software lacks any open interface. Reverse-engineering protocols carries legal risk; hardcoded coordinates break on every UI update.

**Can an Agent operate software by "looking at the screen and tapping buttons" — just like a human?**

This is exactly what agent assistants like [Open Claw](https://github.com/anthropics/claw) are doing. VLM-Pilot validates a key optimization within this approach: **using a UI navigation graph to drive the VLM cost of repeated paths toward zero.**

## How It Works

```
┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│ 1. VLM Explore│ ──→ │ 2. Graph Store│ ──→ │ 3. Coord Replay│
│ Screenshot→Tap│     │ Screens+Edges│     │ Zero VLM·Fast │
└──────────────┘     └──────────────┘     └──────────────┘
```

1. **VLM Exploration & Graph Building** — The VLM analyzes screenshots, executes actions, and simultaneously registers screen nodes and navigation edges via Function Calling. Screen naming, element identification, and edge creation are all decided by the VLM — the code layer makes no semantic judgments
2. **Graph Persistence** — UI Graph (SQLite + FTS5) stores all screens, interactive elements, navigation paths, and tap coordinates
3. **Coordinate Replay** — Same paths read coordinate sequences directly from the graph, skipping VLM entirely — fast and free

### Four-Level Navigation Priority

| Priority | Condition | Behavior | VLM Calls |
|----------|-----------|----------|-----------|
| 1 | Full path in graph | Coordinate replay | Zero |
| 2 | Partial path in graph | Known segments via replay + remaining via VLM | Minimal |
| 3 | No path in graph | VLM semantic navigation, **building graph simultaneously** | Normal |
| 4 | Completely unknown | Ask user for guidance | — |

> Level 3 is not a fallback — it's how the graph grows. Every VLM intervention registers new screens and edges. Next time, the same path auto-upgrades to Level 1.

## Benchmark

We chose a complex mobile game UI as our stress test — multi-level nested menus, scrollable lists, popup confirmations, dark themed interface — to validate the approach under high UI complexity. The test environment connects to an Android emulator via ADB (the device layer is replaceable with real devices or other platforms).

Test task: Starting from the main screen, complete a multi-step operation across 4 screen transitions.

### Key Comparison: Building vs Replay

| Metric | Building (First Run) | Replay (Subsequent) | Savings |
|--------|---------------------|---------------------|---------|
| Steps | 6 | 3 | 50% |
| Time | 174s | 39s | **78%** |
| Tokens | 218,342 | 30,676 | **86%** |
| Cost | ¥0.14 | ¥0.02 | **86%** |

> In this test, 2 of 4 transitions use graph replay (zero VLM), while 2 still need real-time VLM judgment (dynamic list content). Longer paths with more static screens yield even greater savings.

<details>
<summary>Graph building performance by model</summary>

| Model | Steps | Time | Total Tokens | Cost |
|-------|-------|------|-------------|------|
| Doubao Seed 2.0 Pro | 5 | 189s | 171,485 | ¥0.61 |
| Doubao Seed 2.0 Lite | 6 | 174s | 218,342 | ¥0.14 |

</details>

<details>
<summary>Per-step breakdown — Seed 2.0 Pro (5 steps)</summary>

| Step | Action | Tokens | Time | FC Rounds | Notes |
|------|--------|--------|------|-----------|-------|
| 1 | tap Base button | 17,444 | 44.5s | 2 | search_ui_graph + register_screen |
| 2 | tap Ship Production | 38,215 | 45.0s | 3 | register_screen + register_edge |
| 3 | tap Ship Production (retry) | 26,542 | 27.5s | 1 | Coordinate offset, VLM re-taps |
| 4 | tap FG300 Multi-purpose | 68,745 | 52.7s | 3 | register_screen + register_edge |
| 5 | tap Produce button | 20,539 | 18.7s | 0 | Task complete |

</details>

<details>
<summary>Per-step breakdown — Seed 2.0 Lite (6 steps)</summary>

| Step | Action | Tokens | Time | FC Rounds | Notes |
|------|--------|--------|------|-----------|-------|
| 1 | tap Base button | 17,243 | 45.2s | 2 | search_ui_graph + register_screen |
| 2 | wait loading | 8,872 | 7.3s | 0 | Waiting for UI to load |
| 3 | tap Ship Production | 64,260 | 49.2s | 4 | register_screen JSON error x1 |
| 4 | tap FG300 Multi-purpose | 84,095 | 46.7s | 4 | register_screen JSON error x1 |
| 5 | tap FG300 Multi-purpose | 20,328 | 10.3s | 0 | Previous tap missed, re-tap |
| 6 | tap Produce button | 23,544 | 14.7s | 0 | Task complete |

</details>

## Demo

Test scenario: A multi-step operation flow in a space strategy mobile game (MuMu emulator, 1280x720). We chose a game UI because it features multi-level nested menus, dynamic lists, popup confirmations, and other complex GUI elements — an ideal stress test for visual automation.

### Replay Process (Graph Already Built)

| Step 1: Tap Base (Graph Replay) | Step 2: Tap Ship Production (Graph Replay) |
|:---:|:---:|
| ![Step 1](docs/images/en/step1_starmap.jpg) | ![Step 2](docs/images/en/step2_base.jpg) |
| Coordinates from graph, direct tap, zero VLM | Same — coordinate replay |

| Step 3: Select FG300 (VLM Nav) | Step 4: Tap Produce (VLM Nav) |
|:---:|:---:|
| ![Step 3](docs/images/en/step3_production.jpg) | ![Step 4](docs/images/en/step4_confirm.jpg) |
| Dynamic list content, VLM identifies target in real-time | VLM identifies and taps the produce button |

| Done |
|:---:|
| ![Done](docs/images/en/step5_done.jpg) |
| Task complete — navigation path saved to graph for future replay |

## Model Compatibility

This project demands strong Function Calling capabilities from the VLM (multi-tool + multi-round + error recovery). We systematically tested multiple models.

### Recommended

**Doubao Seed 2.0 Series** (Volcengine ARK): Clean FC behavior, zero workarounds, 100% graph building success. Recommend Lite for daily use, Pro for complex scenarios.

### Qwen 3.5 Series

All 6 models **failed on real-device graph building tasks**.

<details>
<summary>FC Protocol Tests (5 tests)</summary>

| Model | Score | basic_fc | fc_exit | tool_choice_none | error_handling | fake_fc |
|-------|-------|----------|---------|------------------|---------------|---------|
| qwen3.5-27b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-35b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-122b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-plus | 4/5 | PASS | PASS | PASS | PASS | **FAIL** |
| qwen3.5-397b | 4/5 | PASS | PASS | PASS | PASS | **FAIL** |
| qwen3.5-flash | 3/5 | PASS | **FAIL** | PASS | PASS | **FAIL** |

</details>

<details>
<summary>Real-device graph building tests</summary>

| Model | FC Test | Graph Building | Failure Point |
|-------|---------|---------------|---------------|
| Seed 2.0 Pro | — | ✅ 5 steps | — |
| Seed 2.0 Lite | — | ✅ 6 steps | — |
| qwen3.5-27b | 5/5 | ❌ Failed | Step 1 stuck |
| qwen3.5-35b | 5/5 | ❌ Failed | Step 1 stuck |
| qwen3.5-122b | 5/5 | ❌ Failed | Step 4 stuck |
| qwen3.5-plus | 4/5 | ❌ Failed | Step 4 stuck |
| qwen3.5-flash | 3/5 | ❌ Failed | Step 1 stuck |

Key conclusion: **Passing simple FC tests ≠ real-world usability**. Instruction following and error recovery under complex system prompts + multi-tool + multi-round FC are the real bottlenecks.

</details>

## Quick Start

### Requirements

- Python 3.10+
- An ADB-accessible Android device (emulator or real device)
- VLM API (Volcengine ARK or Alibaba Cloud DashScope)

### Install & Configure

```bash
git clone https://github.com/Rayin-tom/VLM-Pilot.git
cd VLM-Pilot
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your API keys
```

### Run

```bash
# Multi-step task (auto graph building + replay)
python main.py "your natural language instruction"

# Single-step mode
python main.py --once "tap the button in the center"
```

## Architecture

```
┌───────────────────────────────────┐
│           Orchestrator            │
│     TaskExecutor (multi-step)     │
├───────────┬───────────┬───────────┤
│  Agent    │  Graph    │  Tools    │
│  Planner  │  UIGraph  │  Registry │
│  VLMClient│  PathUtils│  Builtins │
├───────────┴───────────┴───────────┤
│      Device Layer (replaceable)   │
│    ADB · Emulator · Real Device   │
└───────────────────────────────────┘
```

- **Orchestrator** — Main task loop: screenshot → check graph → replay or VLM → execute → verify
- **Agent** — VLM interaction layer, parses responses into structured actions
- **Graph** — UI graph (SQLite + FTS5 + BFS), the primary data source for all navigation decisions
- **Tools** — Tool registry + role-based permissions; VLM invokes graph building/search tools via FC
- **Device** — Device control abstraction; currently ADB, replaceable with other control methods

### VLM-Driven Graph Building

The VLM autonomously manages the graph via tool calls — code only handles deterministic execution:

| Tool | Function | When Called |
|------|----------|------------|
| `search_ui_graph` | Search graph, match screens, find paths | Before each planning step |
| `register_screen` | Register new screen (with elements and coordinates) | VLM arrives at new screen |
| `register_edge` | Register navigation edge (A → action → B) | VLM confirms successful transition |
| `update_screen_elements` | Append elements discovered after scrolling | VLM scrolls and finds new content |

## Future Directions

VLM-Pilot validates a core hypothesis: **pure-vision, API-free Agent automation is viable, and graph-based path caching can drive the cost of repeated operations toward zero.**

This aligns closely with agent assistants like [Open Claw](https://github.com/anthropics/claw) — enabling Agents to understand and operate any software interface through vision alone. VLM-Pilot doesn't reinvent the agent assistant; it focuses on validating that **graph-driven path caching** can solve the cost problem of VLM Agents on repetitive tasks.

Building on this validation, future directions include:

- **Device Layer Expansion** — Currently controls Android devices via ADB (emulator/real device). The device layer is a thin abstraction, extensible to desktop (Accessibility API), web (Playwright), and other platforms
- **Autonomous Exploration** — Background auto-traversal of uncovered screens to expand graph coverage with minimal human guidance
- **Memory & Learning** — Shortcuts (operation template caching), Tips (lessons learned), Archival Memory (vector semantic search) — modules already implemented in the internal version
- **Long-Running Tasks** — Scheduled execution, checkpoint resumption, multi-level error recovery (retry → rollback → restart)
- **More Model Adapters** — Contributions welcome — test other VLMs and submit compatibility reports

## Disclaimer

This project is for research and educational purposes only. Users are solely responsible for ensuring their use complies with all applicable laws, regulations, and terms of service of any software being automated. The authors assume no liability for any misuse of this tool.

## License

MIT
