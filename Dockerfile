FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv/backend
# Dependencies first, so a code change does not install them again.
COPY backend/pyproject.toml ./
RUN mkdir app && touch app/__init__.py && pip install --no-cache-dir -e .
COPY backend/app ./app
COPY data /srv/data
COPY --from=web /web/dist /srv/frontend/dist
RUN useradd --no-create-home twiggy && chown twiggy /srv
USER twiggy
# One worker: live updates are passed between requests in memory. The shutdown limit is for
# open event streams, which never finish by themselves.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*' --timeout-graceful-shutdown 5"]
