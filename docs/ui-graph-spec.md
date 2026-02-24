# UI Graph 数据模型规范

> UI Graph 是 VLM-Pilot 的核心资产，是一张带坐标的界面网络图谱。
> 本文档定义其完整数据模型、存储方案和查询接口。

## 1. 概述

### 1.1 UI Graph 的作用

UI Graph 将目标应用的 GUI 结构抽象为**有向图** G = (Screens, Edges)：
- **Screen（屏幕节点）**：代表应用中的一个独立界面，包含其上所有可交互元素及坐标
- **Edge（操作边）**：代表从一个界面到另一个界面的跳转关系，记录触发操作和坐标

核心理念（借鉴 Agent+P）：**UI 自动化 = 图上寻路**。给定当前界面和目标界面，导航问题退化为图上最短路径问题，路径上的每一步都有精确坐标，可零 VLM 回放执行。

### 1.2 核心概念

| 概念 | 说明 |
|------|------|
| Screen | 一个独立的 GUI 界面，由其上的元素集合唯一标识 |
| Element | 界面上的一个可交互元素（按钮、输入框、标签页等），带精确坐标 |
| Edge | 两个 Screen 之间的有向跳转关系，记录触发动作和坐标 |
| DataSlot | 界面上可见的动态数据类型（数值、计时器、分数等） |
| Confidence | 置信度分数（0-1），反映数据的可靠程度，基于使用统计自动更新 |
| Path | 从起点 Screen 到目标 Screen 的 Edge 序列，即导航路径 |

### 1.3 图谱构建方式（v3.1 修正）

图谱不是前置依赖，而是任务执行的副产品：

```
Day 1:  图谱空白 → VLM 靠语义推理完成任务 → 走过的路自动变成图谱
Day 3:  常用路径已建立 → 坐标回放 → token 消耗骤降
Day 7:  图谱基本完整 → 几乎所有操作零 VLM
Day 30: 高度完善 → 只有应用更新新界面时才消耗 token
```

---

## 2. 数据模型

### 2.1 Screen（屏幕节点）

```python
class Screen:
    screen_id: str              # 唯一ID，如 "base_main"
    name: str                   # VLM 给出的界面名称，如 "基地主界面"
    description: str            # VLM 给出的功能描述（借鉴 UICOMPASS 的语义增强）
    elements: List[Element]     # 可交互元素列表
    visible_data: List[DataSlot]  # 该界面可见的动态数据类型
    reference_screenshot: str   # 参考截图路径，如 "data/graph_screenshots/base_main.png"
    confidence: float           # 整体置信度 (0.0-1.0)
    discovered_at: datetime     # 首次发现时间
    last_verified: datetime     # 最后验证时间（用于过期检测）
    discovered_by: str          # 发现来源："explorer" | "executor" | "teaching"
    scrollable: bool            # 界面是否可滑动（有列表、可滚动区域）
```

**字段说明**：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `screen_id` | str | 是 | 唯一标识，建议格式 `区域_功能名`，如 `base_main`、`ship_management` |
| `name` | str | 是 | VLM 识别的界面名称，用于搜索匹配 |
| `description` | str | 否 | 界面功能的自然语言描述，提升语义搜索精度 |
| `elements` | JSON | 是 | 元素数组，详见 Element 定义 |
| `visible_data` | JSON | 否 | 动态数据槽位数组，详见 DataSlot 定义 |
| `reference_screenshot` | str | 是 | 参考截图路径，每界面仅保留 1 张，永久保留 |
| `confidence` | float | 是 | 默认 0.8（新发现），随使用统计更新 |
| `discovered_at` | datetime | 是 | ISO 8601 格式 |
| `last_verified` | datetime | 是 | 每次成功到达该界面时更新 |
| `discovered_by` | str | 是 | 标记发现来源，用于统计分析 |
| `scrollable` | bool | 是 | 界面是否可滑动。scrollable=true 时 list_item 元素只注册名称不注册坐标 |

### 2.2 Edge（操作边）

