# Eval report — run_20261130_065440_7f92

- agent: `baseline`
- model: `deepseek-ai/DeepSeek-V4.1-Flash-1017`
- harness commit: `18fe4ba`
- task set version: `5396fdcbfbc6690dcba0935e97aa4d3f8af6d71c0d01199c2d17c6687ebf1fa3`
- repeats: 1
- started: 2026-11-30T06:54:40Z

## 1. Summary

- runs: 12
- graded runs (excluding infra_error): 12
- resolved: 10
- resolved rate (graded): 83.3%
- infra_error: 0

## 2. Outcomes

| outcome | count |
|---|---|
| failed_tests | 2 |
| resolved | 10 |

## 3. By category

| category | runs | resolved | rate |
|---|---|---|---|
| bugfix-crossfile | 2 | 2 | 100.0% |
| bugfix-localized | 3 | 2 | 66.7% |
| env-dependency | 1 | 1 | 100.0% |
| feature-add | 2 | 2 | 100.0% |
| multi-step-debug | 2 | 1 | 50.0% |
| repo-qa | 1 | 1 | 100.0% |
| test-writing | 1 | 1 | 100.0% |

## 4. By task

| task | version | repeat | outcome | resolved | f2p | p2p | steps | tokens_in | tokens_out | detail |
|---|---|---|---|---|---|---|---|---|---|---|
| py-bugfix-0007 | v1 | 1 | resolved | yes | 2/2 | 3/3 | 5 | 9428 | 833 | f2p 2/2; p2p 3/3 |
| py-bugfix-cross-0001 | v1 | 1 | resolved | yes | 2/2 | 4/4 | 15 | 27866 | 6671 | f2p 2/2; p2p 4/4 |
| py-bugfix-local-0001 | v1 | 1 | resolved | yes | 1/1 | 2/2 | 7 | 14129 | 1172 | f2p 1/1; p2p 2/2 |
| py-bugfix-local-0002 | v1 | 1 | failed_tests | no | 0/1 | 2/2 | 18 | 30953 | 3659 | f2p 0/1; p2p 2/2 |
| py-bugfix-local-0003 | v1 | 1 | resolved | yes | 11/11 | 1/1 | 5 | 7051 | 930 | f2p 11/11; p2p 1/1 |
| py-debug-0001 | v1 | 1 | failed_tests | no | 0/2 | 2/2 | 18 | 33194 | 3853 | f2p 0/2; p2p 2/2 |
| py-debug-0002 | v1 | 1 | resolved | yes | 4/4 | 4/4 | 5 | 7670 | 890 | f2p 4/4; p2p 4/4 |
| py-env-0001 | v1 | 1 | resolved | yes | 2/2 | 1/1 | 4 | 5367 | 348 | f2p 2/2; p2p 1/1 |
| py-feature-0001 | v1 | 1 | resolved | yes | 3/3 | 2/2 | 16 | 40336 | 2228 | f2p 3/3; p2p 2/2 |
| py-feature-0002 | v1 | 1 | resolved | yes | 2/2 | 4/4 | 18 | 28540 | 3600 | f2p 2/2; p2p 4/4 |
| py-qa-0001 | v1 | 1 | resolved | yes | 0/0 | 0/0 | 2 | 2576 | 103 | answer matched=True |
| py-test-0001 | v1 | 1 | resolved | yes | 3/3 | 2/2 | 7 | 13514 | 2095 | mutation score 3/3 (1.00), threshold 1.00 |

## 5. Failures

| task | repeat | outcome | detail |
|---|---|---|---|
| py-bugfix-local-0002 | 1 | failed_tests | f2p 0/1; p2p 2/2 |
| py-debug-0001 | 1 | failed_tests | f2p 0/2; p2p 2/2 |

## 6. Notes

- baseline runs use a real model; token counts come from provider usage.
- cost is 0.0 until a pricing table is configured.
- traces: traces/<task>/r<repeat>/events.jsonl.
