# coding_harness

Eval-first coding agent harness. The project starts from the measurement instrument, not the agent: context envelope, trace, task manifests, and a Docker-based grading pipeline.

## What exists now (M0)

- **Design specs** — `docs/context_envelope.md`, `docs/trace_schema.md`, `docs/eval.md`
- **Machine contracts** — `docs/envelope.schema.json`, `docs/trace.schema.json`, `docs/task.schema.json`
- **Golden fixtures** — envelopes, a 28-event trace, and 12 runnable tasks
- **Eval skeleton** — task loader, Docker sandbox, three grading modes, deterministic fake agents, `config.json` / `results.jsonl` / `report.md`
- **Baseline runtime** — context envelope builder, text and native tool protocols, long-lived Docker tool session, trace recording
- **Baseline evidence** — `evals/reports/2026-11-27-baseline/report.md` (DeepSeek 10/12, GLM 3/12, local qwen 1/12)

The design set is complete for M0. The runtime (Agent Loop, tools, real model calls) is M1.

## Quickstart

Prerequisites: Python 3.12+, Docker. On Windows the Docker CLI is reached through WSL.

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"     # Windows
# source .venv/bin/activate && pip install -e ".[dev]"  # Linux/macOS
```

Build the evaluation image and pin its ID in task manifests:

```bash
docker build -t coding-harness-eval-py312:m0 -f docker/eval-py312.Dockerfile .
docker image inspect coding-harness-eval-py312:m0 --format '{{.Id}}'
```

The sample tasks currently pin the local image digest
`sha256:55185399a5d1ac7b07a82526632d409faf22359926db38603037725056f4bb4d`.
On another machine, update the `image:` field in `docs/fixtures/tasks/*/task.yaml`
(or push the image to a registry and pin its manifest digest).

Validate and run:

```bash
python -m coding_harness.eval validate --tasks docs/fixtures/tasks

# instrument self-check: all fail
python -m coding_harness.eval run --tasks docs/fixtures/tasks --agent noop --out evals/runs

# instrument self-check: all pass
python -m coding_harness.eval run --tasks docs/fixtures/tasks --agent reference --out evals/runs
```

Expected: `noop` resolves 0/12, `reference` resolves 12/12. The 12 tasks exercise
`tests`, `answers`, and `mutation` grading modes across seven categories.

Real baseline with GLM-4.7-Flash:

```bash
python -m coding_harness.eval run \
  --tasks docs/fixtures/tasks --agent baseline --out evals/runs \
  --base-url https://open.bigmodel.cn/api/paas/v4 \
  --model glm-4.7-flash \
  --api-key-env ZAI_API_KEY \
  --provider zhipu --tool-mode native \
  --max-output-tokens 4096 --max-steps 25 --context-window 65536 \
  --thinking --request-interval 2.0
```

Local qwen (text protocol, no API key):

```bash
python -m coding_harness.eval run \
  --tasks docs/fixtures/tasks --agent baseline --out evals/runs \
  --base-url http://192.168.29.100:8003/v1 \
  --model /home/wq/models/Qwen3-8B/Qwen3-8B-Q4_K_M.gguf \
  --provider llamacpp --tool-mode text \
  --max-output-tokens 1536 --max-steps 15 --context-window 32768
```

DeepSeek V4.1 Flash (run after the no-progress guard):

```bash
python -m coding_harness.eval run \
  --tasks docs/fixtures/tasks --agent baseline --out evals/runs \
  --base-url https://api-inference.modelscope.cn/v1 \
  --model deepseek-ai/DeepSeek-V4.1-Flash-1017 \
  --api-key-env MODELSCOPE_API_KEY \
  --provider modelscope --tool-mode native \
  --max-output-tokens 2048 --max-steps 18 --context-window 65536 \
  --thinking --request-interval 0.5
```

Outputs land in `evals/runs/<run_id>/`:

```
config.json      # task set version, agent, harness commit, seed
results.jsonl    # one row per task x repeat
report.md        # summary, category table, per-task table, failures
workspaces/      # solve workspaces
grade/           # grading workspaces (patches applied, junit output)
```

On Windows, set `HARNESS_DOCKER_DISTRO` if the WSL distribution is not `Ubuntu-22.04`.

## Layout

```
docs/                 specs, schemas, golden fixtures, 12 task manifests
docker/               evaluation image
src/coding_harness/
  eval/
    loader.py         manifest validation and task discovery
    patch.py          patch validation, answer normalization
    sandbox.py        Docker execution (WSL proxy on Windows)
    workspace.py      repo snapshot, git init, patch capture
    agents/entry.py   noop / reference fake agents
    fake_trace.py     synthetic traces for fake-agent runs
    grading.py        tests / answers / mutation graders
    runner.py         solve -> capture -> grade -> results
    report.py         Markdown report
    cli.py            `python -m coding_harness.eval`
  runtime/
    envelope.py       ContextEnvelope builder + message rendering
    model.py          OpenAI-compatible client (text/native tools)
    tools.py          file, patch, test, and shell tools
    loop.py           baseline context -> model -> tool loop
    trace.py          append-only trace recorder
evals/reports/        tracked baseline evidence
tests/                loader, patch, envelope, trace, and parser tests
```

## Status and next

- M0 instrument validated both directions: fake `noop` 0/12, fake `reference` 12/12.
- Trace recording is wired for fake agents and baseline runs. Every run writes `traces/<task>/r<repeat>/events.jsonl`; 4 198 baseline events validate against `docs/trace.schema.json`.
- 12-task baseline, one repeat: **DeepSeek V4.1 Flash 10/12 (83.3%)**, GLM-4.7-Flash 3/12, local qwen3-8b 1/12. GLM had two 429 rate-limit incidents; those tasks were retried separately. DeepSeek was run after the no-progress guard, the other two before it. Evidence: `evals/reports/2026-11-27-baseline/report.md`.
- No-progress guard: exact duplicate calls are blocked after two attempts, and a passing full test suite after a patch forces a finish directive. It cut DeepSeek's `py-bugfix-0007` run from 18 steps / 38 tools to 5 steps / 9 tools; it blocked 40 duplicate calls across the 12-task run.
- Not done yet: pricing/cost table, patch application inside the grade container, registry-pinned image, repeats `k > 1`.
- Next: M1 runtime hardening (approval modes, resume, compaction) behind the same eval instrument.

Design decisions and their rationale live in `docs/`. When code and docs disagree, change the doc first.