```python
class Edge:
    edge_id: str                # 唯一ID，格式 "{from_screen}__to__{to_screen}"
    from_screen: str            # 起点 screen_id
    to_screen: str              # 终点 screen_id
    action_description: str     # 自然语言描述，如 "点击'舰船管理'"
    trigger_element: str        # 触发跳转的元素名称
    coordinates: Tuple[int,int] # 点击坐标 (x, y)
    confidence: float           # 边的置信度 (0.0-1.0)
    use_count: int              # 总使用次数
    success_count: int          # 成功次数
    fail_count: int             # 失败次数
    last_used: datetime         # 最后使用时间
    discovered_at: datetime     # 首次发现时间
```

**字段说明**：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `edge_id` | str | 是 | 若同一对节点间有多条边（不同操作），追加序号 |
| `from_screen` | str | 是 | 外键引用 screens.screen_id |
| `to_screen` | str | 是 | 外键引用 screens.screen_id |
| `action_description` | str | 是 | 自然语言描述操作（借鉴 UICOMPASS） |
| `trigger_element` | str | 是 | 触发跳转的元素名称（借鉴 Agent+P 的边标签） |
| `coordinates` | JSON | 是 | `{"x": int, "y": int}`，点击坐标 |
| `confidence` | float | 是 | 默认 0.8，基于 `success_count / use_count` 动态计算 |
| `use_count` | int | 是 | 默认 0 |
| `success_count` | int | 是 | 默认 0 |
| `fail_count` | int | 是 | 默认 0 |
| `last_used` | datetime | 否 | 每次使用时更新 |

**置信度计算公式**：
```
confidence = (success_count / use_count) * 0.8 + base_confidence * 0.2
// base_confidence: 新建为 0.8，教学来源为 0.9
// 衰减：超过 30 天未使用，confidence *= 0.95
```

### 2.3 Element（UI 元素）

```python
class Element:
    element_id: str             # 唯一ID，格式 "{screen_id}__{element_name}"
    screen_id: str              # 所属界面
    name: str                   # 元素名称，如 "资源管理"
    type: str                   # 元素类型
    x: int                      # X 坐标
    y: int                      # Y 坐标
    width: int                  # 宽度（可选，VLM 估计）
    height: int                 # 高度（可选，VLM 估计）
    description: str            # 元素功能描述
    confidence: float           # 坐标置信度
    explored: bool              # 是否已探索过（点击过并记录结果）
    order: Optional[int]        # 列表项排序序号（可滑动界面的list_item使用）
```

**元素类型枚举**：

| type | 说明 | 示例 |
|------|------|------|
| `button` | 可点击按钮 | "资源管理"、"确认" |
| `input` | 文本输入框 | 搜索框、数量输入 |
| `tab` | 标签页切换 | "全部"、"战舰"、"运输" |
| `list_item` | 列表项 | 舰船列表中的一艘船 |
| `icon` | 图标按钮 | 设置齿轮、返回箭头 |
| `toggle` | 开关控件 | 自动建造开关 |
| `slider` | 滑动条 | 数量调节 |
| `scroll_area` | 可滚动区域 | 长列表区域 |

### 2.4 DataSlot（数据槽位）

```python
class DataSlot:
    slot_id: str                # 唯一ID
    screen_id: str              # 所属界面
    name: str                   # 数据名称，如 "繁荣度"、"金属储量"
    data_type: str              # 数据类型
    region: str                 # 在界面中的大致位置
    description: str            # 补充说明
```

**数据类型枚举**：

| data_type | 说明 | 示例 |
|-----------|------|------|
| `dynamic_number` | 动态数值 | 繁荣度: 1250 |
| `dynamic_timer` | 倒计时/计时器 | 建筑队列: 02:30:15 |
| `dynamic_fraction` | 分数/比例 | 军港容量: 15/20 |
| `dynamic_text` | 动态文本 | 状态: "建造中" |
| `dynamic_list` | 动态列表 | 舰船列表 |

**区域位置约定**：

