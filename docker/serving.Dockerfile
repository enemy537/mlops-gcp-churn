# Multi-stage: build wheels in a fat stage, copy only what runs into a slim stage.
FROM python:3.12-slim AS builder
ENV PIP_NO_CACHE_DIR=1
COPY serving/requirements.txt /tmp/requirements.txt
RUN pip wheel --wheel-dir /wheels -r /tmp/requirements.txt

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/* && rm -rf /wheels \
 && useradd -u 10001 -m app
WORKDIR /srv
COPY serving/app ./app
ARG GIT_SHA=dev
ENV GIT_SHA=${GIT_SHA}
USER 10001
EXPOSE 8080
# One uvicorn worker per container: Kubernetes (HPA) does the horizontal scaling,
# so we size pods small and predictable instead of forking workers inside them.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
