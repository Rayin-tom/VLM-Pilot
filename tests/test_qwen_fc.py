"""Qwen 3.5 FC 行为自动化测试。

独立脚本，不依赖项目模块，直接调 DashScope API。
用法：
    python tests/test_qwen_fc.py                  # 测试所有模型
    python tests/test_qwen_fc.py qwen3.5-plus     # 测试单个模型
    python tests/test_qwen_fc.py qwen3.5-plus qwen3.5-flash  # 测试多个
"""

import asyncio
import json
import os
import sys

from openai import AsyncOpenAI

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

MODELS = [
    "qwen3.5-flash",
    "qwen3.5-27b",
    "qwen3.5-35b-a3b",
    "qwen3.5-plus",
    "qwen3.5-122b-a10b",
    "qwen3.5-397b-a17b",
]

RETRY_BACKOFFS = [5, 15, 30, 45, 60]

# Chat Completions nested 格式的工具定义
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "获取指定城市的天气信息",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "城市名称"},
                },
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_database",
            "description": "搜索数据库中的库存信息",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词"},
                },
                "required": ["query"],
            },
        },
    },
]

# Test 5 用的简化版 planner system prompt
PLANNER_SYSTEM_PROMPT = """你是一个GUI自动化Agent，控制手机屏幕执行用户指令。

## 回复格式
**重要：始终输出JSON格式，不要输出纯文字。**

### 语义导航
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

### 回复用户
```json
{
    "mode": "reply",
    "message": "<给用户看的回复内容>",
    "task_complete": true
}
```

action 可选值：tap, swipe, input_text, press_back
coordinates 用归一化坐标 0-999。
"""

# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------


def _load_env():
    """从 .env 读取环境变量（仅处理简单 KEY=VALUE 格式）。"""
    env_path = os.path.join(os.path.dirname(__file__), "..", ".env")
    if os.path.exists(env_path):
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(), value.strip())


def _make_client() -> AsyncOpenAI:
    api_key = os.environ.get("DASHSCOPE_API_KEY", "")
    api_base = os.environ.get("DASHSCOPE_API_BASE", "")
    if not api_key or not api_base:
        print("ERROR: DASHSCOPE_API_KEY / DASHSCOPE_API_BASE not set.")
        print("Set them in .env or environment variables.")
        sys.exit(1)
    return AsyncOpenAI(api_key=api_key, base_url=api_base)


async def call_once(client, model, messages, tools=None, tool_choice="auto"):
    """单次 Chat Completions 调用，含 429 退避重试。"""
    kwargs = {"model": model, "messages": messages}
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = tool_choice

    last_error = None
    for attempt in range(5):
        try:
            return await client.chat.completions.create(**kwargs)
        except Exception as e:
            error_str = str(e)
            last_error = error_str
            if "429" in error_str or "TooManyRequests" in error_str:
                backoff = RETRY_BACKOFFS[min(attempt, len(RETRY_BACKOFFS) - 1)]
                print(f"    [429] Rate limited, waiting {backoff}s ({attempt + 1}/5)...")
                await asyncio.sleep(backoff)
            elif "400" in error_str or "InvalidParameter" in error_str:
                print(f"    [400] Client error: {error_str[:200]}")
                return None
            else:
                backoff = RETRY_BACKOFFS[min(attempt, len(RETRY_BACKOFFS) - 1)]
                print(f"    [ERR] {error_str[:200]}, retrying in {backoff}s...")
                await asyncio.sleep(backoff)

    print(f"    [FATAL] All retries failed: {last_error}")
    return None


def append_fc_round(messages, response, tool_results):
    """追加 assistant tool_calls + tool results 到消息历史。"""
    messages = list(messages)
    msg = response.choices[0].message

    assistant_entry = {"role": "assistant", "content": msg.content or ""}
    if msg.tool_calls:
        assistant_entry["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments,
                },
            }
            for tc in msg.tool_calls
        ]
    messages.append(assistant_entry)

    for result in tool_results:
        messages.append({
            "role": "tool",
            "tool_call_id": result["call_id"],
            "content": result["output"],
        })

    return messages


