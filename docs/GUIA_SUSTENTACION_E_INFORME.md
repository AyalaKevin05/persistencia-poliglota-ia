# Guía para el Informe Técnico de Evidencias, Video y Sustentación en Vivo

Este documento te sirve como **plantilla directa** para redactar el **Informe Técnico de Evidencias** (entregable #6), grabar el **Video Demostrativo de 3 a 5 minutos** (entregable #7) y responder con dominio técnico durante la **Sustentación en Vivo**.

---

## 1. Plantilla del Informe Técnico de Evidencias

### Portada
- **Título:** Sistema Multi-Agente de Persistencia Políglota Automatizada con IA Generativa
- **Integrante(s):** `[Tu Nombre Completo]`
- **Asignatura:** Bases de Datos II — Politécnico Colombiano Jaime Isaza Cadavid
- **Docente:** Manolo Pájaro Borrás
- **Fecha:** `[Fecha de Entrega]`
- **Repositorio Git:** `[URL de tu repositorio GitHub / GitLab]`

### Resumen Arquitectónico
El sistema se diseñó bajo una arquitectura por capas desacopladas (`webapp` para presentación en Django, `agents` para los 6 agentes especializados e `infrastructure` para conectores de bases de datos y cliente Gemini). Todas las credenciales se inyectan mediante variables de entorno (`.env`).

### Lista de Capturas de Pantalla Obligatorias a Incluir
1. **Infraestructura Docker activa:** Captura de `docker compose ps` mostrando los 5 contenedores (`poliglota_postgres`, `poliglota_mysql`, `poliglota_mongodb`, `poliglota_cassandra`, `poliglota_neo4j`) en estado `healthy` y los indicadores en verde en la barra superior de la web.
2. **Carga de script con errores y parametrización:** Captura de la interfaz Django con `mysql_ecommerce_con_errores.sql` o `postgres_universidad_con_errores.sql` cargado y el selector numérico fijado (ej. `10` registros por tabla).
3. **Auditoría Etapa 1 (Dialecto + ROLLBACK + Autocorrección):** Captura de la pestaña *"Dialecto y SQL Corregido"* mostrando el puntaje de patrones ponderados, el fallo detectado en el Intento #1, la validación limpia con `ROLLBACK` en el Intento #2 y el comparador lado a lado del SQL original frente al corregido.
4. **Auditoría Etapas 2 y 3 (`information_schema` y Poblado):** Captura de la pestaña *"Esquema SQL y Poblado"* + captura en **DBeaver** (conectado a `localhost:5432` o `localhost:3307`) mostrando el diagrama ER y el conteo exacto de filas en las tablas.
5. **Evidencia en MongoDB:** Captura de la justificación en la pestaña *"MongoDB (Documental)"* + captura en **MongoDB Compass** o `mongosh` evidenciando los subdocumentos embebidos y referencias por ID.
6. **Evidencia en Apache Cassandra:** Captura de la pestaña *"Apache Cassandra (Columnar)"* + captura de terminal ejecutando `cqlsh` (`DESCRIBE TABLE ...` y `SELECT * FROM ...`) evidenciando las `PRIMARY KEY ((partition_key), clustering_key)`.
7. **Evidencia en Neo4j:** Captura de la pestaña *"Neo4j (Grafos)"* + captura del grafo visual interactivo en **Neo4j Browser (`http://127.0.0.1:7474`)** tras ejecutar `MATCH (n)-[r]->(m) RETURN n, r, m;`.

---

## 2. Guion Recomendado para el Video Demostrativo (3 a 5 minutos)

- **0:00 – 0:35 | Infraestructura y Seguridad:** Muestra brevemente `docker compose ps` con los 5 contenedores activos, la estructura modular de carpetas (`agents/`, `infrastructure/`, `webapp/`) y que `.gitignore` excluye `.env` y `venv/`.
- **0:35 – 1:30 | Carga de Script con Errores y Ejecución:** En `http://127.0.0.1:8000/`, carga uno de los scripts de `ejemplos_sql/`, señala los errores deliberados de sintaxis y semántica, selecciona la cantidad de registros (ej. `8`) y pulsa **"Ejecutar Flujo Políglota Completo"**, mostrando cómo la consola actualiza en tiempo real sin bloquear la página.
- **1:30 – 2:30 | Revisión de Detección, ROLLBACK e `information_schema`:** Muestra el puntaje del dialecto detectado, explica que antes de puntuar se limpiaron comentarios y literales, muestra cómo falló el primer intento con `ROLLBACK` y cómo Gemini reparó el script. Muestra las PK/FK leídas desde `information_schema` y el orden topológico de inserción.
- **2:30 – 4:30 | Verificación Real en los 4 Destinos:**
  1. Muestra las tablas pobladas en el motor SQL (DBeaver o consola).
  2. Muestra en MongoDB Compass / `mongosh` qué relaciones se embebieron y cuáles quedaron por referencia.
  3. Muestra en `cqlsh` el `KEYSPACE poliglota_ks` y explica la `Partition Key` y `Clustering Key` elegidas sin `JOIN`s.
  4. Muestra en Neo4j Browser (`http://127.0.0.1:7474`) el grafo renderizado y haz clic sobre una arista creada a partir de la tabla puente para mostrar sus propiedades.

---

## 3. Claves Conceptuales para Defender en la Sustentación en Vivo

1. **¿Por qué limpiamos comentarios y literales antes de detectar el dialecto?**  
   Porque un comentario o texto por defecto como `'Migrado desde PostgreSQL SERIAL'` dentro de un script de MySQL alteraría falsamente el puntaje si se evaluaran expresiones regulares sobre el texto crudo. Nuestro analizador léxico vacía `'...'`, `--`, `#` y `/* */` antes de puntuar, pero conserva los backticks `` ` `` porque son sintaxis estructural de MySQL.

2. **¿Por qué validar tanto con `sqlglot` como en Docker con `ROLLBACK`?**  
   `sqlglot` detecta errores gramaticales rápido sin tocar la red, pero **no conoce la semántica interna del motor** (por ejemplo, en MySQL 8 una `FOREIGN KEY` entre una columna `INT` y otra `INT UNSIGNED` es sintácticamente válida pero falla al crearse en InnoDB; o referenciar una columna con nombre inexistente). Probar dentro de una transacción revertida con `ROLLBACK` en Docker garantiza que el script es 100% ejecutable sin dejar basura previa a la Etapa 2.

3. **¿Cómo garantizamos que no fallen las llaves foráneas al poblar la cantidad exacta `N`?**  
   Construimos un grafo dirigido a partir de `information_schema` y aplicamos **ordenamiento topológico (algoritmo de Kahn)** para poblar siempre las tablas padre antes que las tablas hijo, leyendo las PKs reales generadas (`SERIAL` / `AUTO_INCREMENT`) e inyectándolas como dominio válido en las FKs de las tablas hijas.

4. **¿Qué criterio técnico sigue cada motor NoSQL?**
   - **MongoDB (Agregados Documentales):** Embebe relaciones `1:N` de composición o detalles de lectura conjunta para lograr atomicidad y localidad de lectura en un solo documento; referencia por ID entidades maestras independientes o relaciones `N:M` para evitar duplicación masiva y anomalías de actualización.
   - **Apache Cassandra (Query-Driven / Chebotko):** No soporta `JOIN`s ni integridad referencial; primero se diseñan las consultas y se crean tablas desnormalizadas donde la **Partition Key** determina en qué nodo cae el dato por hash (`WHERE pk = ?`) y la **Clustering Key** determina el orden físico en disco y la unicidad de cada fila dentro de la partición.
   - **Neo4j (Grafo de Propiedades Etiquetado):** Las entidades de negocio son **Nodos (`:Etiqueta`)**, las FKs directas son **aristas dirigidas**, y las **tablas puente `N:M`** desaparecen como tablas intermedias para convertirse en **relaciones dirigidas con propiedades** (ej. `nota_definitiva`, `cantidad`, `precio_unitario`), permitiendo recorridos en tiempo proporcional al vecindario local sin costo de `JOIN`s globales.
