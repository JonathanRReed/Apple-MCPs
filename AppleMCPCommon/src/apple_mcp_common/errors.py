"""The error every server except Mail returns when a tool fails."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class ToolError(BaseModel):
    error_code: str
    message: str
    suggestion: str | None = None


class ErrorResponse(BaseModel):
    ok: Literal[False] = False
    error: ToolError
