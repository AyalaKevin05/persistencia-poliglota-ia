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
  echo "[1/3] Instalando dependencias de Python (requirements.txt)..."
  python3 -m pip install --no-cache-dir -r requirements.txt
else
  echo "[1/3] Dependencias de Python listas."
fi

# Instalar y levantar tunel publico automatico (Cloudflare Quick Tunnel - sin login)
if ! command -v cloudflared >/dev/null 2>&1; then
  echo "[2/3] Instalando tunel publico Cloudflared..."
  ARCH=$(dpkg --print-architecture 2>/dev/null || echo "amd64")
  curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${ARCH}" -o /tmp/cloudflared
  chmod +x /tmp/cloudflared
  sudo mv /tmp/cloudflared /usr/local/bin/cloudflared
fi

pkill -f "cloudflared tunnel" >/dev/null 2>&1 || true
: > /tmp/cloudflared.log
nohup cloudflared tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:8000 >/tmp/cloudflared.log 2>&1 &

PUBLIC_URL=""
for i in $(seq 1 15); do
  PUBLIC_URL=$(grep -oE "https://[a-zA-Z0-9-]+\.trycloudflare\.com" /tmp/cloudflared.log | head -n 1 || true)
  if [ -n "$PUBLIC_URL" ]; then
    break
  fi
  sleep 1
done

echo ""
echo "============================================================"
if [ -n "$PUBLIC_URL" ]; then
  echo " ENLACE PUBLICO (CUALQUIER DISPOSITIVO / SIN CUENTA GITHUB):"
  echo "   👉  $PUBLIC_URL"
  echo " (Se destruye automaticamente cuando detengas este script)"
else
  echo " Tunel iniciando... revisa el link con: grep trycloudflare /tmp/cloudflared.log"
fi
echo "============================================================"
echo ""

echo "[3/3] Iniciando Django en puerto 8000..."
python3 manage.py runserver 0.0.0.0:8000
