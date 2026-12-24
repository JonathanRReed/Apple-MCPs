from __future__ import annotations

from collections.abc import Callable
from functools import cached_property
from typing import Any

from mcp.server.mcpserver.tools import Tool


class LazyTool:
    """Stands in for the SDK's ``Tool``, which it builds only when something needs it.

    Building one creates pydantic models and two JSON schemas, and doing that for every tool took
    half of the startup time. ``recorded`` holds the two schemas, so listing the tool builds nothing.
    Without it the first listing builds the tool. Calls always check arguments and results with
    the built tool.
    """

    def __init__(self, fn: Callable[..., Any], recorded: list[Any] | None = None, **options: Any) -> None:
        self.fn = fn
        self.name: str = options["name"]
        self.title = options.get("title")
        self.description: str = options.get("description") or fn.__doc__ or ""
        self.annotations = options.get("annotations")
        self.icons = options.get("icons")
        self.meta = options.get("meta")
        # A tool with the same arguments, whose argument descriptions this one uses.
        self.described_by: LazyTool | None = None
        self._recorded = recorded
        self._options = options

    @cached_property
    def built(self) -> Tool:
        tool = Tool.from_function(self.fn, **self._options)
        if self.described_by is not None:
            described = self.described_by.built.parameters["properties"]
            for name, schema in tool.parameters["properties"].items():
                if description := described.get(name, {}).get("description"):
                    schema["description"] = description
        return tool

    @property
    def parameters(self) -> dict[str, Any]:
        return self._recorded[0] if self._recorded else self.built.parameters

    @property
    def output_schema(self) -> dict[str, Any] | None:
        return self._recorded[1] if self._recorded else self.built.output_schema

    def __getattr__(self, name: str) -> Any:
        if name == "built":  # building failed with an AttributeError; do not try again forever
            raise AttributeError(f"Could not build the tool {self.name}")
        return getattr(self.built, name)
