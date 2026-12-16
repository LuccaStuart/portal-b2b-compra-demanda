#!/bin/bash
# Roda uma única vez, na primeira subida do Postgres, aplicando o esquema oficial
# (BDSD) na ordem correta e depois o seed de demonstração.
set -e
echo ">> Aplicando esquema oficial (BDSD): 01_estrutura.sql"
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /bdsd/01_estrutura.sql
echo ">> 02_carga_perfis.sql"
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /bdsd/02_carga_perfis.sql
for f in $(ls /bdsd/migrations/*.sql | sort); do
  echo ">> migration: $(basename "$f")"
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f "$f"
done
echo ">> seed de demonstração"
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /bdsd/seed.sql
echo ">> Banco pronto."
