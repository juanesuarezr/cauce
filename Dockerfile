FROM node:22-slim AS web
WORKDIR /src
COPY apps/web/package.json apps/web/package-lock.json apps/web/
RUN npm --prefix apps/web ci --no-fund --no-audit
COPY apps/web apps/web
COPY content content
RUN npm --prefix apps/web run build

FROM python:3.13-slim
# The client must be as new as the server, or copies cannot be made.
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-common ca-certificates \
 && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
 && apt-get install -y --no-install-recommends postgresql-client-18 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra server
COPY apps/server apps/server
COPY rules rules
COPY spec spec
COPY LICENSE NOTICE THIRD_PARTY_NOTICES.md ./
COPY --from=web /src/apps/web/dist apps/web/dist
RUN useradd --uid 10001 cauce && mkdir /datos && chown cauce /datos
USER cauce
ENV PATH=/app/.venv/bin:$PATH PYTHONPATH=/app/apps/server PYTHONUNBUFFERED=1 DJANGO_SETTINGS_MODULE=cauce.settings CAUCE_MODE=server CAUCE_DATA_DIR=/datos
VOLUME /datos
EXPOSE 8000
CMD ["waitress-serve", "--listen=0.0.0.0:8000", "--threads=16", "--ident=", "--max-request-body-size=31457280", "cauce.wsgi:application"]
