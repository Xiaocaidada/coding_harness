# M0 evaluation image: Python 3.12 + pytest.
# Build:
#   docker build -t coding-harness-eval-py312:m0 -f docker/eval-py312.Dockerfile .
# Then pin the resulting image ID in task manifests.
FROM python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

RUN pip install --no-cache-dir \
    -i "${PIP_INDEX_URL}" \
    pytest==8.3.4