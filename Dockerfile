# One image for the API and the workers. compose.yaml chooses the command.
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 LOG_TO_STDOUT=1

# Packages first, so a change in the code does not install them again.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache

# The embedding model is part of the image, so a new worker starts without a download.
# The agent user below must be able to read it.
RUN python -c "from fastembed import TextEmbedding; \
TextEmbedding('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', cache_dir='/app/.model_cache')" \
    && chmod -R a+rX .model_cache
ENV HF_HUB_OFFLINE=1

COPY migrations ./migrations
COPY data ./data
COPY repair_agent ./repair_agent

RUN useradd --no-create-home --uid 1001 agent
USER agent
CMD ["python", "-m", "repair_agent", "worker"]