| region | 说明 |
|--------|------|
| `top_left` / `top_center` / `top_right` | 顶部三分区 |
| `center_left` / `center` / `center_right` | 中部三分区 |
| `bottom_left` / `bottom_center` / `bottom_right` | 底部三分区 |
| `status_bar` | 状态栏 |
| `popup` | 弹窗内 |

---

## 3. SQLite DDL

数据库使用 **WAL 模式**，支持并发读和单写。

```sql
-- 开启 WAL 模式
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- ============================================================
-- 屏幕节点表
-- ============================================================
CREATE TABLE IF NOT EXISTS screens (
    screen_id       TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT DEFAULT '',
    elements_json   TEXT NOT NULL DEFAULT '[]',     -- JSON数组，Element列表
    visible_data_json TEXT DEFAULT '[]',             -- JSON数组，DataSlot列表
    reference_screenshot TEXT DEFAULT '',
    confidence      REAL NOT NULL DEFAULT 0.8,
    discovered_at   TEXT NOT NULL,                   -- ISO 8601
    last_verified   TEXT NOT NULL,                   -- ISO 8601
    discovered_by   TEXT NOT NULL DEFAULT 'executor', -- executor|explorer|teaching
    scrollable      INTEGER NOT NULL DEFAULT 0       -- 0=不可滑动, 1=可滑动
);

-- 屏幕名称全文搜索索引
CREATE VIRTUAL TABLE IF NOT EXISTS screens_fts USING fts5(
    screen_id,
    name,
    description,
    content=screens,
    content_rowid=rowid
);

-- ============================================================
-- 操作边表
-- ============================================================
CREATE TABLE IF NOT EXISTS edges (
    edge_id             TEXT PRIMARY KEY,
    from_screen         TEXT NOT NULL REFERENCES screens(screen_id),
    to_screen           TEXT NOT NULL REFERENCES screens(screen_id),
    action_description  TEXT NOT NULL DEFAULT '',
    trigger_element     TEXT NOT NULL DEFAULT '',
    coordinates_json    TEXT NOT NULL DEFAULT '{}',  -- {"x": int, "y": int}
    confidence          REAL NOT NULL DEFAULT 0.8,
    use_count           INTEGER NOT NULL DEFAULT 0,
    success_count       INTEGER NOT NULL DEFAULT 0,
    fail_count          INTEGER NOT NULL DEFAULT 0,
    last_used           TEXT DEFAULT NULL,           -- ISO 8601
    discovered_at       TEXT NOT NULL                -- ISO 8601
);

CREATE INDEX IF NOT EXISTS idx_edges_from ON edges(from_screen);
CREATE INDEX IF NOT EXISTS idx_edges_to ON edges(to_screen);
CREATE INDEX IF NOT EXISTS idx_edges_confidence ON edges(confidence);

-- ============================================================
-- 元素表（可选，也可嵌入 screens.elements_json）
-- ============================================================
CREATE TABLE IF NOT EXISTS elements (
    element_id      TEXT PRIMARY KEY,
    screen_id       TEXT NOT NULL REFERENCES screens(screen_id),
    name            TEXT NOT NULL,
    type            TEXT NOT NULL DEFAULT 'button',
    x               INTEGER NOT NULL,
    y               INTEGER NOT NULL,
    width           INTEGER DEFAULT NULL,
    height          INTEGER DEFAULT NULL,
    description     TEXT DEFAULT '',
    confidence      REAL NOT NULL DEFAULT 0.8,
    explored        INTEGER NOT NULL DEFAULT 0,      -- 0=未探索, 1=已探索
    "order"         INTEGER DEFAULT NULL             -- 列表项排序序号
);

CREATE INDEX IF NOT EXISTS idx_elements_screen ON elements(screen_id);
CREATE INDEX IF NOT EXISTS idx_elements_explored ON elements(explored);

-- 元素名称全文搜索索引
CREATE VIRTUAL TABLE IF NOT EXISTS elements_fts USING fts5(
    element_id,
    name,
    description,
    content=elements,
    content_rowid=rowid
);

-- ============================================================
-- Shortcuts 操作模板表
-- ============================================================
CREATE TABLE IF NOT EXISTS shortcuts (
    shortcut_id     TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT DEFAULT '',
    target_screen   TEXT DEFAULT NULL,               -- 目标界面
    final_steps_json TEXT NOT NULL DEFAULT '[]',     -- 最终操作步骤
    preconditions   TEXT DEFAULT '',                 -- 前置条件描述
    confidence      REAL NOT NULL DEFAULT 0.8,
    success_count   INTEGER NOT NULL DEFAULT 0,
    fail_count      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS shortcuts_fts USING fts5(
    shortcut_id,
    name,
    description,
    content=shortcuts,
    content_rowid=rowid
);

-- ============================================================
-- Tips 经验教训表
-- ============================================================
CREATE TABLE IF NOT EXISTS tips (
    tip_id          TEXT PRIMARY KEY,
    content         TEXT NOT NULL,
    source          TEXT DEFAULT '',                 -- 来源（teaching/pro_review/user）
    related_screens TEXT DEFAULT '[]',               -- 相关界面ID列表
    confidence      REAL NOT NULL DEFAULT 0.8,
    use_count       INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS tips_fts USING fts5(
    tip_id,
    content,
    content=tips,
    content_rowid=rowid
);

-- ============================================================
-- Core Memory 常驻记忆表
-- ============================================================
CREATE TABLE IF NOT EXISTS core_memory (
    block_name      TEXT PRIMARY KEY,                -- game_state|current_plan|user_prefs|agent_persona
    content         TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);

-- ============================================================
-- 调度任务持久化表（APScheduler 使用）
-- ============================================================
CREATE TABLE IF NOT EXISTS scheduled_jobs (
    job_id          TEXT PRIMARY KEY,
    job_type        TEXT NOT NULL,                   -- one_time|interval|cron
    schedule_expr   TEXT NOT NULL,                   -- cron表达式或间隔描述
    task_description TEXT NOT NULL,
    priority        INTEGER NOT NULL DEFAULT 5,
    enabled         INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    last_run        TEXT DEFAULT NULL,
    next_run        TEXT DEFAULT NULL
);
```

