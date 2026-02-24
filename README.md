# VLM-Pilot

[中文](README_CN.md)

**Learn Once, Replay Forever** — A VLM-driven GUI automation framework. On the first run, the VLM explores and builds a UI graph automatically. On subsequent runs, the same paths replay via cached coordinates with zero VLM calls.

## Why This Exists

Many applications have no API.

Especially in certain markets, plenty of software lacks any open interface, let alone well-documented SDKs. Some developers resort to reverse-engineering protocols and intercepting network requests to automate these apps — but this approach carries significant legal risk.

**Is there a way to automate software without touching its underlying protocols or code?**

VLM-Pilot's approach: look at the screen and tap buttons, just like a human. A VLM (Vision-Language Model) analyzes screenshots to understand the interface, then simulates touch operations via ADB. No packet sniffing, no reverse engineering, no private API calls — just an "automation finger that can read the screen."

This project is still rough and far from perfect. We're putting it out there to show a direction: **when APIs are unavailable, agent-driven visual automation may be a viable and compliant path.** Feel free to explore and extend.

## Core Idea

```
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│  1. VLM Explore  │ ──→ │  2. Graph Store  │ ──→ │  3. Coord Replay │
│  Screenshot→Tap  │     │  Screens+Edges   │     │  Zero VLM, Fast  │
└─────────────────┘     └─────────────────┘     └─────────────────┘
```

1. **VLM Exploration & Graph Building**: VLM analyzes screenshots, executes actions (tap/swipe/input), and simultaneously registers screen nodes and navigation edges to the UI Graph via tool calls
2. **Graph Storage**: UI Graph (SQLite) persists all screens, elements, navigation paths and tap coordinates
3. **Coordinate Replay**: Same paths read coordinate sequences directly from the graph — skipping VLM calls entirely

## Demo

Tested on a space strategy mobile game (MuMu emulator), featuring a dark sci-fi UI with multi-level menus, scrollable lists, and popup confirmations. Test task: "Navigate from the star map to Base → Ship Production → Select FG300 Multi-purpose → Tap Produce" — 4 screen transitions total.

### Replay Process (Graph Already Built)

| Step 1: Tap Base (Graph Replay) | Step 2: Tap Ship Production (Graph Replay) |
|:---:|:---:|
| ![Step 1](docs/images/en/step1_starmap.jpg) | ![Step 2](docs/images/en/step2_base.jpg) |
| Star map main screen, "Base" button at bottom-left | Base main screen, "Ship Production" entry on the right |

| Step 3: Select FG300 (VLM Nav) | Step 4: Tap Produce (VLM Nav) |
|:---:|:---:|
| ![Step 3](docs/images/en/step3_production.jpg) | ![Step 4](docs/images/en/step4_confirm.jpg) |
| Production list, VLM identifies target ship | Confirm production, VLM identifies bottom button |

| Done |
|:---:|
| ![Done](docs/images/en/step5_done.jpg) |
| FG300 multi-purpose frigate added to production queue |

> Steps 1-2 are completed via graph coordinate replay (zero VLM calls). Steps 3-4 require real-time VLM analysis (list content is dynamic and not suitable for coordinate caching).

## Benchmark Data

Test environment: MuMu emulator 1280x720, screenshots compressed to 720px/JPEG60.

### Graph Building (First Run, Empty Graph)

| Model | Steps | Time | Total Tokens | Cost |
|-------|-------|------|-------------|------|
| Doubao Seed 2.0 Pro | 5 | 189s | 171,485 | ¥0.61 |
| Doubao Seed 2.0 Lite | 6 | 174s | 218,342 | ¥0.14 |

<details>
<summary>Per-step breakdown — Seed 2.0 Pro (5 steps, 0 format errors)</summary>

| Step | Action | Tokens | Time | FC Rounds | Notes |
|------|--------|--------|------|-----------|-------|
| 1 | tap Base button | 17,444 | 44.5s | 2 | search_ui_graph + register_screen |
| 2 | tap Ship Production | 38,215 | 45.0s | 3 | register_screen + register_edge |
| 3 | tap Ship Production (retry) | 26,542 | 27.5s | 1 | Coordinate offset, VLM re-taps |
| 4 | tap FG300 Multi-purpose | 68,745 | 52.7s | 3 | register_screen + register_edge |
| 5 | tap Produce button | 20,539 | 18.7s | 0 | Task complete |

</details>

<details>
<summary>Per-step breakdown — Seed 2.0 Lite (6 steps, 2 format errors)</summary>

| Step | Action | Tokens | Time | FC Rounds | Notes |
|------|--------|--------|------|-----------|-------|
| 1 | tap Base button | 17,243 | 45.2s | 2 | search_ui_graph + register_screen |
| 2 | wait loading | 8,872 | 7.3s | 0 | Waiting for UI to load |
| 3 | tap Ship Production | 64,260 | 49.2s | 4 | register_screen JSON error x1, retried |
| 4 | tap FG300 Multi-purpose | 84,095 | 46.7s | 4 | register_screen JSON error x1, retried |
| 5 | tap FG300 Multi-purpose | 20,328 | 10.3s | 0 | Previous tap missed, re-tap |
| 6 | tap Produce button | 23,544 | 14.7s | 0 | Task complete |

