"""VLM Client - role-based multi-provider interface using OpenAI-compatible Responses API."""

import asyncio
import base64
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml
from openai import AsyncOpenAI

from tools.tool_registry import ToolRegistry

# Regex for parsing <point> and <bbox> tags from model output
_POINT_RE = re.compile(r"<point>\s*(\d+)\s*[,\s]\s*(\d+)\s*</point>")
_BBOX_RE = re.compile(r"<bbox>\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*</bbox>")

# Role names
ROLES = ("planner", "thinker", "verifier")



@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


@dataclass
class VLMResponse:
    text: str = ""
    tool_calls: list = field(default_factory=list)  # List[ToolCall]
    usage: TokenUsage = field(default_factory=TokenUsage)
    response_id: Optional[str] = None  # For multi-turn via previous_response_id
    error: Optional[str] = None
    fc_rounds: int = 0
    fc_times: list = field(default_factory=list)  # Per-round time in seconds


def norm_to_pixel(nx: int, ny: int, screen_w: int, screen_h: int) -> tuple[int, int]:
    """Convert 0-999 normalized coordinates to pixel coordinates."""
    if nx > 999 or ny > 999:
        # Already pixel coordinates, just clamp
        return max(0, min(nx, screen_w - 1)), max(0, min(ny, screen_h - 1))
    px = int(nx / 999 * screen_w)
    py = int(ny / 999 * screen_h)
    return max(0, min(px, screen_w - 1)), max(0, min(py, screen_h - 1))


def parse_points(text: str) -> list[tuple[int, int]]:
    """Extract all <point>x y</point> coordinates from text."""
    return [(int(m.group(1)), int(m.group(2))) for m in _POINT_RE.finditer(text)]


