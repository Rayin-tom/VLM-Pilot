"""Tool Registry - A/B/C class tool management for VLM function calling."""

from typing import Any, Callable, Optional


class ToolRegistry:
    """Registry for tools that VLM can invoke via function calling."""

    def __init__(self):
        self._tools: dict = {}  # name -> {schema, handler, description, allowed_models}
        self.context: dict = {}  # Runtime context injected by caller (e.g. feishu bot, chat_id)

    def register(
        self,
        name: str,
        schema: dict,
        handler: Callable,
        description: str = "",
        allowed_models: Optional[list] = None,
    ) -> None:
        """Register a tool.

        Args:
            name: Tool function name.
            schema: JSON Schema for parameters.
            handler: Async callable(params) -> result.
            description: Human-readable description.
            allowed_models: List of roles that can use this tool (e.g. ["planner", "thinker"]).
                           None means all models.
        """
        self._tools[name] = {
            "schema": schema,
            "handler": handler,
            "description": description,
            "allowed_models": allowed_models,
        }

    def get_definitions(self, model_level: str = None) -> list:
        """Get tool definitions in flat format (Responses API).

        Args:
            model_level: Filter by role ("planner", "verifier", "thinker"). None returns all.

        Returns:
            List of tool definitions in flat format:
            {"type":"function","name":"...","description":"...","parameters":{...}}
            DashScope nested format conversion is handled by dashscope_adapter.
        """
        definitions = []
        for name, tool in self._tools.items():
            # Filter by model level
            if model_level and tool["allowed_models"]:
                if model_level not in tool["allowed_models"]:
                    continue

            definitions.append({
                "type": "function",
                "name": name,
                "description": tool["description"],
                "parameters": tool["schema"],
            })
        return definitions

    async def execute(self, name: str, params: dict, model_level: str = None) -> Any:
        """Execute a registered tool by name.

        Args:
            name: Tool function name.
            params: Parameters dict.
            model_level: If provided, check permission before executing.

        Returns:
            Tool execution result.

        Raises:
            KeyError: If tool not found.
            PermissionError: If model_level not allowed.
        """
        if name not in self._tools:
            raise KeyError(f"Tool not found: {name}")

        tool = self._tools[name]

        # Permission check
        if model_level and tool["allowed_models"]:
            if model_level not in tool["allowed_models"]:
                raise PermissionError(
                    f"Tool '{name}' not allowed for model level '{model_level}'. "
                    f"Allowed: {tool['allowed_models']}"
                )

        return await tool["handler"](params, self.context)
