# SW-01: build em múltiplos estágios e execução com usuário sem privilégios.

# ---------- estágio 1: instala as dependências num ambiente virtual ----------
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"
COPY services/demanda-service/requirements.txt /tmp/requirements.txt
RUN pip install --upgrade pip && pip install -r /tmp/requirements.txt

# ---------- estágio 2: imagem final, só com o necessário para rodar ----------
FROM python:3.12-slim
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY services/demanda-service/demanda ./demanda
# Contratos dos eventos, registrados no Schema Registry no startup (CT-E07).
COPY comum/contratos/*.schema.json ./contratos/
ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CONTRATOS_DIR=/app/contratos \
    PORT=8104
USER 10001:10001
EXPOSE 8104
# A infra injeta PORT; 8104 é o padrão do demanda-service.
CMD ["sh", "-c", "exec uvicorn demanda.main:app --host 0.0.0.0 --port ${PORT}"]
