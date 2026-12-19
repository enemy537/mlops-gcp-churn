# Image for every batch step (generate / validate / snapshot / train / evaluate / drift).
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# Dependencies first: this layer is cached until pyproject.toml changes.
COPY pyproject.toml README.md ./
RUN mkdir -p src/churn && touch src/churn/__init__.py \
 && pip install ".[gcp]" && pip uninstall -y churn

COPY src ./src
RUN pip install --no-deps .

ARG GIT_SHA=dev
ARG IMAGE=local
ENV GIT_SHA=${GIT_SHA} IMAGE=${IMAGE}
RUN useradd -u 10001 -m app
USER 10001
ENTRYPOINT ["churn"]