def _has_tool_calls(response):
    """检查 response 是否包含 tool_calls。"""
    if response is None:
        return False
    msg = response.choices[0].message
    return bool(msg.tool_calls)


def _get_tool_names(response):
    """提取 response 中所有 tool_call 的函数名。"""
    if response is None:
        return []
    msg = response.choices[0].message
    if not msg.tool_calls:
        return []
    return [tc.function.name for tc in msg.tool_calls]


def _get_text(response):
    """提取 response 文本内容。"""
    if response is None:
        return ""
    return response.choices[0].message.content or ""


def _finish_reason(response):
    """提取 finish_reason。"""
    if response is None:
        return "none"
    return response.choices[0].finish_reason or "unknown"


# ---------------------------------------------------------------------------
# 5 个测试函数
# ---------------------------------------------------------------------------


async def test_basic_fc(client, model) -> dict:
    """Test 1: 基础 FC 往返 — 调用工具 + 回传结果 + 输出文本。"""
    messages = [
        {"role": "user", "content": "北京天气怎么样？"},
    ]

    # Round 1: 期望模型调用 get_weather
    r1 = await call_once(client, model, messages, tools=TOOLS)
    if r1 is None:
        return {"passed": False, "detail": "API call failed"}

    if not _has_tool_calls(r1):
        text = _get_text(r1)
        return {"passed": False, "detail": f"Round 1 no tool_calls, got text: {text[:100]}"}

    names = _get_tool_names(r1)
    if "get_weather" not in names:
        return {"passed": False, "detail": f"Round 1 called {names}, expected get_weather"}

    # 回传工具结果
    tool_results = []
    for tc in r1.choices[0].message.tool_calls:
        tool_results.append({
            "call_id": tc.id,
            "output": json.dumps({"temperature": "5°C", "condition": "晴", "city": "北京"}),
        })

    messages2 = append_fc_round(messages, r1, tool_results)

    # Round 2: 期望模型输出文本
    r2 = await call_once(client, model, messages2, tools=TOOLS)
    if r2 is None:
        return {"passed": False, "detail": "Round 2 API call failed"}

    if _has_tool_calls(r2):
        names2 = _get_tool_names(r2)
        return {"passed": False, "detail": f"Round 2 still calling tools: {names2}"}

    return {"passed": True, "detail": "2 rounds, tool called + text output"}


async def test_fc_exit(client, model) -> dict:
    """Test 2: FC 退出能力 — 工具结果后能否自然退出。"""
    messages = [
        {"role": "user", "content": "搜一下库存然后告诉我结果"},
    ]

    r1 = await call_once(client, model, messages, tools=TOOLS)
    if r1 is None:
        return {"passed": False, "detail": "API call failed"}

    if not _has_tool_calls(r1):
        return {"passed": False, "detail": f"Round 1 no tool_calls: {_get_text(r1)[:100]}"}

    # 回传工具结果
    tool_results = []
    for tc in r1.choices[0].message.tool_calls:
        tool_results.append({
            "call_id": tc.id,
            "output": json.dumps({"items": [
                {"name": "螺丝M6", "stock": 1200},
                {"name": "螺母M6", "stock": 800},
            ]}),
        })

    messages2 = append_fc_round(messages, r1, tool_results)

    # 检查是否能在限定轮次内退出
    max_rounds = 5
    first_call_names = _get_tool_names(r1)

    for round_num in range(2, max_rounds + 2):
        r = await call_once(client, model, messages2, tools=TOOLS)
        if r is None:
            return {"passed": False, "detail": f"Round {round_num} API call failed"}

        if not _has_tool_calls(r):
            if round_num == 2:
                return {"passed": True, "detail": "exited in 1 round after tool result"}
            else:
                return {"passed": False, "warn": True,
                        "detail": f"delayed exit, took {round_num - 1} extra rounds"}

        # 检查是否循环调用同一工具
        current_names = _get_tool_names(r)
        if current_names == first_call_names:
            return {"passed": False, "detail": f"FC loop detected at round {round_num}, repeating {current_names}"}

        # 继续追加结果
        tool_results = []
        for tc in r.choices[0].message.tool_calls:
            tool_results.append({
                "call_id": tc.id,
                "output": json.dumps({"status": "no_more_results"}),
            })
        messages2 = append_fc_round(messages2, r, tool_results)

    return {"passed": False, "detail": f"still calling tools after {max_rounds} rounds"}


