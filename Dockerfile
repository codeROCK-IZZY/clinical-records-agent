# Chartwise as a self-contained demo: installs, fetches the two small search models, builds the demo database from
# the synthetic dev corpus, and serves the web app and MCP server on port 7860 (Hugging Face Spaces' default).
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1 \
    CHARTWISE_DEMO=1 CHARTWISE_HTTPS=1 CHARTWISE_EMBED_IN="https://huggingface.co"
WORKDIR /home/user/app

COPY --chown=user pyproject.toml README.md LICENSE ./
COPY --chown=user src ./src
RUN pip install --no-cache-dir --user -e .

COPY --chown=user . .
RUN python scripts/fetch_models.py && chartwise seed dev

EXPOSE 7860
CMD ["chartwise", "serve", "--host", "0.0.0.0", "--port", "7860"]
