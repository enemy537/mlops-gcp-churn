FROM python:3.12-slim
RUN pip install --no-cache-dir "mlflow==2.22.0" "sqlalchemy>=2.0,<2.1" \
      psycopg2-binary google-cloud-storage \
 && useradd -u 10001 -m mlflow
USER 10001
EXPOSE 5000
ENTRYPOINT ["mlflow", "server"]
