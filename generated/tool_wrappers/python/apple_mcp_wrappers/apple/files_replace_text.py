from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def files_replace_text(
    client: MCPToolCaller,
    path: str,
    old_text: str,
    new_text: str,
    replace_all: bool | None = None
) -> Any:
    """Replace Text In File

    Replace exact text in a UTF-8 file under an allowed root. Requires full_access. The file must be at most 10 MiB before and after editing. Use a unique match or set replace_all.

    Example:
        await files_replace_text(client, path='/path/to/item', old_text='example_old_text', new_text='example_new_text')
    """
    arguments = {
        "path": path,
        "old_text": old_text,
        "new_text": new_text,
        "replace_all": replace_all,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "files_replace_text", payload)
