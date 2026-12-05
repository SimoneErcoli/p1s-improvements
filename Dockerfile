FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY requirements.lock ./
COPY companion ./companion
RUN pip install --no-cache-dir -r requirements.lock && pip install --no-cache-dir --no-deps . && useradd --uid 10001 --create-home companion && mkdir /app/data && chown companion:companion /app/data
USER companion
EXPOSE 8000
CMD ["uvicorn", "companion.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
