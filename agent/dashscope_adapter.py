"""DashScope Chat Completions adapter (OpenAI SDK).

DashScope 不支持 Responses API（404），但其 OpenAI 兼容端点的
Chat Completions API 已修复 FC 协议：role:"tool" + tool_call_id 正常工作。

本模块将 Responses API 格式转换为 Chat Completions 格式。
所有函数为纯格式转换 + API 调用，不含业务逻辑。
"""

import asyncio
import json

from agent.vlm_client import VLMResponse, ToolCall, TokenUsage

RETRY_BACKOFFS = [5, 15, 30, 45, 60]


def to_chat_messages(input_messages: list) -> list:
    """Responses API input → Chat Completions messages.

    Conversions:
      input_text  → text
      input_image → image_url (nested url)
    """
    chat_messages = []
    for msg in input_messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")

        if isinstance(content, str):
            chat_messages.append({"role": role, "content": content})
        elif isinstance(content, list):
            converted = []
            for item in content:
                t = item.get("type", "")
                if t == "input_text":
                    converted.append({"type": "text", "text": item["text"]})
                elif t == "input_image":
                    converted.append({
                        "type": "image_url",
                        "image_url": {"url": item["image_url"]},
                    })
                else:
                    converted.append(item)
            chat_messages.append({"role": role, "content": converted})
        else:
            chat_messages.append({"role": role, "content": str(content)})

    return chat_messages


def to_chat_tools(flat_tools: list) -> list | None:
    """Flat tool defs → Chat Completions nested format.

    Flat:   {"type":"function","name":"...","parameters":{...}}
    Nested: {"type":"function","function":{"name":"...","parameters":{...}}}
    """
    if not flat_tools:
        return None

    result = []
    for tool in flat_tools:
        if "function" in tool:
            result.append(tool)  # already nested
        else:
            result.append({
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "parameters": tool.get("parameters", {}),
                },
            })
    return result


async def call_api(
    model: str,
    messages: list,
    client,
    tools: list = None,
    thinking_params: dict = None,
    max_retries: int = 3,
    tool_choice: str = "auto",
):
    """Single Chat Completions API call with retry on 429."""
    kwargs = {"model": model, "messages": messages}
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = tool_choice
    if thinking_params:
        kwargs["extra_body"] = thinking_params

    last_error = None
    for attempt in range(max_retries):
        try:
            return await client.chat.completions.create(**kwargs)
        except Exception as e:
            error_str = str(e)
            last_error = error_str
            if "429" in error_str or "TooManyRequests" in error_str:
                backoff = RETRY_BACKOFFS[min(attempt, len(RETRY_BACKOFFS) - 1)]
                print(f"[DashScope] Rate limited, waiting {backoff}s ({attempt + 1}/{max_retries})...")
                await asyncio.sleep(backoff)
            elif "400" in error_str or "InvalidParameter" in error_str:
                print(f"[DashScope] Client error: {error_str[:300]}")
                return None
            else:
                backoff = RETRY_BACKOFFS[min(attempt, len(RETRY_BACKOFFS) - 1)]
                print(f"[DashScope] Error: {error_str[:300]}, retrying in {backoff}s...")
                await asyncio.sleep(backoff)

    print(f"[DashScope] All retries failed: {last_error}")
    return None


def parse_response(response) -> VLMResponse:
    """Chat Completions response → VLMResponse."""
    if response is None:
        return VLMResponse(error="API call failed")

    choices = getattr(response, "choices", None)
    if not choices:
        return VLMResponse(error="No choices in response")

    message = choices[0].message
    text = message.content or ""
    tool_calls = []

    if message.tool_calls:
        for tc in message.tool_calls:
            args_str = (
                tc.function.arguments
                if isinstance(tc.function.arguments, str)
                else json.dumps(tc.function.arguments)
            )
            try:
                args = json.loads(args_str)
            except (json.JSONDecodeError, TypeError):
                args = {"_raw": args_str}
            tool_calls.append(ToolCall(
                id=tc.id or "",
                name=tc.function.name,
                arguments=args,
            ))

    usage_obj = getattr(response, "usage", None)
    usage = TokenUsage(
        input_tokens=getattr(usage_obj, "prompt_tokens", 0) if usage_obj else 0,
        output_tokens=getattr(usage_obj, "completion_tokens", 0) if usage_obj else 0,
        total_tokens=getattr(usage_obj, "total_tokens", 0) if usage_obj else 0,
    )

    return VLMResponse(
        text=text,
        tool_calls=tool_calls,
        usage=usage,
        response_id=getattr(response, "id", None),
    )


def append_fc_round(messages: list, raw_response, fc_results: list) -> list:
    """Append assistant tool_calls + tool results to message history.

    Uses role:"tool" + tool_call_id (DashScope now supports this correctly).
    """
    messages = list(messages)  # shallow copy

    # Append assistant message with tool_calls
    assistant_msg = raw_response.choices[0].message
    assistant_entry = {
        "role": "assistant",
        "content": assistant_msg.content or "",
    }
    if assistant_msg.tool_calls:
        assistant_entry["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments,
                },
            }
            for tc in assistant_msg.tool_calls
        ]
    messages.append(assistant_entry)

    # Append tool results (role:"tool" + tool_call_id — now works on DashScope)
    for result in fc_results:
        messages.append({
            "role": "tool",
            "tool_call_id": result["call_id"],
            "content": result["output"],
        })

    return messages
