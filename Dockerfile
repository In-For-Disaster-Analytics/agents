FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CKAN_AGENT_API_HOST=0.0.0.0 \
    CKAN_AGENT_API_PORT=8787

WORKDIR /app

COPY ckan-agent-api/pyproject.toml ckan-agent-api/uv.lock ckan-agent-api/README.md ckan-agent-api/langgraph.json ./
COPY ckan-agent-api/app ./app
COPY ckan-registration ./ckan-registration

ENV CKAN_AGENT_LEGACY_DIR=/app/ckan-registration

# Install the versions pinned in uv.lock (the ones the tests run against), then the
# service itself without resolving again. Installing straight from pyproject.toml picks
# the newest releases at build time: on 2026-12-04 that was fastapi 0.165.1, which
# answered every request with 500.
RUN pip install --no-cache-dir --upgrade pip uv \
    && uv export --frozen --no-hashes --no-emit-project -o /tmp/requirements.txt \
    && pip install --no-cache-dir -r /tmp/requirements.txt \
    && pip install --no-cache-dir --no-deps . \
    && pip uninstall -y uv \
    && rm /tmp/requirements.txt

EXPOSE 8787

CMD ["sh", "-c", "uvicorn app.main:app --host ${CKAN_AGENT_API_HOST} --port ${CKAN_AGENT_API_PORT}"]
