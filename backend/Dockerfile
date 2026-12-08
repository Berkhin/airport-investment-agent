# ---------------------------------------------------------------------------
# Airport Investment Agent - backend image
# Python 3.12 slim, installs the package from pyproject.toml, seeds SQLite on
# start, then serves the FastAPI app with uvicorn on port 8000.
# ---------------------------------------------------------------------------
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install the project (and its dependencies) from pyproject.toml.
COPY pyproject.toml ./
COPY app ./app
RUN pip install --upgrade pip && pip install .

EXPOSE 8000

# Seed the SQLite database (idempotent) before starting the API so the first
# request is always served against a populated catalogue.
CMD ["sh", "-c", "python -m app.data.seed_data && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
