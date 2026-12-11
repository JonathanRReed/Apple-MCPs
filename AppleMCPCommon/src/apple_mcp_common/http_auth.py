from __future__ import annotations

import hmac
import os
import re
import secrets
import stat
import tempfile
from pathlib import Path

from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from apple_mcp_common.atomic import rename_without_replacement

_MAX_TOKEN_LENGTH = 512
_BEARER_TOKEN = re.compile(rb"[A-Za-z0-9._~+/-]+=*")


def _valid_token(token: bytes) -> bool:
    return 43 <= len(token) <= _MAX_TOKEN_LENGTH and _BEARER_TOKEN.fullmatch(token) is not None


def _read_token(path: Path) -> bytes:
    repair = (
        f"HTTP token at '{path}' must be a regular file owned by you with permissions 0600. "
        "Remove any symlink or foreign-owned file, or run chmod 600 on your own file, then restart."
    )
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
                raise ValueError(repair)
            token = handle.read(_MAX_TOKEN_LENGTH + 2).removesuffix(b"\n")
    except FileNotFoundError:
        raise
    except OSError:
        raise ValueError(repair) from None
    if not _valid_token(token):
        raise ValueError(f"HTTP token file at '{path}' is invalid. Remove it and restart to generate a new token.")
    return token


def _load_or_create_token(path: Path) -> bytes:
    directory = path.parent
    repair = (
        f"HTTP token directory '{directory}' must be a directory owned by you with permissions 0700. "
        "Remove any symlink or foreign-owned directory, or run chmod 700 on your own directory, then restart."
    )
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.lstat()
    except OSError:
        raise ValueError(repair) from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError(repair)
    try:
        return _read_token(path)
    except FileNotFoundError:
        pass

    try:
        descriptor, temporary_name = tempfile.mkstemp(dir=directory, prefix=".token-")
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="ascii") as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write(secrets.token_urlsafe(32) + "\n")
            rename_without_replacement(temporary, path)
        except FileExistsError:
            pass
        finally:
            temporary.unlink(missing_ok=True)
    except OSError:
        raise ValueError(f"Could not create HTTP token at '{path}'. Check directory permissions and restart.") from None
    return _read_token(path)


def load_http_token(env_prefix: str) -> bytes:
    prefix = env_prefix.strip()
    if not prefix:
        raise ValueError("Streamable HTTP requires a non-empty env_prefix for bearer authentication.")
    auth_var = f"{prefix}_HTTP_AUTH"
    token_var = f"{prefix}_HTTP_TOKEN"
    enabled = os.environ.get(auth_var, "").strip().lower()
    configured = os.environ.get(token_var)
    if enabled in {"0", "false", "no", "off"}:
        if configured is not None:
            raise ValueError(f"{token_var} is set and Streamable HTTP requires bearer authentication; {auth_var} cannot disable it. Set {auth_var}=1 or unset {auth_var}.")
        raise ValueError(f"Streamable HTTP requires bearer authentication; {auth_var} cannot disable it. Remove {auth_var} or set {auth_var}=1.")
    if enabled not in {"", "1", "true", "yes", "on"}:
        raise ValueError(f"Invalid value for {auth_var}. Streamable HTTP requires bearer authentication; leave {auth_var} unset or set it to 1.")

    if configured is not None:
        token = os.fsencode(configured)
        if not _valid_token(token):
            raise ValueError(f"{token_var} must contain a bearer token of 43 to 512 characters. Use openssl rand -hex 32.")
        return token
    return _load_or_create_token(Path.home() / ".apple-mcps" / "http" / f"{prefix}.token")


class RequireBearerToken:
    def __init__(self, app: ASGIApp, *, token: bytes) -> None:
        if not _valid_token(token):
            raise ValueError("HTTP bearer token must contain 43 to 512 valid bearer characters.")
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = scope["headers"]
        authorization = [value for name, value in headers if name.lower() == b"authorization"]
        if (
            len(authorization) != 1
            or authorization[0][:7].lower() != b"bearer "
            or not hmac.compare_digest(authorization[0][7:], self.token)
        ):
            response = Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
            await response(scope, receive, send)
            return

        await self.app(
            {**scope, "headers": [(name, value) for name, value in headers if name.lower() != b"authorization"]},
            receive,
            send,
        )
