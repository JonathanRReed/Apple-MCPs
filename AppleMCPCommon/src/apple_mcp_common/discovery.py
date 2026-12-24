from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import chain, zip_longest
from typing import Annotated, Any, Literal, NotRequired, cast

from mcp import types
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field
from typing_extensions import TypedDict

STOPWORDS = {
    "a",
    "an",
    "and",
    "app",
    "apple",
    "by",
    "for",
    "from",
    "get",
    "in",
    "inside",
    "into",
    "list",
    "local",
    "macos",
    "of",
    "on",
    "or",
    "read",
    "return",
    "the",
    "through",
    "to",
    "use",
    "with",
}

# Words people type around a request. Verbs such as "read" and "list" stay: they pick a tool.
QUERY_FILLER = {
    "a", "about", "an", "and", "any", "at", "by", "can", "could", "do", "for", "from", "i", "in", "is", "it", "me",
    "my", "of", "on", "or", "please", "s", "some", "someone", "that", "the", "this", "to", "what", "whats", "with", "you",
}

# The word a request starts with -> the action words in the names of the tools that do it.
QUERY_ACTIONS: dict[str, set[str]] = {
    "add": {"create"},
    "check": {"get", "list", "search"},
    "find": {"search"},
    "read": {"get", "list", "search"},
    "remind": {"create"},
    "show": {"get", "list", "search"},
    "text": {"send"},
}

# Describing the arguments of every result would make each search half as long again.
DESCRIBED_RESULTS = 3

DOMAIN_ALIASES: dict[str, tuple[str, ...]] = {
    "calendar": ("calendar", "event", "events", "meeting", "meetings", "schedule"),
    "contacts": ("contact", "contacts", "person", "people", "recipient", "address-book"),
    "files": ("file", "files", "folder", "folders", "document", "documents", "finder", "icloud", "downloads"),
    "mail": ("mail", "email", "emails", "inbox", "thread"),
    "maps": ("maps", "place", "places", "route", "directions", "restaurant", "restaurants"),
    "messages": ("messages", "imessage", "sms", "text", "chat", "conversation"),
    "notes": ("note", "notes", "memo"),
    "reminders": ("reminder", "reminders", "task", "tasks", "todo"),
    "shortcuts": ("shortcut", "shortcuts", "automation", "workflow"),
    "system": ("system", "mac", "desktop", "clipboard", "battery", "focus", "settings"),
    "apple": ("apple", "assistant", "unified", "cross-app"),
}


class ToolMatch(TypedDict):
    name: str
    title: str
    description: str
    domain: str
    tags: list[str]
    risk_level: str
    argument_summary: list[str]
    score: float
    # "detail" and "full" mode
    usage_intent: NotRequired[str]
    aliases: NotRequired[list[str]]
    schema_ref: NotRequired[str]
    # "full" mode
    example_calls: NotRequired[list[dict[str, Any]]]
    read_only: NotRequired[bool]


class SearchToolsResult(TypedDict):
    ok: Literal[True]
    server: str
    domain: str
    query: str
    count: int
    results: list[ToolMatch]


class ToolInfoError(TypedDict):
    code: str
    message: str
    suggestions: list[str]
    suggestion: str


# One type for both outcomes: a union would nest the result under "result".
class ToolInfoResult(TypedDict):
    ok: bool
    error: NotRequired[ToolInfoError]
    name: NotRequired[str]
    title: NotRequired[str]
    description: NotRequired[str]
    domain: NotRequired[str]
    usage_intent: NotRequired[str]
    tags: NotRequired[list[str]]
    aliases: NotRequired[list[str]]
    risk_level: NotRequired[str]
    read_only: NotRequired[bool]
    argument_summary: NotRequired[list[str]]
    example_calls: NotRequired[list[dict[str, Any]]]
    schema_ref: NotRequired[str]
    input_schema: NotRequired[dict[str, Any]]
    output_schema: NotRequired[dict[str, Any] | None]


@dataclass(frozen=True)
class ToolSearchMetadata:
    aliases: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    usage_intent: str | None = None
    example_calls: tuple[dict[str, Any], ...] = ()
    always_visible: bool = False