</details>

### Replay (Graph Already Built)

| Model | Steps | Time | Total Tokens | Cost |
|-------|-------|------|-------------|------|
| Doubao Seed 2.0 Lite | 3 | 39s | 30,676 | ¥0.02 |

### Building vs Replay

| Metric | Building (Lite) | Replay (Lite) | Savings |
|--------|----------------|---------------|---------|
| Steps | 6 | 3 | 50% |
| Time | 174s | 39s | 78% |
| Tokens | 218,342 | 30,676 | 86% |
| Cost | ¥0.14 | ¥0.02 | 86% |

> The longer the path, the greater the replay benefit. In this example, 2 of 4 transitions use graph replay (zero VLM), while the remaining 2 (list selection + tap produce) still need real-time VLM judgment.

## Quick Start

### Requirements

- Python 3.10+
- Android emulator (currently using MuMu emulator; device layer is replaceable)
- VLM API (Volcengine ARK or Alibaba Cloud DashScope)

### Installation

```bash
git clone https://github.com/Rayin-tom/VLM-Pilot.git
cd VLM-Pilot
pip install -r requirements.txt
```

### Configuration

1. Copy the environment variables file:
```bash
cp .env.example .env
```

2. Fill in your API keys in `.env`:
```
VLM_API_BASE=https://ark.cn-beijing.volces.com/api/v3
VLM_API_KEY=your-api-key
```

3. Make sure the emulator is running and accessible via ADB (default `127.0.0.1:16384`)

### Run

```bash
# Multi-step task mode (auto graph building + replay)
python main.py "Navigate to base ship production and produce an FG300"

# Single-step mode (execute one action only)
python main.py --once "Tap the button in the center of the screen"
```

## Architecture Overview

```
┌───────────────────────────────────┐
│           Orchestrator            │
│     TaskExecutor (multi-step)     │
├───────────┬───────────┬───────────┤
│  Agent    │  Graph    │  Tools    │
│  Planner  │  UIGraph  │  Registry │
│  VLMClient│  PathUtils│  Builtins │
├───────────┴───────────┴───────────┤
│           Device Layer            │
│    ADBController + Humanizer      │
└───────────────────────────────────┘
```

- **Orchestrator**: Main task execution loop — screenshot → plan → execute → repeat
- **Agent**: VLM interaction layer; Planner parses VLM responses into structured actions
- **Graph**: UI graph storage (SQLite), BFS pathfinding, FTS5 full-text search
- **Tools**: Tool registry; VLM invokes graph building/search tools via function calling
- **Device**: ADB device control, Gaussian coordinate randomization

### Four-Level Navigation Priority

Before each step, the system decides based on this priority:

1. **Full graph path** → Coordinate replay (zero VLM) — highest priority
2. **Partial graph path** → Known segment via coord replay + remaining via VLM semantic nav
3. **No graph path** → VLM analyzes screenshot for semantic navigation, builds graph simultaneously
4. **Completely unknown** → Reply to user asking for guidance

### VLM-Driven Graph Building

The VLM autonomously manages the graph via tool calls — the code layer makes no semantic judgments:

- `register_screen`: Register new screen (with element list and coordinates)
- `register_edge`: Register navigation edge (which screen, which coordinate, leads to which screen)
- `update_screen_elements`: Append newly discovered elements after scrolling
- `search_ui_graph`: Search graph to match current screen and find target paths

## Directory Structure

```
vlm-pilot/
├── main.py                  # Entry: multi-step task / single-step mode
├── orchestrator/
│   └── task_executor.py     # Multi-step plan→execute loop
├── agent/
│   ├── planner.py           # VLM response parsing + coordinate conversion
│   ├── vlm_client.py        # VLM API client (multi-provider)
│   └── dashscope_adapter.py # Alibaba DashScope Chat Completions adapter
├── graph/
│   ├── ui_graph.py          # SQLite CRUD + FTS5 search
│   ├── models.py            # Screen/Element/Edge data models
│   └── path_utils.py        # BFS shortest path
├── tools/
│   ├── tool_registry.py     # Tool registration + permission filtering
│   └── builtin_tools.py     # Built-in tool implementations
├── device/
│   ├── adb_controller.py    # ADB operations + resolution detection
│   └── humanizer.py         # Coordinate randomization + random delays
├── memory/
│   ├── core_memory.py       # Persistent key-value memory
│   └── recall_memory.py     # Action triple logging
├── config/
│   ├── settings.yaml        # Global configuration
│   └── models/              # Model cards (one yaml per model)
├── tests/                   # Tests
└── docs/                    # Documentation + demo images
```

## Configuration Guide

Key settings in `config/settings.yaml`:

