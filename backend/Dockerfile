FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv

# libmagic is used to check the type of downloaded images
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmagic1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
ENV PATH="/app/.venv/bin:$PATH"

# Install the dependencies first for better caching
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache

COPY . .

# The version the app reports: a release (1.10.0) or a dev version; set by CI
ARG CURIO_VERSION=
ENV CURIO_VERSION=${CURIO_VERSION}

# Create non-root user
RUN useradd -m -u 1000 curio && mkdir -p /app/media /app/data && chown curio:curio /app /app/media /app/data
USER curio

EXPOSE 8000

# Migrate the database first; the app does not start if that fails
CMD ["sh", "-c", "python -m app.core.migrate && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
