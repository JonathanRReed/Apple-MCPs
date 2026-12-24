# Contributing

## AI use in pull requests and issues

If you used AI to make a change or write a pull request or issue, list each model's name and version in the description. If your tool doesn't show the model, name the tool and write "model unknown".

## Development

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
- Before a release, run `uv run python scripts/live_check.py` on a Mac: it reads a little from each app you have allowed and prints only counts and times.
