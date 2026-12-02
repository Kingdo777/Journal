ARG PYTHON_IMAGE=python:3.11-slim
FROM ${PYTHON_IMAGE}

WORKDIR /app
ENV WORKLOG_DATA_DIR=/data
ENV CODEX_HOME=/codex
RUN useradd --uid 1000 --user-group --create-home journal \
    && install -d -m 700 -o journal -g journal /data

COPY . .

USER journal
EXPOSE 3002
ENTRYPOINT ["python", "-B", "-u", "/app/server.py"]
