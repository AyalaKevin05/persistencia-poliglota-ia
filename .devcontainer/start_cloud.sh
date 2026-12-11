#!/usr/bin/env bash
set -e

echo "============================================================"
echo " Iniciando Entorno Cloud - Persistencia Poliglota con IA"
echo "============================================================"

if [ ! -f .env ]; then
  cp .env.example .env
fi

# Si GEMINI_API_KEY existe como Secret de GitHub Codespaces, inyectarla en .env
if [ -n "${GEMINI_API_KEY:-}" ]; then
  sed -i "s|^GEMINI_API_KEY=.*|GEMINI_API_KEY=${GEMINI_API_KEY}|" .env
  echo "[OK] GEMINI_API_KEY cargada desde secretos del entorno Cloud."
fi

echo "[1/2] Levantando los 5 contenedores Docker (PostgreSQL, MySQL, MongoDB, Cassandra, Neo4j)..."
docker compose up -d

echo "[2/2] Iniciando servidor web Django en puerto 8000..."
python manage.py runserver 0.0.0.0:8000
