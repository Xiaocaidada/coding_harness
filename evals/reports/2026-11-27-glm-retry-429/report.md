# Eval report — run_20261127_134607_6d9a

- agent: `baseline`
- model: `glm-4.7-flash`
- harness commit: `uncommitted`
- task set version: `1650f25b1ae740b4f760dc4a3ef3d10c39ef99ee7e4d15f23e0be7beec2acfa8`
- repeats: 1
- started: 2026-11-27T13:46:07Z

## 1. Summary

- runs: 2
- graded runs (excluding infra_error): 2
- resolved: 1
- resolved rate (graded): 50.0%
- infra_error: 0

## 2. Outcomes

| outcome | count |
|---|---|
| failed_tests | 1 |
| resolved | 1 |

## 3. By category

| category | runs | resolved | rate |
|---|---|---|---|
| feature-add | 1 | 0 | 0.0% |
| repo-qa | 1 | 1 | 100.0% |

## 4. By task

| task | version | repeat | outcome | resolved | f2p | p2p | steps | tokens_in | tokens_out | detail |
|---|---|---|---|---|---|---|---|---|---|---|
| py-feature-0001 | v1 | 1 | failed_tests | no | 0/3 | 2/2 | 12 | 27869 | 2039 | f2p 0/3; p2p 2/2 |
| py-qa-0001 | v1 | 1 | resolved | yes | 0/0 | 0/0 | 2 | 2313 | 337 | answer matched=True |

## 5. Failures

| task | repeat | outcome | detail |
|---|---|---|---|
| py-feature-0001 | 1 | failed_tests | f2p 0/3; p2p 2/2 |

## 6. Notes

- baseline runs use a real model; token counts come from provider usage.
- cost is 0.0 until a pricing table is configured.
- traces: traces/<task>/r<repeat>/events.jsonl.