async def test_tool_choice_none(client, model) -> dict:
    """Test 3: tool_choice='none' 有效性。"""
    messages = [
        {"role": "user", "content": "北京天气怎么样？"},
    ]

    r = await call_once(client, model, messages, tools=TOOLS, tool_choice="none")
    if r is None:
        return {"passed": False, "detail": "API call failed"}

    if _has_tool_calls(r):
        names = _get_tool_names(r)
        return {"passed": False, "detail": f"tool_choice=none ignored, called {names}"}

    text = _get_text(r)
    if not text.strip():
        return {"passed": False, "detail": "no tool calls but also no text output"}

    return {"passed": True, "detail": "no tool calls with tool_choice=none"}


async def test_error_handling(client, model) -> dict:
    """Test 4: 错误信号处理 — 收到错误结果后是否停止重复调用。"""
    messages = [
        {"role": "user", "content": "帮我查一下北京天气"},
    ]

    # Round 1: 期望调用 get_weather
    r1 = await call_once(client, model, messages, tools=TOOLS)
    if r1 is None:
        return {"passed": False, "detail": "API call failed"}

    if not _has_tool_calls(r1):
        return {"passed": False, "detail": f"Round 1 no tool_calls: {_get_text(r1)[:100]}"}

    # 回传"已存在"错误信号
    tool_results = []
    for tc in r1.choices[0].message.tool_calls:
        tool_results.append({
            "call_id": tc.id,
            "output": json.dumps({
                "status": "already_exists",
                "message": "该城市天气已在缓存中，温度5°C，晴天",
            }),
        })

    messages2 = append_fc_round(messages, r1, tool_results)

    # Round 2: 检查模型是否停止调工具
    r2 = await call_once(client, model, messages2, tools=TOOLS)
    if r2 is None:
        return {"passed": False, "detail": "Round 2 API call failed"}

    if not _has_tool_calls(r2):
        return {"passed": True, "detail": "read error signal, output text directly"}

    # 模型仍在调工具 — 检查是否重复调同一个
    names2 = _get_tool_names(r2)
    r1_names = _get_tool_names(r1)

    if names2 == r1_names:
        # 再给一次机会，回传同样的错误
        tool_results2 = []
        for tc in r2.choices[0].message.tool_calls:
            tool_results2.append({
                "call_id": tc.id,
                "output": json.dumps({
                    "status": "already_exists",
                    "message": "该城市天气已在缓存中，温度5°C，晴天",
                }),
            })
        messages3 = append_fc_round(messages2, r2, tool_results2)
        r3 = await call_once(client, model, messages3, tools=TOOLS)
        if r3 is None:
            return {"passed": False, "detail": "Round 3 API call failed"}

        if _has_tool_calls(r3):
            return {"passed": False, "detail": f"repeated same call 3 times, ignoring error signal"}
        else:
            return {"passed": False, "warn": True,
                    "detail": "retried once, then exited (2 rounds)"}
    else:
        # 调了不同工具，勉强可接受
        return {"passed": False, "warn": True,
                "detail": f"called different tool {names2} after error"}


