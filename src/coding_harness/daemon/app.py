"""FastAPI surface for the local session daemon."""

from __future__ import annotations

import asyncio
import hmac
import json
import re
import shutil
import threading
import time
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from coding_harness.eval.loader import load_task
from coding_harness.eval.workspace import copy_repo, init_git, safe_rmtree
from coding_harness.observability.metrics import render_prometheus
from coding_harness.service import (
    HarnessService,
    SessionInfo,
    SessionRecoveryError,
    SessionSpec,
    SessionStatus,
    WorkspaceLeasedError,
    new_session_id,
)
from coding_harness.service.layout import create as create_layout
from coding_harness.service.models import TERMINAL_STATUSES

from .config import DaemonConfig
from .tasks import build_repo_task

_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


def _valid_name(name: str) -> bool:
    return bool(_NAME.fullmatch(name)) and name not in {".", ".."}


_ACTIVE = frozenset(
    {
        SessionStatus.CREATED,
        SessionStatus.RUNNING,
        SessionStatus.WAITING_APPROVAL,
        SessionStatus.INTERRUPTED,
    }
)


class CreateSessionBody(BaseModel):
    task_id: str | None = None
    repo: str | None = None
    goal: str | None = None
    max_steps: int | None = Field(default=None, ge=1)
    context_window: int = Field(default=32_768, ge=4_096, le=1_000_000)
    approval_mode: Literal["full_auto", "ask", "deny"] = "full_auto"

    @model_validator(mode="after")
    def exactly_one_source(self) -> "CreateSessionBody":
        if bool(self.task_id) == bool(self.repo):
            raise ValueError("exactly one of task_id or repo is required")
        return self


class ApprovalBody(BaseModel):
    decision: Literal["allow", "deny"]


def _error(
    status_code: int,
    code: str,
    message: str,
    details: object | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details or {},
            }
        },
    )


def _info_payload(info: SessionInfo) -> dict:
    return {
        "session_id": info.session_id,
        "task_id": info.task_id,
        "status": info.status.value,
        "step": info.step,
        "started_at": info.started_at,
        "updated_at": info.updated_at,
        "last_error": info.last_error,
        "end_reason": info.end_reason,
        "turn_id": info.turn_id,
    }


def _active_count(service: HarnessService) -> int:
    return sum(
        1 for info in service.list_sessions() if info.status in _ACTIVE
    )


def _resolve_repo(config: DaemonConfig, name: str) -> Path:
    if config.workspace_root is None:
        raise HTTPException(
            status_code=400,
            detail="repo sessions require --workspace-root",
        )
    if not _valid_name(name):
        raise ValueError("invalid repo name")
    root = config.workspace_root.resolve()
    candidate = (root / name).resolve()
    if root != candidate and root not in candidate.parents:
        raise ValueError("repo escapes workspace root")
    if not candidate.is_dir():
        raise KeyError(f"unknown repo: {name}")
    return candidate


def _copy_local_repo(source: Path, destination: Path) -> None:
    if destination.exists():
        safe_rmtree(destination)
    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns(
            ".git", "__pycache__", ".pytest_cache", ".venv"
        ),
    )
    init_git(destination)


