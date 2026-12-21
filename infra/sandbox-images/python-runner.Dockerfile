FROM python:3.12-slim-bookworm
RUN pip install --no-cache-dir pytest==8.4.2 ruff==0.14.8
ENV PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
