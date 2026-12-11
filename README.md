# Proyecto Final: Persistencia Políglota con Agentes de IA

**Institución:** Politécnico Colombiano Jaime Isaza Cadavid  
**Asignatura:** Bases de Datos II  
**Docente:** Manolo Pájaro Borrás  

Aplicación web modular en **Python + Django** que orquesta un flujo multi-agente impulsado por **Google Gemini** sobre contenedores **Docker** para recibir cualquier script SQL (**MySQL** o **PostgreSQL**), detectar estrictamente su dialecto, validar y autocorregir errores de sintaxis y semántica, inspeccionar su catálogo `information_schema`, poblar datos sintéticos respetando el orden topológico e integridad referencial, y migrar automáticamente tanto el esquema como los registros hacia tres paradigmas NoSQL:
- **Documental:** MongoDB (`poliglota_nosql`)
- **Columnar:** Apache Cassandra (`poliglota_ks`)
- **Grafos:** Neo4j (`bolt://127.0.0.1:7687` / Browser `http://127.0.0.1:7474`)

---

## Arquitectura del Sistema

```mermaid
flowchart LR
    UI["Interfaz Web Django\n(Carga SQL + Consola + Auditoría)"] --> ORCH["Orquestador Asíncrono\n(Hilos en 2do Plano)"]
    ORCH --> S1["Etapa 1: Detección Léxica\nsqlglot + Docker ROLLBACK + Gemini"]
    S1 --> S2["Etapa 2: Materialización DDL\ne Inspección information_schema"]
    S2 --> S3["Etapa 3: Poblado Sintético\nOrden Topológico PK/FK"]
    S3 --> S4["Etapa 4: Agente MongoDB\n(Embebido vs Referencia)"]
    S3 --> S5["Etapa 5: Agente Cassandra\n(Query-Driven CQL)"]
    S3 --> S6["Etapa 6: Agente Neo4j\n(Nodos y Relaciones Cypher)"]
```

### Estructura Modular por Capas

```text
persistencia-poliglota-ia/
├── agents/                              # Capa de Lógica de Negocio y Agentes IA
│   ├── orchestrator.py                  # Orquestación asíncrona de las 6 etapas en hilos
│   ├── stage1_detector_fixer.py         # Limpieza léxica, sqlglot, ROLLBACK y reparación Gemini
│   ├── stage2_materializer_inspector.py # Materialización DDL y lectura de information_schema
│   ├── stage3_synthetic_populator.py    # Orden topológico Kahn y poblado sintético exacto
│   ├── stage4_mongo_agent.py            # Modelado híbrido documental y carga en MongoDB
│   ├── stage5_cassandra_agent.py        # Modelado desnormalizado CQL y carga en Cassandra
│   └── stage6_neo4j_agent.py            # Grafo etiquetado Cypher y carga en Neo4j
├── infrastructure/                      # Capa de Acceso a Datos y Configuración Segura
│   ├── env_config.py                    # Lectura exclusiva por variables de entorno (.env)
│   ├── gemini_client.py                 # Cliente oficial google-genai
│   ├── sql_connector.py                 # Conector unificado PostgreSQL (psycopg) y MySQL (PyMySQL)
│   ├── mongo_connector.py               # Conector MongoDB (pymongo)
│   ├── cassandra_connector.py           # Conector Cassandra (cassandra-driver + respaldo cqlsh)
│   ├── neo4j_connector.py               # Conector Neo4j (Bolt driver oficial)
│   └── serializers.py                   # Normalización de tipos SQL -> JSON/NoSQL
├── webapp/                              # Capa de Presentación Web (Django MVC/MVT)
│   ├── views.py                         # Endpoints REST JSON y descarga de SQL corregido
│   ├── urls.py                          # Rutas de la aplicación
│   ├── templates/webapp/index.html      # Interfaz principal con visor de auditoría
│   └── static/webapp/                   # Estilos CSS y cliente asíncrono JS
├── config/                              # Configuración base del servidor Django
├── ejemplos_sql/                        # Batería de scripts SQL con errores intencionales
│   ├── mysql_ecommerce_con_errores.sql
│   └── postgres_universidad_con_errores.sql
├── docs/
│   └── GUIA_SUSTENTACION_E_INFORME.md   # Plantilla de informe técnico, comandos y guion de video
├── docker-compose.yml                   # Los 5 motores de bases de datos contenedorizados
├── requirements.txt                     # Dependencias de Python
├── .env.example                         # Plantilla segura de variables de entorno (sin claves reales)
└── .gitignore                           # Exclusión estricta de .env, venv/ y cachés
```

---

## Requisitos Previos

