# VLM-Pilot

[English](README.md)

**Learn Once, Replay Forever** — VLM 驱动的 GUI 自动化框架。首次执行任务时 VLM 自动建图，后续相同路径直接坐标回放，零 VLM 调用。

## 为什么做这个

很多软件是没有 API 的。

尤其在国内，不少软件连开放接口都没有，更别提文档齐全的 SDK 了。一些开发者会选择逆向协议、抓包模拟请求来实现自动化——但这条路法律风险极大。在中国，逆向软件通信协议可能触犯《反不正当竞争法》甚至《刑法》中的相关条款，已有不少判例。

**那有没有一种方式，既能自动化操作软件，又不触碰软件的底层协议和代码？**

VLM-Pilot 的思路是：像人一样看屏幕、点按钮。VLM（视觉语言模型）分析截图理解界面，通过 ADB 模拟人的触屏操作。不拆包、不逆向、不调用任何私有接口——只是一个"看得懂屏幕的自动化手指"。

这个项目目前还很粗糙，远谈不上完美。把它放出来，只是提供一个方向：**当 API 不可用时，Agent 驱动的视觉自动化或许是一条合规的路。** 欢迎感兴趣的朋友自行拓展。

## 核心思路

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  1. VLM 探索  │ ──→ │  2. 图谱存储  │ ──→ │  3. 坐标回放  │
│  看截图→点按钮 │     │  界面+边+坐标 │     │  零VLM极快   │
└─────────────┘     └─────────────┘     └─────────────┘
```

1. **VLM 探索建图**：VLM 分析截图，执行操作（tap/swipe/input），同时通过工具调用注册界面节点和导航边到 UI Graph
2. **图谱存储**：UI Graph（SQLite）持久化所有界面、元素、导航路径和点击坐标
3. **坐标回放**：相同路径直接从图谱读取坐标序列回放，跳过 VLM 调用

## 演示

测试使用一款太空策略手游（MuMu 模拟器），界面为深色 sci-fi 主题，包含多级菜单、列表滚动、弹窗确认等典型 GUI 元素。测试任务："从星图主界面进入基地→战舰生产→选择 FG300 多功能型→点击生产"，共 4 次界面跳转。

### 回放过程（图谱已建好）

| Step 1: 点击基地（图谱回放） | Step 2: 点击战舰生产（图谱回放） |
|:---:|:---:|
| ![Step 1](docs/images/step1_starmap.jpg) | ![Step 2](docs/images/step2_base.jpg) |
| 星图主界面，左下角"基地"按钮 | 基地主界面，右侧"战舰生产"入口 |

| Step 3: 选择 FG300（VLM 导航） | Step 4: 点击生产（VLM 导航） |
|:---:|:---:|
| ![Step 3](docs/images/step3_production.jpg) | ![Step 4](docs/images/step4_confirm.jpg) |
| 生产列表，VLM 识别目标舰船 | 确认生产，VLM 识别底部按钮 |

| 完成 |
|:---:|
| ![Done](docs/images/step5_done.jpg) |
| FG300 多用途护卫舰加入生产队列 |

> Step 1-2 由图谱坐标回放完成（红框标注的坐标来自图谱存储），零 VLM 调用。Step 3-4 需要 VLM 实时分析截图（列表内容动态变化，不适合缓存坐标）。

## 实测数据

测试环境：MuMu 模拟器 1280x720，截图压缩至 720px/JPEG60。

### 建图（首次执行，空图谱）

| 模型 | 步数 | 耗时 | 总 Tokens | 费用 |
|------|------|------|-----------|------|
| Doubao Seed 2.0 Pro | 5步 | 189s | 171,485 | ¥0.61 |
| Doubao Seed 2.0 Lite | 6步 | 174s | 218,342 | ¥0.14 |

<details>
<summary>逐步明细 — Seed 2.0 Pro（5步，0次格式错误）</summary>

| Step | 动作 | Tokens | 耗时 | FC轮次 | 说明 |
|------|------|--------|------|--------|------|
| 1 | tap 基地按钮 | 17,444 | 44.5s | 2 | search_ui_graph + register_screen |
| 2 | tap 战舰生产 | 38,215 | 45.0s | 3 | register_screen + register_edge |
| 3 | tap 战舰生产（重试） | 26,542 | 27.5s | 1 | 坐标偏差未跳转，VLM 重新点击 |
| 4 | tap FG300多功能型 | 68,745 | 52.7s | 3 | register_screen + register_edge |
| 5 | tap 生产按钮 | 20,539 | 18.7s | 0 | 任务完成 |

</details>

<details>
<summary>逐步明细 — Seed 2.0 Lite（6步，2次格式错误）</summary>

| Step | 动作 | Tokens | 耗时 | FC轮次 | 说明 |
|------|------|--------|------|--------|------|
| 1 | tap 基地按钮 | 17,243 | 45.2s | 2 | search_ui_graph + register_screen |
| 2 | wait 加载中 | 8,872 | 7.3s | 0 | 等待界面加载 |
| 3 | tap 战舰生产 | 64,260 | 49.2s | 4 | register_screen JSON 格式错误 1 次，重试后成功 |
| 4 | tap FG300多功能型 | 84,095 | 46.7s | 4 | register_screen JSON 格式错误 1 次，重试后成功 |
| 5 | tap FG300多功能型 | 20,328 | 10.3s | 0 | 上一步点击未命中，重新点击 |
| 6 | tap 生产按钮 | 23,544 | 14.7s | 0 | 任务完成 |

</details>

### 回放（图谱已建好）

| 模型 | 步数 | 耗时 | 总 Tokens | 费用 |
|------|------|------|-----------|------|
| Doubao Seed 2.0 Lite | 3步 | 39s | 30,676 | ¥0.02 |

### 建图 vs 回放

| 对比项 | 建图（Lite） | 回放（Lite） | 节省 |
|--------|-------------|-------------|------|
| 步数 | 6步 | 3步 | 50% |
| 耗时 | 174s | 39s | 78% |
| Tokens | 218,342 | 30,676 | 86% |
| 费用 | ¥0.14 | ¥0.02 | 86% |

> 路径越长，回放收益越大。本例 4 步跳转中 2 步走图谱回放（零 VLM），剩余 2 步（列表选择+点击生产）仍需 VLM 实时判断。

## 快速开始

### 环境要求

- Python 3.10+
- Android 模拟器（当前使用 MuMu 模拟器，设备层可替换）
- VLM API（火山引擎 ARK 或阿里云百炼）

### 安装

```bash
git clone https://github.com/Rayin-tom/VLM-Pilot.git
cd VLM-Pilot
pip install -r requirements.txt
```

### 配置

1. 复制环境变量文件：
```bash
cp .env.example .env
```

2. 在 `.env` 中填入 API 密钥：
```
VLM_API_BASE=https://ark.cn-beijing.volces.com/api/v3
VLM_API_KEY=your-api-key
```

3. 确保模拟器已启动并可通过 ADB 连接（默认 `127.0.0.1:16384`）

### 运行

```bash
# 多步任务模式（自动建图+回放）
python main.py "到基地里的舰队生产里给我生产一个FG300多功能型"

