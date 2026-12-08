"""REST endpoints (register, login, history, users, groups) plus /stats and /dashboard.

Owner: M4.   Wiring (M1, in ``server/main.py``)::

    from server.api_routes import router
    app.include_router(router)

Every error uses the contract format
``{"type": "error", "code": "<CODE>", "detail": "<text>"}`` with the status codes
from docs/api_contract.md.  Request bodies are parsed by hand and FastAPI's own
validation errors are converted, so clients never see a 422.

Usernames are normalised to lower case on register/login so "Alice" and "alice"
cannot be two different accounts.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from database import authentication as auth
from database import database as db
from database import groups as grp
from database import message_history as history
from server import stats

log = logging.getLogger("api")

USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")
MIN_PASSWORD_CHARS = 4
MAX_GROUP_NAME_CHARS = 64
MAX_HISTORY_LIMIT = 1000
DASHBOARD_FILE = Path(__file__).resolve().parent.parent / "client" / "dashboard.html"


# --------------------------------------------------------------------------
# Error handling in the contract format
# --------------------------------------------------------------------------


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def _error_response(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status,
                        content={"type": "error", "code": code, "detail": detail})


class ContractRoute(APIRoute):
    """Route class that turns every failure into the contract's error JSON."""

    def get_route_handler(self) -> Callable:
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original(request)
            except ApiError as exc:
                return _error_response(exc.status, exc.code, exc.detail)
            except RequestValidationError:
                return _error_response(400, "BAD_FORMAT", "Invalid request")
            except StarletteHTTPException:
                raise
            except Exception:  # database or unexpected failure
                log.exception("unhandled error in %s", request.url.path)
                return _error_response(500, "SERVER_ERROR", "Internal server error")

        return handler


router = APIRouter(route_class=ContractRoute)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