1. **Docker Desktop** instalado y en ejecución.
2. **Python 3.11 o 3.12**.
3. Una API Key activa de **Google Gemini** (`GEMINI_API_KEY` desde [Google AI Studio](https://aistudio.google.com/)).

---

## Guía Paso a Paso de Instalación y Ejecución

### Paso 1: Configurar el archivo `.env`

Copia la plantilla `.env.example` a `.env` y asigna tu clave real en `GEMINI_API_KEY`:

```powershell
Copy-Item .env.example .env
```

Edita `.env` y reemplaza:
```env
GEMINI_API_KEY=AIzaSy...tu_clave_real_aqui
```
*(El archivo `.env` está protegido en `.gitignore` para no exponer credenciales nunca).*

### Paso 2: Levantar los 5 contenedores Docker

Ejecuta desde la raíz del proyecto:

```powershell
docker compose up -d
```

Verifica que los cinco contenedores estén saludables (`healthy` / `Up`):

```powershell
docker compose ps
```

> **Nota sobre Apache Cassandra y Neo4j:** Cassandra suele tardar entre **35 y 60 segundos** en terminar de inicializar su puerto CQL `9042` la primera vez que arranca. En la esquina superior derecha de la interfaz web cuentas con el botón **"Verificar"** con indicadores luminosos en vivo para los 5 motores y Gemini.

| Servicio | Contenedor | Puerto en Host | Credenciales por defecto (`.env.example`) |
| :--- | :--- | :--- | :--- |
| **PostgreSQL 16** | `poliglota_postgres` | `5435` | `poliglota_user` / `poliglota_pass` (BD: `poliglota_sandbox`) |
| **MySQL 8.0** | `poliglota_mysql` | `3307` | `poliglota_user` / `poliglota_pass` (BD: `poliglota_sandbox`) |
| **MongoDB 7.0** | `poliglota_mongodb` | `27017` | `poliglota_admin` / `poliglota_pass` (BD: `poliglota_nosql`) |
| **Apache Cassandra 4.1** | `poliglota_cassandra` | `9042` | Sin usuario / Keyspace: `poliglota_ks` |
| **Neo4j 5 Community** | `poliglota_neo4j` | `7474` (Web) / `7687` (Bolt) | `neo4j` / `poliglota_pass` |

### Paso 3: Crear entorno virtual e instalar dependencias

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Paso 4: Iniciar la interfaz web en Django

```powershell
python manage.py runserver 8000
```

Abre tu navegador en: **http://127.0.0.1:8000/**

---

## Ejecución en la Web / Nube desde Cualquier Navegador (GitHub Codespaces)

El proyecto incluye configuración nativa en `.devcontainer/devcontainer.json` (con *Docker-in-Docker* y 8 GB de RAM) para ejecutar **Django + los 5 contenedores** directamente en la nube desde cualquier computador (ideal para pruebas remotas o sustentación en vivo en la universidad):

1. En tu repositorio de GitHub, ve a **Settings → Secrets and variables → Codespaces** y crea el secreto `GEMINI_API_KEY` con tu clave real (o edita `.env` dentro del Codespace).
2. Haz clic en el botón verde **Code → pestaña Codespaces → Create codespace on main** (selecciona máquina de **4-core / 8 GB RAM**).
3. En la terminal del Codespace ejecuta:
   ```bash
   bash .devcontainer/start_cloud.sh
   ```
4. GitHub abrirá automáticamente una URL web (`https://...-8000.app.github.dev`) con la interfaz activa y el puerto `7474` para Neo4j Browser.

---

## Verificación Manual de Datos en Cada Motor (Para Evidencias y Sustentación)

Una vez ejecutado el flujo desde la interfaz web, puedes comprobar los datos directamente en cada contenedor:

### 1. PostgreSQL / MySQL
- **PostgreSQL:**
  ```powershell
  docker exec -it poliglota_postgres psql -U poliglota_user -d poliglota_sandbox -c "\dt"
  ```
- **MySQL:**
  ```powershell
  docker exec -it poliglota_mysql mysql -upoliglota_user -ppoliglota_pass poliglota_sandbox -e "SHOW TABLES;"
  ```

### 2. MongoDB (`mongosh` o MongoDB Compass)
- URI para **MongoDB Compass**: `mongodb://poliglota_admin:poliglota_pass@127.0.0.1:27017/?authSource=admin`
- Por consola `mongosh`:
  ```powershell
  docker exec -it poliglota_mongodb mongosh -u poliglota_admin -p poliglota_pass --authenticationDatabase admin poliglota_nosql --eval "db.getCollectionNames().forEach(c => { print('=== ' + c + ' (' + db[c].countDocuments() + ') ==='); printjson(db[c].findOne()); })"
  ```

### 3. Apache Cassandra (`cqlsh`)
```powershell
docker exec -it poliglota_cassandra cqlsh -k poliglota_ks -e "DESCRIBE TABLES;"
```
Y para consultar cualquiera de las tablas desnormalizadas creadas:
```powershell
docker exec -it poliglota_cassandra cqlsh -k poliglota_ks -e "SELECT * FROM <nombre_tabla_cql> LIMIT 10;"
```

### 4. Neo4j Browser (Grafo Visual)
1. Abre **http://127.0.0.1:7474** en tu navegador.
2. Inicia sesión con usuario `neo4j` y contraseña `poliglota_pass`.
3. Ejecuta la consulta Cypher:
   ```cypher
   MATCH (n)-[r]->(m) RETURN n, r, m LIMIT 100;
   ```
