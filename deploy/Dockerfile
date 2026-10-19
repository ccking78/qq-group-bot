FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.lock /app/requirements.lock
RUN pip install --require-hashes -r requirements.lock && useradd --uid 10001 --create-home appuser && mkdir -p /var/lib/qq-pilot && chown 10001:10001 /var/lib/qq-pilot
COPY qq_pilot /app/qq_pilot
USER 10001:10001
CMD ["python", "-B", "-m", "qq_pilot.runtime"]
