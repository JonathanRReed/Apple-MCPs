# Contributing

Set up the [uv](https://docs.astral.sh/uv/) workspace and run the checks CI runs:

```bash
uv sync --all-packages --all-extras
uv run ruff check .
uv run ty check
uv run --project . python -m pytest
uv run python scripts/generate_tool_search_artifacts.py
bash scripts/check_bridge_sync.sh
```

- Keep changes focused. Do not bundle unrelated refactors.
- Do not commit secrets, tokens, or personal data.
- Add or update tests for behavior changes.
- Document user-facing changes in the relevant README files.
- Follow the rules in [SECURITY.md](SECURITY.md#for-contributors).
