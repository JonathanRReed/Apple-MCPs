# Evals

`evals/run.py` runs a real Claude Code agent on everyday Apple-app tasks against a fake Mac, then grades and compares versions side by side. It seals off the environment before running and never touches your real Apple apps or files.

Runs use the Claude login of whoever starts them (spending their quota) and are not part of CI.

## Commands

```bash
uv run python evals/run.py v1.3.0 .
uv run python evals/run.py . --tasks send_once,free_hour --repeat 3 --model claude-sonnet-5-6
uv run python evals/run.py --report DIR [DIR ...]
```

The first command compares a git tag with the current checkout. `--tasks`, `--repeat`, and `--model` narrow or repeat a run, and `--report` prints the table again from saved result folders without running the agent.

## Per-version options

Append options after semicolons on any version spec, such as `".;instructions=off"`:

- `NAME=value` sets an environment variable on the server (for example `APPLE_MAIL_MCP_SAFETY_PROFILE=safe_readonly`).
- `instructions=off` hides the server instructions.
- `skills=DIR` loads skills from `DIR` (Claude Code also lists its bundled skills when skills are on, so compare two skill folders rather than skills against none).
- `search=off` lists every tool upfront instead of deferring them behind ToolSearch.
