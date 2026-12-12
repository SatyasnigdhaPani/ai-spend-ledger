FROM node:24-alpine AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ .
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY ledger ./ledger
RUN pip install --no-cache-dir -e ".[servers]"
COPY --from=web /web/dist ./web/dist
EXPOSE 8000
CMD ["uvicorn", "ledger.api:app", "--host", "0.0.0.0", "--port", "8000"]