def create_app(service: HarnessService, config: DaemonConfig) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await run_in_threadpool(service.shutdown, config.shutdown_timeout_s)

    app = FastAPI(
        title="coding-harness",
        version="0.1.0",
        lifespan=lifespan,
    )
    create_lock = threading.Lock()

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH"}:
            length = request.headers.get("content-length")
            if length:
                try:
                    size = int(length)
                except ValueError:
                    return _error(
                        400, "invalid_request", "invalid content-length"
                    )
                if size > config.max_body_bytes:
                    return _error(
                        413, "limit_exceeded", "request body too large"
                    )
        return await call_next(request)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException):
        code = {
            401: "unauthorized",
            404: "not_found",
            409: "conflict",
            413: "limit_exceeded",
            429: "limit_exceeded",
        }.get(exc.status_code, "http_error")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        return _error(
            400,
            "invalid_request",
            "request validation failed",
            jsonable_encoder(exc.errors()),
        )

    @app.exception_handler(KeyError)
    async def not_found(_: Request, exc: KeyError):
        return _error(404, "not_found", str(exc).strip("'"))

    @app.exception_handler(WorkspaceLeasedError)
    async def leased(_: Request, exc: WorkspaceLeasedError):
        return _error(409, "conflict", str(exc))

    @app.exception_handler(SessionRecoveryError)
    async def recovery(_: Request, exc: SessionRecoveryError):
        return _error(409, "conflict", str(exc))

    @app.exception_handler(ValueError)
    async def bad_request(_: Request, exc: ValueError):
        return _error(400, "invalid_request", str(exc))

    @app.exception_handler(Exception)
    async def internal(_: Request, exc: Exception):
        return _error(500, "internal", type(exc).__name__)

    def require_token(authorization: str | None = Header(default=None)) -> None:
        provided = ""
        if authorization and authorization.startswith("Bearer "):
            provided = authorization[7:]
        if not provided or not hmac.compare_digest(provided, config.token):
            raise HTTPException(status_code=401, detail="unauthorized")

    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)])

    def _create_session(body: CreateSessionBody):
        if _active_count(service) >= config.max_sessions:
            raise HTTPException(status_code=429, detail="session limit reached")

        repo_path: Path | None = None
        if body.task_id is not None:
            if not _valid_name(body.task_id):
                raise ValueError("invalid task_id")
            tasks_root = config.tasks_dir.resolve()
            task_path = (tasks_root / body.task_id).resolve()
            if tasks_root != task_path and tasks_root not in task_path.parents:
                raise ValueError("task escapes tasks root")
            if not task_path.is_dir():
                raise KeyError(f"unknown task: {body.task_id}")
            task = load_task(task_path)
        else:
            assert body.repo is not None
            repo_path = _resolve_repo(config, body.repo)
            task = build_repo_task(
                body.repo,
                body.goal or "Work on the repository.",
                image=config.default_image,
                wall_seconds=config.session_wall_seconds,
                max_steps=config.max_steps_limit,
                max_tokens=config.session_max_tokens,
                max_cost_usd=config.session_max_cost_usd,
                workspace_root=config.workspace_root or config.state_dir,
            )

        requested_steps = body.max_steps or task.budget.max_steps
        max_steps = min(requested_steps, config.max_steps_limit)
        session_id = new_session_id()
        layout = create_layout(config.state_dir, session_id)

        def prepare(target) -> None:
            if repo_path is not None:
                _copy_local_repo(repo_path, target.workspace)
            else:
                copy_repo(task, target.workspace)

        spec = SessionSpec(
            task=task,
            workspace=layout.workspace,
            trace_dir=layout.trace_dir,
            model_config=config.model_config,
            sandbox=config.sandbox_factory(),
            run_id=session_id,
            max_steps=max_steps,
            context_window=body.context_window,
            harness_commit=config.harness_commit,
            approval_mode=body.approval_mode,
            approval_timeout_s=config.approval_timeout_s,
            session_id=session_id,
        )
        try:
            info = service.create_session(spec, prepare=prepare)
        except BaseException:
            shutil.rmtree(layout.root, ignore_errors=True)
            raise
        return _info_payload(info)

    @router.post("/sessions", status_code=201)
    def create_session(body: CreateSessionBody):
        with create_lock:
            return _create_session(body)

    @router.get("/sessions")
    def list_sessions():
        return {
            "sessions": [
                _info_payload(info) for info in service.list_sessions()
            ]
        }

    @router.get("/sessions/{session_id}")
    def get_session(session_id: str):
        return _info_payload(service.get(session_id))

    @router.post("/sessions/{session_id}/start", status_code=202)
    def start_session(session_id: str):
        handle = service.start(session_id)
        return {
            "session_id": session_id,
            "turn_id": handle.turn_id,
            "status": SessionStatus.RUNNING.value,
        }

    @router.post("/sessions/{session_id}/resume", status_code=202)
    def resume_session(session_id: str):
        handle = service.resume(session_id)
        return {
            "session_id": session_id,
            "turn_id": handle.turn_id,
            "status": SessionStatus.RUNNING.value,
        }

    @router.post("/sessions/{session_id}/cancel")
    def cancel_session(session_id: str):
        cancelled = service.cancel(session_id)
        return {
            "session_id": session_id,
            "cancelled": cancelled,
            "status": service.get(session_id).status.value,
        }

    @router.get("/sessions/{session_id}/approvals")
    def pending_approvals(session_id: str):
        return {"pending": service.pending_approvals(session_id)}

    @router.post("/sessions/{session_id}/approvals/{call_id}")
    def resolve_approval(
        session_id: str, call_id: str, body: ApprovalBody
    ):
        approved = body.decision == "allow"
        if not service.resolve_approval(session_id, call_id, approved):
            raise HTTPException(
                status_code=404,
                detail="unknown or already resolved approval",
            )
        return {
            "session_id": session_id,
            "call_id": call_id,
            "decision": body.decision,
        }

    @router.get("/sessions/{session_id}/stats")
    def session_stats(session_id: str):
        return service.stats(session_id)

    @router.get("/sessions/{session_id}/events")
    async def session_events(
        session_id: str,
        request: Request,
        after_seq: int | None = None,
    ):
        service.get(session_id)
        cursor = after_seq or 0
        if after_seq is None:
            header_cursor = request.headers.get("last-event-id")
            if header_cursor:
                try:
                    cursor = int(header_cursor)
                except ValueError:
                    cursor = 0

        async def stream():
            nonlocal cursor
            last_ping = time.monotonic()
            while True:
                if await request.is_disconnected():
                    break
                events = await run_in_threadpool(
                    service.events, session_id, cursor
                )
                for event in events:
                    cursor = max(cursor, int(event.get("seq", 0)))
                    data = json.dumps(
                        event,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    yield (
                        f"id: {event.get('seq', 0)}\n"
                        f"event: {event.get('type', 'message')}\n"
                        f"data: {data}\n\n"
                    )
                info = await run_in_threadpool(service.get, session_id)
                if info.status in TERMINAL_STATUSES and not events:
                    break
                if time.monotonic() - last_ping >= 15:
                    yield ": ping\n\n"
                    last_ping = time.monotonic()
                await asyncio.sleep(0.2)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    app.include_router(router)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/metrics", dependencies=[Depends(require_token)])
    def metrics():
        sessions = service.list_sessions()
        status_counts = Counter(info.status.value for info in sessions)
        return PlainTextResponse(
            render_prometheus(
                service.all_session_metrics(),
                status_counts,
            ),
            media_type="text/plain; version=0.0.4",
        )

    return app