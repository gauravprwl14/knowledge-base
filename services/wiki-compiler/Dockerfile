FROM python:3.11-slim AS base
WORKDIR /app

FROM base AS dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM dependencies AS development
ENV PYTHONUNBUFFERED=1
COPY . .
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8012", "--reload"]

FROM dependencies AS production
COPY app ./app
ENV PYTHONUNBUFFERED=1
# Run as non-root user (security best practice).
RUN addgroup --system kms && adduser --system --ingroup kms kms \
    && mkdir -p /app/wiki \
    && chown -R kms:kms /app/wiki
USER kms
EXPOSE 8012
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8012"]
