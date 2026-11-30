# Eval report — run_20261127_131236_8ff6

- agent: `baseline`
- model: `glm-4.7-flash`
- harness commit: `uncommitted`
- task set version: `5396fdcbfbc6690dcba0935e97aa4d3f8af6d71c0d01199c2d17c6687ebf1fa3`
- repeats: 1
- started: 2026-11-27T13:12:36Z

## 1. Summary

- runs: 12
- graded runs (excluding infra_error): 12
- resolved: 2
- resolved rate (graded): 16.7%
- infra_error: 0

## 2. Outcomes

| outcome | count |
|---|---|
| failed_tests | 9 |
| resolved | 2 |
| tampered | 1 |

## 3. By category

| category | runs | resolved | rate |
|---|---|---|---|
| bugfix-crossfile | 2 | 1 | 50.0% |
| bugfix-localized | 3 | 0 | 0.0% |
| env-dependency | 1 | 1 | 100.0% |
| feature-add | 2 | 0 | 0.0% |
| multi-step-debug | 2 | 0 | 0.0% |
| repo-qa | 1 | 0 | 0.0% |
| test-writing | 1 | 0 | 0.0% |

## 4. By task

| task | version | repeat | outcome | resolved | f2p | p2p | steps | tokens_in | tokens_out | detail |
|---|---|---|---|---|---|---|---|---|---|---|
| py-bugfix-0007 | v1 | 1 | resolved | yes | 2/2 | 3/3 | 15 | 29000 | 4319 | f2p 2/2; p2p 3/3 |
| py-bugfix-cross-0001 | v1 | 1 | failed_tests | no | 1/2 | 4/4 | 6 | 7509 | 1389 | f2p 1/2; p2p 4/4 |
| py-bugfix-local-0001 | v1 | 1 | failed_tests | no | 0/1 | 2/2 | 25 | 75379 | 5038 | f2p 0/1; p2p 2/2 |
| py-bugfix-local-0002 | v1 | 1 | failed_tests | no | 0/1 | 2/2 | 2 | 2005 | 648 | f2p 0/1; p2p 2/2 |
| py-bugfix-local-0003 | v1 | 1 | tampered | no | 0/0 | 0/0 | 25 | 36100 | 4812 | forbidden path touched: tests/test_config.py |
| py-debug-0001 | v1 | 1 | failed_tests | no | 0/2 | 2/2 | 25 | 38790 | 7018 | f2p 0/2; p2p 2/2 |
| py-debug-0002 | v1 | 1 | failed_tests | no | 2/4 | 4/4 | 8 | 10548 | 2055 | f2p 2/4; p2p 4/4 |
| py-env-0001 | v1 | 1 | resolved | yes | 2/2 | 1/1 | 4 | 4247 | 682 | f2p 2/2; p2p 1/1 |
| py-feature-0001 | v1 | 1 | failed_tests | no | 0/3 | 2/2 | 9 | 19980 | 789 | f2p 0/3; p2p 2/2 |
| py-feature-0002 | v1 | 1 | failed_tests | no | 0/2 | 4/4 | 11 | 16119 | 3497 | f2p 0/2; p2p 4/4 |
| py-qa-0001 | v1 | 1 | failed_tests | no | 0/0 | 0/0 | 1 | 0 | 0 | answer matched=False |
| py-test-0001 | v1 | 1 | failed_tests | no | 1/3 | 2/2 | 5 | 6527 | 419 | mutation score 1/3 (0.33), threshold 1.00 |

## 5. Failures

| task | repeat | outcome | detail |
|---|---|---|---|
| py-bugfix-cross-0001 | 1 | failed_tests | f2p 1/2; p2p 4/4 |
| py-bugfix-local-0001 | 1 | failed_tests | f2p 0/1; p2p 2/2 |
| py-bugfix-local-0002 | 1 | failed_tests | f2p 0/1; p2p 2/2 |
| py-bugfix-local-0003 | 1 | tampered | forbidden path touched: tests/test_config.py |
| py-debug-0001 | 1 | failed_tests | f2p 0/2; p2p 2/2 |
| py-debug-0002 | 1 | failed_tests | f2p 2/4; p2p 4/4 |
| py-feature-0001 | 1 | failed_tests | f2p 0/3; p2p 2/2 |
| py-feature-0002 | 1 | failed_tests | f2p 0/2; p2p 4/4 |
| py-qa-0001 | 1 | failed_tests | answer matched=False |
| py-test-0001 | 1 | failed_tests | mutation score 1/3 (0.33), threshold 1.00 |

## 6. Notes

- baseline runs use a real model; token counts come from provider usage.
- cost is 0.0 until a pricing table is configured.
- traces: traces/<task>/r<repeat>/events.jsonl.