@dataclass
class SearchFirstDiscovery:
    """Registers catalog-search helper tools and powers generated tool artifacts.

    Since MCP spec 2026-07-28, every tool is exposed through ``tools/list``
    (modern clients defer-load large tool surfaces themselves). ``search_tools``
    and ``get_tool_info`` remain as ordinary tools so context-constrained
    clients can still discover the catalog incrementally.
    """

    mcp: MCPServer
    server_name: str
    domain: str
    list_all_tools: Callable[[], Awaitable[list[types.Tool]]]
    metadata: Mapping[str, ToolSearchMetadata] = field(default_factory=dict)
    discovery_tool_names: tuple[str, str] = ("search_tools", "get_tool_info")

    def register(self) -> SearchFirstDiscovery:
        async def search_tools(
            query: Annotated[str, Field(description="Keywords describing the task, such as 'send text' or 'list events'.")],
            limit: Annotated[int, Field(description="Maximum number of matching tools to return.")] = 10,
            domain_tags: Annotated[
                list[str] | None, Field(description="Only return tools whose domain or tags include one of these, such as ['mail'].")
            ] = None,
            mode: Annotated[
                str, Field(description="Result detail: 'compact' (default) is enough to call a tool, 'detail' adds usage intent and aliases, 'full' adds examples.")
            ] = "compact",
        ) -> SearchToolsResult:
            catalog = await self.catalog_entries()
            results = self.search_catalog(query=query, catalog=catalog, limit=limit, domain_tags=domain_tags, mode=mode)
            return {
                "ok": True,
                "server": self.server_name,
                "domain": self.domain,
                "query": query,
                "count": len(results),
                "results": results,
            }

        async def get_tool_info(
            name: Annotated[str, Field(description="Exact tool name, as returned by search_tools.")],
            include_schema: Annotated[bool, Field(description="Include the tool's input and output JSON schemas.")] = True,
            include_examples: Annotated[bool, Field(description="Include example calls.")] = True,
        ) -> ToolInfoResult:
            catalog = await self.catalog_entries()
            tools_by_name = await self.tools_by_name()
            tool = tools_by_name.get(name)
            if tool is None:
                suggestions = self.search_catalog(query=name, catalog=catalog, limit=5, domain_tags=None, mode="compact")
                return {
                    "ok": False,
                    "error": {
                        "code": "UNKNOWN_TOOL",
                        "message": f"Unknown tool: {name}",
                        "suggestions": [item["name"] for item in suggestions],
                        "suggestion": "Use search_tools to find the right tool name.",
                    },
                }
            entry = next(item for item in catalog if item["name"] == name)
            payload = cast(ToolInfoResult, dict(entry))
            if include_schema:
                payload["input_schema"] = tool.input_schema
                payload["output_schema"] = tool.output_schema
            else:
                payload.pop("schema_ref", None)
            if not include_examples:
                payload.pop("example_calls", None)
            payload["ok"] = True
            return payload

        self.mcp.add_tool(
            search_tools,
            name=self.discovery_tool_names[0],
            title="Search Tools",
            description="Search this server's tool catalog by keyword, alias, or domain tag. The first results describe every argument; get_tool_info does it for any other tool.",
            annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        self.mcp.add_tool(
            get_tool_info,
            name=self.discovery_tool_names[1],
            title="Get Tool Info",
            description="Load the full schema, examples, and metadata for one tool from this server.",
            annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )

        return self

    async def tools_by_name(self) -> dict[str, types.Tool]:
        tools = await self.list_all_tools()
        tools_by_name: dict[str, types.Tool] = {}
        for tool in tools:
            tools_by_name.setdefault(tool.name, tool)
        return tools_by_name

    async def catalog_entries(self) -> list[dict[str, Any]]:
        tools = await self.list_all_tools()
        catalog: list[dict[str, Any]] = []
        for tool in tools:
            metadata = self.metadata.get(tool.name, ToolSearchMetadata())
            catalog.append(self._catalog_entry(tool, metadata))
        return catalog

    def search_catalog(
        self,
        *,
        query: str,
        catalog: Sequence[dict[str, Any]],
        limit: int,
        domain_tags: Sequence[str] | None,
        mode: str,
    ) -> list[ToolMatch]:
        domain_filters = {item.lower() for item in domain_tags or []}
        candidates = [
            entry
            for entry in catalog
            if entry["name"] not in self.discovery_tool_names
            and (not domain_filters or domain_filters.intersection({self.domain, entry["domain"], *entry["tags"]}))
        ]
        rankings = [self._rank(part, candidates) for part in self._requests(query.strip().lower())]
        described = max(DESCRIBED_RESULTS, len(rankings))
        # The best result of each request, then the second of each, and so on.
        in_turn: dict[str, tuple[float, dict[str, Any]]] = {}
        for item in chain.from_iterable(zip_longest(*rankings)):
            if item:
                in_turn.setdefault(item[1]["name"], item)
        results: list[ToolMatch] = []
        for position, (score, entry) in enumerate(list(in_turn.values())[: max(1, limit)]):
            shaped: ToolMatch = {
                "name": entry["name"],
                "title": entry["title"],
                "description": entry["description"],
                "domain": entry["domain"],
                "tags": [tag for tag in entry["tags"] if not {f"{tag}s", f"{tag}es"}.intersection(entry["tags"])],
                "risk_level": entry["risk_level"],
                "argument_summary": entry["argument_summary"] if position < described else [text.split(" - ")[0] for text in entry["argument_summary"]],
                "score": round(score, 2),
            }
            if mode in {"detail", "full"}:
                shaped["usage_intent"] = entry["usage_intent"]
                shaped["aliases"] = entry["aliases"]
                shaped["schema_ref"] = entry["schema_ref"]
            if mode == "full":
                shaped["example_calls"] = entry["example_calls"]
                shaped["read_only"] = entry["read_only"]
            results.append(shaped)
        return results

    def _requests(self, query: str) -> list[str]:
        """The parts of a query such as "events today, unread messages", if each names an app and they are not all the same."""
        parts = [part.strip() for part in re.split(r"[,;]|\band\b|\bor\b", query) if part.strip()]
        apps = [{app for app, words in DOMAIN_ALIASES.items() if {app, *words}.intersection(self._tokenize(part))} for part in parts]
        return parts if all(apps) and any(app != apps[0] for app in apps) else [query]

    def _rank(self, query: str, entries: Sequence[dict[str, Any]]) -> list[tuple[float, dict[str, Any]]]:
        all_tokens = self._tokenize(query)
        query_tokens = [token for token in all_tokens if token not in QUERY_FILLER] or all_tokens
        scored = [(self._score_entry(entry, query, query_tokens), entry) for entry in entries]
        return sorted(((score, entry) for score, entry in scored if score > 0 or not query), key=lambda item: (-item[0], item[1]["name"]))

    def _catalog_entry(self, tool: types.Tool, metadata: ToolSearchMetadata) -> dict[str, Any]:
        tags = self._tags_for_tool(tool, metadata)
        example_calls = list(metadata.example_calls) or [self._example_call(tool)]
        return {
            "name": tool.name,
            "title": tool.title or self._title_from_name(tool.name),
            "description": tool.description or "",
            "domain": self._tool_domain(tool.name),
            "usage_intent": metadata.usage_intent or self._usage_intent(tool),
            "tags": tags,
            "aliases": list(dict.fromkeys([*metadata.aliases, *self._aliases_for_tool(tool)])),
            "risk_level": self._risk_level(tool),
            "read_only": bool(getattr(tool.annotations, "read_only_hint", False)),
            "argument_summary": self._argument_summary(tool.input_schema),
            "example_calls": example_calls,
            "schema_ref": tool.name,
        }

    def _tool_domain(self, tool_name: str) -> str:
        prefix = tool_name.split("_", 1)[0]
        return prefix if prefix in DOMAIN_ALIASES else self.domain

    def _score_entry(self, entry: Mapping[str, Any], normalized_query: str, query_tokens: Sequence[str]) -> float:
        if not normalized_query:
            return 1.0 if entry["risk_level"] == "low" else 0.5
        exact_tags = set(entry.get("tags", []))
        exact_aliases = set(entry.get("aliases", []))
        name_tokens = set(self._tokenize(entry["name"].replace("_", " ")))
        haystacks = [
            entry["name"].lower(),
            (entry.get("title") or "").lower(),
            (entry.get("description") or "").lower(),
            " ".join(entry.get("aliases", [])).lower(),
            " ".join(entry.get("tags", [])).lower(),
            (entry.get("usage_intent") or "").lower(),
        ]
        score = 0.0
        if normalized_query == entry["name"].lower():
            score += 100
        if normalized_query in set(entry.get("aliases", [])):
            score += 80
        for haystack in haystacks:
            if normalized_query and normalized_query in haystack:
                score += 20
        for token in query_tokens:
            if token in exact_tags:
                score += 12
            if token in exact_aliases:
                score += 10
            if token in name_tokens:
                score += 8
            for haystack in haystacks:
                if token == entry["domain"]:
                    score += 8
                if token and re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", haystack):
                    score += 6
                elif token and token in haystack:
                    score += 2
        if not score:
            return 0.0  # The preferences below only order tools that match.
        score += self._tool_kind_bias(entry["name"], query_tokens)
        if entry["read_only"]:
            score += 0.25
        return score

    def _tool_kind_bias(self, tool_name: str, query_tokens: Sequence[str]) -> float:
        tokens = tool_name.split("_")
        query_token_set = set(query_tokens)
        if {"suggest", "suggestion", "autocomplete", "completion", "complete"}.intersection(query_token_set):
            suggestion_penalty = 0.0
        else:
            suggestion_penalty = -8.0 if "suggest" in tokens else 0.0
        if {"preview", "draft", "plan"}.intersection(query_token_set):
            preview_penalty = 0.0
        else:
            preview_penalty = -10.0 if "preview" in tokens else 0.0
        direct_action_bonus = 0.0
        if {"list", "get", "find", "search", "read", "create", "send", "run", "archive", "delete", "update", "write", "add"}.intersection(tokens):
            direct_action_bonus = 4.0
        if tokens[1:2] in (["list"], ["search"]):
            direct_action_bonus += 1.0  # needs no id, so it comes before a matching "get"
        health_penalty = -10.0 if tokens[-1] == "health" and "health" not in query_token_set else 0.0
        meant_action_bonus = 20.0 if QUERY_ACTIONS.get(query_tokens[0] if query_tokens else "", set()).intersection(tokens) else 0.0
        return suggestion_penalty + preview_penalty + health_penalty + direct_action_bonus + meant_action_bonus

    def _usage_intent(self, tool: types.Tool) -> str:
        description = (tool.description or "").strip()
        if description:
            return description
        return f"Use {tool.name} when the request matches the {self.domain} domain."

    def _risk_level(self, tool: types.Tool) -> str:
        annotations = tool.annotations
        if annotations and getattr(annotations, "destructive_hint", False):
            return "high"
        if annotations and getattr(annotations, "read_only_hint", False):
            return "low"
        return "medium"

    def _argument_summary(self, schema: Mapping[str, Any]) -> list[str]:
        properties = schema.get("properties", {}) if isinstance(schema, Mapping) else {}
        required = set(schema.get("required", [])) if isinstance(schema, Mapping) else set()
        summaries: list[str] = []
        for name, definition in properties.items():
            summary = f"{name}: {self._schema_type_name(definition)} ({'required' if name in required else 'optional'})"
            if values := self._allowed_values(definition):
                summary += f" one of {', '.join(map(json.dumps, values))}"
            if description := definition.get("description"):
                summary += f" - {description}"
            summaries.append(summary)
        return summaries

    def _allowed_values(self, definition: Mapping[str, Any]) -> list[Any]:
        # Optional enums render as anyOf [{enum}, {null}].
        options = [definition, *definition.get("anyOf", ())]
        return next((option["enum"] for option in options if isinstance(option, Mapping) and option.get("enum")), [])

    def _example_call(self, tool: types.Tool) -> dict[str, Any]:
        schema = tool.input_schema or {}
        properties = schema.get("properties", {}) if isinstance(schema, Mapping) else {}
        required = set(schema.get("required", [])) if isinstance(schema, Mapping) else set()
        arguments: dict[str, Any] = {}
        for name, definition in properties.items():
            if name in required or len(arguments) < 2:
                arguments[name] = self._example_value(name, definition)
        if tool.name == "system_get_device_info":
            arguments.clear()  # Demonstrate About This Mac without inventing a serial.
        if {"start_iso", "end_iso"} <= arguments.keys():
            arguments["start_iso"] = "2026-04-07T18:00:00Z"
            arguments["end_iso"] = "2026-04-07T19:00:00Z"
        return {"tool": tool.name, "arguments": arguments}

    def _example_value(self, name: str, definition: Mapping[str, Any]) -> Any:
        if values := self._allowed_values(definition):
            return values[0]
        schema_type = self._schema_type_name(definition)
        if schema_type == "boolean":
            return False
        if schema_type == "integer":
            return 1
        if schema_type == "number":
            return 1.0
        if schema_type == "array":
            return []
        if schema_type == "object":
            return {}
        lowered = name.lower()
        if "path" in lowered:
            return "/path/to/item"
        if "email" in lowered:
            return "person@example.com"
        if "phone" in lowered:
            return "+15551234567"
        if "recipient" in lowered:
            return "Example Person"
        if "date" in lowered or "time" in lowered or lowered.endswith("_iso"):
            return "2026-04-07T18:00:00"
        if "query" in lowered:
            return f"find {self.domain}"
        return f"example_{name}"

    def _aliases_for_tool(self, tool: types.Tool) -> list[str]:
        domain = self._tool_domain(tool.name)
        aliases = list(DOMAIN_ALIASES.get(domain, ()))
        base_name = tool.name
        prefix = f"{domain}_"
        if base_name.startswith(prefix):
            aliases.append(base_name[len(prefix) :].replace("_", " "))
        aliases.append(base_name.replace("_", " "))
        return list(dict.fromkeys(alias.lower() for alias in aliases if alias))

    def _tags_for_tool(self, tool: types.Tool, metadata: ToolSearchMetadata) -> list[str]:
        domain = self._tool_domain(tool.name)
        tags = [domain, *DOMAIN_ALIASES.get(domain, ())]
        tags.extend(metadata.tags)
        tags.extend(self._tokenize(tool.name.replace("_", " ")))
        tags.extend(self._tokenize((tool.title or "") + " " + (tool.description or "")))
        filtered = [token for token in tags if token and token not in STOPWORDS and len(token) > 2]
        return list(dict.fromkeys(filtered))[:20]

    def _tokenize(self, value: str) -> list[str]:
        tokens = re.findall(r"[a-z0-9]+", value.lower())
        expanded: list[str] = []
        for token in tokens:
            expanded.append(token)
            if token.endswith("ies") and len(token) > 3:
                expanded.append(f"{token[:-3]}y")
            elif token.endswith("es") and len(token) > 3:
                expanded.append(token[:-2])
            elif token.endswith("s") and len(token) > 3:
                expanded.append(token[:-1])
        return list(dict.fromkeys(expanded))

    def _schema_type_name(self, definition: Mapping[str, Any]) -> str:
        schema_type = definition.get("type")
        if isinstance(schema_type, list):
            non_null = [item for item in schema_type if item != "null"]
            return non_null[0] if non_null else "any"
        if isinstance(schema_type, str):
            return schema_type
        any_of = definition.get("anyOf")
        if isinstance(any_of, list):
            for item in any_of:
                if item.get("type") and item.get("type") != "null":
                    return str(item["type"])
        return "any"

    def _title_from_name(self, name: str) -> str:
        return name.replace("_", " ").title()


def install_search_first_discovery(
    mcp: MCPServer,
    *,
    server_name: str,
    domain: str,
    list_all_tools: Callable[[], Awaitable[list[types.Tool]]] | None = None,
    metadata: Mapping[str, ToolSearchMetadata] | None = None,
) -> SearchFirstDiscovery:
    discovery = SearchFirstDiscovery(
        mcp=mcp,
        server_name=server_name,
        domain=domain,
        list_all_tools=list_all_tools or mcp.list_tools,
        metadata=metadata or {},
    )
    return discovery.register()
