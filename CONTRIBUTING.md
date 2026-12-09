# Contributing

This is a uv workspace of MCP servers for Apple apps on macOS. Before you finish, run:

```bash
uv sync --all-packages --all-extras
uv run ruff check .
uv run ty check
uv run --project . python -m pytest
uv run python scripts/generate_tool_search_artifacts.py
bash scripts/check_bridge_sync.sh
```

- Add or update tests for behavior changes.
- Document user-facing changes in every README that covers the tool.
