#!/usr/bin/env bash
set -e

echo "============================================================"
echo " Iniciando Entorno Cloud - Persistencia Poliglota con IA"
echo "============================================================"

if [ ! -f .env ]; then
  cp .env.example .env
fi

# Configurar los nombres de host de la red interna de Docker Compose en Codespaces
sed -i "s|^POSTGRES_HOST=.*|POSTGRES_HOST=postgres|" .env
sed -i "s|^POSTGRES_PORT=.*|POSTGRES_PORT=5432|" .env
sed -i "s|^MYSQL_HOST=.*|MYSQL_HOST=mysql|" .env
sed -i "s|^MYSQL_PORT=.*|MYSQL_PORT=3306|" .env
sed -i "s|^MONGO_HOST=.*|MONGO_HOST=mongodb|" .env
sed -i "s|^MONGO_PORT=.*|MONGO_PORT=27017|" .env
sed -i "s|^CASSANDRA_HOST=.*|CASSANDRA_HOST=cassandra|" .env
sed -i "s|^CASSANDRA_PORT=.*|CASSANDRA_PORT=9042|" .env
sed -i "s|^NEO4J_URI=.*|NEO4J_URI=bolt://neo4j:7687|" .env

# Inyectar GEMINI_API_KEY desde GitHub Codespaces Secrets si esta definida
if [ -n "${GEMINI_API_KEY:-}" ]; then
  sed -i "s|^GEMINI_API_KEY=.*|GEMINI_API_KEY=${GEMINI_API_KEY}|" .env
  echo "[OK] GEMINI_API_KEY cargada desde secretos de GitHub Codespaces."
fi

# Verificar dependencias de Python
if ! python3 -c "import django, sqlglot, google.genai" >/dev/null 2>&1; then
  echo "[1/2] Instalando dependencias de Python (requirements.txt)..."
  python3 -m pip install --no-cache-dir -r requirements.txt
else
  echo "[1/2] Dependencias de Python listas."
fi

echo "[2/2] Los 5 motores Docker ya corren en la red del Codespace. Iniciando Django en puerto 8000..."
python3 manage.py runserver 0.0.0.0:8000
