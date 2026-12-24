"""List and render a server's prompts through tools, for clients that only support tools."""

# No "from __future__ import annotations": get_prompt's annotations use a local variable.
import json
from collections.abc import Sequence
from typing import Annotated, Any, Literal, NotRequired

from mcp.server.mcpserver import MCPServer
from mcp.types import InputRequiredResult, PromptMessage, ToolAnnotations
from pydantic import Field
from typing_extensions import TypedDict


class PromptInfo(TypedDict):
    name: str
    title: str | None
    description: str | None


class PromptListResult(TypedDict):
    ok: Literal[True]
    prompts: list[PromptInfo]
    count: int


class RenderedMessage(TypedDict):
    role: str
    content: dict[str, Any]


class PromptError(TypedDict):
    error_code: str
    message: str
    suggestion: NotRequired[str]


# One type for both outcomes: a union would nest the result under "result".
class PromptResult(TypedDict):
    ok: bool
    name: NotRequired[str]
    messages: NotRequired[list[RenderedMessage]]
    message_count: NotRequired[int]
    error: NotRequired[PromptError]


def render_messages(messages: Sequence[PromptMessage]) -> list[RenderedMessage]:
    return [{"role": message.role, "content": message.content.model_dump(mode="json")} for message in messages]


def install_prompt_tools(mcp: MCPServer, *, domain: str) -> None:
    """Add ``<domain>_list_prompts`` and ``<domain>_get_prompt``."""

    async def list_prompts() -> PromptListResult:
        prompts = await mcp.list_prompts()
        return {
            "ok": True,
            "prompts": [{"name": prompt.name, "title": prompt.title, "description": prompt.description} for prompt in prompts],
            "count": len(prompts),
        }

    async def get_prompt(
        name: Annotated[str, Field(description=f"Prompt name from {domain}_list_prompts.")],
        arguments_json: Annotated[
            str | None, Field(description="Prompt arguments as a JSON object string; omit when the prompt takes none.")
        ] = None,
    ) -> PromptResult:
        prompt = await mcp.get_prompt(name, json.loads(arguments_json) if arguments_json else None)
        if isinstance(prompt, InputRequiredResult):
            message = f"Prompt '{name}' needs client input before it can render."
            return {"ok": False, "name": name, "error": {"error_code": "PROMPT_INPUT_REQUIRED", "message": message}}
        return {"ok": True, "name": name, "messages": render_messages(prompt.messages), "message_count": len(prompt.messages)}

    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    mcp.add_tool(
        list_prompts,
        name=f"{domain}_list_prompts",
        title=f"{domain.title()} List Prompts",
        description="Fallback prompt discovery tool for tool-only MCP clients.",
        annotations=annotations,
        structured_output=True,
    )
    mcp.add_tool(
        get_prompt,
        name=f"{domain}_get_prompt",
        title=f"{domain.title()} Get Prompt",
        description="Fallback prompt rendering tool for tool-only MCP clients.",
        annotations=annotations,
        structured_output=True,
    )
