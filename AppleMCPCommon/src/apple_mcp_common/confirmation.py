from __future__ import annotations

import json
import os
import secrets
import time
import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from anyio import from_thread
from mcp.server.elicitation import AcceptedElicitation, render_elicitation_schema
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import UnexpectedToolError
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
    InputResponses,
)
from mcp_types.version import is_version_at_least
from pydantic import BaseModel, Field, StrictBool

from apple_mcp_common.runtime import client_answers_forms

_STATE_PREFIX = "apple-confirmation:"
_ANSWER_KEY = "confirm_action"
_TTL_SECONDS = 600
_MAX_PENDING = 256

# Environment variable -> title of the matching Claude Desktop extension setting.
CONFIRMATION_SETTING_TITLES = {
    "APPLE_MAIL_MCP_CONFIRM_ACTIONS": "Ask before sending or deleting mail",
    "APPLE_MESSAGES_MCP_CONFIRM_SENDS": "Ask before sending messages",
}


class ConfirmationError(Exception):
    def __init__(self, code: str, message: str, suggestion: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.suggestion = suggestion


class Approval(BaseModel):
    confirm: StrictBool = Field(title="Confirm")


class _AskForApproval(Exception):
    def __init__(self, question: str, fingerprint: str) -> None:
        super().__init__()
        self.question = question
        self.fingerprint = fingerprint


@dataclass
class _Pending:
    expires_at: float
    fingerprint: str
    prior_state: str | None
    prior_answers: InputResponses | None


@dataclass
class _Attempt:
    context: Context
    resuming: bool
    pending: _Pending | None


_attempt: ContextVar[_Attempt | None] = ContextVar("confirmation_attempt", default=None)


def confirmation_enabled(variable: str) -> bool:
    value = os.environ.get(variable)
    return value is not None and value.strip().lower() not in {"0", "false", "no", "off"}


def confirmation_required(variable: str, enabled: bool) -> bool:
    attempt = _attempt.get()
    if not enabled and not (attempt is not None and attempt.resuming):
        return False
    if attempt is None or not client_answers_forms(attempt.context):
        title = CONFIRMATION_SETTING_TITLES.get(variable)
        desktop = f' (in Claude Desktop, open Settings > Extensions, configure this extension and turn off "{title}")' if title else ""
        raise ConfirmationError(
            "CONFIRMATION_UNAVAILABLE",
            f"{variable} requires confirmation, but this client cannot show a confirmation form.",
            f"Use a client with MCP form elicitation, or ask the user whether to turn confirmation off: set {variable}=0 in the server's env block{desktop}, then restart the client.",
        )
    if attempt.resuming and attempt.pending is None:
        raise ConfirmationError(
            "CONFIRMATION_EXPIRED", "This confirmation expired or was already used. Ask for a new confirmation."
        )
    return True


def _quoted(value: str, limit: int | None = None) -> str:
    hidden = 0 if limit is None else max(len(value) - limit, 0)
    quoted = "".join(
        char if unicodedata.category(char)[0] != "C" and char not in "\u2028\u2029"
        else f"\\u{ord(char):04x}"
        for char in json.dumps(value[:limit], ensure_ascii=False)
    )
    # The count sits outside the quotes so text cannot imitate it.
    return f"{quoted} (+{hidden} more characters not shown)" if hidden else quoted


def _list_line(label: str, values: Sequence[str]) -> str:
    if any(unicodedata.category(char)[0] == "C" or char in "\u2028\u2029" for value in values for char in value):
        raise ConfirmationError("CONFIRMATION_INVALID_DETAILS", f"The {label} field contains a control character.")
    if sum(len(value) + 4 for value in values) > 600:
        raise ConfirmationError("CONFIRMATION_DETAILS_TOO_LONG", f"The {label} field is too long to show in a confirmation.")
    return f"{label}: " + (", ".join(_quoted(value) for value in values) or "(none)")


def send_question(
    question: str,
    to: Sequence[str],
    *,
    cc: Sequence[str] | None = None,
    bcc: Sequence[str] | None = None,
    from_account: str | None = None,
    subject: str | None = None,
    body: str | None = None,
    attachments: Sequence[str] = (),
) -> str:
    lines = [question, _list_line("To", to)]
    if cc is not None:
        lines.append(_list_line("Cc", cc))
    if bcc is not None:
        lines.append(_list_line("Bcc", bcc))
    if from_account:
        lines.append(f"From account: {_quoted(from_account, 150)}")
    if subject is not None:
        lines.append(f"Subject: {_quoted(subject, 150)}")
    if body is not None:
        lines.append(f"Body: {_quoted(body, 240)}")
    if attachments:
        lines.append(_list_line("Attachments", attachments))
    return "\n".join(lines)


def message_question(question: str, subject: str, sender: str) -> str:
    return f"{question}\nSubject: {_quoted(subject, 150)}\nSender: {_quoted(sender, 250)}"


def _declined() -> ConfirmationError:
    return ConfirmationError("CONFIRMATION_DECLINED", "The user did not approve this action.")


async def _ask_legacy(context: Context, question: str) -> None:
    try:
        result = await context.elicit(question, Approval)
    except ValueError:
        raise _declined() from None
    if not isinstance(result, AcceptedElicitation) or not result.data.confirm:
        raise _declined()


def require_approval(question: str, action: str, **details: Any) -> None:
    attempt = _attempt.get()
    assert attempt is not None
    version = attempt.context.protocol_version
    if version is None or not is_version_at_least(version, "2026-07-28"):
        from_thread.run(_ask_legacy, attempt.context, question)
        return

    canonical = json.dumps([action, details], sort_keys=True, separators=(",", ":"))
    fingerprint = sha256(canonical.encode()).hexdigest()
    if not attempt.resuming:
        raise _AskForApproval(question, fingerprint)
    assert attempt.pending is not None
    if attempt.pending.fingerprint != fingerprint:
        raise ConfirmationError("CONFIRMATION_CHANGED", "The action changed before confirmation. Ask for a new confirmation.")
    answers = attempt.context.input_responses or {}
    answer = answers.get(_ANSWER_KEY)
    if not isinstance(answer, ElicitResult) or answer.action != "accept" or (answer.content or {}).get("confirm") is not True:
        raise _declined()


class ConfirmationRounds:
    def __init__(self) -> None:
        self._pending: dict[str, _Pending] = {}

    async def run(
        self,
        handler: Callable[[str, dict[str, Any], Context | None], Awaitable[CallToolResult | InputRequiredResult]],
        name: str,
        arguments: dict[str, Any],
        context: Context | None,
    ) -> CallToolResult | InputRequiredResult:
        if context is None or context.protocol_version is None:
            return await handler(name, arguments, context)
        state = context.request_state or ""
        resuming = state.startswith(_STATE_PREFIX)
        pending = self._pending.pop(state, None) if resuming else None
        if pending is not None and pending.expires_at <= time.monotonic():
            pending = None
        attempt = _Attempt(context, resuming, pending)
        if resuming:
            # The interactive Messages tool uses Resolve for the missing fields.
            # Restore that round before running the tool with the separate approval.
            tool_context = Context(
                request_context=context.request_context,
                mcp_server=context.mcp_server,
                input_params=CallToolRequestParams(
                    name=name,
                    arguments=arguments,
                    request_state=pending.prior_state if pending else None,
                    input_responses=pending.prior_answers if pending else None,
                ),
            )
        else:
            tool_context = context

        token = _attempt.set(attempt)
        try:
            return await handler(name, arguments, tool_context)
        except UnexpectedToolError as exc:
            if not isinstance(exc.__cause__, _AskForApproval):
                raise
            return self._question(exc.__cause__, context)
        finally:
            _attempt.reset(token)

    def _question(self, ask: _AskForApproval, context: Context) -> InputRequiredResult:
        now = time.monotonic()
        while self._pending:
            oldest = next(iter(self._pending))
            if self._pending[oldest].expires_at > now and len(self._pending) < _MAX_PENDING:
                break
            del self._pending[oldest]
        state = _STATE_PREFIX + secrets.token_urlsafe(24)
        self._pending[state] = _Pending(now + _TTL_SECONDS, ask.fingerprint, context.request_state, context.input_responses)
        request = ElicitRequest(params=ElicitRequestFormParams(
            message=ask.question, requested_schema=render_elicitation_schema(Approval),
        ))
        return InputRequiredResult(input_requests={_ANSWER_KEY: request}, request_state=state)