def parse_bboxes(text: str) -> list[tuple[int, int, int, int]]:
    """Extract all <bbox>x1 y1 x2 y2</bbox> from text."""
    return [(int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
            for m in _BBOX_RE.finditer(text)]


def _load_model_card(card_name: str, models_dir: Path) -> dict:
    """Load a model card yaml from config/models/."""
    card_path = models_dir / f"{card_name}.yaml"
    if not card_path.exists():
        raise FileNotFoundError(f"Model card not found: {card_path}")
    with open(card_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


class VLMClient:
    """VLM client with role-based routing to multiple providers."""

    MAX_FC_ROUNDS = 10
    RETRY_BACKOFFS = [5, 15, 30, 45, 60]  # seconds for 429 retries

    def __init__(self, config: dict, tool_registry: ToolRegistry = None):
        vlm_cfg = config.get("vlm", {})
        self.max_retries: int = vlm_cfg.get("max_retries", 3)
        self.timeout: int = vlm_cfg.get("timeout", 30)
        self.tool_registry = tool_registry
        self.features: dict = config.get("features", {})

        # Locate model cards directory
        project_root = config.get("_project_root", str(Path(__file__).parent.parent))
        models_dir = Path(project_root) / "config" / "models"

        # Load providers
        providers = vlm_cfg.get("providers", {})

        # Build per-role config: {role -> {model, client, thinking, thinking_params}}
        self._roles: dict[str, dict] = {}
        for role in ROLES:
            card_name = vlm_cfg.get(role)
            if not card_name:
                continue

            card = _load_model_card(card_name, models_dir)
            provider_name = card.get("provider", "ark")
            provider = providers.get(provider_name, {})

            self._roles[role] = {
                "model": card.get("model_id", ""),
                "thinking": card.get("thinking", True),
                "thinking_params": card.get("thinking_params", {}),
                "provider": provider_name,
                "client": AsyncOpenAI(
                    api_key=provider.get("api_key", ""),
                    base_url=str(provider.get("api_base", "")).rstrip("/"),
                    timeout=self.timeout,
                ),
            }

    def _resolve_role(self, model_level: str) -> str:
        """Resolve a model_level to a canonical role name."""
        return model_level

    def _encode_screenshot(self, screenshot_path: str) -> tuple[str, str]:
        """Encode screenshot to base64. Returns (base64_data, mime_type).

        When screenshot_compression is enabled, resizes and converts to JPEG.
        """
        if self.features.get("screenshot_compression"):
            from io import BytesIO
            from PIL import Image

            img = Image.open(screenshot_path)
            max_width = self.features.get("screenshot_max_width", 720)
            if img.width > max_width:
                ratio = max_width / img.width
                new_h = int(img.height * ratio)
                img = img.resize((max_width, new_h), Image.LANCZOS)
            # Convert to RGB (JPEG doesn't support alpha)
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            buf = BytesIO()
            quality = self.features.get("screenshot_quality", 60)
            img.save(buf, format="JPEG", quality=quality)
            b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
            return b64, "image/jpeg"

        with open(screenshot_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
        return b64, "image/png"

    async def _call_once(
        self,
        model: str,
        input_messages: list,
        client: AsyncOpenAI,
        tools: list = None,
        thinking_params: dict = None,
        previous_response_id: str = None,
    ):
        """Single API call with retry on 429."""
        kwargs: dict[str, Any] = {
            "model": model,
            "input": input_messages,
        }
        if tools:
            kwargs["tools"] = tools
        if previous_response_id:
            kwargs["previous_response_id"] = previous_response_id

        if thinking_params:
            kwargs["extra_body"] = thinking_params

        last_error = None
        for attempt in range(self.max_retries):
            try:
                response = await client.responses.create(**kwargs)
                return response
            except Exception as e:
                error_str = str(e)
                last_error = error_str
                # Check for rate limit (429)
                if "429" in error_str or "TooManyRequests" in error_str or "BurstTooFast" in error_str:
                    backoff = self.RETRY_BACKOFFS[min(attempt, len(self.RETRY_BACKOFFS) - 1)]
                    print(f"[VLM] Rate limited, waiting {backoff}s ({attempt + 1}/{self.max_retries})...")
                    await asyncio.sleep(backoff)
                elif "400" in error_str or "InvalidParameter" in error_str:
                    # Client error, don't retry
                    print(f"[VLM] Client error: {error_str[:200]}")
                    return None
                else:
                    backoff = self.RETRY_BACKOFFS[min(attempt, len(self.RETRY_BACKOFFS) - 1)]
                    print(f"[VLM] Error: {error_str[:200]}, retrying in {backoff}s...")
                    await asyncio.sleep(backoff)

        print(f"[VLM] All retries failed: {last_error}")
        return None

    def _parse_response(self, response) -> VLMResponse:
        """Parse Responses API response object into VLMResponse."""
        if response is None:
            return VLMResponse(error="API call failed")

        text_parts = []
        tool_calls = []
        response_id = getattr(response, "id", None)

        for item in response.output:
            if item.type == "message":
                for content in item.content:
                    if content.type == "output_text":
                        text_parts.append(content.text)
            elif item.type == "function_call":
                args_str = item.arguments if isinstance(item.arguments, str) else json.dumps(item.arguments)
                try:
                    args = json.loads(args_str)
                except (json.JSONDecodeError, TypeError):
                    args = {"_raw": args_str}
                tool_calls.append(ToolCall(
                    id=item.call_id or item.id or "",
                    name=item.name,
                    arguments=args,
                ))

        usage_obj = getattr(response, "usage", None)
        usage = TokenUsage(
            input_tokens=getattr(usage_obj, "input_tokens", 0) if usage_obj else 0,
            output_tokens=getattr(usage_obj, "output_tokens", 0) if usage_obj else 0,
            total_tokens=getattr(usage_obj, "total_tokens", 0) if usage_obj else 0,
        )

        return VLMResponse(
            text="\n".join(text_parts),
            tool_calls=tool_calls,
            usage=usage,
            response_id=response_id,
        )

    async def call(
        self,
        model_level: str,
        messages: list,
        tools: list = None,
        screenshot: str = None,
        thinking: bool = None,
        previous_response_id: str = None,
        max_fc_rounds: int = None,
    ) -> VLMResponse:
        """Call VLM with automatic function calling loop.

        Args:
            model_level: Role name ("planner", "thinker", "verifier").
            messages: Input messages in Responses API format.
            tools: OpenAI-format tool definitions.
            screenshot: Path to screenshot file to embed.
            thinking: Whether to enable thinking mode. None = use model card default.
            previous_response_id: For multi-turn conversation continuity.
            max_fc_rounds: Max function calling rounds. None = use class default (10).

        Returns:
            VLMResponse with text, tool_calls, usage, and response_id.
        """
        # Resolve role and get config
        role = self._resolve_role(model_level)
        role_cfg = self._roles.get(role)
        if not role_cfg:
            return VLMResponse(error=f"Unknown role/model_level: {model_level}")

        model = role_cfg["model"]
        client = role_cfg["client"]

        # Resolve thinking: explicit param > model card default
        if thinking is None:
            thinking = role_cfg["thinking"]
        thinking_params = role_cfg["thinking_params"] if thinking else None

        # Auto-fetch tool definitions from registry
        if tools is None and self.tool_registry:
            tools = self.tool_registry.get_definitions(model_level)
            if not tools:
                tools = None

        # --- DashScope branch: use Chat Completions API ---
        provider = role_cfg.get("provider", "ark")
        if provider == "dashscope":
            return await self._call_dashscope(
                role_cfg, messages, tools, screenshot,
                thinking_params, max_fc_rounds,
            )

        # --- ARK branch: Responses API (below, unchanged) ---

        # Build input messages, inject screenshot if provided
        input_messages = []
        for msg in messages:
            msg_copy = {"role": msg["role"]}
            content = msg.get("content", "")

            if isinstance(content, str):
                content_list = [{"type": "input_text", "text": content}]
            elif isinstance(content, list):
                content_list = list(content)
            else:
                content_list = [{"type": "input_text", "text": str(content)}]

            msg_copy["content"] = content_list
            input_messages.append(msg_copy)

        # Inject screenshot into last user message
        if screenshot and Path(screenshot).exists():
            b64, mime = self._encode_screenshot(screenshot)
            for i in range(len(input_messages) - 1, -1, -1):
                if input_messages[i]["role"] == "user":
                    input_messages[i]["content"].insert(0, {
                        "type": "input_image",
                        "image_url": f"data:{mime};base64,{b64}",
                    })
                    break

        import time as _time
        total_usage = TokenUsage()
        all_tool_calls = []
        fc_times = []
        prev_id = previous_response_id

        fc_limit = max_fc_rounds if max_fc_rounds is not None else self.MAX_FC_ROUNDS
        for round_num in range(fc_limit):
            round_t0 = _time.time()
            response = await self._call_once(
                model, input_messages, client,
                tools=tools, thinking_params=thinking_params,
                previous_response_id=prev_id,
            )
            parsed = self._parse_response(response)
            api_time = _time.time() - round_t0

            if parsed.error:
                parsed.usage = total_usage
                parsed.tool_calls = all_tool_calls
                parsed.fc_times = fc_times
                return parsed

            # Accumulate usage
            total_usage.input_tokens += parsed.usage.input_tokens
            total_usage.output_tokens += parsed.usage.output_tokens
            total_usage.total_tokens += parsed.usage.total_tokens

            # No tool calls -> final response
            if not parsed.tool_calls:
                fc_times.append(api_time)
                parsed.usage = total_usage
                parsed.tool_calls = all_tool_calls
                parsed.fc_rounds = round_num
                parsed.fc_times = fc_times
                return parsed

            # Execute tool calls
            all_tool_calls.extend(parsed.tool_calls)
            prev_id = parsed.response_id

            # Build function call results for next round
            fc_results = []
            for tc in parsed.tool_calls:
                print(f"[VLM] FC round {round_num + 1}: {tc.name}({json.dumps(tc.arguments, ensure_ascii=False)[:100]})")
                if "_raw" in tc.arguments:
                    result = {"error": "Invalid JSON arguments. Please retry with valid JSON."}
                    print(f"[VLM] Skipped tool execution: malformed JSON args")
                else:
                    try:
                        if self.tool_registry:
                            result = await self.tool_registry.execute(tc.name, tc.arguments)
                        else:
                            result = {"error": "No tool registry configured"}
                    except Exception as e:
                        result = {"error": str(e)}

                result_str = json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result
                fc_results.append({
                    "type": "function_call_output",
                    "call_id": tc.id,
                    "output": result_str,
                })

            fc_times.append(_time.time() - round_t0)

            # Brief delay between FC rounds to avoid ARK RequestBurstTooFast (429)
            await asyncio.sleep(0.5)

            # For next round, input is the function results (with previous_response_id for context)
            input_messages = fc_results

        return VLMResponse(
            text="[Error] Max function calling rounds exceeded",
            tool_calls=all_tool_calls,
            usage=total_usage,
            error="Max FC rounds exceeded",
        )

    async def _call_dashscope(
        self, role_cfg, messages, tools, screenshot,
        thinking_params, max_fc_rounds,
    ) -> VLMResponse:
        """DashScope path — Chat Completions API via OpenAI SDK.

        DashScope doesn't support Responses API (404), but its OpenAI-compatible
        Chat Completions endpoint now correctly handles role:"tool" + tool_call_id.
        """
        from agent import dashscope_adapter

        import time as _time
        model = role_cfg["model"]
        client = role_cfg["client"]

        # Build input messages (Responses API format, then convert)
        input_messages = []
        for msg in messages:
            msg_copy = {"role": msg["role"]}
            content = msg.get("content", "")
            if isinstance(content, str):
                content_list = [{"type": "input_text", "text": content}]
            elif isinstance(content, list):
                content_list = list(content)
            else:
                content_list = [{"type": "input_text", "text": str(content)}]
            msg_copy["content"] = content_list
            input_messages.append(msg_copy)

        # Inject screenshot
        if screenshot and Path(screenshot).exists():
            b64, mime = self._encode_screenshot(screenshot)
            for i in range(len(input_messages) - 1, -1, -1):
                if input_messages[i]["role"] == "user":
                    input_messages[i]["content"].insert(0, {
                        "type": "input_image",
                        "image_url": f"data:{mime};base64,{b64}",
                    })
                    break

        # Convert to Chat Completions format
        chat_messages = dashscope_adapter.to_chat_messages(input_messages)
        chat_tools = dashscope_adapter.to_chat_tools(tools)

        total_usage = TokenUsage()
        all_tool_calls = []
        fc_times = []
        last_tc_signature = None  # Track consecutive identical tool calls
        force_text_next = False

        fc_limit = max_fc_rounds if max_fc_rounds is not None else self.MAX_FC_ROUNDS
        for round_num in range(fc_limit):
            round_t0 = _time.time()
            response = await dashscope_adapter.call_api(
                model, chat_messages, client,
                tools=chat_tools, thinking_params=thinking_params,
                max_retries=self.max_retries,
                tool_choice="none" if force_text_next else "auto",
            )
            parsed = dashscope_adapter.parse_response(response)
            api_time = _time.time() - round_t0

            if parsed.error:
                parsed.usage = total_usage
                parsed.tool_calls = all_tool_calls
                parsed.fc_times = fc_times
                return parsed

            # Accumulate usage
            total_usage.input_tokens += parsed.usage.input_tokens
            total_usage.output_tokens += parsed.usage.output_tokens
            total_usage.total_tokens += parsed.usage.total_tokens

            # No tool calls -> final response
            if not parsed.tool_calls:
                fc_times.append(api_time)
                parsed.usage = total_usage
                parsed.tool_calls = all_tool_calls
                parsed.fc_rounds = round_num
                parsed.fc_times = fc_times
                return parsed

            # Execute tool calls
            all_tool_calls.extend(parsed.tool_calls)
            force_text_next = False  # Reset for this round's evaluation

            fc_results = []
            for tc in parsed.tool_calls:
                print(f"[VLM] FC round {round_num + 1}: {tc.name}({json.dumps(tc.arguments, ensure_ascii=False)[:100]})")

                # Detect consecutive identical tool calls (Qwen FC loop bug)
                tc_sig = f"{tc.name}:{json.dumps(tc.arguments, sort_keys=True)}"
                if tc_sig == last_tc_signature:
                    force_text_next = True
                    print(f"[DashScope] Consecutive identical tool call detected, will force text next round")
                last_tc_signature = tc_sig

                if "_raw" in tc.arguments:
                    result = {"error": "Invalid JSON arguments. Please retry with valid JSON."}
                    print(f"[VLM] Skipped tool execution: malformed JSON args")
                else:
                    try:
                        if self.tool_registry:
                            result = await self.tool_registry.execute(tc.name, tc.arguments)
                        else:
                            result = {"error": "No tool registry configured"}
                    except Exception as e:
                        result = {"error": str(e)}

                result_str = json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result
                fc_results.append({"name": tc.name, "call_id": tc.id, "output": result_str})

                # Tool rejection/error also triggers force text
                if isinstance(result, dict) and result.get("status") in ("rejected", "already_exists"):
                    force_text_next = True

            fc_times.append(_time.time() - round_t0)

            # Accumulate messages for next round
            chat_messages = dashscope_adapter.append_fc_round(
                chat_messages, response, fc_results,
            )

            # Force text next round via tool_choice="none"
            if force_text_next:
                print(f"[DashScope] Will use tool_choice=none next round")

            # Brief delay between FC rounds to avoid rate limiting
            await asyncio.sleep(0.5)

        return VLMResponse(
            text="[Error] Max function calling rounds exceeded",
            tool_calls=all_tool_calls,
            usage=total_usage,
            error="Max FC rounds exceeded",
        )

    async def close(self):
        """Close all underlying clients."""
        closed = set()
        for role_cfg in self._roles.values():
            client = role_cfg["client"]
            client_id = id(client)
            if client_id not in closed:
                await client.close()
                closed.add(client_id)