---

## 4. ChromaDB 索引策略

### 4.1 Collection 设计

| Collection 名称 | 用途 | 文档内容 | 元数据 |
|-----------------|------|---------|--------|
| `screen_elements` | 屏幕和元素语义搜索 | Screen.name + Screen.description + 所有 Element.name 拼接 | `{screen_id, element_count, confidence}` |
| `shortcuts` | 操作模板语义搜索 | Shortcut.name + Shortcut.description | `{shortcut_id, target_screen, confidence}` |
| `tips` | 经验教训语义搜索 | Tip.content | `{tip_id, source, confidence}` |
| `archival_knowledge` | 归档知识搜索 | 用户导入的攻略、数据等 | `{source, category, imported_at}` |

### 4.2 Embedding 策略

```python
# 嵌入模型选择（按优先级）
embedding_options = [
    "text-embedding-3-small",      # OpenAI，精度高
    "bge-small-zh-v1.5",           # 本地部署，中文优化
    "chromadb-default",             # ChromaDB 内置，最简单
]

# 文档构造示例
def build_screen_document(screen: Screen) -> str:
    """将 Screen 转化为可嵌入的文本文档"""
    elements_text = ", ".join([e.name for e in screen.elements])
    return f"界面: {screen.name}. {screen.description}. 元素: {elements_text}"

# 索引时机
# - 新 Screen 注册时：立即添加到 screen_elements collection
# - Screen 元素更新时：删除旧文档 + 添加新文档
# - Shortcut/Tip 创建/更新时：同步更新对应 collection
```

### 4.3 搜索流程

```
用户查询 "造船"
  → 同时查询 SQLite FTS5（关键词匹配）
  → 同时查询 ChromaDB screen_elements（语义匹配）
  → 合并去重
  → 按相关度排序返回

双策略设计（借鉴 Agent+P 的 Node Selector）：
  策略1（快速）：SQLite FTS5 全文搜索 → 零VLM调用
  策略2（语义）：ChromaDB 向量搜索 → 零VLM调用
  策略3（兜底）：多个候选时交给 VLM 选择 → 少量token
```

