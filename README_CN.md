# VLM-Pilot

[English](README.md)

**Learn Once, Replay Forever** — 纯视觉、无 API 依赖的 GUI 自动化 Agent。VLM 看截图操作界面，自主构建 UI 导航图谱；相同路径直接坐标回放，**Token 消耗降低 86%**。

> **首次建图 ¥0.14 → 后续回放 ¥0.02**（同一条 4 步导航路径）。路径越长，节省越多。

## 一个核心问题

很多软件没有 API。尤其在国内，大量软件连开放接口都没有。逆向协议和抓包有法律风险，硬编码坐标又脆弱不堪。

**能不能让 Agent 像人一样「看屏幕、点按钮」来操作软件？**

这正是 [Open Claw](https://github.com/anthropics/claw) 等 Agent 助手产品在做的事。VLM-Pilot 验证的是同一思路下的一个关键优化：**通过 UI 导航图谱，让重复路径的 VLM 调用成本趋近于零。**

## 工作原理

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  1. VLM 探索  │ ──→ │  2. 图谱存储  │ ──→ │  3. 坐标回放  │
│  看截图→点按钮 │     │  界面+边+坐标 │     │  零VLM·极快  │
└─────────────┘     └─────────────┘     └─────────────┘
```

1. **VLM 探索建图** — VLM 分析截图执行操作，同时通过 Function Calling 自主注册界面节点和导航边。界面命名、元素识别、路径建立全由 VLM 决定，代码层不做语义判断
2. **图谱持久化** — UI Graph（SQLite + FTS5）存储所有界面、交互元素、导航路径及点击坐标
3. **坐标回放** — 相同路径直接从图谱读取坐标回放，跳过 VLM，速度快、成本为零

### 四级导航优先级

| 优先级 | 条件 | 行为 | VLM 调用 |
|--------|------|------|---------|
| 1 | 图谱有完整路径 | 坐标直接回放 | 零 |
| 2 | 图谱有部分路径 | 已知段回放 + 剩余段 VLM 导航 | 少量 |
| 3 | 图谱无路径 | VLM 语义导航，**同时建图** | 正常 |
| 4 | 完全未知 | 询问用户 | — |

> 第 3 级不是退化模式，而是图谱生长的入口。每次 VLM 介入都注册新的界面和边，下次同路径自动升级到第 1 级。

## 实测数据

我们选择了一款复杂的手游 UI 作为压力测试场景——多级菜单、滚动列表、弹窗确认、深色主题——用来验证方案在高复杂度界面下的可行性。测试环境通过 ADB 连接 Android 模拟器（设备层可替换为真机或其他平台）。

测试任务：从主界面出发，经过 4 次界面跳转完成一个多步操作。

### 核心对比：建图 vs 回放

| 对比项 | 建图（首次） | 回放（后续） | 节省 |
|--------|-------------|-------------|------|
| 步数 | 6 步 | 3 步 | 50% |
| 耗时 | 174s | 39s | **78%** |
| Tokens | 218,342 | 30,676 | **86%** |
| 费用 | ¥0.14 | ¥0.02 | **86%** |

> 本例 4 步跳转中，2 步走图谱回放（零 VLM），2 步仍需 VLM 实时判断（列表内容动态变化）。路径越长、静态界面越多，回放收益越大。

<details>
<summary>不同模型的建图表现</summary>

| 模型 | 步数 | 耗时 | 总 Tokens | 费用 |
|------|------|------|-----------|------|
| Doubao Seed 2.0 Pro | 5 步 | 189s | 171,485 | ¥0.61 |
| Doubao Seed 2.0 Lite | 6 步 | 174s | 218,342 | ¥0.14 |

</details>

<details>
<summary>逐步明细 — Seed 2.0 Pro（5 步）</summary>

| Step | 动作 | Tokens | 耗时 | FC 轮次 | 说明 |
|------|------|--------|------|---------|------|
| 1 | tap 基地按钮 | 17,444 | 44.5s | 2 | search_ui_graph + register_screen |
| 2 | tap 战舰生产 | 38,215 | 45.0s | 3 | register_screen + register_edge |
| 3 | tap 战舰生产（重试） | 26,542 | 27.5s | 1 | 坐标偏差，VLM 重新点击 |
| 4 | tap FG300 多功能型 | 68,745 | 52.7s | 3 | register_screen + register_edge |
| 5 | tap 生产按钮 | 20,539 | 18.7s | 0 | 任务完成 |

</details>

<details>
<summary>逐步明细 — Seed 2.0 Lite（6 步）</summary>

| Step | 动作 | Tokens | 耗时 | FC 轮次 | 说明 |
|------|------|--------|------|---------|------|
| 1 | tap 基地按钮 | 17,243 | 45.2s | 2 | search_ui_graph + register_screen |
| 2 | wait 加载中 | 8,872 | 7.3s | 0 | 等待界面加载 |
| 3 | tap 战舰生产 | 64,260 | 49.2s | 4 | register_screen JSON 格式错误 1 次 |
| 4 | tap FG300 多功能型 | 84,095 | 46.7s | 4 | register_screen JSON 格式错误 1 次 |
| 5 | tap FG300 多功能型 | 20,328 | 10.3s | 0 | 上步未命中，重新点击 |
| 6 | tap 生产按钮 | 23,544 | 14.7s | 0 | 任务完成 |

</details>

## 演示

测试场景：一款太空策略手游的多步操作流程（MuMu 模拟器，1280x720）。选择游戏 UI 是因为它包含多级嵌套菜单、动态列表、弹窗确认等典型复杂 GUI 元素，是验证视觉自动化方案的理想压力测试环境。

### 回放过程（图谱已建好）

| Step 1: 点击基地（图谱回放） | Step 2: 点击战舰生产（图谱回放） |
|:---:|:---:|
| ![Step 1](docs/images/step1_starmap.jpg) | ![Step 2](docs/images/step2_base.jpg) |
| 从图谱读取坐标，直接点击，零 VLM | 同上，坐标回放 |

| Step 3: 选择 FG300（VLM 导航） | Step 4: 点击生产（VLM 导航） |
|:---:|:---:|
| ![Step 3](docs/images/step3_production.jpg) | ![Step 4](docs/images/step4_confirm.jpg) |
| 列表内容动态变化，VLM 实时识别目标 | VLM 识别并点击生产按钮 |

| 完成 |
|:---:|
| ![Done](docs/images/step5_done.jpg) |
| 任务完成，操作路径已写入图谱供下次回放 |

## 模型兼容性

本项目对 VLM 的 Function Calling 能力要求较高（多工具 + 多轮 + 错误恢复）。我们系统测试了多个模型。

### 推荐

**Doubao Seed 2.0 系列**（火山引擎 ARK）：FC 行为干净，零 workaround，建图成功率 100%。推荐 Lite 日常使用，Pro 用于复杂场景。

### Qwen 3.5 系列

全系 6 个模型在实机建图任务中**全部失败**。

<details>
<summary>FC 协议测试（5 项）</summary>

| 模型 | 得分 | basic_fc | fc_exit | tool_choice_none | error_handling | fake_fc |
|------|------|----------|---------|------------------|---------------|---------|
| qwen3.5-27b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-35b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-122b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-plus | 4/5 | PASS | PASS | PASS | PASS | **FAIL** |
| qwen3.5-397b | 4/5 | PASS | PASS | PASS | PASS | **FAIL** |
| qwen3.5-flash | 3/5 | PASS | **FAIL** | PASS | PASS | **FAIL** |

</details>

<details>
<summary>实机建图测试</summary>

| 模型 | FC 测试 | 实机建图 | 失败点 |
|------|---------|---------|--------|
| Seed 2.0 Pro | — | ✅ 5 步完成 | — |
| Seed 2.0 Lite | — | ✅ 6 步完成 | — |
| qwen3.5-27b | 5/5 | ❌ 失败 | Step 1 卡死 |
| qwen3.5-35b | 5/5 | ❌ 失败 | Step 1 卡死 |
| qwen3.5-122b | 5/5 | ❌ 失败 | Step 4 卡死 |
| qwen3.5-plus | 4/5 | ❌ 失败 | Step 4 卡死 |
| qwen3.5-flash | 3/5 | ❌ 失败 | Step 1 卡死 |

关键结论：**简单 FC 测试通过 ≠ 实机可用**。复杂 system prompt + 多工具 + 多轮 FC 场景下，指令遵循和错误恢复能力是真正的瓶颈。

</details>

## 快速开始

### 环境要求

- Python 3.10+
- ADB 可连接的 Android 设备（模拟器或真机均可）
- VLM API（火山引擎 ARK 或阿里云百炼）

### 安装与配置

```bash
git clone https://github.com/Rayin-tom/VLM-Pilot.git
cd VLM-Pilot
pip install -r requirements.txt
cp .env.example .env
# 编辑 .env 填入 API 密钥
```

### 运行

```bash
# 多步任务（自动建图 + 回放）
python main.py "你的自然语言指令"

# 单步模式
python main.py --once "点击屏幕中间的按钮"
```

## 架构

```
┌───────────────────────────────────┐
│           Orchestrator            │
│     TaskExecutor (多步循环)        │
├───────────┬───────────┬───────────┤
│  Agent    │  Graph    │  Tools    │
│  Planner  │  UIGraph  │  Registry │
│  VLMClient│  PathUtils│  Builtins │
├───────────┴───────────┴───────────┤
│        Device Layer (可替换)       │
│     ADB · 模拟器 · 真机 · ...     │
└───────────────────────────────────┘
```

- **Orchestrator** — 任务执行主循环：截图 → 查图谱 → 回放或 VLM → 执行 → 验证
- **Agent** — VLM 交互层，将 VLM 响应解析为结构化动作
- **Graph** — UI 图谱（SQLite + FTS5 + BFS），所有导航决策的第一数据源
- **Tools** — 工具注册表 + 角色权限，VLM 通过 FC 调用建图/搜索工具
- **Device** — 设备控制抽象层，当前实现为 ADB，可替换为其他控制方式

### VLM 主导建图

VLM 通过工具调用自主管理图谱，代码层只做确定性执行：

| 工具 | 功能 | 调用时机 |
|------|------|---------|
| `search_ui_graph` | 搜索图谱，匹配界面，查找路径 | 每步规划前 |
| `register_screen` | 注册新界面（含元素和坐标） | VLM 到达新界面 |
| `register_edge` | 注册导航边（A → 动作 → B） | VLM 确认跳转成功 |
| `update_screen_elements` | 追加滑动后发现的新元素 | VLM 滚动发现新内容 |

## 未来方向

VLM-Pilot 验证了一个核心假设：**纯视觉、无 API 依赖的 Agent 自动化是可行的，并且通过图谱化可以将重复操作的成本降到极低。**

这与 [Open Claw](https://github.com/anthropics/claw) 等 Agent 助手产品的思路高度一致——让 Agent 像人一样通过视觉理解和操作任何软件界面。VLM-Pilot 不重复造 Agent 助手的轮子，而是专注于验证：**图谱驱动的路径缓存**能否解决 VLM Agent 在重复性任务上的成本问题。

基于这个验证结果，后续方向包括：

- **设备层扩展** — 当前通过 ADB 控制 Android 设备（模拟器/真机），设备层是薄抽象，可扩展到桌面端（Accessibility API）、Web（Playwright）等平台
- **自主探索** — 后台自动遍历未覆盖界面，持续扩展图谱，减少人工引导
- **记忆与学习** — Shortcuts（操作模板缓存多步序列）、Tips（经验教训避免重复犯错）、Archival Memory（向量语义检索）— 模块已在内部版本实现
- **长时运行** — 定时调度、断点续传、多级错误恢复（重试 → 回退 → 重启）
- **更多模型适配** — 欢迎测试其他 VLM 并提交兼容性报告

## 免责声明

本项目仅供研究和学习目的。用户应自行确保其使用符合所有适用的法律法规以及所自动化软件的服务条款。作者不对本工具的任何滥用承担责任。

## License

MIT
