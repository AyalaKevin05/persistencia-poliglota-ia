# Informe Técnico de Evidencias: Sistema Multi-Agente de Persistencia Políglota con IA

**Institución:** Politécnico Colombiano Jaime Isaza Cadavid  
**Asignatura:** Bases de Datos II  
**Docente:** Manolo Pájaro Borrás  
**Autor:** Kevin Ayala  
**Fecha:** Diciembre de 2026  

---

## 1. Resumen Ejecutivo y Arquitectura

El presente proyecto implementa una plataforma web modular en **Python 3.12 y Django 5.2** que orquesta un flujo asíncrono de **seis agentes inteligentes** conectados a **Google Gemini (`gemini-3.8-flash`)** sobre una infraestructura reproducible de **cinco contenedores Docker** (`PostgreSQL 16`, `MySQL 8.0`, `MongoDB 7.0`, `Apache Cassandra 4.1` y `Neo4j 5 Community`).

El sistema recibe cualquier script `.sql` con errores sintácticos o semánticos, identifica estrictamente su dialecto previa limpieza léxica, repara el esquema validándolo con `sqlglot` y dentro de una transacción real con `ROLLBACK` en Docker, inspecciona `information_schema`, genera e inserta la cantidad exacta de registros sintéticos solicitada respetando el orden topológico de llaves foráneas, y migra automáticamente el modelo y los datos hacia los paradigmas documental, columnar y de grafos.

### Separación de Responsabilidades (Arquitectura por Capas)

- **Capa de Presentación (`webapp/`):** Vistas HTTP/JSON en Django, carga de archivos `.sql`, control de volumen validado (`1..50`), monitoreo de salud de contenedores, consola de eventos asíncrona sin bloqueos y visor de auditoría en 5 pestañas con descarga del SQL corregido.
- **Capa de Agentes y Orquestación (`agents/`):** `PipelineOrchestrator` sobre hilos (`threading.Thread`) y seis agentes especializados independientes (`stage1_detector_fixer.py` a `stage6_neo4j_agent.py`).
- **Capa de Infraestructura y Seguridad (`infrastructure/`):** Conectores dedicados para SQL (`psycopg` / `PyMySQL`), MongoDB (`pymongo`), Cassandra (`cassandra-driver` + respaldo `cqlsh`), Neo4j (`neo4j` Bolt driver) y cliente `google-genai`, cargando credenciales exclusivamente desde variables de entorno (`.env` excluido en `.gitignore`).

---

## 2. Evidencia de Infraestructura Docker y Salud de Servicios

Los cinco motores de bases de datos se despliegan mediante un único archivo `docker-compose.yml` con pruebas de salud (`healthcheck`) activas.

![Verificación de Contenedores Docker y PostgreSQL](evidencias/09_terminal_docker_y_psql.png)

---

## 3. Evidencia de la Interfaz Web y Etapa 1 (Detección, `ROLLBACK` y Autocorrección SQL)

Para la demostración integral se cargó el script de prueba **`postgres_universidad_con_errores.sql`** y se parametrizó un volumen exacto de **`6` registros sintéticos por tabla** (`24` registros relacionales en total). El script contenía cuatro errores deliberados además de un comentario trampa con palabras clave de MySQL (`AUTO_INCREMENT ENGINE=InnoDB UNSIGNED`):

1. Error léxico/sintáctico: `CREAT TABLE facultades` mal escrito.
2. Error sintáctico: ausencia de coma antes de `CONSTRAINT fk_est_facultad` en `estudiantes`.
3. Error semántico de orden DDL: creación de la tabla puente `matriculas` antes de existir la tabla padre `asignaturas`.
4. Error semántico de integridad referencial: llave foránea apuntando a la columna inexistente `asignaturas(id_materia_inexistente)` en vez de `asignaturas(id_asignatura)`.