---

## 5. 查询接口约定

### 5.1 核心查询函数

```python
# ---- 图谱查询 ----

def search_screens(keywords: str, limit: int = 5) -> List[ScreenSummary]:
    """搜索界面节点（FTS5 + ChromaDB 联合）

    Args:
        keywords: 搜索关键词，如 "舰船管理" 或 "造船"
        limit: 返回结果数量上限

    Returns:
        匹配的界面摘要列表，包含 screen_id, name, elements概要, 出边列表
    """

def search_elements(keywords: str, limit: int = 10) -> List[ElementInfo]:
    """跨界面搜索元素

    Args:
        keywords: 元素名称关键词
        limit: 返回结果数量上限

    Returns:
        匹配的元素列表，包含 element_id, name, screen_id, coordinates, confidence
    """

def get_screen(screen_id: str) -> Optional[Screen]:
    """获取界面完整信息

    Returns:
        完整的 Screen 对象（含所有元素和数据槽位），或 None
    """

def get_edges_from(screen_id: str) -> List[Edge]:
    """获取从指定界面出发的所有边

    Returns:
        所有出边列表，按 confidence 降序排列
    """

def get_edges_to(screen_id: str) -> List[Edge]:
    """获取到达指定界面的所有边

    Returns:
        所有入边列表
    """

def find_path(from_screen: str, to_screen: str) -> Optional[List[Edge]]:
    """BFS寻找两个界面之间的最短路径

    Args:
        from_screen: 起点 screen_id
        to_screen: 终点 screen_id

    Returns:
        Edge 序列（即导航路径），或 None（无路径）

    Note:
        只返回 confidence > 0.5 的边构成的路径
        优先选择 confidence 高的边
    """

# ---- 图谱写入 ----

def register_screen(screen: Screen) -> str:
    """注册新界面节点

    Returns:
        screen_id

    Side effects:
        - 写入 SQLite screens 表
        - 写入 elements 表（如使用独立表）
        - 更新 ChromaDB screen_elements collection
        - 保存参考截图
    """

def register_edge(edge: Edge) -> str:
    """注册新的界面跳转关系

    Returns:
        edge_id
    """

def update_edge_stats(edge_id: str, success: bool) -> None:
    """更新边的使用统计

    Args:
        edge_id: 边ID
        success: 本次使用是否成功

    Side effects:
        - use_count += 1
        - success_count 或 fail_count += 1
        - 重新计算 confidence
        - 更新 last_used
    """

# ---- 知识库查询 ----

def search_shortcuts(keywords: str, limit: int = 5) -> List[Shortcut]:
    """搜索操作模板（FTS5 + ChromaDB）"""

def search_tips(keywords: str, limit: int = 5) -> List[Tip]:
    """搜索经验教训（FTS5 + ChromaDB）"""

def save_shortcut(shortcut: Shortcut) -> str:
    """保存新的操作模板"""

def update_shortcut(shortcut_id: str, updates: dict) -> None:
    """更新已有操作模板"""

def save_tip(tip: Tip) -> str:
    """保存新的经验教训"""

# ---- 记忆操作 ----

def get_core_memory() -> Dict[str, str]:
    """获取所有 Core Memory blocks"""

def update_core_memory(block_name: str, content: str) -> None:
    """更新指定 Core Memory block"""

def search_archival(query: str, limit: int = 5) -> List[str]:
    """搜索归档知识（ChromaDB 语义搜索）"""
```

### 5.2 VLM Tool Call 返回格式

为控制 token 量，返回给 VLM 的格式要精简：

```json
{
  "_comment": "search_ui_graph 返回示例（Phase 2 重构后格式）",
  "current_screen": {"screen_id": "base_main", "name": "基地主界面"},
  "target": {"screen_id": "ship_prod", "name": "战舰生产列表"},
  "path_to_target": [
    {"tap": [52, 910], "expect": "base_main_inner"},
    {"tap": [998, 304], "expect": "ship_prod"}
  ],
  "vlm_needed_at_target": true,
  "reason": "目标界面可滑动，目标元素无固定坐标"
}
```

