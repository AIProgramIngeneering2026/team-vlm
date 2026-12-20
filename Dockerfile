FROM python:3.12-slim
WORKDIR /app
ENV PYTHONPATH=/app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY postcard postcard
COPY migrations migrations
COPY migrations_postgres migrations_postgres
COPY tests tests
COPY docs/api docs/api
COPY scripts scripts
RUN useradd --uid 10001 --create-home postcard
USER postcard
EXPOSE 8000
CMD ["python", "-m", "postcard.container"]