```yaml
vlm:
  planner: seed2.0-lite       # Planning model (model card name)
  providers:
    ark:
      api_base: "${VLM_API_BASE}"
      api_key: "${VLM_API_KEY}"

device:
  type: "mumu"                # Emulator type
  adb_host: "127.0.0.1"
  adb_port: 16384
  action_delay: 3             # Wait seconds after each action

features:
  screenshot_compression: true  # Screenshot compression (reduces tokens)
  screenshot_max_width: 720     # Max width after compression
  screenshot_quality: 60        # JPEG quality
  code_level_graph_search: true # Code-level pre-search (skip VLM)
```

### Model Configuration

Each model has a card file (`config/models/*.yaml`) recording provider, model_id, and thinking parameters. Switch models by changing the role binding in `settings.yaml`.

| Card | Provider | Input Price | Output Price |
|------|----------|------------|-------------|
| seed2.0-lite | Volcengine ARK | ¥0.6/M | ¥3.6/M |
| seed2.0-pro | Volcengine ARK | ¥3.2/M | ¥16/M |
| seed2.0-mini | Volcengine ARK | ¥0.2/M | ¥2/M |
| qwen3.5-* | Alibaba DashScope | — | — |

> Prices are for ≤32K context. 32K-128K is 1.5x, >128K is 3x. Unit: CNY per million tokens.

## Model Compatibility

This project has high requirements for VLM Function Calling (FC) capabilities. We systematically tested multiple models.

### Recommended Models

**Doubao Seed 2.0 Series** (Volcengine ARK): Clean FC behavior, zero workarounds needed, 100% graph building success rate. Recommend Lite for daily use (cheap), Pro for complex scenarios.

### Qwen 3.5 Series Test Results

All 6 Qwen 3.5 models (flash / 27B / 35B / plus / 122B / 397B) **failed on real-device graph building tasks**.

<details>
<summary>FC Protocol Tests (Simple scenarios, 5 tests)</summary>

Using standalone test script `tests/test_qwen_fc.py` to verify basic FC behavior:

| Model | Score | basic_fc | fc_exit | tool_choice_none | error_handling | fake_fc |
|-------|-------|----------|---------|------------------|---------------|---------|
| qwen3.5-27b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-35b-a3b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-122b-a10b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-plus | 4/5 | PASS | PASS | PASS | PASS | **FAIL** |
| qwen3.5-397b-a17b | 4/5 | PASS | PASS | PASS | PASS | **FAIL** |
| qwen3.5-flash | 3/5 | PASS | **FAIL** | PASS | PASS | **FAIL** |

</details>

<details>
<summary>Real-Device Graph Building Tests (FG300 production, empty graph)</summary>

| Model | FC Test | Graph Building | Failure Point |
|-------|---------|---------------|---------------|
| Seed 2.0 Pro | — | ✅ 5 steps | — |
| Seed 2.0 Lite | — | ✅ 6 steps | — |
| qwen3.5-27b | 5/5 | ❌ Failed | Step 1 stuck (register_edge loop) |
| qwen3.5-35b-a3b | 5/5 | ❌ Failed | Step 1 stuck (register_edge loop + fake FC) |
| qwen3.5-122b-a10b | 5/5 | ❌ Failed | Step 4 stuck (register_edge loop) |
| qwen3.5-plus | 4/5 | ❌ Failed | Step 4 (FC loop stuck) |
| qwen3.5-flash | 3/5 | ❌ Failed | Step 1 (FC loop stuck) |

</details>

<details>
<summary>Root Cause Analysis</summary>

Qwen 3.5 exhibits four types of FC errors:

1. **Cannot exit FC mode**: After completing tool calls, continues generating new calls instead of outputting text
2. **Fake FC**: Wraps the action JSON required by the prompt (e.g., `semantic_navigation`) as a function call
3. **Ignores error signals**: After tool returns `rejected`/`already_exists`, retries with identical parameters
4. **Violates graph building sequence**: Calls `register_edge` before reaching the target screen, enters death loop after rejection

Key conclusion: **Passing simple FC protocol tests (5/5) ≠ real-world usability**. Qwen falls short on instruction following and error recovery in complex system prompt + multi-tool + multi-round FC scenarios.

</details>

## Future Directions

- **Autonomous Exploration**: Background auto-traversal of unexplored screens to continuously expand graph coverage
- **Memory System**: Shortcuts (operation templates) + Tips (lessons learned) + Archival (vector search) — modules implemented, pending integration optimization
- **Scheduled Tasks**: APScheduler support for timed tasks and checkpoint resumption
- **Multi-Device Support**: Device layer is replaceable, extensible to real devices or other emulators
- **More Model Adapters**: Contributions welcome — test other VLMs and submit compatibility reports

## Disclaimer

This project is for research and educational purposes only. Users are solely responsible for ensuring their use complies with all applicable laws, regulations, and terms of service of any software being automated. The authors assume no liability for any misuse of this tool.

## License

MIT
