"""Command line entry point for the evaluation instrument."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from coding_harness.runtime.model import ModelConfig

from .loader import TaskError, discover_tasks
from .runner import run_eval
from .sandbox import DockerSandbox


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m coding_harness.eval")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run the evaluation suite")
    run.add_argument("--tasks", default="docs/fixtures/tasks")
    run.add_argument("--agent", choices=("noop", "reference", "baseline"), required=True)
    run.add_argument("--repeat", type=int, default=1)
    run.add_argument("--out", default="evals/runs")
    run.add_argument("--only", action="append", default=[])
    run.add_argument("--docker-distro")
    run.add_argument("--base-url", default="http://192.168.29.100:8003/v1")
    run.add_argument("--model", default="/home/wq/models/Qwen3-8B/Qwen3-8B-Q4_K_M.gguf")
    run.add_argument("--api-key-env", default="")
    run.add_argument("--provider", default="llamacpp")
    run.add_argument("--tool-mode", choices=("text", "native"), default="text")
    run.add_argument("--request-interval", type=float, default=0.0)
    run.add_argument("--temperature", type=float, default=0.0)
    run.add_argument("--seed", type=int, default=None)
    run.add_argument("--max-output-tokens", type=int, default=1_024)
    run.add_argument("--max-steps", type=int, default=None)
    run.add_argument("--context-window", type=int, default=32_768)
    run.add_argument(
        "--thinking",
        action="store_true",
        help="enable model thinking (default: disabled)",
    )

    validate = subparsers.add_parser("validate", help="validate task manifests")
    validate.add_argument("--tasks", default="docs/fixtures/tasks")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        tasks = discover_tasks(Path(args.tasks))
    except TaskError as exc:
        print(f"invalid task: {exc}", file=sys.stderr)
        return 1

    if args.command == "validate":
        for task in tasks:
            print(f"{task.id} v{task.version} mode={task.grading.mode} category={task.category}")
        return 0

    if args.only:
        wanted = set(args.only)
        tasks = [task for task in tasks if task.id in wanted]
        missing = wanted - {task.id for task in tasks}
        if missing:
            print(f"unknown task ids: {', '.join(sorted(missing))}", file=sys.stderr)
            return 1
    if not tasks:
        print("no tasks selected", file=sys.stderr)
        return 1

    baseline_config = None
    if args.agent == "baseline":
        api_key = None
        if args.api_key_env:
            api_key = os.environ.get(args.api_key_env)
            if not api_key:
                print(
                    f"missing environment variable: {args.api_key_env}",
                    file=sys.stderr,
                )
                return 1
        baseline_config = ModelConfig(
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
        )

    sandbox = DockerSandbox(args.docker_distro)
    summary = run_eval(
        tasks,
        agent=args.agent,
        repeats=args.repeat,
        output_root=Path(args.out),
        sandbox=sandbox,
        baseline_config=baseline_config,
        max_steps=args.max_steps,
        context_window=args.context_window,
    )
    resolved = sum(1 for result in summary.results if result["resolved"])
    graded = sum(
        1 for result in summary.results if result["outcome"] != "infra_error"
    )
    print(f"run {summary.run_id} -> {summary.output_dir}")
    print(f"resolved {resolved}/{graded} graded runs")
    return 0