-- ============================================================================
-- SCRIPT DE PRUEBA 2: SISTEMA UNIVERSITARIO (DIALECTO POSTGRESQL CON ERRORES)
-- Comentario trampa para probar limpieza léxica: AUTO_INCREMENT ENGINE=InnoDB UNSIGNED
-- Contiene 4 tablas relacionadas (1:N y tabla puente N:M) con errores deliberados:
--   1. Error de sintaxis: `CREAT TABLE` mal escrito en `facultades`.
--   2. Error semántico de orden: `matriculas` aparece ANTES de `asignaturas`.
--   3. Error semántico de referencia: `matriculas` apunta a la columna inexistente
--      `asignaturas(id_materia_inexistente)` en lugar de `asignaturas(id_asignatura)`.
--   4. Error de sintaxis: falta coma antes de `CONSTRAINT fk_est_facultad` en `estudiantes`.
-- ============================================================================

CREAT TABLE facultades (
    id_facultad SERIAL PRIMARY KEY,
    codigo_facultad VARCHAR(20) NOT NULL UNIQUE,
    nombre_facultad TEXT NOT NULL,
    decano VARCHAR(120) NOT NULL,
    presupuesto_anual NUMERIC(14, 2) NOT NULL DEFAULT 50000000::numeric
);

CREATE TABLE estudiantes (
    id_estudiante SERIAL PRIMARY KEY,
    documento VARCHAR(25) NOT NULL UNIQUE,
    nombre_estudiante VARCHAR(130) NOT NULL,
    correo_institucional VARCHAR(130) NOT NULL UNIQUE,
    id_facultad INTEGER NOT NULL,
    perfil_extra JSONB DEFAULT '{"becado": false}'::jsonb,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT NOW()
    CONSTRAINT fk_est_facultad FOREIGN KEY (id_facultad) REFERENCES facultades (id_facultad)
);

-- Error semántico: tabla puente creada antes que `asignaturas` y referenciando columna errónea
CREATE TABLE matriculas (
    id_estudiante INTEGER NOT NULL,
    id_asignatura INTEGER NOT NULL,
    periodo_academico VARCHAR(15) NOT NULL DEFAULT '2026-2',
    nota_definitiva NUMERIC(3, 2) NOT NULL CHECK (nota_definitiva >= 0.0 AND nota_definitiva <= 5.0),
    fecha_matricula TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (id_estudiante, id_asignatura),
    CONSTRAINT fk_mat_estudiante FOREIGN KEY (id_estudiante) REFERENCES estudiantes (id_estudiante),
    CONSTRAINT fk_mat_asignatura FOREIGN KEY (id_asignatura) REFERENCES asignaturas (id_materia_inexistente)
);

CREATE TABLE asignaturas (
    id_asignatura SERIAL PRIMARY KEY,
    codigo_asignatura VARCHAR(20) NOT NULL UNIQUE,
    nombre_asignatura VARCHAR(140) NOT NULL,
    creditos INTEGER NOT NULL CHECK (creditos >= 1 AND creditos <= 8),
    id_facultad INTEGER NOT NULL REFERENCES facultades (id_facultad)
);
