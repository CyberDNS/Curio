#!/bin/bash

# Install backend dependencies
if [ -f /workspace/backend/pyproject.toml ]; then
    cd /workspace/backend && uv sync
fi

# Install frontend dependencies
if [ -f /workspace/frontend/package.json ]; then
    cd /workspace/frontend && npm ci
fi

echo "Development environment ready!"
