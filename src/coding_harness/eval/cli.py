"""Command line entry point for the evaluation instrument."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from coding_harness.runtime.model import ModelConfig

from .loader import TaskError, discover_tasks, select_split
from .runner import run_eval
from .sandbox import DockerSandbox


def _ask_approval(decision, call_id: str, tool_name: str, args: dict) -> bool:
    print(
        f"[approval] {tool_name} ({decision.risk_tier}): {decision.reason}\n"
        f"  call={call_id} args={json.dumps(args, ensure_ascii=False)[:300]}",
        file=sys.stderr,
    )
    try:
        answer = input("approve? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m coding_harness.eval")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run the evaluation suite")
    run.add_argument("--tasks", default="tasks")
    run.add_argument("--split", choices=("dev", "holdout", "all"), default=None)
    run.add_argument("--agent", choices=("noop", "reference", "baseline"))
    run.add_argument(
        "--planner",
        action="store_true",
        help="run the read-only planner before the baseline executor",
    )
    run.add_argument("--repeat", type=int, default=1)
    run.add_argument("--out", default="runs")
    run.add_argument(
        "--resume",
        metavar="RUN_DIR",
        default=None,
        help="resume an interrupted baseline run directory",
    )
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
        "--approval-mode",
        choices=("full_auto", "ask", "deny"),
        default=None,
        help="tool policy mode (default: full_auto)",
    )
    run.add_argument(
        "--thinking",
        action="store_true",
        help="enable model thinking (default: disabled)",
    )

    validate = subparsers.add_parser("validate", help="validate task manifests")
    validate.add_argument("--tasks", default="tasks")
    validate.add_argument("--split", choices=("dev", "holdout", "all"), default="all")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        tasks = discover_tasks(Path(args.tasks))
    except TaskError as exc:
        print(f"invalid task: {exc}", file=sys.stderr)
        return 1

    if args.command == "validate":
        tasks = select_split(tasks, args.split)
        for task in tasks:
            print(f"{task.id} v{task.version} mode={task.grading.mode} category={task.category}")
        return 0

    resume_config = None
    if args.resume:
        config_path = Path(args.resume) / "config.json"
        if not config_path.is_file():
            print(f"missing run config: {config_path}", file=sys.stderr)
            return 1
        resume_config = json.loads(config_path.read_text(encoding="utf-8"))
        run_agent = resume_config.get("agent")
        if args.agent and args.agent != run_agent:
            print(
                f"resume agent mismatch: requested {args.agent}, run used {run_agent}",
                file=sys.stderr,
            )
            return 1
        args.agent = run_agent
        wanted = set(resume_config.get("task_ids", []))
        tasks = [task for task in tasks if task.id in wanted]
    elif not args.agent:
        print("--agent is required unless --resume is used", file=sys.stderr)
        return 1

    split = args.split
    if split is None:
        split = resume_config.get("split", "dev") if resume_config else "dev"
    tasks = select_split(tasks, split)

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
        model_data = resume_config.get("model_config") if resume_config else None
        if resume_config and not model_data:
            print("resume config has no model_config", file=sys.stderr)
            return 1
        if model_data:
            baseline_config = ModelConfig(
                base_url=model_data["base_url"],
                model=model_data["model"],
                api_key=api_key,
                temperature=float(model_data.get("temperature", 0.0)),
                max_output_tokens=int(model_data.get("max_output_tokens", 1_024)),
                seed=model_data.get("seed"),
                no_think=bool(model_data.get("no_think", True)),
                provider=str(model_data.get("provider", "openai-compatible")),
                tool_mode=str(model_data.get("tool_mode", "text")),
                request_interval=float(model_data.get("request_interval", 0.0)),
            )
        else:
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

    approval_mode = args.approval_mode
    if approval_mode is None:
        approval_mode = (
            resume_config.get("approval_mode", "full_auto")
            if resume_config
            else "full_auto"
        )
    approval_handler = _ask_approval if approval_mode == "ask" else None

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
        resume_dir=Path(args.resume) if args.resume else None,
        approval_mode=approval_mode,
        approval_handler=approval_handler,
        split=split,
        planner=args.planner,
    )
    resolved = sum(1 for result in summary.results if result["resolved"])
    graded = sum(
        1 for result in summary.results if result["outcome"] != "infra_error"
    )
    print(f"run {summary.run_id} -> {summary.output_dir}")
    print(f"resolved {resolved}/{graded} graded runs")
    return 0