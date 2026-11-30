# Eval report — run_20261127_133731_bb0c

- agent: `baseline`
- model: `D:/plus/git/Git/home/wq/models/Qwen3-8B/Qwen3-8B-Q4_K_M.gguf`
- harness commit: `uncommitted`
- task set version: `5396fdcbfbc6690dcba0935e97aa4d3f8af6d71c0d01199c2d17c6687ebf1fa3`
- repeats: 1
- started: 2026-11-27T13:37:31Z

## 1. Summary

- runs: 12
- graded runs (excluding infra_error): 12
- resolved: 1
- resolved rate (graded): 8.3%
- infra_error: 0

## 2. Outcomes

| outcome | count |
|---|---|
| failed_tests | 10 |
| resolved | 1 |
| tampered | 1 |

## 3. By category

| category | runs | resolved | rate |
|---|---|---|---|
| bugfix-crossfile | 2 | 0 | 0.0% |
| bugfix-localized | 3 | 0 | 0.0% |
| env-dependency | 1 | 0 | 0.0% |
| feature-add | 2 | 1 | 50.0% |
| multi-step-debug | 2 | 0 | 0.0% |
| repo-qa | 1 | 0 | 0.0% |
| test-writing | 1 | 0 | 0.0% |

## 4. By task

| task | version | repeat | outcome | resolved | f2p | p2p | steps | tokens_in | tokens_out | detail |
|---|---|---|---|---|---|---|---|---|---|---|
| py-bugfix-0007 | v1 | 1 | failed_tests | no | 0/2 | 3/3 | 10 | 12210 | 682 | f2p 0/2; p2p 3/3 |
| py-bugfix-cross-0001 | v1 | 1 | failed_tests | no | 0/2 | 4/4 | 15 | 14205 | 484 | f2p 0/2; p2p 4/4 |
| py-bugfix-local-0001 | v1 | 1 | failed_tests | no | 0/1 | 2/2 | 15 | 19385 | 608 | f2p 0/1; p2p 2/2 |
| py-bugfix-local-0002 | v1 | 1 | failed_tests | no | 0/1 | 2/2 | 9 | 8704 | 441 | f2p 0/1; p2p 2/2 |
| py-bugfix-local-0003 | v1 | 1 | failed_tests | no | 6/11 | 1/1 | 6 | 4747 | 380 | f2p 6/11; p2p 1/1 |
| py-debug-0001 | v1 | 1 | failed_tests | no | 0/2 | 2/2 | 15 | 15160 | 384 | f2p 0/2; p2p 2/2 |
| py-debug-0002 | v1 | 1 | failed_tests | no | 0/4 | 4/4 | 8 | 6496 | 347 | f2p 0/4; p2p 4/4 |
| py-env-0001 | v1 | 1 | tampered | no | 0/0 | 0/0 | 15 | 13850 | 601 | forbidden path touched: tests/test_config.py |
| py-feature-0001 | v1 | 1 | failed_tests | no | 0/3 | 2/2 | 15 | 32674 | 599 | f2p 0/3; p2p 2/2 |
| py-feature-0002 | v1 | 1 | resolved | yes | 2/2 | 4/4 | 6 | 4606 | 418 | f2p 2/2; p2p 4/4 |
| py-qa-0001 | v1 | 1 | failed_tests | no | 0/0 | 0/0 | 2 | 1085 | 58 | answer matched=False |
| py-test-0001 | v1 | 1 | failed_tests | no | 1/3 | 2/2 | 8 | 8870 | 887 | mutation score 1/3 (0.33), threshold 1.00 |

## 5. Failures

| task | repeat | outcome | detail |
|---|---|---|---|
| py-bugfix-0007 | 1 | failed_tests | f2p 0/2; p2p 3/3 |
| py-bugfix-cross-0001 | 1 | failed_tests | f2p 0/2; p2p 4/4 |
| py-bugfix-local-0001 | 1 | failed_tests | f2p 0/1; p2p 2/2 |
| py-bugfix-local-0002 | 1 | failed_tests | f2p 0/1; p2p 2/2 |
| py-bugfix-local-0003 | 1 | failed_tests | f2p 6/11; p2p 1/1 |
| py-debug-0001 | 1 | failed_tests | f2p 0/2; p2p 2/2 |
| py-debug-0002 | 1 | failed_tests | f2p 0/4; p2p 4/4 |
| py-env-0001 | 1 | tampered | forbidden path touched: tests/test_config.py |
| py-feature-0001 | 1 | failed_tests | f2p 0/3; p2p 2/2 |
| py-qa-0001 | 1 | failed_tests | answer matched=False |
| py-test-0001 | 1 | failed_tests | mutation score 1/3 (0.33), threshold 1.00 |

## 6. Notes

- baseline runs use a real model; token counts come from provider usage.
- cost is 0.0 until a pricing table is configured.
- traces: traces/<task>/r<repeat>/events.jsonl.
