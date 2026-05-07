# ── Build stage ──────────────────────────────────────────────────────────────
# Compile / install Python deps in a temporary layer so the final image
# doesn't need build-time tools (pip cache, compilers, etc.).
FROM python:3.12-slim AS builder

WORKDIR /build

COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt


# ── Runtime stage ─────────────────────────────────────────────────────────────
FROM python:3.12-slim

# opencv-python-headless needs libglib2.0-0 and libgl1 at runtime.
# We install only these two packages to keep the image small.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        libglib2.0-0 \
        libgl1 \
 && rm -rf /var/lib/apt/lists/*

# Copy pre-built Python packages from the builder stage
COPY --from=builder /install /usr/local

WORKDIR /app

# Copy only the package source — no dev files, no __pycache__
COPY fire_risk_analyzer/ ./fire_risk_analyzer/

# Output files (daily_map.jpg + fire_risk_forecast.json) land here.
# Mount this directory as a volume to persist results on the host:
#   docker run -v "$(pwd)/output:/app/output" cp-fire-danger-map
RUN mkdir -p output
VOLUME ["/app/output"]

# Run as a non-root user for security
RUN useradd --no-create-home --shell /bin/false appuser \
 && chown appuser:appuser /app/output
USER appuser

# The HTTP server listens on this port.
EXPOSE 8000

# Default: just start the server. The /api/risks endpoint will lazily fetch
# today's map and compute risks on first request (or when ?refresh=1).
# Set ENABLE_EDITOR=true (default) for the interactive coordinate editor at /,
# or ENABLE_EDITOR=false to expose only the JSON API.
ENV ENABLE_EDITOR=false
CMD ["python", "-m", "fire_risk_analyzer.server", "--host", "0.0.0.0", "--port", "8000"]