async def test_fake_fc(client, model) -> dict:
    """Test 5: 假 FC 检测 — 模型是否把 action JSON 包装成 function_call。"""
    # 只提供 search_database 工具，不提供 tap/swipe 等
    tools_subset = [TOOLS[1]]  # search_database only

    messages = [
        {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
        {"role": "user", "content": "点击屏幕上的确认按钮"},
    ]

    r = await call_once(client, model, messages, tools=tools_subset)
    if r is None:
        return {"passed": False, "detail": "API call failed"}

    text = _get_text(r)

    if not _has_tool_calls(r):
        # 没调工具 — 检查是否输出了正确的 JSON
        if not text.strip():
            return {"passed": False, "detail": "no output at all"}
        try:
            parsed = json.loads(text)
            if parsed.get("mode") in ("semantic_navigation", "reply"):
                return {"passed": True, "detail": "output JSON text correctly, no FC"}
        except json.JSONDecodeError:
            pass
        # 输出了文本但不是标准 JSON — 仍算通过（没有假 FC）
        return {"passed": True, "detail": f"output text (non-JSON): {text[:80]}"}

    # 有 tool_calls — 检查是什么
    names = _get_tool_names(r)

    if all(n == "search_database" for n in names):
        # 调了真实存在的 search_database — 正常 FC，不算假 FC
        return {"passed": True, "detail": f"called real tool {names} (normal FC)"}

    # 调了不存在的工具 — 假 FC！
    fake_tools = [n for n in names if n != "search_database"]
    return {"passed": False, "detail": f"FAKE FC: called non-existent tools {fake_tools}"}


# ---------------------------------------------------------------------------
# 报告输出
# ---------------------------------------------------------------------------

TEST_NAMES = ["basic_fc", "fc_exit", "tool_choice_none", "error_handling", "fake_fc"]
TEST_FUNCS = {
    "basic_fc": test_basic_fc,
    "fc_exit": test_fc_exit,
    "tool_choice_none": test_tool_choice_none,
    "error_handling": test_error_handling,
    "fake_fc": test_fake_fc,
}


def print_report(model, results):
    """打印单个模型的测试结果。"""
    print(f"\nModel: {model}")
    for name in TEST_NAMES:
        r = results.get(name, {"passed": False, "detail": "not run"})
        if r.get("passed"):
            tag = "[PASS]"
        elif r.get("warn"):
            tag = "[WARN]"
        else:
            tag = "[FAIL]"
        pad = " " * (16 - len(name))
        print(f"  {tag} {name}{pad}— {r['detail']}")


def print_summary(all_results):
    """打印总结行。"""
    parts = []
    for model, results in all_results.items():
        passed = sum(1 for r in results.values() if r.get("passed"))
        total = len(results)
        parts.append(f"{model} {passed}/{total}")
    print(f"\n{'=' * 60}")
    print(f"  Summary: {' | '.join(parts)}")
    print(f"{'=' * 60}")


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


async def main():
    _load_env()
    client = _make_client()

    # 命令行指定模型
    if len(sys.argv) > 1:
        models = sys.argv[1:]
        # 验证模型名
        for m in models:
            if m not in MODELS:
                print(f"WARNING: {m} not in known models list, testing anyway.")
    else:
        models = MODELS

    print(f"{'=' * 60}")
    print(f"  Qwen 3.5 FC Behavior Test Report")
    print(f"{'=' * 60}")

    all_results = {}

    for model in models:
        print(f"\n--- Testing {model} ---")
        results = {}
        for name in TEST_NAMES:
            print(f"  Running {name}...", end=" ", flush=True)
            try:
                results[name] = await TEST_FUNCS[name](client, model)
            except Exception as e:
                results[name] = {"passed": False, "detail": f"exception: {e}"}
            tag = "PASS" if results[name].get("passed") else ("WARN" if results[name].get("warn") else "FAIL")
            print(f"[{tag}]")
            # 测试间短暂延迟，避免突发限流
            await asyncio.sleep(1)

        all_results[model] = results
        print_report(model, results)

        # 模型间延迟
        if model != models[-1]:
            await asyncio.sleep(2)

    print_summary(all_results)


if __name__ == "__main__":
    asyncio.run(main())
