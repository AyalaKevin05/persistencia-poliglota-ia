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

# Verificar que Docker este disponible (no estar en Recovery Mode)
if ! command -v docker >/dev/null 2>&1; then
  echo "[ERROR] El Codespace esta en Recovery Mode (sin Docker)."
  echo "Solucion: ejecuta 'git pull', luego presiona Ctrl+Shift+P y elige 'Codespaces: Rebuild Container'."
  exit 1
fi

# Asegurar que el demonio Docker interno este activo
if ! docker info >/dev/null 2>&1; then
  echo "[INFO] Iniciando demonio Docker interno..."
  if [ -x /usr/local/share/docker-init.sh ]; then
    sudo /usr/local/share/docker-init.sh >/tmp/dockerd.log 2>&1 &
  else
    sudo dockerd >/tmp/dockerd.log 2>&1 &
  fi
  for i in $(seq 1 20); do
    if docker info >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done
fi

# Asegurar dependencias de Python instaladas
if ! python3 -c "import django, sqlglot, google.genai" >/dev/null 2>&1; then
  echo "[INFO] Instalando dependencias de Python (requirements.txt)..."
  python3 -m pip install -r requirements.txt
fi

echo "[1/2] Levantando los 5 contenedores Docker (PostgreSQL, MySQL, MongoDB, Cassandra, Neo4j)..."
docker compose up -d

echo "[INFO] Esperando 35s a que MySQL, Neo4j y Cassandra inicialicen puertos..."
sleep 35
docker compose ps

echo "[2/2] Iniciando servidor web Django en puerto 8000..."
python3 manage.py runserver 0.0.0.0:8000