# 单步模式（仅执行一步操作）
python main.py --once "点击屏幕中间的按钮"
```

## 架构概览

```
┌───────────────────────────────────┐
│           Orchestrator            │
│     TaskExecutor (多步循环)        │
├───────────┬───────────┬───────────┤
│  Agent    │  Graph    │  Tools    │
│  Planner  │  UIGraph  │  Registry │
│  VLMClient│  PathUtils│  Builtins │
├───────────┴───────────┴───────────┤
│           Device Layer            │
│    ADBController + Humanizer      │
└───────────────────────────────────┘
```

- **Orchestrator**：任务执行主循环，截图→规划→执行→重复
- **Agent**：VLM 交互层，Planner 解析 VLM 响应为结构化动作
- **Graph**：UI 图谱存储（SQLite），BFS 路径查找，FTS5 全文搜索
- **Tools**：工具注册表，VLM 通过 function calling 调用建图/搜索工具
- **Device**：ADB 设备控制，坐标高斯随机化

### 四级导航优先级

每步操作前，系统按以下优先级决策：

1. **图谱完整路径** → 坐标回放（零 VLM），最高优先级
2. **图谱部分路径** → 已知段坐标回放 + 剩余段 VLM 语义导航
3. **图谱无路径** → VLM 看截图语义导航，同时建图
4. **完全未知** → 回复用户请求指示

### VLM 主导建图

VLM 通过工具调用自主管理图谱，代码层不做语义判断：

- `register_screen`：注册新界面（含元素列表和坐标）
- `register_edge`：注册导航边（从哪个界面点哪个坐标到哪个界面）
- `update_screen_elements`：滑动后追加新发现的元素
- `search_ui_graph`：搜索图谱匹配当前界面、查找目标路径

## 目录结构

```
vlm-pilot/
├── main.py                  # 入口：多步任务 / 单步模式
├── orchestrator/
│   └── task_executor.py     # 多步 plan→execute 循环
├── agent/
│   ├── planner.py           # VLM 响应解析 + 坐标转换
│   ├── vlm_client.py        # VLM API 客户端（多 Provider）
│   └── dashscope_adapter.py # 阿里云 DashScope 适配器
├── graph/
│   ├── ui_graph.py          # SQLite CRUD + FTS5 搜索
│   ├── models.py            # Screen/Element/Edge 数据模型
│   └── path_utils.py        # BFS 最短路径
├── tools/
│   ├── tool_registry.py     # 工具注册 + 权限过滤
│   └── builtin_tools.py     # 内置工具实现
├── device/
│   ├── adb_controller.py    # ADB 操作 + 分辨率检测
│   └── humanizer.py         # 坐标随机化 + 随机延迟
├── memory/
│   ├── core_memory.py       # 持久化键值记忆
│   └── recall_memory.py     # 操作三元组日志
├── config/
│   ├── settings.yaml        # 全局配置
│   └── models/              # 模型卡片（每模型一个 yaml）
├── tests/                   # 测试
└── docs/                    # 文档 + demo 截图
```

## 配置说明

`config/settings.yaml` 关键配置：

```yaml
vlm:
  planner: seed2.0-lite       # 计划模型（可切换模型卡片名）
  providers:
    ark:
      api_base: "${VLM_API_BASE}"
      api_key: "${VLM_API_KEY}"

