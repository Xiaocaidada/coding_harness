"""CLI entry point for ``python -m coding_harness.daemon``."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

import uvicorn

from coding_harness.runtime.model import ModelConfig
from coding_harness.service import HarnessService

from .app import create_app
from .config import DaemonConfig
from .tasks import make_spec_loader

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _harness_commit() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=Path(__file__).resolve().parents[3],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.stdout.strip() if completed.returncode == 0 else "uncommitted"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m coding_harness.daemon")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--state-dir", default="state")
    parser.add_argument("--tasks", default="tasks")
    parser.add_argument("--workspace-root", default=None)
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--max-sessions", type=int, default=4)
    parser.add_argument("--max-body-bytes", type=int, default=1_048_576)
    parser.add_argument("--shutdown-timeout", type=float, default=10.0)
    parser.add_argument("--token-env", default="HARNESS_API_TOKEN")
    parser.add_argument("--docker-distro", default=None)
    parser.add_argument(
        "--default-image", default="coding-harness-eval-py312:m0"
    )
    parser.add_argument("--base-url", default="http://192.168.29.100:8003/v1")
    parser.add_argument(
        "--model", default="/home/wq/models/Qwen3-8B/Qwen3-8B-Q4_K_M.gguf"
    )
    parser.add_argument("--provider", default="llamacpp")
    parser.add_argument("--api-key-env", default="")
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--max-output-tokens", type=int, default=1_024)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--thinking", action="store_true")
    parser.add_argument("--tool-mode", choices=("text", "native"), default="text")
    parser.add_argument("--request-interval", type=float, default=0.0)
    parser.add_argument("--log-level", default="info")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.host not in _LOOPBACK and not args.allow_remote:
        print(
            f"refusing to bind {args.host} without --allow-remote",
            file=sys.stderr,
        )
        return 2

    token = os.environ.get(args.token_env, "").strip()
    if not token:
        print(
            f"missing API token environment variable: {args.token_env}",
            file=sys.stderr,
        )
        return 2

    api_key = None
    if args.api_key_env:
        api_key = os.environ.get(args.api_key_env)
        if not api_key:
            print(
                f"missing environment variable: {args.api_key_env}",
                file=sys.stderr,
            )
            return 2

    config = DaemonConfig(
        state_dir=Path(args.state_dir).resolve(),
        tasks_dir=Path(args.tasks).resolve(),
        token=token,
        model_config=ModelConfig(
            base_url=args.base_url,
            model=args.model,
            api_key=api_key,
            temperature=args.temperature,
            max_output_tokens=args.max_output_tokens,
            seed=args.seed,
            no_think=not args.thinking,
            provider=args.provider,
            tool_mode=args.tool_mode,
            request_interval=args.request_interval,
        ),
        workspace_root=Path(args.workspace_root).resolve()
        if args.workspace_root
        else None,
        default_image=args.default_image,
        harness_commit=_harness_commit(),
        max_sessions=args.max_sessions,
        max_body_bytes=args.max_body_bytes,
        shutdown_timeout_s=args.shutdown_timeout,
    )
    service = HarnessService(
        config.state_dir,
        spec_loader=make_spec_loader(config),
        log_events=True,
    )
    recovered = service.recover()
    if recovered:
        print(f"recovered {len(recovered)} interrupted sessions")
    app = create_app(service, config)
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())