### Resultados verificados en la Etapa 1:
- **Limpieza léxica efectiva:** El comentario trampa con tokens de MySQL fue descartado antes de puntuar, obteniendo **PostgreSQL = 28 pts vs. MySQL = 0 pts (100% de confianza)**.
- **Ciclo de validación y reparación:** En el Intento #1, `sqlglot` y la ejecución transaccional en Docker detectaron los fallos; el agente Gemini reparó tanto la sintaxis como el orden topológico del DDL y el nombre de la columna referenciada. En el **Intento #2**, el script superó `sqlglot` y ejecutó limpiamente contra `poliglota_postgres` dentro de una transacción revertida con **`ROLLBACK`**.

![Interfaz General Django en Ejecución al 100%](evidencias/01_django_interfaz_general.png)

![Comparador de Dialecto, Bitácora ROLLBACK y SQL Original vs Corregido](evidencias/02_django_dialecto_y_sql_corregido.png)

*(Adicionalmente se verificó el flujo completo con el dialecto **MySQL 8.0** mediante `mysql_ecommerce_con_errores.sql`, obteniendo **MySQL = 53 pts vs. PostgreSQL = 0 pts**, reparando errores `PRIMARI KEY`, comas sobrantes e incompatibilidad `INT` vs `INT UNSIGNED` en llaves foráneas).*

---

## 4. Evidencia de las Etapas 2 y 3 (`information_schema` y Poblado Sintético Topológico)

Una vez materializado el DDL corregido, el agente de la Etapa 2 consultó directamente las vistas estándar `information_schema.tables`, `information_schema.columns`, `information_schema.table_constraints` y `information_schema.key_column_usage`, identificando **4 tablas** y **4 llaves foráneas**, y clasificando automáticamente a `matriculas` como tabla puente asociativa (`bridge_nm`).

El agente de la Etapa 3 aplicó **ordenamiento topológico (algoritmo de Kahn)**:
`facultades → asignaturas → estudiantes → matriculas`

Insertó exactamente **`6/6` registros por tabla** (`24` filas totales), cumpliendo todas las restricciones `NOT NULL`, `UNIQUE`, `JSONB` y `CHECK` (`nota_definitiva` entre `0.0` y `5.0`, `creditos` entre `1` y `8`).

![Esquema Verificado desde information_schema y Poblado Sintético](evidencias/03_django_information_schema_y_poblado.png)

---

## 5. Evidencia de la Etapa 4: Migración Documental a MongoDB

### Justificación Técnica del Modelado Documental
El agente documental diseñó un esquema **híbrido (Embebido + Referencia)** en la base `poliglota_nosql`:
- **Subdocumentos embebidos:** La tabla puente `matriculas` se embebió como el arreglo `matriculas_detalle[]` dentro de cada documento de la colección `estudiantes` (junto con el subdocumento nativo `perfil_extra`), permitiendo consultar el expediente académico completo de un estudiante en una sola lectura atómica.
- **Referencias por identificador:** Las entidades maestras `facultades` (`6` documentos) y `asignaturas` (`6` documentos) se mantuvieron en colecciones independientes referenciadas mediante `id_facultad` e `id_asignatura`, evitando duplicar datos del catálogo académico en múltiples estudiantes y previniendo anomalías de actualización (`18` documentos totales en `3` colecciones).

![Auditoría de Migración Documental a MongoDB en Django](evidencias/04_django_mongodb_documental.png)

![Verificación Real en Contenedor MongoDB con mongosh](evidencias/10_terminal_mongosh.png)

---

## 6. Evidencia de la Etapa 5: Migración Columnar a Apache Cassandra

### Justificación Técnica del Modelado Query-Driven (CQL)
Siguiendo la metodología orientada a consultas (sin `JOIN`s ni llaves foráneas), el agente pre-desnormalizó los atributos descriptivos de las tablas padre y creó **4 tablas CQL** en el `KEYSPACE poliglota_ks`:

