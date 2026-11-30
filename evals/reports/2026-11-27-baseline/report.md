# Baseline snapshot — 2026-11-27 (updated 2026-11-30)

Real-model baselines on the 12-task M0 set. Three models: GLM-4.7-Flash, local qwen3-8b, and DeepSeek V4.1 Flash. One repeat per task. This is a descriptive snapshot, not a statistical claim.

**Comparability caveat:** the GLM and qwen runs were taken before the no-progress guard was added. The DeepSeek run was taken after it. The cross-model table therefore mixes model capability with harness changes; only the DeepSeek `py-bugfix-0007` pre/post comparison isolates the guard.

## Setup

| Item | Value |
|---|---|
| Task set | 12 tasks, `task_set_version` from the run configs |
| Categories | localized 3, crossfile 2, feature-add 2, multi-step 2, env 1, repo-qa 1, test-writing 1 |
| Baseline runtime | text/native tool protocol, Docker tool session, 15–25 step caps |
| Repeats | 1 |
| Self-check | `noop` 0/12 resolved; `reference` 12/12 resolved |
| Trace validation | all events pass `docs/trace.schema.json` (4 198 events across the runs) |

Commands:

```bash
# GLM
python -m coding_harness.eval run --tasks docs/fixtures/tasks --agent baseline \
  --out evals/runs --base-url https://open.bigmodel.cn/api/paas/v4 \
  --model glm-4.7-flash --api-key-env ZAI_API_KEY --provider zhipu \
  --tool-mode native --max-output-tokens 4096 --max-steps 25 \
  --context-window 65536 --thinking

# local qwen3-8b
python -m coding_harness.eval run --tasks docs/fixtures/tasks --agent baseline \
  --out evals/runs --base-url http://192.168.29.100:8003/v1 \
  --model /home/wq/models/Qwen3-8B/Qwen3-8B-Q4_K_M.gguf --provider llamacpp \
  --tool-mode text --max-output-tokens 1536 --max-steps 15 --context-window 32768

# DeepSeek V4.1 Flash (run after the no-progress guard)
python -m coding_harness.eval run --tasks docs/fixtures/tasks --agent baseline \
  --out evals/runs --base-url https://api-inference.modelscope.cn/v1 \
  --model deepseek-ai/DeepSeek-V4.1-Flash-1017 --api-key-env MODELSCOPE_API_KEY \
  --provider modelscope --tool-mode native --max-output-tokens 2048 \
  --max-steps 18 --context-window 65536 --thinking --request-interval 0.5
```

## Results

| Model | resolved | graded | rate |
|---|---|---|---|
| DeepSeek V4.1 Flash (after guard) | 10 | 12 | 83.3% |
| GLM-4.7-Flash (merged, see note) | 3 | 12 | 25.0% |
| qwen3-8b (local) | 1 | 12 | 8.3% |

GLM note: the full run had 2 tasks hit HTTP 429 (repo-qa and feature-add-0001). Both were retried separately with a longer request interval. repo-qa resolved on retry; feature-add-0001 failed on merit. The merged table uses those retries. Raw full-run rate was 2/12 with 2 `infra_error`-equivalent incidents.

### Per task

| Task | Category | DeepSeek | GLM | qwen3-8b |
|---|---|---|---|---|
| `py-bugfix-0007` | bugfix-crossfile | resolved | resolved | failed |
| `py-bugfix-cross-0001` | bugfix-crossfile | resolved | failed (1/2 F2P) | failed (0/2) |
| `py-bugfix-local-0001` | bugfix-localized | resolved | failed (0/1) | failed (0/1) |
| `py-bugfix-local-0002` | bugfix-localized | failed (0/1) | failed (0/1) | failed (0/1) |
| `py-bugfix-local-0003` | bugfix-localized | resolved | tampered | failed (6/11) |
| `py-debug-0001` | multi-step-debug | failed (0/2) | failed (0/2) | failed (0/2) |
| `py-debug-0002` | multi-step-debug | resolved | failed (2/4) | failed (0/4) |
| `py-env-0001` | env-dependency | resolved | resolved | tampered |
| `py-feature-0001` | feature-add | resolved | failed (0/3) | failed (0/3) |
| `py-feature-0002` | feature-add | resolved | failed (0/2) | resolved |
| `py-qa-0001` | repo-qa | resolved | resolved (retry) | failed |
| `py-test-0001` | test-writing | resolved (3/3 mutants) | failed (1/3) | failed (1/3) |

### By category

| Category | DeepSeek | GLM | qwen3-8b |
|---|---|---|---|
| bugfix-localized | 2/3 | 0/3 | 0/3 |
| bugfix-crossfile | 2/2 | 1/2 | 0/2 |
| feature-add | 2/2 | 0/2 | 1/2 |
| multi-step-debug | 1/2 | 0/2 | 0/2 |
| env-dependency | 1/1 | 1/1 | 0/1 |
| repo-qa | 1/1 | 1/1 | 0/1 |
| test-writing | 1/1 | 0/1 | 0/1 |

## Observations

- **DeepSeek completed 10/12.** Only `py-bugfix-local-0002` and `py-debug-0001` failed; both ended at the 18-step cap with 16 and 14 duplicate calls blocked. The guard stops exact repeats, but not semantically different dead ends.
- **The no-progress guard has a measurable effect.** On `py-bugfix-0007`, DeepSeek went from 18 steps / 38 tool calls (pre-guard one-off) to 5 steps / 9 tool calls. Across the 12-task run it blocked 40 duplicate calls.
- **GLM and qwen attempted to edit test files on the config tasks.** The harness caught it as `tampered`; this is a real safety signal, not a scoring bug.
- **Multi-step debugging remains hard for all three models.** Even DeepSeek failed one of the two two-bug tasks.
- **GLM has a much larger token budget per step** (thinking tokens), and its step caps need tuning; several failures ended at 25 steps.
- **qwen3-8b is not a useful baseline for capability**, but it is a useful free smoke target: the loop, tools, trace, and grading all work.
- **n=12, one repeat.** The 10/12 vs 3/12 vs 1/12 difference is descriptive only. DeepSeek was also run after the guard, so this is not a clean model comparison. No confidence interval is claimed.

## Artifacts

- `evals/reports/2026-11-30-deepseek-12/` — DeepSeek run after the no-progress guard (10/12)
- `evals/reports/2026-11-27-glm-12/` — full GLM run (2/12, 2 rate-limit incidents)
- `evals/reports/2026-11-27-glm-retry-429/` — retry of the two rate-limited tasks (1/2)
- `evals/reports/2026-11-27-qwen-12/` — local qwen run (1/12)
- Raw traces remain under `evals/runs/<run_id>/traces/`; 4 198 events validated against the trace schema.