---

## 6. 图谱更新三策略

借鉴 Agent+P 的运行时动态更新机制，VLM-Pilot 的图谱通过以下三种策略持续演进。

### 6.1 新屏幕发现

**触发条件**：VLM 到达一个图谱中不存在的界面。

```
触发场景：
  - 任务执行中走到新界面（模块C，v3.1的"边干活边建图"）
  - 后台探索发现新界面（模块B）
  - 教学过程中用户引导到新界面（模块D）

处理流程：
  1. Lite 截图 → 识别界面名称和所有可交互元素（含坐标）
  2. Lite 识别界面上的动态数据类型
  3. tool call: register_screen({
       name: "VLM给的界面名",
       elements: [{name, type, x, y}, ...],
       visible_data: [{name, data_type, region}, ...]
     })
  4. tool call: register_edge({
       from_screen: 来源界面,
       to_screen: 新界面,
       action: "点击XXX",
       coordinates: {x, y}
     })
  5. 保存参考截图到 data/graph_screenshots/
  6. 更新 ChromaDB 索引

成本：已包含在正常 VLM 调用中，零额外 token
```

### 6.2 已知屏幕元素变化

**触发条件**：VLM 到达已知界面，但发现元素坐标或内容与记录不同。

```
触发场景：
  - 慢速导航模式中 Mini 检测到坐标偏差
  - 应用更新后界面布局微调
  - 某些界面元素位置随状态变化

处理流程：
  1. Mini/Lite 对比截图与图谱记录的元素列表
  2. 检测到差异类型：
     ├─ 坐标偏移（元素还在，位置变了）
     │   → 更新该元素的 x, y 坐标
     │   → 更新相关 Edge 的 coordinates
     │   → confidence 适度下调（0.05）
     │
     ├─ 新增元素（图谱中没有的元素出现了）
     │   → 添加新 Element 记录
     │   → 标记 explored = false
     │
     └─ 元素消失（图谱中有但截图中看不到）
         → 不立即删除，标记 confidence *= 0.5
         → 连续 3 次确认消失 → 软删除

注意：元素变化只在导航失败的慢速模式或 Pro 审查时处理，
     正常执行不做逐元素对比（节省 token）
```

### 6.3 边权重/置信度更新

**触发条件**：每次使用边（无论成功失败）后自动更新。

```
自动更新（B类，零VLM）：
  每次导航使用某条边后：
    edge.use_count += 1
    if 成功到达预期界面:
      edge.success_count += 1
    else:
      edge.fail_count += 1
    edge.confidence = recalculate(edge)
    edge.last_used = now()

置信度衰减：
  Maintenance 定期扫描：
    超过 30 天未使用的边：confidence *= 0.95
    超过 90 天未使用的边：confidence *= 0.85

Pro 审查（每周）：
  收集 confidence < 0.7 的边和节点
  Pro 分析：
    ├─ 需要重新验证 → 加入探索队列
    ├─ 可以淘汰 → 软删除
    └─ 数据异常 → 标记待人工确认

借鉴 Agent+P 的图谱学习策略：
  - 更新边：已有边的操作信息变化 → 更新 coordinates 和 trigger_element
  - 添加边：已知界面间发现新的跳转路径 → 添加新 Edge
  - 添加节点：发现全新界面 → 添加 Screen + Edge
```

---

## 附录：数据量估算

| 数据 | 典型规模 | SQLite 大小 |
|------|---------|------------|
| Screen 节点 | 50-200 个 | < 1MB |
| Edge 边 | 100-500 条 | < 1MB |
| Element 元素 | 500-2000 个 | < 2MB |
| Shortcuts | 50-200 个 | < 1MB |
| Tips | 100-500 条 | < 1MB |
| Core Memory | 4 个 block | < 1KB |
| **SQLite 总计** | | **< 10MB** |
| ChromaDB 索引 | 1000-3000 文档 | < 50MB |
| 参考截图 | 50-200 张 | < 20MB |