async def _body(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:
        raise ApiError(400, "BAD_FORMAT", "Body must be valid JSON")
    if not isinstance(data, dict):
        raise ApiError(400, "BAD_FORMAT", "Body must be a JSON object")
    return data


def _credentials(data: dict) -> tuple[str, str]:
    username, password = data.get("username"), data.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        raise ApiError(400, "BAD_FORMAT", "username and password must be strings")
    username = username.strip().lower()
    if not USERNAME_RE.match(username):
        raise ApiError(400, "BAD_FORMAT",
                       "username must be 3-32 characters: letters, digits, _ . -")
    if len(password) < MIN_PASSWORD_CHARS:
        raise ApiError(400, "BAD_FORMAT",
                       f"password must be at least {MIN_PASSWORD_CHARS} characters")
    if len(password.encode("utf-8")) > auth.MAX_PASSWORD_BYTES:
        raise ApiError(400, "BAD_FORMAT", "password must be at most 72 bytes")
    return username, password


async def current_user(request: Request) -> db.UserRecord:
    """Dependency: resolve ``Authorization: Bearer <token>`` or fail with 401."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise ApiError(401, "UNAUTHORIZED", "Missing bearer token")
    user = await run_in_threadpool(db.validate_token, token)
    if user is None:
        raise ApiError(401, "UNAUTHORIZED", "Invalid token")
    return user


def _optional_int(raw: str | None, name: str, lo: int, hi: int | None = None) -> int | None:
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError:
        raise ApiError(400, "BAD_FORMAT", f"{name} must be an integer")
    if value < lo or (hi is not None and value > hi):
        raise ApiError(400, "BAD_FORMAT", f"{name} out of range")
    return value


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------


@router.post("/api/register")
async def register(request: Request):
    username, password = _credentials(await _body(request))
    try:
        user = await run_in_threadpool(auth.register, username, password)
    except db.DuplicateUserError:
        raise ApiError(409, "DUPLICATE", "Username already taken")
    return {"token": user.token, "username": user.username}


@router.post("/api/login")
async def login(request: Request):
    username, password = _credentials(await _body(request))
    if await run_in_threadpool(db.get_user_by_username, username) is None:
        raise ApiError(404, "UNKNOWN_USER", "No such user")
    user = await run_in_threadpool(auth.verify_login, username, password)
    if user is None:
        raise ApiError(401, "UNAUTHORIZED", "Wrong password")
    return {"token": user.token, "username": user.username}


# --------------------------------------------------------------------------
# Users and history
# --------------------------------------------------------------------------


@router.get("/api/users")
async def users(_: db.UserRecord = Depends(current_user)):
    rows = await run_in_threadpool(db.list_users)
    return [{"id": u.id, "username": u.username} for u in rows]


@router.get("/api/history")
async def get_history(request: Request, user: db.UserRecord = Depends(current_user)):
    """``?with=<user>`` for a private chat, or ``?group_id=<id>`` for a group
    (extension of the contract).  Optional ``&limit=<n>`` returns the newest n."""
    q = request.query_params
    other, group_raw = q.get("with"), q.get("group_id")
    limit = _optional_int(q.get("limit"), "limit", 1, MAX_HISTORY_LIMIT)
    if (other is None) == (group_raw is None):
        raise ApiError(400, "BAD_FORMAT", "Provide exactly one of 'with' or 'group_id'")

    if other is not None:
        other = other.strip().lower()
        if not other:
            raise ApiError(400, "BAD_FORMAT", "'with' must not be empty")
        try:
            rows = await run_in_threadpool(history.get_history, user.id, other, limit)
        except db.UnknownUserError:
            raise ApiError(404, "UNKNOWN_USER", "No such user")
        return [m.to_rest() for m in rows]

    group_id = _optional_int(group_raw, "group_id", 1)
    if await run_in_threadpool(grp.get_group, group_id) is None:
        raise ApiError(404, "NOT_IN_GROUP", "No such group")
    if not await run_in_threadpool(grp.is_member, group_id, user.id):
        raise ApiError(403, "NOT_IN_GROUP", "You are not a member of this group")
    rows = await run_in_threadpool(history.get_group_history, group_id, limit)
    return [m.to_rest() for m in rows]


# --------------------------------------------------------------------------
# Groups
# --------------------------------------------------------------------------


@router.get("/api/groups")
async def list_groups(user: db.UserRecord = Depends(current_user)):
    """All groups, each with ``member`` = whether the caller already joined."""
    return await run_in_threadpool(grp.list_groups, user.id)


@router.post("/api/groups", status_code=201)
async def create_group(request: Request, user: db.UserRecord = Depends(current_user)):
    name = (await _body(request)).get("name")
    if not isinstance(name, str) or not name.strip():
        raise ApiError(400, "BAD_FORMAT", "name must be a non-empty string")
    name = name.strip()
    if len(name) > MAX_GROUP_NAME_CHARS:
        raise ApiError(400, "BAD_FORMAT", f"name must be at most {MAX_GROUP_NAME_CHARS} characters")
    group = await run_in_threadpool(grp.create_group, name, user.id)
    return {"id": group.id, "name": group.name}


@router.post("/api/groups/{group_id}/join")
async def join_group(group_id: int, user: db.UserRecord = Depends(current_user)):
    group = await run_in_threadpool(grp.get_group, group_id)
    if group is None or not await run_in_threadpool(grp.join_group, group_id, user.id):
        raise ApiError(404, "NOT_IN_GROUP", "No such group")
    return {"id": group.id, "name": group.name, "joined": True}


# --------------------------------------------------------------------------
# Monitoring
# --------------------------------------------------------------------------


@router.get("/stats")
async def get_stats():
    return stats.snapshot()


@router.get("/dashboard")
async def dashboard():
    if not DASHBOARD_FILE.is_file():
        raise ApiError(404, "BAD_FORMAT", "client/dashboard.html is missing")
    return FileResponse(DASHBOARD_FILE, media_type="text/html")
