# Builds the page, then puts it beside the Python program that serves it.

FROM node:24-slim AS page
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY invoices.csv playbook.json sample_replies.md ./
COPY evals evals
COPY scripts scripts
COPY app app
COPY --from=page /web/dist web/dist

# Everything the agent remembers is in /app/var, so that is the folder to keep.
RUN useradd --create-home agent && mkdir var && chown agent var
USER agent
VOLUME /app/var

# Inside a container the program must accept connections from outside it.
# Publish the port to 127.0.0.1 only, because the workspace has no login.
ENV HOST=0.0.0.0 PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"]
CMD ["python", "-m", "app"]