device:
  type: "mumu"                # 模拟器类型
  adb_host: "127.0.0.1"
  adb_port: 16384
  action_delay: 3             # 操作后等待秒数

features:
  screenshot_compression: true  # 截图压缩（减少 token）
  screenshot_max_width: 720     # 压缩后最大宽度
  screenshot_quality: 60        # JPEG 质量
  code_level_graph_search: true # 代码层预搜索（跳过 VLM）
```

### 模型配置

每个模型对应一张卡片（`config/models/*.yaml`），记录 provider、model_id、thinking 参数。切换模型只需修改 `settings.yaml` 中的角色绑定。

| 卡片 | Provider | 输入价格 | 输出价格 |
|------|----------|---------|---------|
| seed2.0-lite | 火山引擎 ARK | ¥0.6/M | ¥3.6/M |
| seed2.0-pro | 火山引擎 ARK | ¥3.2/M | ¥16/M |
| seed2.0-mini | 火山引擎 ARK | ¥0.2/M | ¥2/M |
| qwen3.5-* | 阿里云百炼 | — | — |

> 价格为 32K context 以内，超过 32K 为 1.5x，超过 128K 为 3x。单位：元/百万 tokens。

## 模型兼容性

本项目对 VLM 的 Function Calling（FC）能力有较高要求。我们对多个模型进行了系统测试。

### 推荐模型

**Doubao Seed 2.0 系列**（火山引擎 ARK）：FC 行为干净，零 workaround，建图成功率 100%。推荐 Lite 日常使用（便宜），Pro 用于复杂场景。

### Qwen 3.5 系列测试结论

Qwen 3.5 全系 6 个模型（flash / 27B / 35B / plus / 122B / 397B）在**实机建图任务中全部失败**。

<details>
<summary>FC 协议测试（简单场景，5 项测试）</summary>

使用独立测试脚本 `tests/test_qwen_fc.py` 验证基础 FC 行为：

| 模型 | 得分 | basic_fc | fc_exit | tool_choice_none | error_handling | fake_fc |
|------|------|----------|---------|------------------|---------------|---------|
| qwen3.5-27b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-35b-a3b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-122b-a10b | **5/5** | PASS | PASS | PASS | PASS | PASS |
| qwen3.5-plus | 4/5 | PASS | PASS | PASS | PASS | **FAIL** |
| qwen3.5-397b-a17b | 4/5 | PASS | PASS | PASS | PASS | **FAIL** |
| qwen3.5-flash | 3/5 | PASS | **FAIL** | PASS | PASS | **FAIL** |

</details>

<details>
<summary>实机建图测试（FG300 生产，空图谱）</summary>

| 模型 | FC 测试 | 实机建图 | 失败点 |
|------|---------|---------|--------|
| Seed 2.0 Pro | — | ✅ 5步完成 | — |
| Seed 2.0 Lite | — | ✅ 6步完成 | — |
| qwen3.5-27b | 5/5 | ❌ 失败 | Step 1 卡死（register_edge 循环） |
| qwen3.5-35b-a3b | 5/5 | ❌ 失败 | Step 1 卡死（register_edge 循环 + 假FC） |
| qwen3.5-122b-a10b | 5/5 | ❌ 失败 | Step 4 卡死（register_edge 循环） |
| qwen3.5-plus | 4/5 | ❌ 失败 | Step 4（FC 循环卡死） |
| qwen3.5-flash | 3/5 | ❌ 失败 | Step 1（FC 循环卡死） |

</details>

<details>
<summary>失败根因分析</summary>

Qwen 3.5 存在四类 FC 错误：

1. **无法退出 FC 模式**：完成工具调用后持续产生新调用，不输出文本
2. **假 FC**：把 prompt 要求的 action JSON（如 `semantic_navigation`）当作函数调用发出
3. **忽略错误信号**：工具返回 `rejected`/`already_exists` 后，用相同参数反复重试
4. **违反建图时序**：未到达目标界面就调 `register_edge`，被拒后死循环

关键结论：**简单 FC 协议测试（5/5 通过）≠ 实机可用**。Qwen 在复杂 system prompt + 多工具 + 多轮 FC 场景下，指令遵循和错误恢复能力不足。

</details>

## 未来方向

- **自主探索**：后台自动遍历未探索界面，持续扩展图谱覆盖
- **记忆系统**：Shortcuts（操作模板）+ Tips（经验教训）+ Archival（向量检索），模块已实现，待集成优化
- **定时调度**：APScheduler 支持定时任务、断点续传
- **多设备支持**：设备层可替换，扩展到真机或其他模拟器
- **更多模型适配**：欢迎测试其他 VLM 并提交兼容性报告

## 免责声明

本项目仅供研究和学习目的。用户应自行确保其使用符合所有适用的法律法规以及所自动化软件的服务条款。作者不对本工具的任何滥用承担责任。

## License

MIT
