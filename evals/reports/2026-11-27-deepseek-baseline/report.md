# Eval report — run_20261127_125947_110f

- agent: `baseline`
- model: `deepseek-ai/DeepSeek-V4.1-Flash-1017`
- harness commit: `uncommitted`
- task set version: `7d74ad29ddc6134747519994b1b52a43e800ab3cd00cb01d1e14f7fe5e00790f`
- repeats: 1
- started: 2026-11-27T12:59:47Z

## 1. Summary

- runs: 3
- graded runs (excluding infra_error): 3
- resolved: 3
- resolved rate (graded): 100.0%
- infra_error: 0

## 2. Outcomes

| outcome | count |
|---|---|
| resolved | 3 |

## 3. By category

| category | runs | resolved | rate |
|---|---|---|---|
| bugfix-crossfile | 1 | 1 | 100.0% |
| repo-qa | 1 | 1 | 100.0% |
| test-writing | 1 | 1 | 100.0% |

## 4. By task

| task | version | repeat | outcome | resolved | f2p | p2p | steps | tokens_in | tokens_out | detail |
|---|---|---|---|---|---|---|---|---|---|---|
| py-bugfix-0007 | v1 | 1 | resolved | yes | 2/2 | 3/3 | 6 | 11613 | 1453 | f2p 2/2; p2p 3/3 |
| py-qa-0001 | v1 | 1 | resolved | yes | 0/0 | 0/0 | 3 | 4328 | 185 | answer matched=True |
| py-test-0001 | v1 | 1 | resolved | yes | 3/3 | 2/2 | 18 | 54033 | 4645 | mutation score 3/3 (1.00), threshold 1.00 |

## 5. Failures

None.

## 6. Notes

- baseline runs use a real model; token counts come from provider usage.
- cost is 0.0 until a pricing table is configured.
- traces: traces/<task>/r<repeat>/events.jsonl.