1. `asignaturas_por_facultad` — `PRIMARY KEY (id_facultad, codigo_asignatura, id_asignatura)`: agrupa todas las materias de una facultad en una misma partición física ordenadas por código.
2. `estudiantes_por_facultad` — `PRIMARY KEY (id_facultad, creado_en, id_estudiante) WITH CLUSTERING ORDER BY (creado_en DESC, id_estudiante DESC)`: recupera los estudiantes más recientes de una facultad en tiempo constante por partición.
3. `matriculas_por_estudiante` — `PRIMARY KEY (id_estudiante, periodo_academico, id_asignatura) WITH CLUSTERING ORDER BY (periodo_academico DESC, id_asignatura DESC)`: historial académico completo desnormalizado de un estudiante ordenado del semestre más reciente al más antiguo.
4. `matriculas_por_asignatura_periodo` — `PRIMARY KEY ((id_asignatura, periodo_academico), id_estudiante)`: utiliza **Partition Key compuesta** `(id_asignatura, periodo_academico)` para distribuir uniformemente las listas de clase por materia y semestre en el clúster.

![Diseño Query-Driven y Claves de Partición/Agrupamiento en Cassandra](evidencias/05_django_cassandra_claves.png)

![DDL CQL Ejecutado y Muestra de Filas Leídas desde Cassandra](evidencias/06_django_cassandra_ddl_y_filas.png)

![Verificación Directa en Contenedor Cassandra con cqlsh](evidencias/11_terminal_cqlsh.png)

---

## 7. Evidencia de la Etapa 6: Migración de Grafos a Neo4j

### Justificación Técnica del Grafo de Propiedades Etiquetado
El agente de grafos transformó el modelo relacional hacia **Cypher** sobre el contenedor `poliglota_neo4j`:
- **Nodos etiquetados (`18` nodos totales):** `:Facultad` (`6`), `:Asignatura` (`6`) y `:Estudiante` (`6`), serializando de forma segura atributos complejos para compatibilidad nativa con propiedades de grafo.
- **Relaciones dirigidas desde FKs (`12` aristas `:PERTENECE_A`):** `(:Estudiante)-[:PERTENECE_A]->(:Facultad)` (`6`) y `(:Asignatura)-[:PERTENECE_A]->(:Facultad)` (`6`).
- **Transformación de tabla puente en relación con propiedades (`6` aristas `:MATRICULADO_EN`):** La tabla asociativa `matriculas` no se creó como un nodo intermedio artificial, sino como la arista dirigida `(:Estudiante)-[:MATRICULADO_EN {periodo_academico, nota_definitiva, fecha_matricula}]->(:Asignatura)`, habilitando recorridos directos de recomendación académica y análisis curricular.

![Auditoría de Nodos, Relaciones y Sentencias Cypher en Django](evidencias/07_django_neo4j_auditoria.png)

![Grafo Visual Interactivo Renderizado en Neo4j Browser](evidencias/08_neo4j_browser_grafo_visual.png)

---

## 8. Conclusiones

1. La combinación de **análisis estático (`sqlglot`)** con **validación transaccional real (`ROLLBACK`) en Docker** demostró ser indispensable: mientras el parser estático detecta errores gramaticales inmediatos, el motor relacional contenedorizado captura errores semánticos profundos (orden de dependencias FK, columnas inexistentes o tipos incompatibles como `INT` vs `INT UNSIGNED` en MySQL 8).
2. La lectura directa desde **`information_schema`** junto con el **ordenamiento topológico de Kahn** garantizó una tasa del 100% de éxito en integridad referencial al poblar exactamente la cantidad de registros solicitada por el usuario.
3. La **persistencia políglota asistida por agentes de IA** permitió adaptar automáticamente un mismo dominio relacional a tres patrones de acceso NoSQL complementarios: agregados JSON de lectura atómica en **MongoDB**, particionamiento columnar sin `JOIN`s en **Apache Cassandra** y navegación de relaciones enriquecidas con propiedades en **Neo4j**.
