FROM python:3.12-slim
WORKDIR /app
COPY services/demanda-service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/demanda-service/demanda ./demanda
# A infra injeta PORT; 8104 é o padrão do demanda-service.
ENV PORT=8104
EXPOSE 8104
CMD ["sh", "-c", "uvicorn demanda.main:app --host 0.0.0.0 --port ${PORT}"]
